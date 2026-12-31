# ADR-0001: Storage and application architecture

| Item | Value |
| ---- | ----- |
| Status | Proposed; awaiting approval by the product owner |
| Date | 30 December 2026 |
| Affects | PMP-ARC-001 §6, ingestion, scoring, trends, retention, backup |

## Context

When this was proposed, the platform stored samples, scores and sensor outputs in TimescaleDB
hypertables. The other
Traverse applications store time series in Apache IoTDB and application data in PostgreSQL.
The product owner stated on 30 December 2026 that this platform is to follow the same
arrangement and that all live data arrives through MQTT. Revision B of PMP-ARC-001 also
describes a rebuild as eight services with Kafka.

## Decision

| # | Decision | Origin |
| - | -------- | ------ |
| 1 | Time series (samples, scores, sensor outputs) are stored in Apache IoTDB. | Product owner |
| 2 | PostgreSQL holds configuration, models, alerts, cases, users and audit records. | Product owner |
| 3 | Live data arrives through MQTT; the results of CPA and Instrumental through their existing Kafka topics (31 December 2026). The REST batch interface is retained for other gateways. | Product owner; retention of REST is proposed |
| 4 | The present Python modular monolith is extended. It is not rebuilt as eight services. | Proposed |
| 5 | The platform reads the loop data written by CPA and never writes to it. Its own results go to a separate IoTDB database, proposed as `root.<site>.pdm`, with its own retention period. | Proposed |
| 6 | Raw values are the model inputs. Instrumental and CPA results are context only. | Proposed |
| 7 | Control valves with their loops, and pumps and compressors, are developed in parallel. | Product owner |

## Reference installation

The CPA repository records IoTDB 1.3.2 (tree model) in production, with loop data at
`root.<site>.cpm.<loop>.{pv,sp,op,vp,mode}` and 90 days' retention. In that version the
retention period is set per database and databases cannot be nested, which is the reason for
the separate database in decision 5.

## Consequences

- Without IoTDB, scores and alerts are saved in one PostgreSQL transaction. A transaction
  cannot span both databases, so with IoTDB score writes must be repeatable, and a completion
  record in PostgreSQL must mark each finished cycle.
- The TimescaleDB hourly aggregates, compression and retention functions need replacements.
- Backup and restore must cover two databases.
- TimescaleDB remains in use until the migration is complete and its results match the
  reference data.

## Progress

| Part | Content | State |
| ---- | ------- | ----- |
| 1 | Raw samples and their hourly roll-up in IoTDB, at `PMP_IOTDB_URL` | Built |
| 2 | Scores, sensor outputs and their roll-ups | Built |
| 3 | IoTDB in the production stack; backup and restore of both databases | Built |
| 4 | Removal of TimescaleDB | Built |

Part 1 settled these points, each checked on IoTDB 1.3.2:

- **REST service, not the native client.** Both stored 10,000 values in about half a second.
  The 1.3 client requires SQLAlchemy 1.4, which this application has left behind.
- **Samples are written before the PostgreSQL commit.** Writing the same tag and time again
  replaces the value, so a sender that repeats a batch after a failure causes no duplicates.
- **Time resolution is the server's,** normally one millisecond. Two values of one tag in the
  same millisecond become one.
- **The roll-up is calculated by IoTDB on PMP's request,** every five minutes and after
  each import. Long trends and the history overview can therefore be five minutes behind, and
  half an hour for samples that arrive more than two hours late.

Part 2 settled these, checked in the same way:

- **The runtime status is the completion record.** A cycle's score and outputs are written to
  IoTDB first. Its alerts and the model's runtime status then follow in one PostgreSQL
  transaction. If that fails, the cycle is scored again and replaces what was written.
- **A row is deleted before it is written again.** IoTDB keeps the old value where a null is
  written over it, so a cycle without a Deviation Index would otherwise show the former one.
  Samples always have a value and a quality; only their optional raw quality code can remain
  from an earlier write.
- **A re-score is not one transaction in IoTDB.** Each hour is calculated completely, then
  replaced. A reader can see that hour incomplete for a moment.
- **Speed** on one development machine, IoTDB against TimescaleDB: scoring 100 models with
  5,000 tags took 8.6 s against 6.7 s (limit 30 s). For one year of scores and 60 days of 20
  sensors at one minute, trends took between 9 and 409 ms against 8 and 673 ms.

Part 3 settled these:

- **The backup reads through the REST service.** IoTDB's own backup tool requires the server to be
  stopped and copies all of it, which a server shared with other applications does not allow.
- **Only periods that changed are written.** The server calculates the count and the sums of each
  day, and a day is written again only when they differ from the last copy.
- **PostgreSQL is copied first.** A score without its cycle's status is scored again; a status
  without its score would leave a gap.
- **Existing data is not copied** from TimescaleDB to IoTDB: no installation with field data
  is recorded in this repository.

Part 4 settled these:

- **An upgrade never deletes history.** The migration that removes the old tables stops while they
  hold samples or scores.
- **PostgreSQL is the standard image,** pinned by digest. Nothing in PMP needs an extension that is
  not part of it.

## Responsibilities outside this repository

The data pipeline team will address the following, as stated by the product owner:

- retention of raw data beyond 90 days, because model training needs 6 to 12 months;
- unchanged values: the plant gateway publishes on change only, while this platform treats a
  silent tag as stale. Unchanged values must reach the platform within the stale limit.

## Alternatives considered

- **Retain TimescaleDB:** the least work, but it would leave two time-series databases in the
  Traverse product family.
- **Rebuild as eight services with Kafka:** permits independent scaling, but no present
  capacity limit requires it, and tested functions would have to be written again.
