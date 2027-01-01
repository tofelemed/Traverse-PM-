"""Live data over MQTT (PHI-001 §5.1, change 1 of §19).

PMP subscribes to `<prefix>/+/samples` on the plant broker with QoS 1 and a persistent
session. Each message is one JSON batch; it is mapped, checked and stored exactly as a
REST batch, and acknowledged (PUBACK) only after the database commit, so a crash before
the commit makes the broker deliver it again. A message that cannot be read is kept in
the reject log with its reason and acknowledged; the subscriber never stops on one bad
message. The connection state is written for the ingestion-health screen.

With the format `traverse` it reads the production OT gateway instead (pmp.ingestion.gateway):
one value per message, stored in groups because the plant sends hundreds a second.
"""

from __future__ import annotations

import contextlib
import json
import logging
import queue
import ssl
import threading
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from paho.mqtt import client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from pydantic import ValidationError
from sqlalchemy import Connection
from sqlalchemy.exc import InterfaceError, OperationalError

from pmp.core import (
    Database,
    LockKey,
    Settings,
    TimeSeriesError,
    holds_advisory_lock,
    try_advisory_lock,
)
from pmp.ingestion.domain import BatchIn, SampleIn
from pmp.ingestion.gateway import DEFAULT_IGNORED, DEFAULT_TOPICS, Point, Refusal, parse_point
from pmp.ingestion.service import (
    ingest_batch,
    log_rejection,
    record_unmapped,
    set_transport_state,
)
from pmp.registry import is_calculated_source, resolve_tag_ids

logger = logging.getLogger(__name__)
TRANSPORT = "mqtt"
STATE_EVERY = timedelta(seconds=5)  # the last-message time is written at most this often
LOOK_EVERY = timedelta(seconds=15)  # the connection and the lock are looked at this often
MAX_GROUP = 500  # single-value messages stored in one transaction
# The broker holds back new messages while too many wait for their acknowledgement (20 by
# default in Mosquitto), so a group is stored as soon as no further message is at hand.
GROUP_WAIT_S = 0.005
RETRY_S = 5.0


class MessageFormat(StrEnum):
    BATCH = "batch"  # pmp/v1/<source>/samples, the JSON of the REST interface
    TRAVERSE = "traverse"  # OT/<site>/.../<device>/<group>/<item>, one value per message


@dataclass(frozen=True)
class BrokerConfig:
    url: str  # mqtt://host:1883 or mqtts://host:8883
    topic_prefix: str = "pmp/v1"
    username: str | None = None
    password: str | None = None
    ca_file: Path | None = None
    client_id: str = "pmp-subscriber"
    message_format: MessageFormat = MessageFormat.BATCH
    topics: tuple[str, ...] = DEFAULT_TOPICS  # traverse format only
    ignored_items: frozenset[str] = DEFAULT_IGNORED  # traverse format only

    @property
    def filters(self) -> tuple[str, ...]:
        if self.message_format is MessageFormat.TRAVERSE:
            return self.topics
        return (f"{self.topic_prefix.rstrip('/')}/+/samples",)

    @property
    def topic(self) -> str:
        """The subscribed topics, for the screen and the logs."""
        return ", ".join(self.filters)

    def topic_of(self, source: str) -> str:
        """Where one source's messages arrive, for the screen."""
        if self.message_format is MessageFormat.TRAVERSE:
            return f"OT/{source}/#"
        return f"{self.topic_prefix.rstrip('/')}/{source}/samples"

    @property
    def display_url(self) -> str:
        """The URL without credentials, for the screen and the logs."""
        u = urlparse(self.url)
        return f"{u.scheme}://{u.hostname}:{self.port}"

    @property
    def tls(self) -> bool:
        return urlparse(self.url).scheme in ("mqtts", "ssl")

    @property
    def port(self) -> int:
        return urlparse(self.url).port or (8883 if self.tls else 1883)

    @property
    def host(self) -> str:
        return urlparse(self.url).hostname or "localhost"


def broker_config(settings: Settings) -> BrokerConfig | None:
    """The broker in the settings, or None when no URL is set."""
    if not settings.mqtt_url:
        return None
    return BrokerConfig(
        url=settings.mqtt_url,
        topic_prefix=settings.mqtt_topic_prefix,
        username=settings.mqtt_username,
        password=settings.mqtt_password.get_secret_value() if settings.mqtt_password else None,
        ca_file=settings.mqtt_ca_file,
        client_id=settings.mqtt_client_id,
        message_format=MessageFormat(settings.mqtt_format),
        topics=_items(settings.mqtt_topics) or DEFAULT_TOPICS,
        ignored_items=frozenset(_items(settings.mqtt_ignore_items)),
    )


def _items(text: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in text.split(",") if part.strip())


def source_of(topic: str, prefix: str) -> str | None:
    """`pmp/v1/gw-site-a-01/samples` -> `gw-site-a-01`; None for any other topic."""
    head = prefix.rstrip("/") + "/"
    if not topic.startswith(head) or not topic.endswith("/samples"):
        return None
    source = topic[len(head) : -len("/samples")]
    return source if source and "/" not in source else None


def handle_message(
    database: Database,
    config: BrokerConfig,
    topic: str,
    payload: bytes,
    *,
    now: datetime,
    late_window: timedelta,
) -> tuple[int, int]:
    """Store one message in one transaction. Returns (accepted, rejected). A message that
    cannot be read is kept in the reject log and counts as one rejection."""
    source = source_of(topic, config.topic_prefix) or topic[:100]
    reason, detail = None, None
    batch = None
    try:
        data = json.loads(payload)
        if isinstance(data, dict) and "source" not in data:
            data["source"] = source
        batch = BatchIn.model_validate(data)
        if batch.source != source:
            reason, detail = "source_mismatch", f"payload source {batch.source!r} on {topic}"
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        reason, detail = "malformed", f"not JSON: {error}"
    except ValidationError as error:
        reason, detail = "malformed", str(error.errors()[0].get("msg", "invalid"))[:500]
    with database.session() as session:
        if reason is not None or batch is None:
            log_rejection(
                session,
                source=source,
                transport=TRANSPORT,
                reason=reason or "malformed",
                now=now,
                detail=detail,
            )
            return 0, 1
        result = ingest_batch(session, batch, now=now, late_window=late_window, transport=TRANSPORT)
    return result.accepted, len(result.rejected)


def handle_points(
    database: Database,
    config: BrokerConfig,
    messages: Sequence[tuple[str, bytes]],
    *,
    now: datetime,
    late_window: timedelta,
) -> tuple[int, int]:
    """Store single-value messages in one transaction. Returns (accepted, refused).

    A tag that is not registered is counted in the unmapped list, without a reject-log
    entry: the plant sends every loop continuously, registered or not.
    """
    points: dict[str, list[SampleIn]] = {}
    refusals: list[Refusal] = []
    for topic, payload in messages:
        parsed = parse_point(topic, payload, config.ignored_items)
        if isinstance(parsed, Point):
            points.setdefault(parsed.source, []).append(parsed.sample)
        elif isinstance(parsed, Refusal):
            refusals.append(parsed)
    accepted, refused = 0, len(refusals)
    if not points and not refusals:
        return 0, 0
    with database.session() as session:
        for refusal in refusals:
            log_rejection(
                session,
                source=refusal.source,
                transport=TRANSPORT,
                reason=refusal.reason,
                now=now,
                detail=refusal.detail,
            )
        for source, samples in sorted(points.items()):
            known = resolve_tag_ids(session, source, {s.tag for s in samples})
            if is_calculated_source(source):  # refused as a whole, each on the reject log
                known = {s.tag: 0 for s in samples}
            unmapped = Counter(s.tag for s in samples if s.tag not in known)
            if unmapped:
                record_unmapped(session, source, unmapped, now)
                refused += unmapped.total()
            batch = BatchIn(source=source, samples=[s for s in samples if s.tag in known])
            if batch.samples:
                result = ingest_batch(
                    session, batch, now=now, late_window=late_window, transport=TRANSPORT
                )
                accepted += result.accepted
                refused += len(result.rejected)
    return accepted, refused


class Subscriber:
    """Subscribes and stores until stopped. One instance per process, and of several workers
    one at a time (an advisory lock): the broker knows them by the same client ID and would
    disconnect the one with each connection of the other."""

    def __init__(
        self,
        database: Database,
        config: BrokerConfig,
        *,
        late_window: timedelta,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.database = database
        self.config = config
        self.late_window = late_window
        self.clock = clock
        self.stopping = threading.Event()
        self._last_state: datetime | None = None
        self._looked: datetime | None = None
        self._error: str | None = None  # why the connection is away
        self._waiting: queue.Queue[mqtt.MQTTMessage] = queue.Queue()
        self.client = make_client(config, clean_start=False)
        self.client.manual_ack_set(True)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message

    def _state(self, connected: bool, error: str | None = None, message: bool = False) -> None:
        now = self.clock()
        try:
            with self.database.session() as session:
                set_transport_state(
                    session,
                    TRANSPORT,
                    url=self.config.display_url,
                    topic=self.config.topic,
                    connected=connected,
                    now=now,
                    error=error,
                    message_at=now if message else None,
                )
        except Exception:  # the state is informative; never stop the subscriber over it
            logger.exception("Could not record the MQTT connection state")

    def _on_connect(self, client: mqtt.Client, _u: Any, _f: Any, reason: Any, _p: Any) -> None:
        if reason.is_failure:
            logger.warning("MQTT connection refused: %s", reason)
            self._error = f"Connection refused: {reason}"
            self._state(False, self._error)
            return
        client.subscribe([(topic, 1) for topic in self.config.filters])
        logger.info("Subscribed to %s on %s", self.config.topic, self.config.display_url)
        self._error = None
        self._state(True)

    def _on_disconnect(self, _c: mqtt.Client, _u: Any, _f: Any, reason: Any, _p: Any) -> None:
        if not self.stopping.is_set():
            logger.warning("MQTT connection lost: %s", reason)
            self._error = f"Connection lost: {reason}"
        self._state(False, None if self.stopping.is_set() else self._error)

    def _on_message(self, _c: mqtt.Client, _u: Any, message: mqtt.MQTTMessage) -> None:
        self._waiting.put(message)  # stored and acknowledged by _store_groups

    def _note_message(self, now: datetime) -> None:
        if self._last_state is None or now - self._last_state >= STATE_EVERY:
            self._last_state = now
            self._state(True, message=True)

    def _next_group(self) -> list[mqtt.MQTTMessage]:
        """The messages at hand, up to MAX_GROUP; empty when none arrives for a while. A
        batch is a transaction by itself."""
        most = MAX_GROUP if self.config.message_format is MessageFormat.TRAVERSE else 1
        group: list[mqtt.MQTTMessage] = []
        with contextlib.suppress(queue.Empty):
            group.append(self._waiting.get(timeout=0.5))
            while len(group) < most:
                group.append(self._waiting.get(timeout=GROUP_WAIT_S))
        return group

    def _store_groups(self, connection: Connection) -> None:
        """Until stopped, or until another worker may have taken over."""
        while not self.stopping.is_set():
            group = self._next_group()
            if group:
                self._store(group)
            now = self.clock()
            if self._looked is None or now - self._looked >= LOOK_EVERY:
                self._looked = now
                if not holds_advisory_lock(connection, LockKey.SUBSCRIBER):
                    logger.warning("The MQTT subscriber lost its lock; stepping down")
                    return
                connected = self.client.is_connected()
                self._state(connected, None if connected else self._error)

    def _keep(self, group: list[mqtt.MQTTMessage], now: datetime) -> None:
        if self.config.message_format is MessageFormat.TRAVERSE:
            handle_points(
                self.database,
                self.config,
                [(m.topic, bytes(m.payload)) for m in group],
                now=now,
                late_window=self.late_window,
            )
            return
        for message in group:
            handle_message(
                self.database,
                self.config,
                message.topic,
                bytes(message.payload),
                now=now,
                late_window=self.late_window,
            )

    def _store(self, group: list[mqtt.MQTTMessage]) -> None:
        """Store and acknowledge a group. While the database is away the group is tried
        again; a message that fails for another reason is refused on its own, so one bad
        message cannot hold up the plant's data."""
        while not self.stopping.is_set():
            now = self.clock()
            try:
                self._keep(group, now)
            except (OperationalError, InterfaceError, TimeSeriesError):
                logger.exception("Storage not available; %d messages wait", len(group))
                self.stopping.wait(RETRY_S)
                continue
            except Exception as error:
                if len(group) > 1:
                    for message in group:
                        self._store([message])
                    return
                logger.exception("Could not store an MQTT message on %s", group[0].topic)
                if not self._refuse(group[0], now, error):
                    self.stopping.wait(RETRY_S)
                    continue
            for message in group:  # PUBACK only after the commit
                self.client.ack(message.mid, message.qos)
            self._note_message(now)
            return

    def _refuse(self, message: mqtt.MQTTMessage, now: datetime, error: Exception) -> bool:
        """Log a message that cannot be stored; False when the log cannot be written, so the
        message is not acknowledged and nothing is lost without a trace."""
        try:
            with self.database.session() as session:
                log_rejection(
                    session,
                    source=message.topic[:100],
                    transport=TRANSPORT,
                    reason="not_stored",
                    now=now,
                    detail=f"{message.topic[:200]}: {type(error).__name__}",
                )
        except Exception:
            logger.exception("Could not log a refused message on %s", message.topic)
            return False
        return True

    def run(self) -> None:
        self.client.reconnect_delay_set(min_delay=1, max_delay=60)
        while not self.stopping.is_set():
            try:
                self._lead()
            except Exception:
                logger.exception("The MQTT subscriber failed; trying to lead again")
                self.stopping.wait(RETRY_S)

    def _lead(self) -> None:
        with self.database.engine.connect() as connection:
            while not self.stopping.is_set():
                if try_advisory_lock(connection, LockKey.SUBSCRIBER):
                    try:
                        self._read(connection)
                    finally:  # closed and not kept in the pool, so the lock is free again
                        connection.invalidate()
                    return
                self.stopping.wait(RETRY_S)

    def _read(self, connection: Connection) -> None:
        while not self.stopping.is_set():
            try:
                self.client.connect(self.config.host, self.config.port, keepalive=30)
                break
            except OSError as error:
                logger.warning("Cannot reach the MQTT broker: %s", error)
                self._error = f"Cannot reach the broker: {error}"
                self._state(False, self._error)
                self.stopping.wait(10)
        self.client.loop_start()
        try:
            self._store_groups(connection)
        finally:
            self.client.disconnect()
            self.client.loop_stop()
            # Not acknowledged, so the broker sends them again to whoever connects next.
            self._waiting = queue.Queue()

    def stop(self) -> None:
        self.stopping.set()


def make_client(config: BrokerConfig, *, clean_start: bool) -> mqtt.Client:
    client = mqtt.Client(
        CallbackAPIVersion.VERSION2,
        client_id=config.client_id,
        protocol=mqtt.MQTTv311,
        clean_session=clean_start,  # persistent session: QoS 1 messages wait while away
    )
    if config.username:
        client.username_pw_set(config.username, config.password)
    if config.tls:
        context = ssl.create_default_context(cafile=str(config.ca_file) if config.ca_file else None)
        client.tls_set_context(context)
    return client


def check_broker(config: BrokerConfig, timeout_s: float = 5.0) -> tuple[bool, str]:
    """Connect once with a throw-away client id and report what happened."""
    done = threading.Event()
    outcome: dict[str, Any] = {}
    probe = BrokerConfig(
        config.url,
        config.topic_prefix,
        config.username,
        config.password,
        config.ca_file,
        f"{config.client_id}-test",
    )
    client = make_client(probe, clean_start=True)

    def on_connect(_c: mqtt.Client, _u: Any, _f: Any, reason: Any, _p: Any) -> None:
        outcome["ok"] = not reason.is_failure
        outcome["text"] = "Connected" if outcome["ok"] else f"Refused: {reason}"
        done.set()

    client.on_connect = on_connect
    try:
        client.connect(probe.host, probe.port, keepalive=10)
    except OSError as error:
        return False, f"Cannot reach {probe.display_url}: {error}"
    client.loop_start()
    finished = done.wait(timeout_s)
    client.disconnect()
    client.loop_stop()
    if not finished:
        return False, f"No answer from {probe.display_url} within {timeout_s:g} s"
    return bool(outcome["ok"]), str(outcome["text"])
