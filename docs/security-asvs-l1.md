# OWASP ASVS 4.0.3 level 1 review (NFR-SEC, ARC §9, plan 9.2)

How PMP meets the level 1 requirements that apply to it, chapter by chapter, as of 1 January
2027. "Not applicable" means PMP has no such feature. The chapters and numbers are those of
ASVS 4.0.3; version 5.0 has been published since, and the review against it is part of
pre-production. The review of January 2027 found claims here that did not hold (sign-in,
access by unit, uploads, limits of a model in service, the mail relay); they are corrected and
each has a test. What is still open is listed at the end.

| Chapter | Status | How it is met (evidence) |
| ------- | ------ | ------------------------ |
| V1 Architecture | Met | Level 1 has no testable items. The design is documented in ARC-001; trust boundaries are the proxy, the API key scopes and the role matrix (ARC §9). |
| V2 Authentication | Met | Passwords 12 to 128 characters, any characters, no composition rules, not containing the username (2.1.1–2.1.9, `pmp/core/users.py`, `tests/unit/test_passwords.py`); Argon2id hashing (2.4); the same message and the same work for unknown user, wrong password and locked account; failures are counted one at a time, 5 from one address lock the account there for 15 minutes, 20 in all lock it everywhere, and one address gets 10 failures a minute (2.2.1); users change their own password with the current one, and 5 wrong entries of it end the session (2.1.5); administrators reset others' and every session of that user ends; a password an administrator sets (new account or reset) is temporary and must be changed before anything else (2.3.1, migration 0032). API keys are 256-bit random, shown once, stored as SHA-256, scoped (ingest or results-read), limited to the sources an administrator names (an ingest key without a list may send for every source), unable to replace stored history, revocable and rotatable (2.10). |
| 2.1.7 breached passwords | Met by a local check | The host is offline from the internet by design (NFR-SEC-02), so no breach service can be queried. Passwords made of common words (also with digits for letters), keyboard runs, sequences or repetitions, and those that contain the user name, are refused (`pmp/core/passwords.py`). |
| V3 Session management | Met | Session tokens are 256-bit random, stored as SHA-256 (3.2); idle timeout 30 minutes, absolute 12 hours, ended on sign-out, deactivation and password reset (3.3); cookie `HttpOnly`, `Secure`, `SameSite=Lax`, `__Host-` prefixed over HTTPS (3.4, `tests/integration/test_users.py`); changes through the cookie need the session's CSRF token (3.5, 4.2.2). Tokens are never in URLs. |
| V4 Access control | Met | Every operation checks the ARC §9.2 role matrix and the user's scope in the hierarchy on the server; what is outside the scope answers as what does not exist (4.1, 4.2, decision 6.7); roles are read on every request so changes apply at once. `tests/integration/test_api_contract.py` replays every change as every refused role (AC-07), and every call as a user with every role for another unit. Alert limits of a model in service change only with a second engineer's approval. Administrative screens are also hidden from other roles, but the server check is what counts. |
| V5 Validation, sanitisation, encoding | Met | Every request body and parameter is validated by Pydantic schemas with types, lengths and ranges; unknown fields are refused on the ingest schema (5.1). SQL uses bound parameters only (5.3.4). The front end is React, which escapes output; there is no `dangerouslySetInnerHTML` (5.3.3). No XML, no templates rendered from user input. Model artefacts are the only serialised objects loaded, written by PMP's own training and checked against the SHA-256 stored with the version before loading (5.5). |
| V6 Stored cryptography | Met | Python's `secrets` for tokens, keys and CSRF values (6.3); Argon2id for passwords, SHA-256 only for random secrets (6.2); no custom cryptography. |
| V7 Error handling and logging | Met | Errors return RFC 7807 problem details; unexpected ones say "Internal error" and nothing more, the detail goes to the log (7.4). Structured JSON logs with request ID and user (ARC §10.3); sign-ins, failures, lockouts, CSRF refusals and API key use go to the `pmp.security` log; secrets are `SecretStr` and never logged (7.1). Every administrative change, and every history import by a user or a key, is in the audit trail (FR-AUD-01). In the production stack the account of web and worker can read the trail and add to it, nothing else; entries are removed after 7 years by a database function that refuses newer ones (`tests/integration/test_application_account.py`). The owner of the database can still change it: that password is known to the migration, the backup and whoever can read `.env`. |
| V8 Data protection | Met | API responses are `Cache-Control: no-store` (8.2.1); no sensitive data in URLs; the browser stores only remembered filters, never tokens (8.2.2); data retention is configurable (NFR-DATA-01). |
| V9 Communications | Met | TLS at the Caddy proxy (TLS 1.2 and 1.3 only, HTTP redirected to HTTPS, HSTS), certificates from the corporate CA (9.1, `deploy/Caddyfile`). The SMTP relay uses STARTTLS on 587, and its certificate is checked against the system's authorities or `PMP_SMTP_CA_FILE`. |
| V10 Malicious code | Met | No dynamic code loading from users; dependencies pinned by lock files; base images, database and proxy images and the actions of the pipeline are named by digest; `make audit`, `make fe-audit` and the scan of every shipped image (`make scan`, Trivy, fails on a critical or high one with a fix; exceptions below) run in CI; an SBOM is produced for every build and image; a release package is signed and an upgrade refuses one that is not (10.3). |
| V11 Business logic | Met | Sequential steps are enforced on the server (model lifecycle, case states, alert transitions); ingestion is rate limited per key (11.1.4); uploads are limited in size and must leave disk space free. |
| V12 Files and resources | Met | Who sends a file, its size and the free disk space are checked before it is read (`pmp/api/bodies.py`, and the sizes at the proxy). Workbooks are refused when they unpack to more than 200 MB. History uploads: `.csv` and `.parquet` only, at most `PMP_BACKFILL_MAX_MB`, stored under a random name outside the served files, never executed (12.1, 12.3, 12.4). Downloads (audit CSV) are generated, not user paths. No server-side fetches of user URLs (12.6). |
| V13 API | Met | Authentication on every API operation except sign-in, health and the internal `/metrics` (blocked at the proxy); content types checked; a size limit on every request body (13.1–13.2). The OpenAPI document matches the API, checked in CI. |
| V14 Configuration | Met | Configuration from environment variables, secrets in `deploy/.env` never committed (14.1); PMP's image and PostgreSQL run as an ordinary user; every container without capabilities (the proxy has two), with `no-new-privileges`, memory and process limits and, except IoTDB, a read-only file system; the databases are on a network without a way in or out; each service receives only its own settings and secrets (14.1.5, `tests/unit/test_stack.py`); security headers on every response, unexpected errors included: CSP, `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy`, HSTS (14.4); the `Server` header is removed at the proxy. The interactive API page (`/api/v1/docs`) loads scripts from a public server, so it is off unless `PMP_API_DOCS=true` (development); the description needs a sign-in. |

## Open, for pre-production

- **IoTDB 1.3.7 has known critical vulnerabilities with no fix in version 1.3.** Four in IoTDB itself
  are fixed in version 2.0 only, others are in libraries it contains, and its image is built on Ubuntu
  20.04, which no longer gets updates. `deploy/trivyignore.yaml` names each one with a reason and a last
  day, 1 April 2027. What reduces the risk: only PMP reaches it, on a network without a way in or out, with
  a password. What removes it: support for IoTDB 2.0, or a 1.3 image that is built anew.
- The newest Caddy image has high ones too (the Go library and its HTTP part), fixed in its next
  release; they are in the same file with the same last day.
- The private key that signs releases does not exist yet. Until the release manager makes it
  (deploy/README.md, Signature), no release can be made, and upgrades need `--unsigned-own-build`.
- IoTDB and the proxy run as root inside their containers.
- Web and worker sign in to the stack's own IoTDB with its account `root`, so whoever takes one of
  them over can change or delete the time series. An account with rights on PMP's database only would not
  prevent that: PMP itself writes and deletes there, and the server holds nothing else. What protects
  the series is the backup. On a server that the plant already has, give PMP such an account
  (`deploy/.env.example`; `tests/integration/test_sample_store.py`).
- Web believes the client address that the proxy tells it, from every container that reaches it. One that
  was taken over on the network of the databases could get around the limit of failed sign-ins per
  address, not the lock of the account; from outside the proxy replaces the address. Trusting the
  proxy only needs a fixed address range for the network, another for each installation on a host.
- Traffic between the containers is not encrypted, as is usual on one host.
- Backups are not encrypted by PMP; deploy/README.md says where they may be kept and who may read them.

To recheck: `make check` (tests listed above), `make audit`, `make fe-audit`, `make scan`.
