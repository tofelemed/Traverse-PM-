# Central monitoring of all installations

For the vendor: one page that shows, for every customer's installation, whether it runs, its
release, its operational alerts, and when it last scored and backed up. It is not part of a
release for customers.

Installations report outwards over HTTPS, once a minute. Nothing here can reach into a plant's
network, and the plant's firewall needs one outbound rule to one address (NIST SP 800-82r3,
IEC 62443-3-3 SR 5.1 and 5.2).

| Sent | Never sent |
| ---- | ---------- |
| Name of the installation, release and commit | Names of equipment, tags, sources or people |
| Number of operational alerts by kind | The text of an alert |
| Number of models by status | Measured values, scores, health, cases |
| Time of the last scoring and the last backup | |

`monitor-start.sh` in the installation holds that list. `make test-install` checks it.

## Set up

On a host that installations can reach, with Docker Compose:

```
cp .env.example .env        # name, certificate, password of Grafana's "admin"
docker compose up -d --wait
```

Then open `https://<CENTRAL_HOSTNAME>/`. To be told by e-mail, set a receiver in
`alertmanager.yml` and run `docker compose restart alertmanager`. Give each person an account of
their own in Grafana.

## Add an installation

1. Agree with the customer on what is sent, and on the outbound rule.
2. Here: `./centralctl add pmp-acme`, with the installation's `COMPOSE_PROJECT_NAME`. It prints a
   password once. The proxy restarts; installations send again what they could not.
3. In the installation's `.env`: add `,monitoring` to `COMPOSE_PROFILES`, and set
   `PMP_MONITOR_URL=https://<CENTRAL_HOSTNAME>/api/v1/write` and `PMP_MONITOR_PASSWORD`. For a
   certificate of a private authority put the authority in `config/` and set
   `PMP_MONITOR_CA_FILE`; for a site proxy set `PMP_MONITOR_PROXY`.
4. There: `./pmpctl check`, then `docker compose up -d --wait`.

`./centralctl list` shows them all; `./centralctl remove pmp-acme` ends the access of one. It stays
on the page as silent for 30 days, and its history for 90.

## Alerts

| Alert | When | First step |
| ----- | ---- | ---------- |
| InstallationSilent | Nothing received for 20 minutes | Ask the site: network, firewall, host |
| ApplicationDown | PMP has not answered for 10 minutes | On site: `./pmpctl status` |
| OperationalAlert | PMP has reported a problem of its own for 15 minutes | On site: Administration has the text |

Test a change to `rules.yml` with `make central-check`.

## Limits

- The password proves that a report comes from a known installation, not from which one: the name
  inside is what the installation says. Treat a password as that customer's secret.
- Nothing watches the central monitoring itself. Look at it daily, or have another system
  request `https://<CENTRAL_HOSTNAME>/api/health`.
- The images are not in a release. A site without access to a registry needs `prom/prometheus`
  loaded beforehand.
