# Gateway interface control document (OI-01, ARC §7)

The interface between the client's OT gateway and PMP, from PMP's side, as built in
release 0.1.0. Items marked **To confirm** are open until the gateway owner agrees them
(PRD OI-01). The live API description is at
`https://<pmp-host>/api/v1/openapi.json`, for anyone signed in.

## 1. Connection

| Item | Value |
| ---- | ----- |
| Direction | The gateway connects to PMP. PMP never connects into OT networks (NFR-SEC-02). |
| Address | `https://<pmp-host>` on 443, through PMP's reverse proxy. |
| TLS | TLS 1.2 or 1.3; the certificate is issued by the client's corporate CA. Mutual TLS at the proxy is possible. **To confirm** whether it is required. |
| Authentication | `Authorization: ApiKey <key>` on every request. Keys are issued by a PMP administrator (Administration → API keys, or `pmp apikey create --name "Site A gateway" --scope ingest`), shown once, and can be revoked or rotated: a rotated key gets a replacement, and the old one is revoked once the gateway has switched. |
| Key scopes | `ingest`: send samples and history. `results-read`: read current health. A key has one scope; using it for anything else gets 403. |
| Sources of a key | An `ingest` key can be limited to named sources (Administration → API keys, or `--source gw-site-a-01`, once for each). Give each gateway a key for its own source. Data for another source gets 403 with the code `source_not_allowed`, nothing of the request is stored, and the refusal is in PMP's security log. A key without a list may send for every source. An administrator can change the list at any time; the key stays the same. |
| Firewall | Allow the gateway's address to the PMP host on 443 only. |

## 2. Live samples: REST batch (primary)

`POST /api/v1/ingest/samples`, `Content-Type: application/json`, gzip accepted
(`Content-Encoding: gzip`).

```json
{
  "source": "gw-site-a-01",
  "samples": [
    { "tag": "K101.TI1012.PV", "ts": "2026-10-08T14:20:00Z", "v": 78.42, "q": 0 },
    { "tag": "K101.ZI1015.PV", "ts": "2026-10-08T14:20:00Z", "v": 412.0, "q": "Good" },
    { "tag": "K101.TI1018.PV", "ts": "2026-10-08T14:20:00Z", "v": null, "q": "Bad" }
  ]
}
```

| Field | Rule |
| ----- | ---- |
| `source` | The gateway's name, 1 to 100 characters; spaces around it do not count. Tags are registered per source, so the same tag name under two sources is two tags. |
| `tag` | The tag's source name as registered in PMP, 1 to 200 characters. |
| `ts` | ISO 8601 with a time-zone offset (`Z` or `+04:00`); stored in UTC. A time without an offset is refused. The gateway's clock is the sample's clock: keep it synchronised (NTP). |
| `v` | A number. `null` (no value, as OPC UA sends with Bad quality) refuses that sample only. |
| `q` | An OPC UA StatusCode (unsigned 32-bit: bits 30–31 give 00 Good, 01 Uncertain, 10 or 11 Bad) or the strings `Good`, `Uncertain`, `Bad`. Omitted means Good. |
| Unknown fields | Refused (the whole batch, 400). |

**Limits:** at most 10,000 samples and 5 MB per request (the proxy also refuses bodies
over 5 MB). Rate limit: 50 requests per second per key by default
(`PMP_INGEST_RATE_LIMIT`). Recommended: one batch every 5 to 10 seconds.

**Responses**

| Status | Meaning | Gateway action |
| ------ | ------- | -------------- |
| 202 | Stored (committed before the answer). Body: `{"accepted": n, "rejected": [{"index": i, "reason": "…"}]}` | Nothing; log the rejections. |
| 400 | Not valid JSON or not the schema; nothing stored; `errors` lists what is wrong | Fix the payload; do not resend unchanged. |
| 401 / 403 | Key missing, unknown or revoked / key without the `ingest` scope, or not for this `source` (`source_not_allowed`) | Check the key and its sources. |
| 413 | Over 10,000 samples or 5 MB | Split the batch. |
| 429 | Rate limit; `Retry-After` gives the seconds to wait | Wait, then resend. |
| 503 | Database or time-series store unavailable | Buffer and resend later (D-3). |

**Rejection reasons** (one sample refused, the rest stored):

| Reason | Cause |
| ------ | ----- |
| `calculated` | PMP calculates this tag itself (source `PMP-calculated`); it takes no samples. |
| `unregistered_tag` | The tag is not registered for this source. PMP counts it under Plant data → Tags and mapping, where an engineer can register it; it is not written to the reject log. |
| `no_value` | `v` is null. |
| `too_old` | More than 7 days old (`PMP_LATE_DATA_DAYS`). Send older history as a backfill (section 4). |
| `in_future` | More than 5 minutes ahead of PMP's clock. |

**Semantics:** a sample is identified by (source, tag, timestamp). Resending stores it once;
the last value sent wins. Order does not matter, and late samples within 7 days are
accepted, so the gateway can buffer during an outage and resend on reconnection (D-3,
NFR-REL-02).

**Timing:** PMP scores each model every 60 s (per model, at least 10 s), 3 s after the
cycle boundary, with the newest sample of each sensor at or before the boundary. A source
that delivers later than that can be given a longer grace (`pmp ingest grace <source>
<seconds>`, up to 600 s), at the cost of later scores.

**Health:** PMP shows per source and tag what arrived (Plant data → Live data).
A source that sends nothing for 2 of its scan intervals is stale and administrators are
e-mailed, and likewise of a source whose samples are all refused for that long. A clock
difference over 60 s between receive time and sample time is flagged.

## 3. Live samples: MQTT (optional)

Built after release 0.1.0. When `PMP_MQTT_URL` is set, PMP subscribes to
`pmp/v1/<source>/samples` on the client's broker with QoS 1 and a persistent session. The
payload is the same JSON batch as REST, and a message is acknowledged only after it is
stored. Use `mqtts://` for TLS; a plain `mqtt://` broker is shown as not encrypted on
Live data. `PMP_MQTT_TOPIC_PREFIX` changes the `pmp/v1` prefix.

### 3.1 Traverse OT gateway format

With `PMP_MQTT_FORMAT=traverse`, PMP reads the production OT gateway instead. Every value is
its own message:

```text
OT/<site>/<area>/<line>/<device>/<group>/<item>
OT/SITE-A/FCS01/Flow/FIC1001/PIDParams/PV
{"value": 60.4, "unit": "t/h", "quality": "GOOD", "ts": "2026-12-30T06:52:44.761Z",
 "device": "FIC1001", "site": "SITE-A", "item": "PV"}
```

| Subject | Rule |
| ------- | ---- |
| Registry | The source is `<site>` and the tag is `<device>.<item>`, for example `FIC1001.PV` of `SITE-A` |
| `PMP_MQTT_TOPICS` | Topic filters, comma-separated. Default `OT/+/+/+/+/PIDParams/+` |
| `PMP_MQTT_IGNORE_ITEMS` | Items acknowledged but not stored. Default `P,I,D,GW` (controller tuning) |
| Quality | `GOOD`, `UNCERTAIN`, `BAD` in any case, or an OPC UA StatusCode. Anything else, or none, is stored as Bad |
| Identity | `site`, `device` and `item` in the payload must match the topic when present; a mismatch is refused with `source_mismatch` |
| Unregistered tags | Listed under unmapped tags on Live data; not written to the reject log |
| Units | The payload's `unit` is not used; the unit registered for the tag applies |
| Acknowledgement | After the database commit. Messages are stored in groups of up to 500; during a database outage they stay with the broker |

While PMP or its database is away, the broker keeps the messages of PMP's session, up to its
own limit, and discards the rest. Mosquitto's default limit is 1,000 messages, which a plant
of 160 loops can fill within seconds: set `max_queued_messages` for the longest outage to be
bridged. Longer gaps are closed from the history source (section 4).

One PMP system reads one of the two formats. The gateway publishes on change, so a constant
value sends nothing; it must be republished within two scan intervals of the tag, or the tag
is shown as stale.

## 4. History: backfill

`POST /api/v1/ingest/backfill`, a multipart upload of a CSV or Parquet file with the form
field `source`, by an `ingest` key or an engineer in the UI (Plant data → Historical data → Upload history).
It is checked and imported as a background job; the answer gives a job ID, and
`GET /api/v1/jobs/{id}` its progress and report.

| Field | Default | Meaning |
| ----- | ------- | ------- |
| `file` | | `.csv` or `.parquet`, up to `PMP_BACKFILL_MAX_MB` (2 GB). |
| `layout` | detected | `long` (columns ts, tag, value, quality) or `wide` (ts and one column per tag). |
| `mode` | `skip` | Where samples exist already: `skip` keeps them, `overwrite` replaces them. An API key may only use `skip`; replacing history needs a signed-in user. |
| `preview` | false | Check and report only; import later with `POST /api/v1/ingest/backfill/{upload_id}/load`. |
| `naive_as_utc` | false | Treat times without an offset as UTC (otherwise they are refused). |
| `ts_column`, `tag_column`, `value_column`, `quality_column` | ts, tag, value, quality | Column names in a long file. |

### 4.1 Direct retrieval from a historian or another system

PMP can fetch history itself. It reads through one interface, so a site connects whichever
system it has, and the import is the same for all of them:

| `kind` | System | Averages by |
| ------ | ------ | ----------- |
| `pi_web_api` | AVEVA PI through PI Web API; Basic or bearer sign-in (Kerberos is not supported) | PI, time-weighted |
| `iotdb` | Apache IoTDB 1.x (tree model) through its REST service version 2 | IoTDB |
| `sql` | Any database with a history table. PostgreSQL and TimescaleDB work as installed; others need their SQLAlchemy driver in the image | PMP, mean of the Good values |
| a plug-in's name | A Python package with an entry point in the group `pmp.history_sources` that meets `HistorySource` in `pmp/ingestion/history/contract.py` | the plug-in |
| none | The file upload above, and the history that builds up from the live feed | |

The system administrator lists the connections in a TOML file on the server and names it in
`PMP_HISTORY_FILE`. With the shipped Compose file, put it at `deploy/config/history.toml` and set
`PMP_HISTORY_FILE=/config/history.toml`; the web and worker containers both read that folder. Passwords stay out of
the file: `password_env`, `token_env` and `url_env` name the environment variable to read. The shipped
Compose file passes these names on, to the worker alone: `PMP_HISTORY_PI_PASSWORD`,
`PMP_HISTORY_IOTDB_PASSWORD`, `PMP_HISTORY_SQL_URL`, and `PMP_HISTORY_SECRET_1` to
`PMP_HISTORY_SECRET_4` for further connections. Set them in `deploy/.env`.

```toml
[plant-pi]
kind = "pi_web_api"
source = "SITE-A"                          # the registry source its tags belong to
url = "https://pi.plant.example/piwebapi"
data_server = "PISRV01"
username = "pmp-reader"
password_env = "PMP_HISTORY_PI_PASSWORD"
ca_file = "/config/plant-ca.pem"           # only for a private certificate authority

[plant-pi.tags]                            # names that do not follow tag_pattern
"FIC1001.PV" = "SITEA:FIC1001.PV"

[loops]
kind = "iotdb"
source = "SITE-A"
url = "https://iotdb.plant.example:18080"  # plain http needs allow_http = true
username = "pmp_reader"
password_env = "PMP_HISTORY_IOTDB_PASSWORD"
tag_pattern = "root.plant.cpm.{device}.{item_lower}"  # FIC1001.PV -> ...FIC1001.pv

[archive]
kind = "sql"
source = "SITE-A"
url_env = "PMP_HISTORY_SQL_URL"
query = """SELECT ts, value, quality FROM history
           WHERE tag = :tag AND ts >= :start AND ts < :end ORDER BY ts"""
find_query = "SELECT tag, unit, description FROM tags WHERE tag LIKE :pattern ORDER BY tag"
```

`tag_pattern` may use `{tag}`, `{device}`, `{item}` and `{item_lower}`; the default is the
registry name itself. Use a read-only account in every system.

With the shipped Compose file, put `docker compose exec worker` before each command:

```text
pmp history list
pmp history check plant-pi
pmp history tags plant-pi "FIC10*"
pmp history import plant-pi --from 2026-01-01 --to 2026-07-01 --every 60 --preview
```

The same is available to registry editors under `/api/v1/ingest/history-connections`, where
an import runs as a background job.

- The period includes its start and excludes its end. A repeated import adds nothing twice.
- `--every` asks for averages, stamped with the start of each interval; intervals fall on whole
  minutes or hours. Do not average
  controller modes or other states, and do not average data meant for valve-stiction
  analysis, which needs the recorded values.
- Values must be in the unit registered for the tag; the historian's unit is shown by
  `pmp history tags` and is not converted.
- A tag that cannot be read is reported and the others load. When the system does not
  answer, nothing is stored and the job is tried again.
- IoTDB holds no quality, so its values are stored as Good.

## 5. Results for plant systems

`GET /api/v1/results/health?scope=<asset code>` with a `results-read` key returns every
model in service, under the asset if given (404 if the code is unknown):

```json
{ "ts": "2026-10-08T14:20:00Z",
  "models": [ { "asset": "K-101", "model": "main v3", "modelId": 4, "health": 41, "di": 29.5,
                "band": "Alert", "status": "Running", "lastCycle": "2026-10-08T14:20:00Z",
                "activeAlerts": 1, "urgency": "High" } ] }
```

`band` is Healthy, Watch, Alert or Unknown; `status` the runtime status (null while a
deployed model has not been scored yet); `health` and `di` are null when the band is
Unknown; `urgency` is the most urgent forecast of the model's open alerts as of `ts`, or null, also
while the equipment does not run.
Recommended: one call a minute, after the cycle (for example 10 s past the minute).

The same key may also read the alerts: `GET /api/v1/alerts?state=active` returns the
active alerts (paged, `next_cursor` for more) with asset, model, priority, severity, DI,
raised time and forecast urgency.

## 6. Results of other plant applications: Kafka

A control loop performance application judges each control loop, and an instrument asset
management application the condition of each instrument (NAMUR NE 107). PMP shows both on the
equipment page, tab **Control loop**, as evidence beside its own model. They are not inputs of
the models: the loop results cover 12 hours, and the valve models are trained on hourly values.

PMP reads the topics that these applications already publish. It never writes to them, and its
own consumer group leaves other readers unaffected.

| Setting | Meaning |
| ------- | ------- |
| `PMP_KAFKA_SERVERS` | The brokers, `host:port`, comma-separated. Empty: not read |
| `PMP_KAFKA_SITE` | The site of messages that name none; none of today's messages does |
| `PMP_KAFKA_TOPICS` | The topics, comma-separated. Default: the four below |
| `PMP_KAFKA_GROUP` | The consumer group. Default `pmp-results` |
| `PMP_KAFKA_SECURITY` | `plaintext`, `ssl`, `sasl_plaintext` or `sasl_ssl`. Use an encrypted one outside a trusted network |
| `PMP_KAFKA_USERNAME`, `_PASSWORD`, `_SASL_MECHANISM`, `_CA_FILE` | Sign-in (`SCRAM-SHA-512` by default) and the cluster's CA |

| Topic | Message | What PMP does with it |
| ----- | ------- | --------------------- |
| `traverse.cpa.clpm.gate.results.v1` | `CPLM_GATE_RESULT`: one loop, one window | Keeps the 12 h windows that end on the full hour, `LIVE` or `BACKFILL`; a recalculated result stays |
| `domain.instrument.episode.opened` | `EPISODE_OPENED`: a condition began | Keeps the condition with its NE 107 category, code and severity |
| `domain.instrument.episode.closed` | `EPISODE_CLOSED`: it ended | Sets its end |
| `domain.instrument.device.health.changed` | `DEVICE_HEALTH_CHANGED`: the instrument's new state | Sets the state |

| Subject | Rule |
| ------- | ---- |
| Delivery | At least once. Offsets are committed after the database commit; a message that comes twice changes nothing |
| Order | The three instrument topics are not ordered among each other. Each message is placed by the time it speaks of, and an older one never replaces a newer state |
| A message that cannot be used | Written to the reject log with the reason (transport `kafka`); the reader goes on |
| Sticking valves | Judged by the hypothesis `STICTION`, not by `diagnosis`, which names only the cause with the highest score, nor by a stiction index |
| A window that was not judged | `INSUFFICIENT_DATA` and `EXCLUDED_…` are shown as not assessed. Their scores of 0 are not read as healthy |
| Instrument state | Only changes are published, so PMP shows the last report with its time and cannot confirm it. A change missed for longer than the topic keeps it stays missed until the next one |
| Cause and remedy | `fault_message`, `fault_cause` and `fault_remedy` in `EPISODE_OPENED`. The application is to add them; without them PMP shows the category, code and source |
| Which equipment | The messages name no equipment. A model engineer links loops and instruments on the equipment page; PMP proposes those with the valve's number |

PMP also reads the state of an instrument as a whole (`STATE_SNAPSHOT`, `STATE_EVENT`,
`SOURCE_AVAILABILITY`), with cause, remedy and confirmation: add the topic that carries it to
`PMP_KAFKA_TOPICS`. It then replaces the changes for that instrument, and "good" is shown only
while it is confirmed.

`pmp loops load FILE` reads messages from a file: one per line, bare or as
`{"topic", "key", "value"}`. `pmp testdata valves --messages FILE` writes such a file for the
simulated valves. The formats follow the applications' specifications; the product owner
confirms the final payloads before pre-production. A change of a field name is made in one place,
`backend/pmp/loops/messages.py`. Compare one message of each topic before the first use.

## 7. Open items with the gateway owner

1. Transport: MQTT is confirmed for live data (30 December 2026,
   [ADR-0001](decisions/0001-storage-and-architecture.md)). The topic layout is open.
2. Source names and tag naming: the tag list per source for the registry import.
3. Quality: OPC UA StatusCodes or the strings.
4. Mutual TLS at the proxy: needed or not.
5. Batching interval and expected delivery delay (sets the scoring grace).
6. Buffering during PMP outages: how long, and the resend rate.
7. Results: whether the DCS reads `/results/health`, and how often.
