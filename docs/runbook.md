# PMP runbook

Day-to-day operation of a PMP installation for the site administrator. Installing,
backups, restore and upgrades are in [deploy/README.md](../deploy/README.md); the gateway
interface is in [gateway-icd.md](gateway-icd.md).

All commands run on the PMP host, in the folder of the installation (deploy/README.md), with
`DC="docker compose"` set first. `./pmpctl status` shows its release and services.

## 1. Daily check (5 minutes)

1. Sign in as an administrator and open **Plant data → Live data**. The
   **Operational alerts** panel at the top appears only when something needs attention (section 3).
2. On the same page: every source "Receiving", no clock skew, the
   rejected count not growing.
3. **Fleet overview:** no "No new scores" banner (a model not scored for three cycles), and
   no unexpected models in "Unknown".
4. **Administration → Notification log:** no `failed` e-mails.

## 2. Start, stop, status

| Task | Command |
| ---- | ------- |
| Status of every service | `$DC ps -a` (all `running`, web `healthy`; `migrate` `exited (0)`, because it only runs at the start) |
| Start everything | `$DC up -d --wait` |
| Stop everything | `$DC down` (data stays in the volumes) |
| Restart one service | `$DC restart worker` (or `web`, `proxy`, `backup`) |
| Follow the logs | `$DC logs -f --tail 100 web worker` |
| Health from outside | `curl https://<host>/healthz` answers `ok`; `/readyz` also checks the database |
| Scoring status | `$DC exec web pmp score status` (each model's status and last cycle) |

The worker runs scoring, jobs (training, imports, re-scores, retention) and e-mails. Only
one worker leads scoring, sends e-mails and subscribes to MQTT at a time, so a second worker
is safe but does not score more; it takes over when the first one stops.
One process scores all models, and there is nothing to set: on 4 vCPU a cycle of 100 models with
50 sensors each, or of 500 models with 10, takes about 2 s, and up to 4 s when all of them raise
alerts at once. The first cycle after a start loads the models and takes longer (4 s for 100
models, 10 s for 500).
Logs are JSON, one line per event, with the request ID, user and model.

## 3. Operational alerts and what to do

| Alert | Likely cause | Action |
| ----- | ------------ | ------ |
| Source X has sent nothing for N min | Gateway stopped, network or firewall change, key revoked | Check the gateway and the path to PMP. `$DC logs web` shows refused keys (401). Affected models show "Insufficient data" until data returns; nothing is lost if the gateway buffers (it resends up to 7 days). |
| Every sample of source X has been refused for N min (reason) | The gateway's clock is wrong, or it sends no values | For a time stamp reason correct the gateway's NTP. The refused samples are in the reject log on Live data; they have to be sent again or imported as history. |
| The newest sample of source X is N s behind or ahead of the server time | Clock skew, or a gateway that delivers late | Correct the gateway's NTP; scores use sample times, so a skewed clock shifts them. |
| The last scoring cycle is N min in the future | The clock of the worker's host was or is ahead | Correct the host's NTP. Scoring goes on with the present cycle by itself. |
| The time-series store cannot be read | IoTDB stopped, disk full, or the network to it | `$DC ps`; the IoTDB log. Nothing is lost: senders keep their data, and missed cycles are scored afterwards (section 6). |
| No scoring cycle for N min | Worker stopped or stuck | `$DC ps worker`; `$DC logs --tail 200 worker`; `$DC restart worker`. Missed cycles are added by themselves (section 6). |
| Scoring took N s, over half the cycle | Host overloaded or short of memory, slow disk; seldom the number of models (section 2) | Check `docker stats`, the free memory and disk I/O: most of a cycle is waiting for IoTDB and PostgreSQL. If it persists, raise the host's CPU or lengthen cycles of less critical models. |
| N jobs waiting over 10 min | Worker stopped, or long jobs (big import, 30-day re-score, cycles missed in a long outage) ahead of them | `$DC ps worker`; the jobs' progress is in the screen that started them. Restart the worker if it is down; jobs resume. |
| N background jobs failed in the last 24 h; the latest (type): reason | A job that cannot succeed: a file it cannot read, a model that cannot train, or a defect | The reason names the cause. Fix the input and start it again from the screen that started it. A job that keeps failing for the same reason is a defect: send the reason and `$DC logs --tail 200 worker`. The worker keeps running after any failure. |
| N e-mails of the last 24 h could not be sent: reason | The mail relay is down, refuses PMP, or its certificate is not trusted | The reason names the cause: check `PMP_SMTP_*` and the relay, then **Send a test e-mail** (My notifications). E-mails about open alerts are sent once it answers. |
| Backup failed / no successful backup for N h | Disk full, database unreachable, backup service stopped | `$DC logs --tail 50 backup`; `df -h`; then run one now: `$DC run --rm --no-deps backup backup`. |

## 4. Users and access

| Task | Where |
| ---- | ----- |
| Add a user, give roles (optionally limited to part of the hierarchy) | Administration → Users, or `$DC exec -it web pmp user create <name> --name "Full Name" --email <e-mail> --role analyst` |
| Leaver | Deactivate (Users and roles, or `pmp user deactivate <name>`): sign-in stops and sessions end; the account stays for the audit trail. |
| Forgotten password or locked account (5 failures from one address lock it there for 15 minutes, 20 in all lock it everywhere) | Reset the password (Users and roles, or `pmp user reset-password <name>`): unlocks and ends their sessions. The password is temporary: at the next sign-in the user chooses their own before anything else, as after an account is created. |
| "Too many failed sign-ins from this address" | After 10 failures in a minute, whatever the user name; it passes by itself within a minute. Where many users share one address (remote desktop, NAT), raise `PMP_LOGIN_FAILURES_PER_MINUTE`. |
| "Not enough disk space" at an upload | An upload must leave 1 GB free (`PMP_UPLOAD_RESERVE_MB`), so that the databases never stop for lack of space. Free or add disk space. |
| Plant time zone | Administration → Plant settings. Times are stored in UTC; the zone sets how every screen shows them and when quiet hours and the daily digest fall. Until it is chosen, `PMP_PLANT_TIMEZONE` applies. |
| Who changed what | Administration → Audit log (filter, export CSV), or `pmp audit --from -7d`. Sign-ins of known users (and failed or refused ones) and refused deployments are there too; attempts with an unknown user name are only in the security log. |

Roles (ARC §9.2): Viewer and Manager read; Operator reads, acknowledges and shelves alerts, and adds observations; Reliability Analyst handles alerts, forecasts and cases;
Maintenance works on cases assigned to them and plans outages, as do all the others but Viewer and Manager; Model Engineer builds models and data-quality
rules; Administrator does all of these and also manages users, keys, retention and
settings. A refusal says why: the role does not include the action, it covers another part
of the plant, or (Maintenance) the case is not assigned to them; an action's owner may mark
that action done.

## 5. API keys

Issue one key per gateway and per reading system (Administration → API keys), and choose the
gateway's own source for it. A key shown with **All sources** may send data in the name of every
gateway: limit it with **Change sources** in its menu. To change a
key without a gap: **Rotate** gives a replacement; give it to the gateway, check Ingestion
health shows data still arriving, then **Revoke** the old one. Revoke at once if a key may
have leaked. Key use is logged in the security log, and so are data
refused because of the key's sources (`api_key_source_refused`; the gateway gets 403).

## 6. Data tasks

| Task | How |
| ---- | --- |
| Import history | Plant data → Historical data → Upload history (preview first; see the ICD) |
| Re-score a period (after a fix to data or limits) | Model version page → Re-score…, or `pmp score rescore <asset> <model> --days 30`. Replaces scores only: no alerts, no e-mails. |
| Scores after an outage | Nothing to do. When scoring runs again after five minutes or more without it, one job per model adds the missed cycles, ten minutes later so that gateways can first send what they kept. It raises no alerts and sends no e-mails for that time. A model of 50 sensors takes about 15 s per missed day. At most the last 7 days are added; for a longer outage, or data that arrived after the job, re-score the period. |
| Change retention | Administration → Retention (default 24 months raw, 60 months hourly). A shorter period asks first and then deletes for good. The samples that models in service were trained and validated on stay beyond that, until the version is replaced or retired; the run's summary counts them. |
| Pause a model during an outage of its equipment | Model management → Pause (open alerts go out of service; resume afterwards) |
| Exclude a faulty sensor | Asset analysis → sensor table → Exclude… (with a reason and an end) |

## 7. Disk and capacity

ARC §6 expects 0.35 GB a day per 5,000 tags at 60 s. That was estimated for TimescaleDB; measure
it on the site's IoTDB in the first weeks. Watch the `pgdata`, `iotdb` and `backups` volumes: `docker system df -v`. Retention
deletes raw data older than the policy once a day. Backups keep 14 daily and 8 weekly
copies; copy them off the host as the site's policy requires.

### Time series in Apache IoTDB

| Point | What to know |
| ----- | ------------ |
| Server settings | `enable_rest_service=true` (off by default). Use HTTPS (`enable_https=true`); plain HTTP needs `PMP_IOTDB_ALLOW_HTTP=true` and sends the password unencrypted |
| Database | PMP's own (`PMP_IOTDB_DATABASE`). PMP deletes by age there, so never name a database that another application writes. |
| Account | On a server of the plant, one of its own with `READ` and `WRITE` on that database only (`deploy/.env.example`); the server's administrator creates both. |
| Expiry | PMP applies its retention policy itself. Leave the server's TTL for this database unset: a shorter one deletes data without PMP knowing. `$DC logs migrate` shows it after each start. |
| Outage | Nothing is lost while a sender keeps its data: MQTT messages stay unacknowledged and REST answers 503. The worker tries the current scoring cycle again every second; cycles that end during the outage are scored afterwards (section 6). |
| Re-score | An hour of scores is replaced at a time. If the store fails in the middle of one, that hour is incomplete until the job runs again (three attempts). |
| Version | 1.3; tested with 1.3.7, which the stack runs. A volume that a newer version has used cannot be opened by an older one: never set back the image in `compose.yaml`. |
| Power failure | IoTDB confirms a write before its log reaches the disk (`wal_mode=ASYNC`, flushed within about a second). Set `wal_mode=SYNC` if that second matters. |
| Backup | `pmp backup` copies PMP's database there with the rest, while the server runs ([deploy/README.md](../deploy/README.md)). A server the plant shares needs no other backup for PMP. |

### Accounts of the database

Web and worker sign in to PostgreSQL as `pmp_app`, an account that owns nothing and can only add to the
audit log; `migrate` and `backup` use the owner, `pmp`. If web stops with "password authentication
failed" or "permission denied", `$DC up -d --wait` runs `migrate` again, which sets the account's
password and rights anew. To give it a new password: `$DC down`,
`docker volume rm pmp-<name>_account`, `$DC up -d --wait`.
Entries of the audit log older than 7 years are removed once a day by a function of the database, which
refuses anything newer; no account of web or worker can change or remove others.

A container that is killed for lack of memory (`docker inspect`: `OOMKilled`) has reached its limit:
raise `PMP_WORKER_MEMORY_LIMIT` or `PMP_WEB_MEMORY_LIMIT` in `.env`, then `$DC up -d --wait`.

## 8. Monitoring from outside

Prometheus can scrape `http://web:8000/metrics` from the stack's network `front` (not through the
proxy). The metric names and their meaning are in
[deploy/README.md](../deploy/README.md#monitoring-arc-103). Alert on
`pmp_ingest_source_stale == 1`, `time() - pmp_scoring_last_cycle_timestamp_seconds > 600`,
`pmp_job_queue_oldest_seconds > 600` and `pmp_backup_last_failed == 1`.

## 9. Escalation

Collect before calling the PMP developer: the time of the problem, `$DC ps`, the last
200 log lines of `web` and `worker`, the Operational alerts shown, and the release
(`pmp:<version>`; the version is also in the user menu).
