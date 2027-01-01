"""Results of the plant's other applications, read from their Kafka topics.

The reader has its own consumer group, so it takes nothing away from other readers. Offsets
are committed only after the messages are stored: a message may come twice, never not at all,
and `store` must accept that. A message that cannot be used goes to the reject log with its
reason and does not hold up the rest.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from confluent_kafka import Consumer, KafkaError, KafkaException, Message
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.orm import Session

from pmp.core import Database, Settings, TimeSeriesError
from pmp.ingestion.service import log_rejection, set_transport_state

logger = logging.getLogger(__name__)

TRANSPORT = "kafka"
MAX_GROUP = 200
STATE_EVERY = timedelta(seconds=15)
RETRY_S = 5.0

# The storage is away. Any other error comes from the message and would come again.
_AWAY = (OperationalError, InterfaceError, TimeSeriesError)

# (session, topic, payload, now): stores one message; ValueError: it cannot be used.
Store = Callable[[Session, str, bytes, datetime], object]


@dataclass(frozen=True)
class KafkaConfig:
    servers: str
    topics: tuple[str, ...]
    group: str
    security: str = "plaintext"
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    mechanism: str = "SCRAM-SHA-512"
    ca_file: Path | None = None

    @property
    def encrypted(self) -> bool:
        return self.security in ("ssl", "sasl_ssl")

    def client_settings(self) -> dict[str, Any]:
        found: dict[str, Any] = {
            "bootstrap.servers": self.servers,
            "group.id": self.group,
            "enable.auto.commit": False,
            "auto.offset.reset": "earliest",  # at first, all that the topic still holds
            "security.protocol": self.security,
        }
        if self.security.startswith("sasl_"):
            found |= {
                "sasl.mechanism": self.mechanism,
                "sasl.username": self.username or "",
                "sasl.password": self.password or "",
            }
        if self.ca_file and self.encrypted:
            found["ssl.ca.location"] = str(self.ca_file)
        return found


def kafka_config(settings: Settings) -> KafkaConfig | None:
    """The cluster in the settings, or None when no server is set."""
    if not settings.kafka_servers:
        return None
    secret = settings.kafka_password
    return KafkaConfig(
        servers=settings.kafka_servers,
        topics=tuple(t.strip() for t in settings.kafka_topics.split(",") if t.strip()),
        group=settings.kafka_group,
        security=settings.kafka_security,
        username=settings.kafka_username,
        password=secret.get_secret_value() if secret else None,
        mechanism=settings.kafka_sasl_mechanism,
        ca_file=settings.kafka_ca_file,
    )


class KafkaReader:
    """Reads and stores until stopped. One instance per process."""

    def __init__(
        self,
        database: Database,
        config: KafkaConfig,
        store: Store,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.database, self.config, self.store, self.clock = database, config, store, clock
        self.stopping = threading.Event()
        self._error: str | None = None
        self._noted: datetime | None = None

    def run(self) -> None:
        consumer = Consumer({**self.config.client_settings(), "error_cb": self._on_error})
        consumer.subscribe(list(self.config.topics), on_assign=self._on_assign)
        self._note(connected=False)
        try:
            while not self.stopping.is_set():
                self._step(consumer)
        finally:
            consumer.close()
            self._note(connected=False)

    def stop(self) -> None:
        self.stopping.set()

    def _step(self, consumer: Consumer) -> None:
        messages = []
        for m in consumer.consume(MAX_GROUP, timeout=1.0):
            if error := m.error():
                self._on_error(error)
            else:
                messages.append(m)
        if messages:
            self._keep(messages)
            if self.stopping.is_set():
                return
            try:
                consumer.commit(asynchronous=False)
            except KafkaException as error:  # they come again, which `store` accepts
                logger.warning("Could not commit the Kafka offsets: %s", error)
            self._error = None
            self._note(connected=True, message=True)
        elif self._noted is None or self.clock() - self._noted >= STATE_EVERY:
            assigned = bool(consumer.assignment())
            if assigned or self._error is not None:
                self._note(connected=self._error is None)
            # else another worker of the group reads the topics, and says so

    def _keep(self, messages: Sequence[Message]) -> None:
        """Store the group in one transaction; while the database is away, try again."""
        while not self.stopping.is_set():
            try:
                with self.database.session() as session:
                    for m in messages:
                        self._keep_one(session, m)
                return
            except Exception:
                logger.exception("Could not store %d Kafka messages; they wait", len(messages))
                self.stopping.wait(RETRY_S)

    def _keep_one(self, session: Session, message: Message) -> None:
        topic, now = message.topic() or "", self.clock()
        try:
            with session.begin_nested():
                self.store(session, topic, message.value() or b"", now)
        except _AWAY:
            raise
        except Exception as error:
            known = isinstance(error, ValueError)
            if not known:
                logger.exception("Could not store a message of %s; it is refused", topic)
            log_rejection(
                session,
                source=topic,
                transport=TRANSPORT,
                reason="malformed" if known else "not_stored",
                now=now,
                detail=str(error) if known else f"{type(error).__name__}: {error}",
            )

    def _on_assign(self, _consumer: Consumer, partitions: Sequence[object]) -> None:
        logger.info("Reading %d partitions of %s", len(partitions), ", ".join(self.config.topics))
        self._error = None
        self._note(connected=True)

    def _on_error(self, error: KafkaError) -> None:
        logger.warning("Kafka: %s", error)
        self._error = error.str()
        self._note(connected=False)

    def _note(self, *, connected: bool, message: bool = False) -> None:
        now = self._noted = self.clock()
        try:
            with self.database.session() as session:
                set_transport_state(
                    session,
                    TRANSPORT,
                    url=self.config.servers,
                    topic=", ".join(self.config.topics),
                    connected=connected,
                    now=now,
                    error=self._error,
                    message_at=now if message else None,
                )
        except Exception:  # the state is informative; never stop the reader over it
            logger.exception("Could not record the Kafka connection state")
