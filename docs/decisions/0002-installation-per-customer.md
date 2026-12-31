# ADR-0002: A separate installation for each customer

| Item | Value |
| ---- | ----- |
| Status | Accepted by the product owner on 31 December 2026 |
| Date | 31 December 2026 |
| Affects | PMP-ARC-001 §2, §10; build, release, installation, upgrade |

## Context

The platform is a product for several customers. The application was designed for one plant:
no table, query, role or setting names a customer. It holds operating data of industrial
plants, whose networks are commonly divided into zones that the vendor cannot reach from
outside (NIST SP 800-82r3, IEC 62443-3-3).

## Decision

1. Each customer has an installation of its own: application, PostgreSQL, IoTDB, files,
   backups, users and secrets. It runs on the customer's site or is hosted by the vendor.
2. Every installation runs an unchanged numbered release. What differs between customers is
   configuration (`.env`, `config/`, `certs/`) and data, never code.
3. A release is one file, `pmp-<version>.tar`, with the image, the stack's files and `pmpctl`,
   so that a plant without access to the internet can be upgraded. Versions follow semantic
   versioning and are set in `backend/pyproject.toml` only.
4. An upgrade checks first and changes nothing when a check fails. It backs up after the
   application has stopped, so the way back loses nothing recorded before it.
5. Going back restores the application database of that backup. Time series are left as they
   are, because an upgrade does not change them. A release that has to change them must say so
   in its release notes and give its own way back.
6. Equipment types and sensor roles come with the release and are the same everywhere. Failure
   modes and model templates also come with it, but each customer keeps its own copy. A release
   offers changes and never applies them, because they alter diagnostics and new models: a model
   engineer decides (management of change).
7. The vendor sees the condition of all installations on one page
   ([deploy/central](../../deploy/central/README.md)). Each installation reports outwards, when the
   customer has agreed: its release, operational alerts by kind, models by status, last scoring
   and last backup. No plant data, name of equipment or person is sent, and the vendor cannot
   reach in.

## Consequences

- A defect or a mistake in one installation cannot show one customer's data to another.
- Customers can run different releases. Support needs the version of each: it is in the account
  menu, `pmp --version`, `./pmpctl status` and the metric `pmp_build_info`.
- The cost of operation grows with the number of customers. Central monitoring limits it; upgrades
  remain a step on each site.
- The checksum shows that a release arrived undamaged, not who made it. Releases are not signed.
- The images of PostgreSQL, IoTDB and Caddy are not in the release. A host without access to
  the internet needs them from the customer's own registry, or loaded beforehand.

## Alternatives

| Alternative | Why not |
| ----------- | ------- |
| One shared installation with a customer on every row | Every table, query, job, topic and permission would need it, and a single omission would disclose data between customers. It cannot run inside a plant's network. |
| Central monitoring that reads each installation | It needs a way into every plant's network. |
| One application with a database for each customer | Users, jobs and scoring would still be shared, and all customers would have to upgrade together. |
