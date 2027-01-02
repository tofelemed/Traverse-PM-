# Deployment

The production stack (ARC §10, plan 9.1): `compose.yaml` runs the Caddy reverse proxy, the
web and worker roles and the nightly backup from one image (`Dockerfile`), with PostgreSQL for
the application and Apache IoTDB for time series
([ADR-0001](../docs/decisions/0001-storage-and-architecture.md)). `compose.dev.yaml` is the
development databases and mail catcher only (`make db-up`).

| Service  | What it does                                                                   |
| -------- | ------------------------------------------------------------------------------ |
| `proxy`  | TLS on 443 (HTTP on 80 redirects), HTTP/2, 5 MB limit on gateway batches, live events unbuffered (`Caddyfile`) |
| `migrate` | `pmp migrate`: runs at every start and ends. The migrations of the database, and the account that web and worker use |
| `web`    | `pmp web`: API, live events and the front end                                  |
| `worker` | `pmp worker`: scoring scheduler, jobs (training, imports, re-scores), e-mails   |
| `db`     | PostgreSQL 16, volume `pgdata`                                                 |
| `iotdb`  | Apache IoTDB 1.3.7, reached only on the stack's network, volume `iotdb`. Runs while `COMPOSE_PROFILES=iotdb` is set |
| `backup` | `pmp backup --at 02:30`: nightly copy of both databases and the artefacts, volume `backups` |

**Accounts.** Only `migrate` and `backup` have the password of the database's owner
(`POSTGRES_PASSWORD`). Web and worker use the account `pmp_app`, which owns nothing, cannot change
the tables and can only add to the audit log. `migrate` makes it, with a password that is kept in the
volume `account` and nowhere else; there is nothing to set.

**Confinement.** Every container runs without Linux capabilities (the proxy has two), without a way
to gain rights, with limits for memory and processes (`.env`), and with a read-only file system except
IoTDB, whose start writes its settings into its own folders. The proxy and IoTDB run as root inside
their containers, all others as an ordinary user. The databases are on the network `data`, which has
no way in or out; the proxy reaches only `web`. Each service receives only the settings that
`compose.yaml` names for it, so a variable added to `.env` alone has no effect.

## Install

Each customer has an installation of its own
([ADR-0002](../docs/decisions/0002-installation-per-customer.md)): a folder on the host with the
files of a release, its settings and its own containers and volumes. The commands below run in
that folder; `acme` stands for the customer.

Needs Docker with the compose plugin, ports 80 and 443 free, and 4 vCPU / 16 GB for the
PoC fleet (ARC §6). The images of PostgreSQL, IoTDB and Caddy named in `compose.yaml` are pulled
at the first start; load them beforehand on a host without access to the internet. They are named by
digest: what is pulled is exactly what was tested.

1. Check the package, unpack it and make the settings, with new secrets. `release-key.pub` is the
   vendor's public key; get it from the vendor by another way than the package (Signature, below):
   ```
   openssl dgst -sha256 -verify release-key.pub -signature pmp-<version>.tar.sig pmp-<version>.tar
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
   has, follow the comments there; they name the rights that PMP's account needs. Its version must be 1.3 (tested with 1.3.7 and 1.3.2). Two
   installations on one server need a `PMP_IOTDB_DATABASE` each.
6. Start, then create the first administrator:
   ```
   ./pmpctl install
   docker compose exec -it web pmp user create admin --name "Plant admin" --role administrator
   ```
7. Check: `https://<hostname>/healthz` answers `ok`; sign in; issue the gateway's `ingest`
   API key under Administration → API keys, for the gateway's source only.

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

`docker compose ps` shows the worker as `unhealthy` when no round of scoring worked for three
minutes; `docker compose logs worker` says why. A second worker that stands by is healthy.

Prometheus metrics are at `http://web:8000/metrics` on the stack's network (the proxy
answers 404 for `/metrics`, so they are not public). Add a Prometheus service to the
network `front` and scrape `web:8000`. With several web processes each scrape reaches one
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

## Backups (NFR-REL-03: RPO 24 h, RTO 4 h)

Every day at `PMP_BACKUP_AT` (UTC) the `backup` service writes into the `backups` volume a
database dump (`pmp-<time>.dump`, pg_dump custom format) and the model artefacts
(`pmp-<time>-artefacts.tar.gz`) and the list of the time series
(`pmp-<time>-series.json`), then keeps the newest copy of each of the last 14 days and
of each of the last 8 weeks. Every run is recorded (`backup_run`); a failed one is retried
the next night. Copy the volume off the host as the plant's backup policy requires:

```
docker compose run --rm --no-deps backup backup     # one now
sudo install -d -m 700 pmp-backups                  # a copy off the host: a folder only root reads
docker run --rm -v pmp-acme_backups:/b:ro -v "$PWD/pmp-backups":/out alpine sh -c 'cp -a /b/* /out'
```

**Who may read a backup.** It is not encrypted. It holds all data of the plant in PMP, the users'
names and e-mail addresses, and the hashes of passwords and API keys; the passwords of `.env` are not
in it. On the host only root and those who may use Docker can read the volume; the files
themselves are for the service alone, and `cp -a` keeps that, also on the way back. Keep the copies where
only the people who may restore PMP can read them, in storage that is encrypted, and keep `.env`
somewhere else. For a disk or a server that is not encrypted, encrypt the copy itself:

```
sudo tar -c pmp-backups | gpg --symmetric --cipher-algo AES256 -o pmp-backups.tar.gpg   # asks for a password
gpg --decrypt pmp-backups.tar.gpg | sudo tar -x
```

PMP does not encrypt backups itself, because the key would have to lie on the same host for the
nightly run, beside the databases it protects: whoever can read one can read the other.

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
cover about four months of such data, or proportionally more with fewer tags. At the start, `migrate` applies any
migrations newer than the backup and gives the application's account its rights again.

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
docker network connect --alias db pmp-acme_data pmp-acme-db-1
docker compose run --rm --no-deps migrate
docker compose exec db psql -U pmp pmp -c 'DROP EXTENSION timescaledb'
docker compose exec -T db pg_dump -U pmp -Fc --no-privileges pmp > pmp-move.dump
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
./pmpctl upgrade /path/to/pmp-<version>.tar      # with its .sha256 and .sig files beside it
```

| Step | What it does | If it fails |
| ---- | ------------ | ----------- |
| 1 | Checks a copy of the file and its signature (this needs room for it here), that it is newer, and that `.env` has every setting it needs | Nothing has changed |
| 2 | The new release checks the running installation: migrations, equipment library, IoTDB | Nothing has changed |
| 3 | Stops web, worker and backup. **Users and the gateway cannot reach PMP from here on** | |
| 4 | Backs up both databases and the artefacts | Starts the old release again |
| 5 | Puts the new files in place, keeps the old ones in `.previous`, sets `PMP_IMAGE` | `./pmpctl rollback --yes` |
| 6 | Starts everything, `migrate` first; checks the version and both databases | `./pmpctl rollback --yes` |

Then check scoring: `docker compose exec web pmp score status` shows a new last cycle within two
minutes. Gateways that keep what they could not send deliver it afterwards; MQTT messages sent
meanwhile are kept only as far as the broker keeps them for the client.

Failure modes and model templates of the plant stay as they are. If the release brings new ones,
`docker compose exec web pmp content` lists them, and a model engineer decides on Equipment
library, Standard content.

**From release 0.2.0 or earlier.** The `pmpctl` of those releases does not check signatures: do it by
hand as in Install, step 1. Nothing else is to be done: the account of web and worker is made during the
upgrade, and a `PMP_SECRET_KEY` in `.env` is no longer used and may be deleted. If `history.toml`
names a variable of your own for a password, step 2 says which names reach PMP now.

**IoTDB.** When a release brings a newer IoTDB, the volume cannot be opened by the older one any more.
`./pmpctl rollback` therefore goes back with PMP and keeps the newer IoTDB.

Step 2 refuses a release whose equipment library lacks a type or role that the database holds. Raise
it with the PMP vendor.

## Going back after an upgrade

```
./pmpctl rollback --yes
```

It restores the application database and the artefacts from the backup of step 4 and starts the
previous release. What users entered since the upgrade is not in it: that database is set aside
under the name the command prints, until you drop it (`docker compose exec db dropdb -U pmp <name>`). Time series are left as they are, so no
measurement is lost. Only the last upgrade can be taken back. If the release notes say that a
release changes the time series, restore the whole backup instead (Restore into an empty database).

## Signature

Each package is signed, so that `./pmpctl upgrade` takes nothing that somebody else made or changed on
the way. It works without the internet: `pmp-<version>.tar.sig` is a signature of the package (ECDSA
P-256 with SHA-256, made by openssl), and `release-key.pub`, in the folder of the installation, is the
public key that checks it. An upgrade brings the key for the next one.

- **Who holds the private key:** the release manager at the vendor, and one deputy. It is kept with a
  password, off GitHub and off the build machines, and is never committed. Nobody at the customer needs it.
- **The first time:** the key must not come with the package it checks. The vendor gives it, or its
  fingerprint (`openssl dgst -sha256 release-key.pub`), by another way, such as by telephone.
- **A package that is not signed, or not by this key, is refused** and nothing is changed. For one that
  you built yourself from the source: `./pmpctl upgrade pmp-<version>.tar --unsigned-own-build`. It
  warns and waits 10 seconds. Never use it for a package that somebody sent.
- **A new key**, because its holder leaves: make it, replace `deploy/release-key.pub`, and sign that one
  release with the **old** key. If the private key was lost or may be known to others, tell every
  customer; each puts the new `release-key.pub` into the folder by hand, checked as the first time.

To make the key, once, on the release manager's computer:

```
openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -aes-256-cbc -out release-key.pem
openssl pkey -in release-key.pem -pubout -out deploy/release-key.pub     # commit only this one
```

## Making a release

1. Set `version` in `backend/pyproject.toml`, run `uv lock` in `backend/`, and give the release
   notes a section `## PMP <version> (<month and year>)`.
2. When that is merged, tag the commit `v<version>` and push the tag. The release workflow checks
   the two, runs the whole pipeline with the installation test, and makes a **draft** release on
   GitHub with the package, its checksum, and the bill of materials and the vulnerability report of
   every image.
3. Review the draft. Download the package to `dist/`, check its checksum, sign it with
   `make sign KEY=release-key.pem`, and add `pmp-<version>.tar.sig` to the draft.
4. Publish it. In a public repository everyone can then download it.

`make bundle` makes the same package on a development machine, and `make test-install` tests it, with a
key of its own.
`make test-live` takes a test installation that runs through an alert: it imports the demo plant, puts
a model in service, sends samples over the limit and acknowledges the alert in a browser
(`PMP_LIVE_URL`, and `PMP_LIVE_COMMAND` when `pmp` does not run in the containers of `make up`).
Before the first migration after a release, keep its data for the upgrade test:
`cd backend && uv run python tools/keep_release.py v<version>`, and commit the file it writes.

**Versions.** The images of `compose.yaml`, the base images of `Dockerfile` and the actions of the
workflows are named by digest. `make scan` checks all images that ship and fails on a critical or high
vulnerability that has a fix. First look for a newer image. Only if there is none, add a line to
`trivyignore.yaml` with the reason and a last day at most three months away; the scan fails again after
that day.
