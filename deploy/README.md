# Deployment

The production stack (ARC §10, plan 9.1): `compose.yaml` runs the Caddy reverse proxy, the
web and worker roles and the nightly backup from one image (`Dockerfile`), with PostgreSQL for
the application and Apache IoTDB for time series
([ADR-0001](../docs/decisions/0001-storage-and-architecture.md)). `compose.dev.yaml` is the
development databases and mail catcher only (`make db-up`).

| Service  | What it does                                                                   |
| -------- | ------------------------------------------------------------------------------ |
| `proxy`  | TLS on 443 (HTTP on 80 redirects), HTTP/2, 5 MB limit on gateway batches, live events unbuffered (`Caddyfile`) |
| `web`    | `pmp web`: API, live events and the front end; runs migrations on start-up     |
| `worker` | `pmp worker`: scoring scheduler, jobs (training, imports, re-scores), e-mails   |
| `db`     | PostgreSQL 16, volume `pgdata`                                                 |
| `iotdb`  | Apache IoTDB 1.3.2, reached only on the stack's network, volume `iotdb`. Runs while `COMPOSE_PROFILES=iotdb` is set |
| `backup` | `pmp backup --at 02:30`: nightly copy of both databases and the artefacts, volume `backups` |

## Install

Each customer has an installation of its own
([ADR-0002](../docs/decisions/0002-installation-per-customer.md)): a folder on the host with the
files of a release, its settings and its own containers and volumes. The commands below run in
that folder; `acme` stands for the customer.

Needs Docker with the compose plugin, ports 80 and 443 free, and 4 vCPU / 16 GB for the
PoC fleet (ARC §6). The images of PostgreSQL, IoTDB and Caddy named in `compose.yaml` are pulled
at the first start; load them beforehand on a host without access to the internet.

1. Unpack the release and make the settings, with new secrets:
   ```
   sha256sum --check pmp-<version>.tar.sha256
   mkdir -p /opt/pmp/acme && tar -xf pmp-<version>.tar -C /opt/pmp/acme --strip-components=1
   cd /opt/pmp/acme
   ./pmpctl init --name acme --hostname pmp.acme.example
   ```
   Keep a copy of `.env` in the password safe: a backup cannot replace it.
2. Certificate. For a trial, leave `PMP_TLS=internal` in `.env`: Caddy issues its own
   certificate and browsers warn. For the plant, put the corporate-CA certificate and key in
   `certs/` as `pmp.crt` and `pmp.key` and set `PMP_TLS=/certs/pmp.crt /certs/pmp.key`.
3. Sizing: `PMP_WEB_WORKERS` is 2 per vCPU, at most 8; `PMP_DB_SHARED_BUFFERS` a quarter
   of the memory, and `PMP_IOTDB_MEMORY` another quarter.
4. Notifications: set the `PMP_SMTP_*` lines for the plant's relay (587 with STARTTLS).
5. Time series: `.env` starts the installation's own IoTDB. To use a server the plant already
   has, follow the comments there. Its version must be 1.3 (tested with 1.3.2). Two
   installations on one server need a `PMP_IOTDB_DATABASE` each.
6. Start, then create the first administrator:
   ```
   ./pmpctl install
   docker compose exec -it web pmp user create admin --name "Plant admin" --role administrator
   ```
7. Check: `https://<hostname>/healthz` answers `ok`; sign in; issue the gateway's `ingest`
   API key under Administration → API keys.

**Several customers on one host** (vendor-hosted): give each a folder and a name, and an address of
its own with `--http-port 10.0.0.11:80 --https-port 10.0.0.11:443`. With only another port the
redirect from HTTP to HTTPS does not work. Add up the memory of all of them.

**From the source**, for development and tests: copy `.env.example` to `.env` in `deploy/`, change
each `change-me`, and run `make up`. The names of containers and volumes then start with `pmp`.

The database password is set only when the `pgdata` volume is first created. A volume
left from an earlier stack keeps its old password: set `POSTGRES_PASSWORD` to that one,
or, on a test machine only, start clean with `make down` and `docker volume rm pmp-acme_pgdata`.
The same holds for `PMP_IOTDB_PASSWORD` and the volume `pmp-acme_iotdb`; the `iotdb` log then says
"Cannot sign in as root".

## Monitoring (ARC §10.3)

Administrators see the built-in operational alerts at the top of Administration: a source
that has stopped sending, a scoring pass over half its cycle, no scoring for 10 minutes
(worker down), a job waiting over 10 minutes, and a failed backup or none for 26 hours.

Prometheus metrics are at `http://web:8000/metrics` on the stack's network (the proxy
answers 404 for `/metrics`, so they are not public). Add a Prometheus service to the
compose network and scrape `web:8000`. With several web processes each scrape reaches one
of them; only `pmp_sse_clients` differs between processes.

| Metric | Meaning |
| ------ | ------- |
| `pmp_ingest_samples_accepted_total`, `_rejected_total` `{source}` | samples per source (use `rate()` for samples/s) |
| `pmp_ingest_source_stale{source}` | 1 while a source is stale |
| `pmp_scoring_cycle_duration_seconds`, `pmp_scoring_last_cycle_timestamp_seconds` | the scheduler's last pass |
| `pmp_models{status}` | models by runtime status |
| `pmp_jobs_queued`, `pmp_job_queue_oldest_seconds` | the job queue |
| `pmp_sse_clients` | open live-event streams (this process) |
| `pmp_notifications_failed_total` | e-mails given up after retries |
| `pmp_backup_last_success_timestamp_seconds`, `pmp_backup_last_failed` | backups |
| `pmp_ops_alerts{kind}` | operational alerts now, by kind |
| `pmp_build_info{version,revision}` | the release that runs |

### Central monitoring by the vendor

Off by default. When it is on, the service `monitor` sends the condition of this installation to
the vendor once a minute: its name and release, whether it answers, the number of operational
alerts by kind and of models by status, and the time of the last scoring and backup. It sends no
measured value and no name of equipment, tag, source or person; the list is in
`monitor-start.sh`. The connection goes outwards only, over HTTPS to one address.

To switch it on, take the address and the password from the vendor and, in `.env`, add
`,monitoring` to `COMPOSE_PROFILES` and set `PMP_MONITOR_URL` and `PMP_MONITOR_PASSWORD`. Then
`./pmpctl check` and `docker compose up -d --wait`. To switch it off, take `,monitoring` out again
and run `docker compose rm --stop --force monitor`.

## Backups (NFR-REL-03: RPO 24 h, RTO 4 h)

Every day at `PMP_BACKUP_AT` (UTC) the `backup` service writes into the `backups` volume a
database dump (`pmp-<time>.dump`, pg_dump custom format) and the model artefacts
(`pmp-<time>-artefacts.tar.gz`) and the list of the time series
(`pmp-<time>-series.json`), then keeps the newest copy of each of the last 14 days and
of each of the last 8 weeks. Every run is recorded (`backup_run`); a failed one is retried
the next night. Copy the volume off the host as the plant's backup policy requires:

```
docker compose run --rm --no-deps backup backup     # one now
docker run --rm -v pmp-acme_backups:/b -v "$PWD":/out alpine cp -r /b /out/pmp-backups
```

The time series themselves are Parquet files under `series/`, one for each day of samples,
scores and sensor outputs and each 30 days of an hourly average. A backup writes only the
days that changed since the last one, and several lists name the same file, so **always copy
the whole volume, never single files**. The first backup of a long history takes far longer
than the nightly ones. IoTDB keeps running throughout, and only PMP's own database on that
server is copied.

## Restore into an empty database

`pmp restore` refuses a database that has tables or time series, so a running system is never
overwritten.

```
docker compose stop web worker backup
docker compose exec db dropdb -U pmp pmp
docker compose exec db createdb -U pmp pmp
docker compose exec iotdb bash -c \
    'start-cli.sh -h 127.0.0.1 -u root -pw "$PMP_IOTDB_PASSWORD" -e "delete database root.pmp"'
docker compose run --rm --no-deps backup \
    restore /data/backups/pmp-20261030T023000Z.dump
docker compose up -d --wait
```

The artefact archive next to the dump is unpacked and its time series are loaded too, the
newest first. If that stops part way, delete the database in IoTDB as above and run
`restore-series /data/backups/pmp-<time>-series.json` in place of `restore`. Allow time for
a long history: about 115,000 rows a second were loaded on a development machine, which is two
minutes for each stored day of 5,000 scored tags at one minute. Four hours (the RTO) then
cover about four months of such data, or proportionally more with fewer tags. The web role then applies any
migrations newer than the backup.

## From TimescaleDB to IoTDB (once)

Versions before migration 0034 kept time series in PostgreSQL with TimescaleDB. PMP does not copy
them: the migration stops, and changes nothing, while the tables still hold samples or scores.
The plain PostgreSQL image cannot open the old `pgdata` volume either, so an installation that
only holds configuration moves like this. The steps were tested one by one, not on a running
stack:

```
# 1. Back up as usual, stop the application and leave the old database running
docker compose stop proxy web worker backup
# 2. Get the new version. Add the IoTDB lines of .env.example to .env, then
docker compose up -d --wait iotdb
# 3. Migrate the old database, remove the extension and dump it
docker compose run --rm --no-deps web migrate
docker compose exec db psql -U pmp pmp -c 'DROP EXTENSION timescaledb'
docker compose exec -T db pg_dump -U pmp -Fc pmp > pmp-move.dump
# 4. A new volume with the new image (this deletes the old one: keep the dump and the backup)
docker compose rm --stop --force db
docker volume rm pmp-acme_pgdata
docker compose up -d --wait db
docker compose exec -T db pg_restore -U pmp --no-owner -d pmp < pmp-move.dump
docker compose up -d --wait
```

With nothing to keep, delete the old volume (`docker volume rm pmp-acme_pgdata`) and install anew.

## Upgrade (ARC §10.4)

Releases follow semantic versioning. Read `release-notes.md` of the new one first, then:

```
./pmpctl upgrade /path/to/pmp-<version>.tar      # with pmp-<version>.tar.sha256 beside it
```

| Step | What it does | If it fails |
| ---- | ------------ | ----------- |
| 1 | Checks the file, that it is newer, and that `.env` has every setting it needs | Nothing has changed |
| 2 | The new release checks the running installation: migrations, equipment library, IoTDB | Nothing has changed |
| 3 | Stops web, worker and backup. **Users and the gateway cannot reach PMP from here on** | |
| 4 | Backs up both databases and the artefacts | Starts the old release again |
| 5 | Puts the new files in place, keeps the old ones in `.previous`, sets `PMP_IMAGE` | `./pmpctl rollback --yes` |
| 6 | Runs the migrations and starts everything; checks the version and both databases | `./pmpctl rollback --yes` |

Then check scoring: `docker compose exec web pmp score status` shows a new last cycle within two
minutes. Gateways that keep what they could not send deliver it afterwards; MQTT messages sent
meanwhile are kept only as far as the broker keeps them for the client.

Failure modes and model templates of the plant stay as they are. If the release brings new ones,
`docker compose exec web pmp content` lists them, and a model engineer decides on Equipment
library, Standard content.

Step 2 refuses a release whose equipment library lacks a type or role that the database holds. Raise
it with the PMP vendor.

## Going back after an upgrade

```
./pmpctl rollback --yes
```

It restores the application database and the artefacts from the backup of step 4 and starts the
previous release. What users entered since the upgrade is not in it: that database is set aside
under the name the command prints, until you drop it. Time series are left as they are, so no
measurement is lost. Only the last upgrade can be taken back. If the release notes say that a
release changes the time series, restore the whole backup instead (Restore into an empty database).

## Making a release

1. Set `version` in `backend/pyproject.toml`, run `uv lock` in `backend/`, and give the release
   notes a section `## PMP <version> (<month and year>)`.
2. When that is merged, tag the commit `v<version>` and push the tag. The release workflow checks
   the two, runs the whole pipeline with the installation test, and makes a **draft** release on
   GitHub with the package, its checksum, the bill of materials and the vulnerability report.
3. Review the draft and publish it. In a public repository everyone can then download it.

`make bundle` makes the same package on a development machine, and `make test-install` tests it.
