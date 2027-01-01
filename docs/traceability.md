# Traceability: requirements and specifications against the build (plan 9.3)

Every requirement and specification item in the six Rev A documents, checked against the
built product on 3 November 2026 and brought up to date on 23 November 2026 after the
revamp to the Traverse PM design and the Phase 1 spec-compliance fixes (see "Revamp and
Phase 1"). Status values:

| Status | Meaning |
| ------ | ------- |
| Met | Built and tested; the evidence is the plan sub-phase (its row in the implementation plan names the code, tests and screens). |
| Met, deviation | Built differently from the letter of the spec, for a logged reason (implementation plan, decisions). |
| Gap, fixed | Found missing in this audit and fixed in sub-phase 9.4. |
| Not built (Should) | An optional Release 1–2 item, not built, with the reason. |
| Out of scope (R3/R4) | Release 3 (stretch list) or Release 4. |
| Client | The client's or gateway owner's responsibility. |

## Summary

- **PRD:** 85 requirements. Release 1–2 "Must": all met (two were incomplete, FR-ALM-03
  and FR-ADV-01, and were fixed in 9.4). Release 1–2 "Should": 6 met (MQTT and PCA since the revamp). Release 3–4: not in scope. Non-functional: all met except NFR-SEC-03 in part (known vulnerabilities in IoTDB 1.3), one is the client's (NFR-REL-02).
- **UCS:** 19 use cases. All main scenarios and in-scope alternate flows met (two steps,
  UC-09 step 6 and UC-18 step 3, were fixed in 9.4). Library
  proposals (UC-13 step 3, UC-16 1a) and SSO (UC-17 1a) are Release 3. Section 6 formulas
  met (reference tests).
- **PDS:** 14 screens in scope, all built (SCR-02 filters and SCR-11 wording fixed in 9.4).
- **ARC:** followed; every deviation is a logged decision.
- **GAP:** Release 1–2 capabilities closed.
- **Wireframes:** followed (audited in 6.7).

## Gaps found (all fixed in sub-phase 9.4)

| # | Item | What was missing | Fix (9.4) |
| - | ---- | --------------- | ------------ |
| G1 | FR-ALM-03 (Must R1), PDS SCR-02 | The alert list shows persistence, linked case and forecast urgency but cannot filter or sort by them; the PDS lists "has case" and "urgency" filters. | Filters "Urgency" and "Case" and sorts by forecast urgency, persistence and linked case, in the API (`urgency`, `has_case`, `sort`) and the alert list. |
| G2 | FR-ADV-01 (Must R2), UCS UC-09 step 6 | Recommended tasks are shown on diagnostics but cannot be "copied into a case on request". | `POST /cases/{id}/tasks`; on the case, "Add tasks of <mode>" for the snapshot's likely modes adds their tasks as actions, once each. |
| G3 | UCS UC-18 step 3, FR-API-02 | A results-read key cannot call `GET /alerts?state=active`; the use case says the consumer may. | Results-read keys may read `GET /alerts`, with `state=active` for both active states. |
| G4 | PDS SCR-11 | The version page still says proposed limits "arrive with the prediction model (Phase 7)"; they are shown in the validation report above it. | Replaced. |

## Not built and out of scope

- Release 3: FR-MOD-09, DIA-04, PRG-03, ADV-02, NOT-02, -03, VIS-05,
  SEC-03, what remains of ALM-05, DIA-05, CAS-04 and VIS-04 (below), and the screen parts that depend on
  them (SCR-04 scheduled re-forecast, SCR-05 and SCR-12 library proposals, SCR-15 reports,
  UC-13 step 3 proposal, UC-16 1a, UC-17 1a SSO). Release 4: FR-MOD-10, FR-CAS-05, C-15,
  C-26.

## Deviations (built differently, for a logged reason)

Recorded with their reasons under "Decisions" in the implementation plan; the main ones:
scoring grace 3 s instead of the ARC table's 20 s (to meet NFR-PERF-02); a source is stale
after 2 scan intervals (to warn within 3, FR-ING-07); case snapshots stored as data and
redrawn rather than as images (UCS §6.9); some REST paths named differently from ARC §7.3's
selected list (for example `/library` for `/library/modes`, and case changes through
`/cases/{id}/transition` and its siblings), all in the OpenAPI document;
UC-09 2a "close the alert as a sensor issue" is done through the case outcome "Sensor
issue", since ISA-18.2 alerts return to normal by themselves; the false-alert target
(AC-04) is agreed with the client after the data review.

## Revamp and Phase 1 (November 2026)

The front end was rebuilt to the Traverse PM design: five navigation groups (Find
problems, Check equipment, Act, Set up, System), the Traverse design system, and a guided
setup (hierarchy, equipment, tags, mapping, history, models). The Phase 1 fixes then
closed the spec items below.

| # | Item | What was missing | Fix |
| - | ---- | ---------------- | --- |
| A1 | PDS §3.4, UCS §6.3.1 | Cycles outside the training envelope, and periods a sensor was not used, were not marked on the trends. | Grey bands for periods not scored normally or outside the training envelope; hatching for periods a sensor was not used, with the reason; magenta ticks for bad data. All read out at the cursor. |
| A2 | PDS §3.4, SCR-03 | The analysis window was fixed at 7 days. | Time range picker (1 h to 90 d, or custom) with the time zone, kept in the link; zoom kept when the window slides. |
| A3 | FR-MOD-07, SCR-03 | Scores could not be shown for one model version. | "Model version shown": all versions as scored, or one version only. |
| A5, A6 | UC-09 3a, UC-13 2a | A false alert or an untrained operating condition did not reach the model engineers. | Review requests on the model: opened by a case closed as a false alert, by shelving an alert as an untrained condition, or by hand; shown on Models and the version page; closed by a deploy or with a note. |
| A11 | UCS §6.8, FR-PRG-01 | A sensor forecast assumed an upper limit. | "Limit type" (upper or lower) on sensor forecasts. |
| A12 | UCS §6.8 | A forecast could be stored with an alert on another target. | Stored only with an alert on the same DI or sensor; refused otherwise. |

## Phase 2: onboarding at scale (November 2026)

| # | Item | What was missing | Fix |
| - | ---- | ---------------- | --- |
| P2.1 | FR-MOD-08, UC-07, PRD §4 (Model Engineer: templates) | Templates could be made only from a file on the command line or the API. | Template editor on Equipment types and roles (roles, periods, operating mode, alert limits); Save as template on a model version; templates can be removed. |
| P2.2 | FR-ING-03, UC-02, DP-03 | Every history file had to use registry tag names, registry units, ISO 8601 times and a comma separator. | Import profiles per data source: columns, separator, decimal mark, time format and zone, tag aliases and unit conversions; picked on upload; unregistered names in a check can be mapped as aliases at once. |
| P2.3 | GAP C-02, C-08 | A type's setup (roles, templates, failure modes, data-quality rules) could not move between sites. | Equipment packs: export a type as one file; import with a preview of every change, all or nothing. |

Bulk onboarding of equipment and tags with role mappings is the registry workbook import
(FR-REG-03), unchanged. Adding a single tag from the UI (gap B5) is awaiting approval.

## Deviations agreed for the revamp

| # | Spec | Deviation | Reason |
| - | ---- | --------- | ------ |
| R1 | UCS §6.5 | Weighted roll-up by criticality not built; the roll-up is worst band and lowest Health. | The spec gives no formula; deferred until one is agreed. |
| R2 | UCS §2, FR-SEC-01 | Administrators have every permission, including case work and model management. | Agreed: administrators need full access to every function. |
| R3 | PDS screen list and navigation | Screens and navigation follow the Traverse PM design rather than the PDS screen list. Every PDS function is kept. | Agreed design. |
| R4 | ARC-001 §11, PDS §9 | The analysis, overview and unit charts are SVG components; the model builder and version pages keep Apache ECharts. | The SVG charts share one window, cursor, zoom and event lane, with keyboard readouts (PDS §3.4 synchronisation). |
| R5 | FR-API-02 | The results interface has no screen. | It serves plant systems, not people. |
| R6 | Gap A10 (BIC) | Deferred. | Agreed for a later phase. |

## PMP-PRD-001: functional and non-functional requirements

| ID | Priority | Requirement (short) | Status | Evidence and notes |
| -- | -------- | ------------------- | ------ | ------------------ |
| FR-ING-01 | Must R1 | Accept time-series samples from the OT gateway through an authenticated REST batch endpoint. Each sample carri… | Met | plan 1.2 |
| FR-ING-02 | Should R1 | Optionally subscribe to an MQTT broker topic namespace carrying the same sample schema (JSON). Sparkplug B dec… | Met | JSON over MQTT and REST both built; the broker is set by `PMP_MQTT_URL`. The Traverse gateway's one-value messages are read with `PMP_MQTT_FORMAT=traverse`. Sparkplug B decoding is Phase 5. |
| FR-ING-03 | Must R1 | Load historical data in bulk for training, through file upload (CSV, Parquet) in the UI and a backfill API. | Met | plan 1.3, 6.6. Direct retrieval from AVEVA PI, IoTDB, SQL or a plug-in: gateway ICD §4.1 |
| FR-ING-04 | Must R1 | Writes are idempotent on (tag, timestamp). Late and out-of-order samples are accepted within a configurable wi… | Met | plan 1.2, 1.3 |
| FR-ING-05 | Must R1 | Preserve the source quality code and map it to Good, Uncertain or Bad using OPC UA status-code semantics. | Met | plan 1.2 |
| FR-ING-06 | Must R1 | Reject samples for unregistered tags with a per-item reason. Record them in an "unmapped tags" list that can b… | Met | plan 1.2, 6.6 |
| FR-ING-07 | Should R2 | Show ingestion health: last received time per source and tag, throughput, rejection counts, and stale-source w… | Met | plan 8.7 |
| FR-REG-01 | Must R1 | Maintain an asset hierarchy Enterprise › Site › Area › Unit › Equipment, aligned to ISA-95 / IEC 62264, with a… | Met | plan 1.1, 6.6 |
| FR-REG-02 | Must R1 | Maintain a tag registry: source name, description, engineering unit, instrument range, expected sampling inter… | Met | plan 1.1, 6.6 |
| FR-REG-03 | Must R1 | Import the hierarchy and tag list from CSV or Excel with a validation report before commit. | Met | plan 1.1, 6.6 |
| FR-REG-04 | Must R2 | Define asset types with standard roles (for example "drive-end bearing temperature") and map each asset's tags… | Met | plan 1.1, 6.6 |
| FR-DQ-01 | Must R1 | Evaluate configurable sensor rules on every scoring cycle: stale, flatline, out of instrument range, rate-of-c… | Met | plan 2.1, 6.6 |
| FR-DQ-02 | Must R1 | Express sensor status in NAMUR NE 107 categories: Good, Failure, Function check, Out of specification, Mainten… | Met | plan 2.1, 6.3 |
| FR-DQ-03 | Must R1 | Exclude sensors in Failure, Out of specification or Function check from scoring automatically. A model continu… | Met | plan 2.1, 4.1 |
| FR-DQ-04 | Must R2 | Allow manual exclusion of a sensor with reason, user and expiry (NE 107 "Function check"). | Met | plan 8.1 |
| FR-DQ-05 | Should R2 | Provide a sensor-health list across all models showing category, rule, duration and impacted models, with over… | Met | plan 8.1 |
| FR-MOD-01 | Must R1 | Provide a web-based model-building wizard: asset, sensors, training periods, cleansing, training, validation,… | Met | plan 6.5, 7.4 |
| FR-MOD-02 | Must R1 | Cleanse training data: automatic robust outlier removal, data-quality filtering, and manual exclusion of perio… | Met | plan 7.2 |
| FR-MOD-03 | Must R1 | Define operating-mode filters as condition expressions (for example "II-1001 \> 120") applied to training and… | Met | plan 3.1, 4.1, 7.2 |
| FR-MOD-04 | Must R1 | Train a normal-behaviour model with the default algorithm (auto-associative kernel regression with a cluster-b… | Met | plan 7.1 |
| FR-MOD-05 | Should R2 | Provide an alternative built-in algorithm (principal component reconstruction). | Built | `pmp/modelling/algorithms/pca.py`, and boosted virtual sensors in `boosted.py`; `tests/unit/test_candidates.py`. AAKR stays the default. |
| FR-MOD-06 | Must R1 | Validate by playback over a hold-out period. Report per-sensor fit, Deviation Index distribution and alert cou… | Met | plan 3.2, 7.3, 6.5 |
| FR-MOD-07 | Must R1 | Version every trained model; support deploy, pause, resume, supersede and retire. Only one version per model i… | Met | plan 3.3, 6.5; second-engineer approval before deployment: `pmp/alerting/approval.py`, `tests/integration/test_model_approval.py` |
| FR-MOD-08 | Must R2 | Create models for all assets of a type in one action, from an asset-type model template. | Met | plan 8.6 |
| FR-MOD-09 | Should R3 | Provide a plug-in interface for custom Python algorithms (fit/predict contract). Plug-in models use all downst… | Out of scope (R3/R4) | On the stretch list |
| FR-MOD-10 | Could R4 | Compare two model versions on the same period (champion / challenger). | Out of scope (R3/R4) | Release 4 |
| FR-MOD-11 | Should R3 | Define calculated tags (soft sensors) with an expression engine for use as model inputs. | Built | `pmp/calculated/`, a fixed library of checked formulas instead of free expressions; `tests/unit/test_calculated_formulas.py` (worked examples, dimensions), `tests/unit/test_calculated_gain.py`, `tests/integration/test_calculated.py`, `tests/integration/test_api_calculated.py`, `calculatedValue.test.tsx` |
| FR-RUN-01 | Must R1 | Score each deployed model at its configured cycle (default 60 s, minimum 10 s) using the latest valid samples. | Met | plan 4.1 |
| FR-RUN-02 | Must R1 | For every sensor compute actual, predicted, residual, relative deviation q and standardised residual z. For th… | Met | plan 2.3, 4.1 |
| FR-RUN-03 | Must R1 | Persist all outputs as time series for trends, reports and the API. | Met | plan 4.1, 5.4 |
| FR-RUN-04 | Must R1 | Maintain a runtime status per model: Running, Not in operating mode, Insufficient data, Paused, Out of service… | Met | plan 4.1 |
| FR-RUN-05 | Should R2 | Re-score a historical period on demand (for example after late data or a new version), without raising live no… | Met | plan 8.7 |
| FR-HLT-01 | Must R1 | Show a Health Score (0–100) and band (Healthy, Watch, Alert, Unknown) per model, rolled up to asset, unit, are… | Met | plan 2.3, 4.3, 6.2. Worst band and lowest Health beneath; equipment that is stopped is "Not running", which changes no band; the weighted roll-up by criticality (UCS §6.5) is deferred (R1). |
| FR-ALM-01 | Must R1 | Configure alert rules on DI and on per-sensor z with warning and alert limits, persistence (n of m cycles), on… | Met | plan 3.1, 4.2 |
| FR-ALM-02 | Must R1 | Manage the alert lifecycle per ANSI/ISA-18.2: Active-Unacknowledged, Active-Acknowledged, Returned-to-normal-U… | Met | plan 4.2, 6.4 |
| FR-ALM-03 | Must R1 | Provide an alert list with filtering and sorting by hierarchy, state, priority, severity, age, persistence, li… | Gap, fixed | plan 5.2, 6.4; Fixed in 9.4: filters for linked case and forecast urgency; sorts by urgency, persistence and case (G1). |
| FR-ALM-04 | Must R2 | Derive alert priority (P1–P4) from asset criticality and severity through a configurable matrix. | Met | plan 4.2 |
| FR-ALM-05 | Should R3 | Report alert performance KPIs per ISA-18.2 monitoring: alerts per model per week, standing alerts, shelved cou… | Partly met | Performance, Alert quality (`GET /reports/alert-quality`): most frequent sources, alerts that come and go, standing alerts; suppression by a planned outage. Not built: the number of shelved alerts over time. Proved by `test_alert_quality.py`, `test_outages.py` |
| FR-DIA-01 | Must R1 | Rank signal contributions to the current DI (share of Σq²) with direction and z. | Met | plan 2.3, 6.3 |
| FR-DIA-02 | Must R2 | Maintain a failure-mode library per asset type with symptom signatures (role, expected direction, weight), cod… | Met | plan 8.2 |
| FR-DIA-03 | Must R2 | Compute a signature match score per failure mode for the current state and as a trend. | Met | plan 8.2 |
| FR-DIA-04 | Should R3 | Show a fault-tree view (asset type › failure modes › symptoms) with current match status. | Out of scope (R3/R4) | On the stretch list |
| FR-DIA-05 | Should R3 | Retrieve similar past cases by signature similarity. | Partly met | Closed cases of the same failure mode, on the case and the equipment page, this equipment first (`tests/integration/test_similar_cases.py`); they are matched by failure mode, not by comparing signatures |
| FR-PRG-01 | Must R2 | Forecast time to threshold for a selected sensor or DI by trend regression (linear and exponential) with an 80… | Met | plan 8.3; since the maintenance release from the detected change, over several growth curves (ISO 13381-1) |
| FR-PRG-02 | Must R2 | Classify urgency from time to threshold using configurable bands (Immediate, High, Medium, Low, None). | Met | plan 8.3 |
| FR-PRG-03 | Should R3 | Re-run forecasts on a schedule for models in Alert. | Out of scope (R3/R4) | On the stretch list |
| FR-ADV-01 | Must R2 | Display recommended inspections and tasks for each matched failure mode. | Gap, fixed | plan 8.2; Fixed in 9.4: "Add tasks of …" on the case copies a mode's tasks as actions (G2). |
| FR-ADV-02 | Should R3 | Allow authorised users to edit the library with version history; closed-case lessons can be proposed as librar… | Out of scope (R3/R4) | On the stretch list |
| FR-CAS-01 | Must R2 | Create a case from one or more alerts and attach a snapshot of trends, contributions, diagnostics and forecast… | Met | plan 8.4 |
| FR-CAS-02 | Must R2 | Run the case workflow Open › Investigating › Action required › Monitoring › Closed (or Cancelled), with assign… | Met | plan 8.4 |
| FR-CAS-03 | Must R2 | Keep an activity log (comments, attachments, actions; who and when). Require closure with an outcome (true fin… | Met | plan 8.4 |
| FR-CAS-04 | Should R3 | Search the case library by asset, mode, outcome and text. | Partly met | By equipment and failure mode through similar past cases (`tests/integration/test_similar_cases.py`), by outcome and by title, number or equipment in the case list; the text of findings and lessons is not searched |
| FR-CAS-05 | Could R4 | Export a case as a CMMS work-request payload (JSON or CSV). | Out of scope (R3/R4) | Release 4 |
| FR-NOT-01 | Must R2 | Send e-mail notifications on alert raise, escalation and case assignment, filtered by subscription (scope, pri… | Met | plan 8.5 |
| FR-NOT-02 | Should R3 | Send webhook notifications (signed JSON) for integration with collaboration tools. | Out of scope (R3/R4) | On the stretch list |
| FR-NOT-03 | Should R3 | Send a daily digest of the fleet state per subscriber. | Out of scope (R3/R4) | On the stretch list |
| FR-VIS-01 | Must R1 | Provide a fleet overview: hierarchy with health bands, KPI strip (models running, assets in Alert/Watch/Unknow… | Met | plan 6.2 |
| FR-VIS-02 | Must R1 | Provide asset analysis: DI and Health trends with limits; actual vs predicted with expected band per sensor; c… | Met | plan 6.3 |
| FR-VIS-03 | Must R1 | Update the live health dashboard automatically at least once per scoring cycle without page reload. | Met | plan 5.3, 6.1 |
| FR-VIS-04 | Should R3 | Compare assets of the same type side by side (health, DI and residuals of a common role). | Built in part | Health and the measured value of a common role: `pmp/reporting/comparison.py`, `tests/integration/test_api_calculated.py`, `compare.test.tsx`. The DI itself and the residuals are not compared |
| FR-VIS-05 | Should R3 | Produce reports: model performance, alert KPIs, case outcomes; export to PDF and CSV. | Out of scope (R3/R4) | On the stretch list |
| FR-API-01 | Must R1 | Expose a documented REST API (OpenAPI 3.1) for hierarchy, models, health, outputs, alerts and cases. | Met | plan 5.2 |
| FR-API-02 | Should R2 | Provide a read-only results interface for the gateway or plant systems to retrieve health, status and active a… | Met | plan 8.7; One call returns all models; since 9.4 the same key reads `GET /alerts?state=active` (G3). An API only, with no screen (R5). |
| FR-SEC-01 | Must R1 | Local user accounts with Argon2id password hashing, session cookies (web) and bearer tokens (API); roles Viewe… | Met | plan 9.1 |
| FR-SEC-02 | Must R1 | Machine credentials (API keys) for the gateway, scoped to ingestion or results-read only, with rotation and re… | Met | plan by design, 9.2 review |
| FR-SEC-03 | Should R3 | Single sign-on through OpenID Connect. | Out of scope (R3/R4) | plan 0.3, 6.1, 9.1, 9.2; On the stretch list |
| FR-AUD-01 | Must R1 | Record an audit trail of configuration changes, model lifecycle, alert and case actions, and user administrati… | Met | plan 0.2, 5.1, 6.6 |
| NFR-PERF-01 |   | Design target on the reference host (8 vCPU, 32 GB RAM, SSD): 100 deployed models and 5,000 tags at a 60 s cyc… | Met | plan 4.1, 9.2 |
| NFR-PERF-02 |   | Latency from sample acceptance to updated health in the browser is no more than one cycle plus 5 s. | Met | plan 5.3, 9.2; 64.5 s for every model at the design size on 4 vCPU (`make perf-latency`, [acceptance](acceptance.md)); `test_a_cycle_asks_no_more_for_five_models_than_for_two` and `test_the_last_samples_of_silent_and_new_tags_are_read_together` keep the cost from growing with the plant |
| NFR-PERF-03 |   | A 30-day trend of 20 sensors renders in under 3 s using server-side downsampling (min/max per pixel bucket). | Met | plan 5.2, 9.2 |
| NFR-PERF-04 |   | Ingestion sustains 10,000 samples/s through the REST batch endpoint. | Met | plan 1.2, 9.2 |
| NFR-REL-01 |   | Accepted samples are durable once 202 is returned. Jobs survive process restart. The scheduler resumes without… | Met | plan 0.2, 4.1 |
| NFR-REL-02 |   | The gateway buffers data during application unavailability and back-fills on reconnection (gateway responsibil… | Client | plan client; Gateway buffering is the gateway owner's; PMP accepts 7 days of late data. |
| NFR-REL-03 |   | Nightly backup of database and artefacts; documented restore achieves RPO 24 h and RTO 4 h for the PoC. | Met | plan 9.1. The backup includes the time series in IoTDB (ADR-0001) |
| NFR-SEC-01 |   | TLS 1.2 or higher on all external interfaces. Controls oriented to IEC 62443-3-3 security level 1 (identificat… | Met | plan 9.1 |
| NFR-SEC-02 |   | No write path to control systems. OT integration is inbound-only for data; results are pulled by, or published… | Met | plan by design, 9.2 review |
| NFR-SEC-03 |   | Web application meets OWASP ASVS level 1. Dependencies are scanned on every build; no known critical vulnerabi… | Partly met | plan 0.3, 6.1, 9.1, 9.2; `make scan` covers every shipped image. IoTDB 1.3.7 has critical ones that are fixed in version 2.0 only: `deploy/trivyignore.yaml` names them with a last day, `security-asvs-l1.md` says what reduces the risk |
| NFR-MAIN-01 |   | Modular monolith with module boundaries enforced by import contracts in CI. Analytics modules have at least 80… | Met | plan 0.1, 0.3 |
| NFR-MAIN-02 |   | Schema changes only through versioned migrations. All configuration through environment variables or the datab… | Met | plan 0.2 |
| NFR-USE-01 |   | Displays follow ANSI/ISA-101.01 principles: neutral background, colour reserved for abnormal states. A sensor … | Met | plan 6.1, 6.2, 9.2 |
| NFR-USE-02 |   | WCAG 2.1 AA contrast. Status is never conveyed by colour alone (shape and text are always present). | Met | plan 6.1, 9.2 |
| NFR-PORT-01 |   | One container image runs both roles on Linux x86-64 and is deployed with docker compose. No external services … | Met | plan 0.3, 9.1 |
| NFR-COMP-01 |   | Timestamps stored in UTC (ISO 8601 at interfaces). Units are carried per tag. The API is described in OpenAPI … | Met | plan 1.2, 5.2 |
| NFR-ACC-01 |   | Every alert is traceable to its model version, rule, input samples, contributions and data-quality state at th… | Met | plan 4.2 |
| NFR-DATA-01 |   | Raw samples and outputs retained for a configurable period (default 24 months). Compression applies to chunks … | Met | plan 5.4 |


## PMP-UCS-001: use cases

| UC | Main scenario | Alternate flows | Notes |
| -- | ------------- | --------------- | ----- |
| UC-01 Ingest live data | Met (1.2) | 2a, 2b, 3a, 5a, 5b met; MQTT alternative built since (FR-ING-02) | |
| UC-02 Load historical data | Met (1.3, 6.6) | 2a, 3a met | |
| UC-03 Configure hierarchy and tags | Met (1.1, 6.6) | 1a, 2a met | |
| UC-04 Configure data-quality rules | Met (2.1, 6.6) | 3a met | |
| UC-05 Build, train and validate | Met (3.x, 6.5, 7.x) | 6a, 7a, 8a met; no overlapping periods enforced | |
| UC-06 Manage model lifecycle | Met (3.3, 6.5); step 4 re-score (8.7) | 1a, 1b met | |
| UC-07 Templates | Met (8.6) | 2a met | |
| UC-08 Monitor fleet health | Met (4.3, 6.2) | 2a met | |
| UC-09 Investigate an alert | Met (6.3, 8.2, 9.4) | 2a via case outcome; 3a, 4a met | Step 6 tasks fixed in 9.4 |
| UC-10 Acknowledge or shelve | Met (4.2, 6.4) | 1a, 1b met; 7-day maximum | |
| UC-11 Forecast | Met (8.3) | 2a met | |
| UC-12 Cases | Met (8.4) | 1a, 3a met; automatic states | |
| UC-13 Close a case | Met (8.4) | 2a met | Step 3 library proposal is R3 |
| UC-14 Sensor exclusions | Met (8.1) | 1a met | |
| UC-15 Notifications | Met (8.5) | 3a met | |
| UC-16 Failure-mode library | Met (8.2) | 1a is R3 | |
| UC-17 Users and credentials | Met (5.1, 6.6) | 1a is R3 (SSO) | |
| UC-18 Results via API | Met (8.7, 9.4) | 1a met | |
| UC-19 Audit trail | Met (5.1, 6.6) | — | |

Section 6: §6.1 data-quality rules (2.1), §6.2 outputs and §6.5 bands (2.3, AC-03 reference
set to 1e-6), §6.3.1 AAKR (7.1), §6.3.2 PCA (FR-MOD-05), §6.3.3 plug-in contract (2.2; the
reference plug-in is R3), §6.4 cleansing and limits (7.2, 7.3), §6.6 alert logic (4.2,
reference sequences), §6.7.1–2 contributions and matching (2.3, 8.2), §6.7.3 R3,
§6.8 prognostics (8.3), §6.9 cases (8.4), §6.10 notifications (8.5).

## PMP-PDS-001: screens

| Screen | Status | Notes |
| ------ | ------ | ----- |
| SCR-01 Fleet overview | Met (6.2) | KPI strip, hierarchy sort by band or health, live highlight, stale banner |
| SCR-02 Alert list | Met (6.4, 9.4) | Columns, filters (incl. has case and urgency since 9.4), bulk actions, saved filter, default sort |
| SCR-03 Asset analysis | Met (6.3) | |
| SCR-04 Diagnostics and forecast | Met (8.2, 8.3) | Similar past cases are on the equipment page; scheduled re-forecast is R3 |
| SCR-05 Case detail | Met (8.4) | Library proposal is R3 |
| SCR-06 Model builder | Met (6.5, 7.x) | |
| SCR-07 Sensor health | Met (8.1) | |
| SCR-08 Area / unit view | Met (6.2) | |
| SCR-09 Case list | Met (8.4) | Text search is R3 (FR-CAS-04) |
| SCR-10 Model management | Met (6.5) | |
| SCR-11 Model version detail | Met (6.5, 7.3, 9.4) | |
| SCR-12 Failure-mode library | Met (8.2) | Proposals are R3 |
| SCR-13 Registry and import | Met (6.6) | |
| SCR-14 Administration | Met (6.6, 8.5, 8.7, 9.1) | |
| SCR-15 Reports | Out of scope (R3) | |

Global (§2–3): navigation rail, top bar, deep links, colour tokens with a dark theme,
status shapes, chart conventions (expected band, limits, excluded periods, bad-data
ticks, alert bar, forecast cone, synchronised cursor, server-side downsampling): met
(6.1–6.4, 8.3).

## PMP-ARC-001: architecture

Modular monolith with import contracts (0.1, CI), one image with web, worker and backup
roles (0.3, 9.1), PostgreSQL, with time series, hourly roll-ups and retention in Apache
IoTDB in place of TimescaleDB (0.2, 5.4, ADR-0001), scoring leader with advisory locks (4.1), events through LISTEN/NOTIFY and SSE
(5.3), interfaces §7.1–7.2 (1.2, 1.3, 8.7; MQTT added since), REST API §7.3 (5.2), security
§9 with the role matrix (5.1, contract test), deployment, configuration, observability and
upgrade §10 (9.1). Met, with the deviations listed above.

## PMP-GAP-001: parity matrix

Release 1–2 capabilities C-01 to C-08, C-11 to C-14, C-16 to C-25 (their R1–R2 parts),
C-27 to C-31 and C-33: closed by the requirements above. C-04: AAKR and PCA built.
C-09, C-10 and the R3 parts of C-18, C-21 to C-25, C-27: Release 3. C-15, C-26: Release 4.
C-32 and C-34: not in a release.

## PMP-PHI-001: functional and analytical philosophy

Checked against the build on 29 November 2026 after the PHI-001 compliance work (migration
0026). PHI-001 governs where it is more specific than the Rev A documents.

| Item | Rule (PHI-001) | Status | Built |
| ---- | -------------- | ------ | ----- |
| G1 | §13.1 Creating a case from an alert acknowledges it | Gap, fixed | Creating or linking acknowledges the alerts; a returned-to-normal one closes |
| G2 | §5.3, §12.2 Tag alarm limit as the forecast threshold | Gap, fixed | Tag alarm low and high (screen, API, workbook); sensor forecasts default to alarm high for a rising value, alarm low for a falling one; vibration zone D without an alarm limit (migration 0052); trip limits beyond them (migration 0047) |
| G3 | §12 The forecast trends the most important sensor | Gap, fixed | Opens on a sensor alert's own sensor, else the top contributor, else the DI |
| G4 | §12.2 Horizon 30 days | Gap, fixed | "Not reached within 30 d" beyond the horizon; urgency stays from the lower bound |
| G5 | §8.4 Healthy is never green | Gap, fixed | The Healthy chart zone and its label are neutral |
| G6 | §13.1 Closed only from Monitoring | Gap, fixed | Action required closes no longer; the work is done first |
| G7, G8 | §13.2 Each outcome teaches the system | Gap, fixed | False alert: review limits; known condition: retrain; sensor issue: tune the sensor's data-quality rules (a sensor request, closed by a rule set covering it) |
| G9 | Robustness: re-imports do not erase | Gap, fixed | Blank cell or missing optional column keeps the stored value, `-` clears it; the check lists every field change and dry runs count exactly |
| G10 | §14 Criticality-weighted roll-up, configurable | Not built (option) | PHI-001 names it an option beside the worst-band rule, which is built; deferred |
| G11 | §7.6 At most 1 estimated false alert per model-week | Gap, fixed | Deploy blocked above it, counted on the hold-out with the limits deployed; no override. A hold-out under 7 days is marked uncertain. One estimate, rule by rule, behind the validation report, the limits screen and the deploy check; Suggest limits raises the noisiest rules' warnings, from the proposed limits up, until the hold-out gives at most one a week |
| G12 | §7.4 step 4 Bandwidth by mean relative deviation | Gap, fixed | Mean absolute scaled residual; a tie keeps the smaller bandwidth |
| G13 | §12.1 x_ref = median of x̂ over training; P90 option | Gap, fixed | Both stored at training; older versions fall back to the sensor median, stated, with P90 refused |
| G14 | §3.2 A model needs related signals | Gap, fixed | At least 3 sensors on every route (builder, API, templates); older models keep running and are flagged |
| G15 | §13.2 Lead time, avoided events, library evidence | Gap, fixed | A true finding records the DCS alarm and functional failure times; the library shows confirmed cases, before-failure count and median lead time |
| G16 | §5.2 Historian compression | Gap, fixed | The history check warns per tag on repeated values and runs past the flatline window |
| R1 | Robustness | Fixed | An equipment's type cannot change while tags are mapped to its roles |
| R2 | Robustness | Fixed | A tag used by models in service cannot move; a unit change needs confirmation and asks those models to retrain |
| R3 | Robustness | Fixed | Add equipment is one transaction (`POST /equipment`) |
| R4 | Robustness | Fixed | Creating an existing type or role on screen is refused (409); imports still update |

### Independent line-by-line check (29 November 2026)

A separate review read PHI-001 against the code, section by section, without the notes
above. What it found and what changed:

| Item | Rule (PHI-001) | Status | Built |
| ---- | -------------- | ------ | ----- |
| L1 | §7.4 step 5 Out-of-envelope shown at runtime | Gap, fixed | Every scored cycle stores the flag; the trends shade it |
| L2 | §7.3 Outliers against the training median and MAD | Clarified | The median and MAD are taken per operating state found by §7.3's first k-means pass; see the note below |
| L3 | §7.2, §15 Engineer confirms the training period is healthy | Gap, fixed | Required to train on every route (builder, template apply, API, CLI); who and when are kept on the version |
| L4 | §13.2 Case-history indicators on a reports screen | Gap, fixed | Reports: false-alert rate per model-week, lead time, diagnostic accuracy, cycle time, avoided events |
| L5 | §7.4 step 3 Euclidean distance | Gap, fixed | AAKR 1.1; versions saved by 1.0 keep their distance scale |
| L6 | §12.1 x_ref from the deployed model | Gap, fixed | Predicted after the bandwidth is calibrated |
| L7 | §8.4 Healthy never green | Gap, fixed | The Healthy zone label is neutral too |
| L8 | §12.3 Re-run every cycle it is viewed | Gap, fixed | The forecast on screen re-runs each 60 s cycle; one stored forecast per cycle. The 6-hourly job for models in Alert is Release 3 |
| L9 | §15 A faulty sensor is never an equipment problem | Gap, fixed | Stale, out-of-range and spike cannot be switched off; an override keeps only a flatlined sensor in scoring, with a reason and an end |
| L10 | §1, §15 One reading never raises an alert | Gap, fixed | Persistence at least 2 of m |
| L11 | §12.2 Horizon | Gap, fixed | A valid trend most refits never complete reads "not reached within 30 d"; urgency from the lower bound |
| L12 | §7.6, §16 Sensor z limits 3 and 5 | Gap, fixed | Every model sensor gets the rule unless the definition lists its sensor rules; the deploy estimate counts sensor rules as well as the DI rule |
| L13 | §12.2 Load-corrected sensor by default; 24 h, 3 d, 7 d windows | Gap, fixed | API default with a sensor; windows limited to the three |
| L14 | §11.1 Insufficient evidence shown in words | Gap, fixed | No bar is drawn |
| L15 | §7.2 Hold-out after training | Gap, fixed | Enforced in the definition check |
| L16 | §7.3 Nearest-centroid distance | Gap, fixed | Distance to the nearest centre of all clusters |
| L17 | §15 Nothing dropped silently | Gap, fixed | A refused REST batch is kept in the reject log |
| L18 | §5.1 TLS on 8883 | Partly | A plain mqtt:// broker is shown as not encrypted on Ingestion health |
| L19 | §14 Children per band; weighted roll-up | Open (G10) | Counts cover the monitored equipment beneath a node; the weighted option stays deferred |
| L20 | §8.2 Flatline and spike against the training range | Gap, fixed | Training assessed against the instrument range, so steady signals (pressures, levels) counted as flatlined; it now uses the training period's own P99 − P1, and the hold-out is assessed against the training range as runtime is |

Outlier note (L2): one median and MAD over the whole training set removes a rarer normal
state as outliers. On the demo pumps, turndown is about 5 % of training, sits more than
four MADs below full rate and was removed whole, so each validation turndown gave a
Deviation Index near 145 %. §7.2 requires every normal operating mode in training, so
§7.3 is applied per operating state: the threshold (robust z > 4), the whole-cycle
removal and the nearest-centroid step are unchanged. A state with fewer than 50 cycles is
judged against all the training data, so a burst of bad values cannot pass as a state.
For confirmation by the PHI-001 owner.

Ranking note: on an equal match score, the mode with more matched symptom weight is
ranked first (PHI-001 is silent on ties).

The forecast also states its reference load (§12.1) and words a load-corrected result "at
reference operating conditions" (§12.3). Publishing results over MQTT is not a PHI-001 or
Release 1–2 requirement and is not planned in Phase 5.

### Data governance check (1 December 2026)

A check of how reference data is created, named and changed. Fixed in steps; each row says
what is built.

| Item | Finding | Status | Built |
| ---- | ------- | ------ | ----- |
| G1 | Roles per type, code made from free text: one measurement could get two codes, one code two meanings | Fixed (steps 1, 2) | One plant-wide role catalogue (code, name, quantity, default unit); types pick catalogue roles; an import that gives one code two quantities or two names is refused row by row; migration 0027 splits a code that meant two quantities and moves the type's failure modes, templates and rules with it; a new role or type that looks like an existing one (Discharge temp beside discharge_temp, Centrifugal pumps beside Centrifugal pump) is refused until it is confirmed different, on screen, over the API and in imports (distinct_from) |
| G2 | Asset codes, tag names and type codes case-sensitive | Fixed (step 2) | Unique regardless of case in the database (migration 0028 stops and lists any existing clash); a code written with other capitals is refused with the stored spelling; gateways that send tag names in other capitals reach the registered tag |
| G3 | Gateway source of a tag is free text | Fixed (step 2) | Registered gateway sources (Ingestion health, or the registry file's sources sheet); every tag names one; a near-miss of a registered code (case, separators, leading zeros) is refused; sources that send data unregistered are shown with a Register action |
| G4 | Units free text; a tag's unit not checked against its role | Fixed (step 1) | Units list by quantity with conversions; every tag and role unit must be in it and is stored as its canonical symbol; a tag mapped to a role uses a unit of the role's quantity |
| G5 | Equipment types have no ISO 14224 class (PHI-001 §5.2) | Fixed (step 1) | ISO 14224 equipment class on each type, from a reference list kept in a data file |
| G6 | Failure-mode ISO 14224 code free text | Fixed (step 1) | Chosen from the reference list |
| G7 | Types and roles cannot be edited on screen | Superseded by G14 | Types and roles come from the equipment library and are not edited at a site; a site retires what it does not use. Gateway sources are edited on Ingestion health (name, description; the code is fixed) |
| G8 | A role cannot be retired; nothing guards a role in use | Fixed (step 3) | Types and roles are retired, not deleted, while in use: a retired type keeps its equipment but is not given to new equipment, a retired role stays on its types but is not given to another; delete, and taking a role off a type, are refused while equipment, tags, failure modes, templates or data-quality rules use them, and the refusal names each use (migration 0029) |
| G9 | Deleting a type or an asset would cascade into library history and cases | Fixed (step 4) | The database refuses it (migration 0030): a type keeps its failure modes, their versions, its templates and its roles; an asset keeps its cases; a failure mode named by a case stays; a role stays on a type while tags are mapped to it |
| G10 | Database allows persistence 1 of m; the rule needs at least 2 | Fixed (step 4) | The alert-rule check now needs at least 2 cycles (migration 0030) |
| G11 | Case status and outcome have no database check | Fixed (step 4) | Status, priority and outcome must be known values; a closed case has an outcome, a closed or cancelled case its closing time, a true finding its confirmed failure mode (migration 0030). Existing rows that break a rule are listed and the migration stops |
| G12 | The role catalogue and the failure-mode library could not be moved between sites as a whole | Fixed (step 6) | Roles: every site has the same equipment library (G14), and its roles export as CSV for tag files. Failure modes: one library file of every type, exported and imported from the Failure modes screen, the API and `pmp library`, checked first and saved all or nothing |
| G13 | Removing a model or an alert would remove its history | Fixed (step 6) | The database refuses it (migration 0031): a model keeps its versions, alerts, forecasts and review requests; an alert keeps its events and its case link |
| G14 | Anyone with registry rights could create equipment types and roles: two sites, or two engineers, could describe one thing differently (PHI-001 §5.2: types follow the ISO 14224 taxonomy) | Fixed | An equipment library of types and roles ships with PMP and is loaded by `pmp migrate`, which stops if the database holds anything outside it. No screen, API, import or pack creates, edits or deletes a type or role; a site retires what it does not use (a retired role takes no new tag). The library is checked whole: units of the role's quantity, an ISO 14224 class per type, no look-alikes. Starter set: the demo plant's six types, to be checked against ISO 14224:2016 Annex A |
| G15 | A tag's unit could change after history was stored in it: the old values would then read in the new unit | Fixed (batch 6) | Once a tag has history its unit is fixed; a signal in another unit is registered as a new tag and mapped to the role. Before any history, a unit change still needs confirmation and sends models in service for retraining |

## Use cases and the screens that carry them

Moved here from the application, where it was a page until the menu was arranged in modules.

| Use case | What happens | Who | Release | Screens | What the screens show |
| --- | --- | --- | --- | --- | --- |
| UC-01 | Plant data arrives over MQTT and is saved | OT gateway | R1 | Live data | Broker state, sources with clock skew and rates, tags with a stale filter, unregistered tags, reject log |
| UC-02 | Past data is loaded from a CSV or Parquet file | Model engineer | R1 | Historical data, Historical data (Upload history) | Four-step upload: file, column mapping, check, import; coverage per equipment |
| UC-03 | The plant tree and tag list are set up, by hand or by import | Model engineer, administrator | R1 | Plant and equipment, Plant and equipment (Import registry), Equipment library, Plant and equipment (list), Tags and mapping | Levels, workbook import with problems by sheet and row, roles with unit, kind and required |
| UC-04 | Rules that catch bad sensors are set and previewed | Model engineer | R1 | Sensor health (Data-quality rules), Sensor health | Inherit, on or off per scope, preview then save; NE 107 categories per sensor |
| UC-05 | A model is built, trained and tested in the browser | Model engineer | R1 | Models (New model) | Six steps: sensors, periods, cleansing, training, validation with the false-alert estimate, limits |
| UC-06 | A model version is deployed, paused, replaced or retired | Model engineer | R1 | Models | One live version per model, confirmations, re-score a period, limits in force, playback |
| UC-07 | Models are created for all machines of one type in one go | Model engineer | R2 | Apply a template, Equipment library | Pick type and template, check the equipment, preview, create the models |
| UC-08 | The live fleet health is watched | Reliability engineer, supervisor | R1 | Overview, Units, Equipment | Scope, figures, equipment needing attention, units, recent events |
| UC-09 | An alert is investigated: trends, contributors, failure-mode match | Reliability engineer | R1–R2 | Equipment, Alerts | Deviation and health, sensors compared, contributors, ranked failure modes with checks |
| UC-10 | An alert is acknowledged, or shelved with a reason and an end time | Reliability engineer | R1 | Alerts | ISA-18.2 states, persistence, shelving up to 7 days with a reason |
| UC-11 | The time to reach a limit is forecast, with an urgency | Reliability engineer | R2 | Equipment | Load-corrected trend with an interval; already past the limit is Immediate |
| UC-12 | A case is opened from an alert, assigned and tracked | Reliability, maintenance | R2 | Cases | Status, priority and overdue; assignee, due date, work order; actions and checks |
| UC-13 | A case is closed with an outcome and lessons learned | Maintenance, reliability | R2 | Cases | Outcome required; the confirmed failure mode for a true finding; lessons |
| UC-14 | A sensor is taken out of the calculation for a set time | Reliability, model engineer | R2 | Sensor health | Exclude or override until a date, with a reason; end the exclusion |
| UC-15 | People receive e-mail about important alerts and cases | Everyone | R2 | My notifications | Subscriptions by scope and priority, immediate or daily digest, quiet hours, log |
| UC-16 | Failure modes, symptoms and checks are maintained | Model engineer | R2 | Failure modes | Modes by type, ISO 14224 code, symptoms with weights, checks, versions |
| UC-17 | Users, roles and machine keys are managed | Administrator | R1 | Administration (Users, API keys) | Five roles with scope, lockout, ingest and results-read keys shown once |
| UC-18 | Plant systems read results through the API | Plant systems | R2 | Administration (Users, API keys) | Health, alerts and forecasts at /api/v1/results with a results-read key; OpenAPI description at /api/v1/openapi.json |
| UC-19 | Who changed what, and when, is looked up | Administrator | R1 | Administration (Audit log), Administration (Retention) | Filter by date, user and record; before and after; export; retention minimums |
