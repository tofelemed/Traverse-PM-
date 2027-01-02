# Release notes

## Unreleased: maintenance

### Corrections of the second independent review (migrations 0055 to 0057)

**Alarms, scores and calculated values**

- **Corrected: vibration zones are watched whenever the machine runs**, also outside the operating mode of the
  model, where the equipment read only "Not running". A value that does not move counts, and one just above
  the instrument range as the top of it. The zones rest only in a planned outage or when the
  running signal of the machine is near zero.
- **Corrected: one alert for one vibration.** Two models of the same equipment no longer raise an alert each
  for the same tag, nor do two that are scored at different intervals clear each other's.
- **Corrected: scores that are calculated again keep the vibration zones.** **Re-score** and the recovery
  after an interruption made Health and band look better than the live ones they replaced.
- **Pausing a model says** when the vibration zones of the equipment are then not watched either.
- **Corrected: the first values of a calculated value** (migration 0056). A steady healthy machine had bad
  values for good when the value was made soon after the data began. What is normal is now learnt from a
  week of running, and what was calculated before is then calculated again. Existing calculated values
  do this once after the upgrade, in the background.
- **Corrected: calculated values and late samples.** A source that is always late no longer fills the jobs and
  the change list every minute. Late samples are taken in within about ten minutes. A value that
  cannot be calculated no longer holds up the others; its job says which one it was.
- **The flatline window has a maximum of 1,000 samples.** A very long one could stop all scoring; one
  that is set higher now counts as 1,000.
- **Corrected: one model that cannot be read no longer stops the others**, and a cycle that could not be stored
  because a database was away is scored again on the next round.
- **Corrected: after a clock that was ahead** the data quality, the hourly and daily jobs and the clean-up of
  old data go on at once, or after one interval. They waited until the real time had caught up.
- **Corrected: the trial of a new version and the drift check** compare the models only. An alert of a
  vibration zone no longer counts for or against them.
- **Corrected: operating modes show their limits with all digits**; 12345.67 read as 12345.7.

**Time to a limit, causes and cases**

- **Corrected: the time to a limit counts from now** on every page, in the action plan, in the open risk
  and in the results API, and so does the urgency. It stood still between two forecasts, and for good
  once they stopped. A forecast older than 12 hours says of when it is.
- **Corrected: no forecast for a machine that stands.** The forecast rests while the equipment does not
  run or settles after a start, and counts from the last cycle with a score. A forecast from before a
  stand of more than 6 hours no longer counts.
- **Corrected: a limit of your own is a trial.** A forecast to a value you enter stays on the tab
  **Time to limit**: it no longer sets the urgency of the alert or the date to act, nor appears in the
  results API. The value must be within the range of the tag.
- **Corrected: the forecast chart** shows the projection, its range and the crossing of the limit. They
  lay outside the period shown.
- **Corrected: Open risk** shows the case that holds the alert, and names one that is for another alert as
  such, as the equipment page now does too. **Act by** is there without a case as well. Equipment
  without a forecast has a column of its own instead of counting as "No limit in 30 days".
- **Corrected: the repair of a case that failed** (migration 0057). Work done before the failure no longer
  ends the repair, so the run to failure and its repair stay out of the training of models. The
  upgrade corrects the closed cases.
- **Corrected: the confirmed failure mode** must belong to the type of the equipment, and so must the one
  whose tasks are copied.
- **Corrected: days for parts and crew.** Of several failure modes the longest days count, unless
  somebody set those of the case. **Act by** and the due date offered no longer shift by a day when
  the clocks change.
- **Corrected: the likely cause with few sensors.** A failure mode with too little measured comes behind one
  that accounts for what is seen, and cavitation of a pump is judged only with a suction pressure,
  discharge pressure or flow. A falling heat transfer now counts as a sign of fouled boiler tubes. The
  upgrade offers the changed modes under **Standard content**.
- **Corrected: comparing machines with gas flows** in Nm³/h and in Sm³/h or MMSCFD. Normal (0 °C) and standard
  (15 °C) cubic metres were taken as the same, 5.5 % apart. Calculated values were right and stay as
  they are.

**Pages for monitoring and work**

- **Corrected: every page that shows a state says when scoring has stopped**, with the time of the
  states. It was said only on the Overview, Units and Sensor health. A model that has had no score for
  10 minutes reads **Stopped** instead of Running, and its equipment no longer "Ready and scoring".
- **A judgement can be changed.** **Change judgement** in the details of an alert corrects a wrong one.
  A judgement that the outcome of a case gave stays with the case.
- **Corrected: the selection on Alerts.** A tile or a filter no longer leaves alerts selected that it
  hides, and a button in the details acts on the alert shown there. **Open alerts** clears the filters.
- **Corrected: charts.** The labels of the value axis have the decimals that their distance needs; they
  repeated ("11, 12, 12, 13") on a narrow range. A value that does not move is drawn in the middle.
- **Corrected: an equipment in the alert list shows the soonest limit and the case of all its
  alerts.** The row read "No forecast" while an alert under it had one.
- **Corrected: the equipment page gives the soonest limit of all its alerts** and names the alert it
  comes from. A newer alert without a forecast hid the time to limit and the last day to act.
- **Corrected: whole values on a tablet held upright.** Tables and figures no longer cut their last
  column or digit. The filters of Alerts stay on one line beside the details, and the codes of the
  search stand on one line.
- **The action plan shows the parts** of each action, for the planner.
- **One name for one thing.** Persons stand by their name, alerts as A-43, units by their name, tags by
  their code and sensor roles by the name in the role catalogue, in lists, histories and messages.
- **Corrected: smaller points.** The title of a new case can be emptied and typed anew. Records show their
  year. A history is in order of time. Open risk says when the alert was **Raised**. "Add tasks of ..." goes
  once the case has them. After a record is removed the keyboard stays at its list, and the requests
  under Reviews and approvals follow a closed case at once.

**Set-up, models and administration**

- **Corrected: nothing is overwritten unnoticed.** **Add a failure mode** and **New template** refuse a name
  that exists, also of a retired one; before, they replaced it. Tags, failure modes, maintenance records,
  users, calculated values and templates now say when somebody else changed them meanwhile, as cases do, and a
  tag or an equipment sends only what was changed.
- **New: earlier versions of a failure mode** open from its **Version history**; **Restore this version** saves
  one again as the newest.
- **Standard content compares.** A row opens with the present and the new symptoms and tasks, or the two
  templates, side by side in the words of the page, with what differs marked (`/standard-content` gives
  `standard` and `plant` instead of `changes`).
- **Maintenance planners plan outages**: they may plan, extend, end and cancel one, as operators may.
- **Corrected: training after maintenance.** When recorded work leaves nothing of a period, the builder says
  after which date to choose, and does not go on. Time left out for maintenance no longer counts as left
  out on the trend.
- **Corrected: limits of a model.** A warning above its alert, an empty or an impossible limit is named
  before it is sent, beside the sensor it belongs to.
- **Corrected: numbers** may have a decimal comma or a minus sign in every field. Some browsers emptied such a
  field, and the value was lost.
- **Corrected: leaving a form with changes** asks first also with the browser's back button, and on the
  priority matrix, the retention and the calculated value.
- **Corrected: a shorter retention** asks before it deletes, and says what goes.
- **Corrected: Reviews and approvals** shows since when a version waits and which request is your own.
- **Corrected: audit log.** Entries name the record and not only its number, a click lists its other changes,
  days are those of the plant, and the address keeps the filters.
- **Corrected: names and messages.** Pages and messages use the names of people, roles, units and sensor
  roles instead of their codes, and refusals stand beside the buttons and disappear with the next change.
- **Corrected: layout.** Date fields show the whole time in a 12-hour browser, table rows have one
  height, and after removing a record the keyboard stays at its place in the list.

**Operation and access**

- **Corrected: a time far outside the calendar is refused** (migration 0055). A planned outage, maintenance,
  a case or a history file with a time before 1970 or after the year 9999 was taken, and lists, or the
  scoring after it, could not be read any more. The migration corrects what is there and writes it to
  the audit log. Lists and trends take any period and show what there is in it.
- **The alert list reads only the page it shows**, also when it is sorted by risk, urgency, persistence or case. With
  100,000 ended alerts it took 6 to 9 s or ended in an error, and takes 0.1 to 0.6 s now. An action on 200
  alerts takes 0.2 s instead of 1.9 s.
- **Live data opens faster with thousands of tags** (0.2 to 0.35 s instead of 0.75 to 0.9 s with 5,000). **Accepted, 24 h**
  now means the samples accepted in the last 24 hours, whatever their own time; after the upgrade it starts
  from zero and is complete after a day.
- **Corrected: a case is announced only to those who may see its equipment.** Other signed-in users were told
  that one had changed, without what or where.
- **Who may see what.** Maintenance and planned outages answer the same for equipment of another area and
  for equipment that does not exist, and an ingest key no longer learns the import profiles of other sources.
- **The proxy does not pass on `/metrics`**; Prometheus reads it inside the stack, as the runbook says.
- **Backup files can be read by the backup service alone.** Use the new command in `deploy/README.md` for a copy
  off the host: it keeps these rights.
- **`./pmpctl upgrade` checks and loads its own copy of the package**, for which it needs room next to the
  installation. The password of IoTDB no longer shows in the list of processes.
- **PMP's account on a plant's IoTDB needs rights on its own database only**: the two commands for its
  administrator are in `deploy/.env.example`.
- **Every text has a maximum length**: names 200, descriptions and comments 2,000 characters. What is stored already stays.
- **Gateways.** Spaces around the name of a source no longer make another source of it, and a body that is nested
  too deeply is refused with 400 and stands in the list of refusals.
- **An entry of the audit log has the time at which it was written**, not the one at which a long change began.

### New and changed

- **Security of the installation** (migration 0054). Web and worker use a database account of their own,
  which owns nothing and can only add to the audit log; a service `migrate` runs the migrations at
  each start. An ingest key can be limited to sources (**Administration**, **API keys**); existing keys stay
  valid for **all sources** until an administrator limits them. Containers run without extra rights, with
  limits and on separate networks, and get only the settings `compose.yaml` names. Release packages
  are signed, and `./pmpctl upgrade` refuses one that is not. IoTDB is now 1.3.7, Caddy 2.11.9 and
  PostgreSQL 16.16; **the IoTDB volume cannot go back to an older version**, so a rollback keeps the newer
  one. `./pmpctl upgrade` needs no new setting. `PMP_SECRET_KEY` is no longer used. A password variable in
  `history.toml` must have one of the names in `.env.example`; the upgrade says so before it changes
  anything. `pmp demo replay` reads the key from `PMP_REPLAY_KEY` instead of `--key`.
- **Faster scoring, and every model in time.** The sensors of up to 500 tags are read and judged
  together and their models are written in one transaction, instead of a question for each model and
  sensor. With 100 models of 50 sensors (4 vCPU) a cycle takes 1.0 to 1.4 s instead of 6.0 s, and
  1.6 s instead of 10.9 s when all models raise alerts at once. A new sample reaches the
  browser after at most 64.6 s for every model (63.4 s for class A), within the target of one cycle
  plus 5 s; it was 74.3 s. The first cycle after a start takes about 3 s, because it loads the models. Tags that are new, or whose gateway has stopped, are no longer asked for
  one by one. A model that fails still stops no other. There is nothing to set.
  Equipment types, roles, equipment packs and the operational alerts ask the databases less as well.
- **The worker has a health check.** `docker compose ps` shows the worker as unhealthy when no round
  of scoring worked for three minutes, and `make up` and `pmpctl` wait for the first one.
- **More is checked before a release.** The pipeline upgrades the data of an earlier release, and
  drives the delivered stack from a sample over the limit to the acknowledged alert in a browser
  (`make test-live` does the same on a test installation of yours). Dependencies and the image are
  also scanned every week. [Traceability](traceability.md) names the proving test of each
  requirement and physics rule.
- **Corrected: the first values of a new installation.** IoTDB refuses values for a moment after its
  database is created (error 305). `pmp migrate` now waits until it takes them.
- **New: calculated values** (migration 0053). **Tags and mapping**, **Add a calculated value** makes
  a tag from other tags with a fixed library of formulas: head, hydraulic power and efficiency of a
  pump, exponent, head and efficiency of a compressor, duty and UA of an exchanger or boiler, flow
  coefficient of a control valve, and the deviation from a design curve. The last 7 days are shown
  before it is saved; the past is then calculated by a job, and the worker adds the newest values
  before each scoring (`/calculated-values`). Models, alerts and forecasts use it as any other tag.
  The standard pump and compressor templates take the calculated efficiency as an optional sensor,
  and impeller wear and gas path fouling count a low one as a sign.
  The source name `PMP-calculated` is reserved and takes no samples from outside.
- **New: machines of the same type side by side.** The **Compare** tab of the equipment page shows
  Health and one measurement of up to four machines over the same period
  (`GET /assets/{id}/comparison`).
- **New: more failure modes, and vibration bands.** The standard content gains, for pumps and
  compressors: imbalance of a pump, seal leak, blocked strainer, journal bearing wear, a leaking
  recycle valve, and the winding and bearings of the motor; for the others: piston rings, rod and
  plunger packing, boiler tube leak and water-side deposits. Roles for the 1x
  and 2x amplitude, the bearing band, axial vibration, shaft position, seal pot, strainer, motor and
  recycle valve are optional in the templates. A symptom can now say what it means when it is not
  measured (`need`: `usual`, `key`, `extra`), so equipment without the bands is judged as before. An
  upgrade offers all of this under **Standard content** and changes nothing by itself. The 1x phase
  (new unit `deg`) is for trends only. `pmp testdata machines --monitored` simulates a machine for
  each fault; the README has what the back-test found, on simulated data.
- **New: vibration zones and start-up monitoring** (migration 0052). A tag that measures vibration
  or shaft displacement takes the limits between the zones A to D (Tags and mapping, the columns
  `zone_ab`, `zone_bc` and `zone_cd` of the workbook, or the API); no values are supplied. Zone C
  raises a warning and zone D an alert, whatever the model says, also while a model cannot score
  and for a tag that is not in it. Without an alarm limit, a forecast goes to zone D
  (`threshold_kind: zone`). After a start the state says until when the machine settles. In that
  time a sensor past its DCS alarm limit raises an alert. A version that learnt from at least 5
  starts also warns when a sensor leaves its usual start-up range, and shows each start beside it
  on the **Start-up** tab (`GET /models/{id}/starts`, `/starts/curve`). Versions trained before
  this release get that range when they are trained again.
- **New: planned outages** (migration 0051). Operators, analysts and model engineers plan the outage
  of an area, a unit or an equipment ahead (**⋯**, **Plan an outage**; at most 90 days), and extend,
  end or cancel it under **Units**. While it lasts everything below the place reads "Not running",
  raises no alert, sends no alert e-mail and gives no date to act by; an alert that was active is
  held and evaluated again afterwards, once the settling time has passed, and one that ends with the
  outage is judged "Stop, start or maintenance" by the system. Training leaves the time out
  (`outage_periods`). API: `GET /outages`, `POST /assets/{id}/outages`, `PATCH` and `DELETE
  /outages/{id}`, `POST /outages/{id}/end`; alerts carry `held_until`. New permission: `plan_outage`.
- **New: alert quality.** Performance lists the sources that raise the most alerts, those that come
  and go (back 3 times or more within 24 hours) and those active for more than 7 days, each with the
  way to its alert limits (`GET /reports/alert-quality`; ISA-18.2 monitoring).
- **New: criticality with a reason, task details and similar past cases** (migration 0050).
  Equipment can record the consequence of a failure for safety, environment, production and repair
  cost, and whether a spare is installed. PMP proposes the class from the answers; another class
  needs a reason. The class shows its reason on hover and focus. The registry workbook takes the
  optional columns `safety`, `environment`, `production`, `repair_cost`, `spare` and
  `criticality_reason`. Classes given before stay as they are.
  A recommended task and a case's action say who does it, whether the equipment must be running or
  stopped, the parts and the hours; the action plan filters on the first two and adds up the hours.
  The tasks PMP ships with carry these details, offered under **Standard content** as an update.
  A failure mode's `tasks` are now objects in the API and in the library and pack files (file
  format 2); tasks written as plain texts are still read, but an earlier release does not read the
  new files.
  A case, and equipment with an active alert, list closed cases of the same failure mode with what
  was learnt (`GET /cases/similar`).
- **New: value and open risk in one view.** Performance opens with the estimated value, the avoided
  events, the failures announced and the open risks. **Open risk** lists the equipment with an
  active alert by criticality and by how soon a limit may be reached, with the latest date to act
  and its case, and marks a limit ahead that has no case (`GET /reports/open-risk`; risk matrix,
  ISO 31010).
- **New: the latest date to act** (migration 0049). The action plan, the case and the equipment page
  give the day by which the work must start: the earliest end of the forecast, less the days for
  parts and crew. A case has its own number of days, or takes that of its failure mode (Failure
  modes, **Parts and crew**; `PUT /library/{id}/lead-time`). The plan lists the most pressing action
  first and marks a due date that lies after this day; a new case is offered a due date before it.
  A failure mode shows the time from the first deviation to the failure in closed cases (the P-F
  interval), and warns when the parts take longer. The plan no longer counts the forecast of an
  alert that has returned to normal.
- **New: maintenance of the equipment** (migration 0048). The equipment page records overhauls,
  repairs, replaced parts, realignments and sensor changes (**Maintenance** tab,
  `/assets/{id}/maintenance`), and every trend marks them. Training leaves out the time from the
  fault to the end of the work, and everything before work that changed what is normal; the version
  keeps what was left out (`maintenance_periods`). Such work asks for a retrain of the model in
  service. Closing a case as a true finding records the repair, and the migration does so for the
  cases already closed. New permission: `record_maintenance`.
- **Fixed:** with several training periods, samples between them no longer enter a sensor's
  reference range and scatter.
- **New: trip limits** (migration 0047). A tag takes the limits at which the plant stops the
  equipment beside its DCS alarm limits (Tags and mapping, or the columns `trip_lo` and `trip_hi`
  of the workbook). Once the value is past the alarm limit, an alert's forecast gives the time to
  the trip limit ("38-60 h to trip 110 °C") instead of "already passed"; **Time to limit** offers
  both (`threshold_kind: trip`).
- **Fixed:** the limit an engineer chose for an alert's forecast was kept for one repeat only, then
  replaced by the usual one.
- **New: failure modes a model can detect.** The first step of the model builder and the page of a
  model version list the failure modes of the equipment type: those the chosen sensors can confirm,
  those that are possible only, and those they cannot detect, with the symptoms that are not
  measured, a tag of the equipment that would measure one, and the modes that look alike
  (`GET /library/coverage?asset=&tag_id=`; ISO 13379-1).
- **Fixed: alert states.** An unacknowledged alert that returns at warning level stays an alert; it
  used to move to the watch list and close with nobody having seen it. An acknowledgement at the
  moment the scoring cycle clears the same alert no longer leaves it open for good, silencing the
  next fault; an alert already in that state is raised again. Opening a case is all or nothing
  (`POST /cases` now takes the priority, the assignee, the due date and the failure mode whose
  tasks to add).
- **One rule for the likely cause.** A failure mode is named only when one of its symptoms is past
  3 sigma in the expected direction. Otherwise every page says "No clear match" with the sensor
  that deviates most. A cause with too few measured symptoms is named as possible, not confirmed,
  instead of being left out in favour of a weaker one. The equipment page, the overview, the case
  and `pmp diagnose` name the same cause (`GET /models/{id}/diagnostics`: `cause`, `largest`,
  `supported`); diagnostic accuracy is measured against it.
- **Time to limit names its limit** ("4-9 d to alarm 95 °C"). Once an alert is past the model's own
  limit, the forecast moves on to the plant's alarm limit instead of reading "Immediate, limit
  passed" for good, and somebody's trial forecast is no longer shown as the equipment's.
- **Alert list:** the most urgent alert stands for its equipment, a closed group is selected as a
  whole, and each action applies to the selected alerts that take it. A link to an alert opens the
  equipment on that alert. A case is due by priority, or before the forecast limit if earlier.
- **Spike rule** (migration 0042). A sample is compared with the last accepted value and the
  median of the five before it, so a burst of bad readings is set aside as a whole and the good
  reading after it is kept; a new level is accepted after three samples. The limit is never below
  six times the sensor's own noise, learnt in training, so a steady, noisy sensor no longer loses
  10 to 40 % of its samples. `spike_pct` is at most 1000. Versions in service use their residual
  noise until they are trained again.
- **Data intake in faults.** One message that cannot be stored no longer stops the Kafka reader, and
  an MQTT batch waits for the database instead of being left behind. Of several workers one
  subscribes to MQTT, and the connection state is confirmed every 15 s. Samples of unregistered
  tags are counted under Unregistered tags and no longer written to the reject log, which is now
  kept for 30 days (retention, Reject log). A time at the end of the calendar refuses one sample
  and not the batch.
- **A source whose samples are all refused**, such as one with a wrong clock, is shown, raises a
  critical operational alert and is e-mailed like a source that stopped. New operational alerts:
  the time-series store cannot be read, a gateway clock and a server clock that is wrong. New
  metrics: `pmp_time_series_store_up`, `pmp_ingest_source_refused`.
- **Fixed:** a server clock that was ahead for a minute stopped scoring until real time caught up. An
  alert raised just before the notifier was interrupted was never e-mailed; it is sent late now,
  unless the alert has closed. A store that is away no longer holds up every e-mail or hides the
  operational alerts.
- **A page says when its data cannot be read.** It used to show "0 alerts" or an empty list, as if all
  were well. Now it states the reason with **Try again**, and a figure that is not known is "…" or
  "—". When the connection is lost, the page keeps its figures and says from when they are. The live
  stream sends a `ping` every 15 s; without one the browser connects again, and meanwhile reads the
  figures every 30 s. A page that fails to open leaves the menu usable, and a tab left open during
  an upgrade reloads by itself.
- **Nothing typed is lost.** When the session ends during a change, the page asks for the password and
  stays as it is. A case entry is cleared only once it is saved, and adding a comment no longer
  discards an unsaved due date or work order. Leaving a case, the Add equipment steps or a filled
  dialog asks first.
- **Fixed: numbers.** An amount or a limit typed with a comma, a minus sign or separators is read as
  meant, or refused if it could mean two values ("42,000"); closing a case shows the value it will
  store. "-500" used to become 500.
- **Fixed: history upload.** A file without a quality column was read with its first column as the
  quality. "None: all samples are good" is now a choice, also in an import profile, and a column
  that the names do not explain must be chosen (`has_quality` in `POST /ingest/backfill`).
- **Fixed: chart day marks** stand at the plant's midnight, not at midnight UTC.
- **Faster with many models** (migration 0043). Measured with 500 models and 5,000 tags on 4 vCPU:
  the fleet figures take 0.07 s instead of 0.92 s, the list of models 0.06 s instead of 0.50 s, a
  page of sensor health 0.06 s instead of 1.2 s, a report by unit 0.23 s instead of 1.7 s, and a
  scoring cycle 12.0 s instead of 14.2 s. The latest band, Deviation Index and health are kept with
  the model's state, and how much history each tag has is counted once an hour and after an import.
  The API keeps its connection to IoTDB open.
- **Critical equipment is scored first** in each cycle, a few models at a time, so its result does not
  wait for the sensors of the whole plant. `make perf-latency` now measures 100 models of 50 sensors
  (the figures are above); it used to measure one model of four sensors.
- **Security and access** (migration 0044), after a review against OWASP ASVS and IEC 62443:
  - Users limited to part of the plant can have e-mail notifications, which were refused to them.
    Everything outside their part answers as if it did not exist, also in lists, jobs, template
    drafts and messages; a test repeats every call of the API as such a user.
  - **Alert limits of a model in service need the second engineer**, as the version did: **Change
    limits** on its page sends a request, and the approval puts them in force at once. A request
    can be withdrawn or declined (`DELETE /versions/{id}/approval-request`).
  - Uploads are refused before they are read when the sender may not send them, when they are too
    large, or when they would leave less than 1 GB of disk space free. A registry file that
    cannot be read says why (CSV not saved as UTF-8, for example) instead of "Internal error".
  - Sign-in: guesses are counted one by one, lock the account for the address they come from (and
    everywhere after 20), and are limited to 10 failures a minute per address. Five wrong entries
    of the current password end the session. Common passwords, sequences and repetitions are
    refused; existing passwords stay valid.
  - An ingest key can add history but not replace it, and its imports are in the audit log.
  - The mail relay's certificate is checked (`PMP_SMTP_CA_FILE` for a corporate authority). The
    interactive API page is off unless `PMP_API_DOCS=true`; the description at
    `/api/v1/openapi.json` needs a sign-in.
  - **Before upgrading:** if the relay's certificate comes from a corporate authority, set
    `PMP_SMTP_CA_FILE`, or e-mails stop. A script that replaces history with an API key needs a
    user's token instead.
- **Alerts are judged** (migration 0046). Alerts that end without a case wait under Alerts, To judge,
  for an engineer to say what they were: a real problem, a false alert, a sensor issue, a known
  condition, or a stop, start or maintenance. An ended alert can also be judged when it is
  acknowledged, and the outcome of a case judges its alerts (`POST /alerts/judge`, `judgement` on
  `POST /alerts/{id}/ack`, `GET /alerts?to_judge=true`).
  - The false-alert rate used to miss every false alert without a case. It now counts the alerts
    judged false, by the time they were raised, and says how many of the alerts were judged.
- **Closing a case records what was learnt:** a failure mode the library does not have (the model
  engineers are asked to add it), a replaced part or realignment (asks for a retrain), the basis of
  the value, and whether a failure was avoided. An avoided event is no longer assumed from the
  outcome: someone must confirm it, and cases closed before this release are not counted.
  - **Deviation before and after the work** on the case page (`GET /cases/{id}/effect`). Closing
    within 24 running hours of the work, or with an alert still active, shows a warning.
  - **Report a failure** on the Cases page, for one that no alert announced
    (`POST /cases/failures`).
  - A DCS alarm or failure that came before the alert can be entered; its lead time is "late".
- **Performance** shows failures announced, alerted late and missed, warnings as well as alerts, and
  the value of the findings in the plant's currency (Administration, Plant settings).
- **Equipment without a criticality** reads "Not classified" and is listed on the setup checklist.
- **A stopped machine is "Not running"** (migration 0045), no longer "Unknown": it is not ranked
  among the equipment that needs attention and does not change the band of its unit. The page says
  since when. Unknown now always means that the model cannot judge.
- **Health counts the sensors too.** An alert on one sensor used to leave Health near 90 when the
  other sensors were well. Health is now lowered by the sensor whose alert is active, and 50 always
  means "at an alert limit". A re-scored cycle takes its band from the Deviation Index alone: a
  single reading of one sensor no longer sets it.
- **Causes that the readings cannot tell apart are both named** ("Bearing wear or misalignment";
  `GET /models/{id}/diagnostics`: `equally_likely`).
- **Standard content revised** after a review by the rules of ISO 14224 and ISO 13379-1. Take over
  the changes under Equipment library, Standard content:
  - The pump and compressor templates have no duty sensor. Worn impellers and fouling lower the
    flow, and a flow outside its trained range stopped the scoring. The model builder now warns of
    a duty sensor that is a symptom of a failure mode.
  - The control valve template has the process value and the set point, without which a plugged or
    eroded trim cannot be seen. Their roles, `process_value` and `set_point`, take a tag in any
    unit.
  - 27 failure modes: bearing wear at the non-drive end and a valve that stays too far open are
    new; the ISO codes of seven modes, and several symptoms and tasks, are corrected.
  - Measured with `pmp library backtest`. On the simulated machines with known faults, the right
    mode comes first in 82 % of the cycles and among the first two in 99 %; an imbalanced
    compressor rotor is mostly named misalignment first (12 %, but always among the first two).
    On ten new valves with blind faults and the standard template (`pca`), it comes first in 72 %
    and among the first two in 86 %. The weak point is an actuator air leak, which is often named
    stiction (first in 0 to 37 %). These figures replace those given with the earlier library.
- **Long lists are read in parts.** Cases are filtered and counted on the server, so an old open case
  is no longer left out once there are more than 200 (`GET /cases` answers a page with `items`,
  `next_cursor` and `total`; new: `GET /cases/totals`). Closed alerts come 200 at a time under **Show
  more** instead of stopping at 10,000 without saying so; sensors and tags show 200 rows at a time.
  The unit page reads all its trends in one request (`GET /models/scores?under=`), and the list of
  forecasts can leave the plotted values out (`series=false`).
- **A page in a hidden tab reads nothing** until it is opened again, and a burst of events causes one
  reading instead of many.
- **Database connections:** each process uses at most 15, and a request that gets none within
  15 s is answered 503 with a time to try again. The stack allows PostgreSQL 200 connections; with a
  PostgreSQL of your own allow 15 for each web process and the worker.
- **Less text.** Help texts, dialogs, empty states and table notes are about half as long, and what a
  page says twice is said once. The equipment page names the model and when it last scored; why a
  model is not scoring is shown only when it is not. Lists leave the equipment code out of the name
  beside it. The terms on Performance are explained under **?**.
- **One navigation on each page.** The breadcrumb trail is gone: a page opened from another one has
  one back arrow beside its title, and the line under the title says where the equipment or unit
  is. On the equipment page the tabs are the only way to the evidence and the forecast, the period
  stands beside them, and a request for a model review is under **⋯**. Buttons that cannot be used
  are left out. The unit page no longer shows zero alerts while they are being read.
- **Records are kept clean.** Finished jobs, the backup log, ended sessions and the files of removed
  imports go after 90 days (Administration, Retention: Finished jobs, backup log and ended
  sessions). Shortening the raw history by command obeys the same limits as the page. Changed quiet
  hours are in the audit log.
- **E-mails.** Each is sent in its own transaction, so none goes out twice when the next one fails. An
  e-mail about an alert that is still open is tried until the relay answers, and e-mails that could
  not be sent raise an operational alert (`mail_failed`). The time in an e-mail is the plant's. The
  same subscription cannot be added twice.
- **Re-scoring keeps what it cannot compute again:** cycles whose samples are past their retention
  period keep their scores, and the page says how many.
- **The equipment page says what to do next in more cases:** a model that is being prepared, a
  returned alert that waits for acknowledgement, equipment without a model, and a review that was
  already requested. What your role cannot do is worded as a request to the role that can.
- **Search** in the top bar also finds tags, cases (C-0006) and alerts (A-49), and ignores dashes,
  spaces and accents.
- **Cases and actions.** A done action can be reopened (`POST /cases/{id}/actions/{action}/reopen`).
  When someone else changed the case meanwhile, the page says what changed and keeps your entry.
- **Model builder.** The proposed periods lie inside the stored history. "The equipment was healthy"
  is asked again when the periods change. A new version starts from the limits proposed for it, not
  from those of the version in service, and each limit says whether it is as proposed.
- **Administration.** A user's name and e-mail can be edited; a new user starts as Viewer; deactivating
  asks first. Two active API keys cannot have the same name, and the revoke question shows which key
  it is. After a rotation the old key works until it is revoked, as the page now says.
- **Tags.** The DCS alarm limits can be given when a tag is registered. A tag registered by mistake can
  be removed while it has no stored history and no model uses it (`DELETE /tags/{id}`).
- **Filters stay in the link** on Performance, and the menu's figures follow the plant scope
  (`GET /fleet/kpis?asset=`).
- **Smaller corrections:** times entered on the day the clocks change; decimal commas in limits and
  templates; empty and unreadable history files are named as such; the second press of a double-click
  no longer sends a form twice; a link to a unit under the equipment address, or to a record that
  does not exist, leads to the right page; a dialog starts in its first field and returns to the
  button that opened it; the browser tab carries the name of the record; a table wider than its
  place fades at the edge; a chart without samples says "No data".
- **Control loop** on the equipment page (migration 0041): what the plant's control loop
  performance application concludes about the loop, and the NE 107 condition of its instruments
  with their history, beside PMP's own model. PMP reads both from Kafka
  ([gateway-icd.md](gateway-icd.md) §6, `PMP_KAFKA_SERVERS`), or from files (`pmp loops load`). A model
  engineer links loops and instruments to equipment. They are kept for 24 months (retention,
  Loop results and instrument conditions). `pmp testdata valves` makes them for the simulated valves.
- **Standard content** (migration 0040): 27 failure modes and 3 model templates (centrifugal pump,
  centrifugal compressor, control valve) ship with the release. A new installation starts with
  them. An upgrade never changes what a plant has: a model engineer takes over or declines what is
  new on Equipment library, Standard content (`GET` and `POST /standard-content`,
  `pmp content`). They were tested on simulated equipment only: have a reliability engineer review
  them.
- **Fixed: control valve models were not scored live.** A controller stays in automatic for weeks,
  so its mode is constant; the flatline rule took that for a stuck sensor and the model reported
  "Not in operating mode". The rule no longer applies to a tag that only an operating-mode filter
  reads. Re-score valve models that were in service (`pmp score rescore`).
- **Installation name:** `PMP_ENVIRONMENT`, such as Pre-production, is shown beside the product
  name. It replaces the fixed text "PoC"; leave it out in production.
- **Alert list:** every column fits a laptop screen. The severity column is gone, because alerts and
  warnings have separate tabs. A forecast says when its limit is already passed.
- **Fixed:** a model template whose operating filter used a role that is not one of its sensors was
  refused with an internal error.
- **Numbered releases and an installation for each customer**
  ([ADR-0002](decisions/0002-installation-per-customer.md)). `make bundle` packs a release;
  `pmpctl` in it makes the settings, installs, upgrades with checks and a backup first, and goes
  back ([deploy/README.md](../deploy/README.md)). A tag `v<version>` makes a draft release. The
  version is in the account menu, `pmp --version` and the metric `pmp_build_info`. New commands:
  `pmp upgrade-check` and `pmp restore --keep-series`. `deploy/compose.yaml` no longer builds the
  image: use `make up`.
- **The menu is arranged in six modules** (Monitor, Work, Performance, Models, Plant data,
  Administration), and each role sees the ones it works with. **Units** lists every unit, worst
  first. Pages on one subject are now tabs of one page: data-quality rules on Sensor health, the
  equipment register on Plant and equipment, the role catalogue in the Equipment library, and
  users, API keys, retention, plant settings and the audit log on Administration. Reports is
  named Performance, and Ingestion health is named Live data and also open to model engineers.
  Addresses of the earlier menu lead to the new pages.
- **The equipment page starts with the conclusion** (state, likely cause, time to limit, what
  to do) and handles several models on one equipment. The case page shows the evidence beside
  the actions, with the activity log below.
- **Action plan**: the open actions of all cases on one page, by date, with the owner and the time
  to limit; the owner and date of an action can now be changed (`GET /actions`,
  `PATCH /cases/{id}/actions/{action_id}`). Maintenance planners start there.
- **Reviews and approvals**: the versions that wait for a decision and the open review requests
  of models and sensors on one page. Model engineers start there.
- **History connections** on Historical data: test a connection, search the system's tags, and
  check and import a period. **Priority matrix** in Administration: the priority an alert gets
  from criticality and severity. Both were available only through the API and the command line.
- **Fixed:** a model version that never had enough data to be scored stopped its shadow operation,
  and in a new installation the hourly summaries, with an IoTDB error.
- **Performance over time**: the indicators by month, unit and equipment type, and the failure
  modes that came back on the same equipment (`GET /reports/breakdown`,
  `GET /reports/repeated-findings`).
- **Algorithm comparison** on the model version page: faults found, warning time and false alerts
  by algorithm. `pmp compare` now stores its result (migration 0039,
  `GET /models/{id}/comparisons`); `--no-save` only prints it.
- **Tablets**: Monitor and Work fit a tablet upright and across. Upright, the menu opens from a
  button at the top left; buttons and fields are larger on touch screens.
- **Open alerts are forecast by themselves**, when raised and every 6 hours, by the worker.
- **Roles Operator and Manager** (migration 0038). An operator acknowledges and shelves alerts,
  and adds observations to alerts and comments to cases. A manager reads, and starts on
  Performance. Each role now starts on the page of its own work.
- **Time series in Apache IoTDB in the production stack.** IoTDB 1.3.2 runs beside a
  plain PostgreSQL 16; TimescaleDB is no longer used, and `PMP_IOTDB_URL` is a required setting.
  Migration 0034 removes the old tables and stops if they still hold samples or scores, because
  history is not copied. See "From TimescaleDB to IoTDB" in
  [deploy/README.md](../deploy/README.md). On a development machine run `make db-reset`.
- **Backups include the time series in IoTDB**, by the day and only where they changed, and
  `pmp restore` loads them again. New command: `pmp restore-series`.
- **Scoring cycles missed during an outage are added afterwards**, for up to 7 days, without
  late alerts or e-mails (runbook, section 6). Re-scores run about five times faster.
- **Retention keeps the training data of models in service**, however old it is.
- **Simulated pumps and compressors** with developing equipment and instrument faults, as
  history or live, and a blind set for comparing models (`pmp testdata machines`).
- **Settling time after a start** (`params.settle_s`, step 3 of the model builder): cycles
  this soon after the equipment started are neither trained on nor scored, so a warm-up
  raises no false alerts. Existing models keep none until it is set.
- **A second engineer approves a model version before it is deployed**, together with the
  alert limits it is deployed with (migration 0035). The approver is not one of the people
  who built the version, and the audit log keeps the request and the approval. A plant with
  one model engineer sets `PMP_MODEL_APPROVAL=false`; `pmp model deploy` needs the approval
  too, or `--without-approval`, which the audit log records. Models in service stay in service.
- **Shadow operation**: a validated version that waits to be deployed is scored on live data
  once an hour, apart from the scores in service and without alerts or e-mails. Its page
  shows the alerts its limits would have raised, for the engineer who approves it.
- **Drift check**: once a day each model in service is compared with its validation. When it
  no longer fits the equipment, a request to retrain appears on Models with the reason
  (migration 0036).
- **Diagnosis ranks by what a failure mode explains** as well as by its score, so a mode that
  only shares a symptom no longer comes first late in a fault. The demo library has four more
  modes (impeller wear and misalignment on pumps; gas path fouling and rotor imbalance on
  compressors) and corrected symptoms; they are in the standard content.
  New command: `pmp library backtest`. On 15 simulated faults the right mode came first in
  about 80 % of the cycles (33 % before) and among the first two in 95 % (53 %).
- **New models of control valves use `pca`**, unless the definition names another algorithm;
  all other equipment keeps `aakr`. Existing model versions keep the algorithm they have.
- **Control valves**: the equipment library has roles for hourly loop results (control error,
  demand travel and reversals, oscillation regularity, stiction index) and supply pressure, and
  the demo failure-mode library has five valve faults and two loop problems that are not the
  valve's. New test data: `pmp testdata valves`. On ten valves with blind faults the right
  mode came first in 80 to 85 % of the cycles.
- **Time to limit starts from the change** (ISO 13381-1) instead of fitting one curve to the
  whole window, and weighs several growth curves. For known growth curves the 80 % range now
  holds the true time in about 85 % of cases (17 % before); on simulated machines in about
  65 % (under 5 % before). It is still a guide, not a guarantee. Stored forecasts are kept.
- **Warnings are on a watch list** beside the alerts, as ISA-18.2 reserves alarms for what
  needs a response. They send no e-mail, need no acknowledgement, close when the condition
  ends and are left out of the alert counts. Subscribers to "Alert raised" are told when a
  warning becomes an alert. Migration 0037 closes warnings that only waited for an
  acknowledgement.
- **Duty sensors** (`params.duty_sensors`, step 3 of the model builder): a cycle is not
  scored while the flow, speed or other duty chosen is outside the range seen in training, so
  an unusual load raises no false alerts. Existing models have none until they are chosen.
- Fixed: training judged frozen values and spikes against a range that included stopped
  periods, and so left out steady signals such as shaft speed and oil pressure. It now uses the
  running cycles, as live scoring does. Retrain a model to benefit.
- **Two more algorithms**, principal components (`pca`) and boosted virtual sensors
  (`boosted`), and `pmp compare`, which tries algorithms on the same models and fault history.
  AAKR stays the default except for control valves.
- Dependencies with published vulnerabilities upgraded: `filelock` 4.7.0,
  `react-router-dom` 7.18.8, and the build tools `vite` 8.3.8 and `typescript-eslint` 8.79.0.
- [ADR-0001](decisions/0001-storage-and-architecture.md) records the move of time series to
  Apache IoTDB.

## Unreleased: PHI-001 compliance

Database migrations 0026 to 0033 (run `make migrate`). See the PHI-001 table in
[traceability.md](traceability.md).

- Tags carry DCS alarm limits; sensor forecasts use them, trend the load-corrected value at
  the median (or P90) of the model's estimate over training, state the reference, and look
  30 days ahead.
- Cases: taking an alert into a case acknowledges it; a case closes only from Monitoring;
  each outcome opens the matching request (limits, retrain, or a sensor's data-quality
  rules); a true finding records the DCS alarm and failure times, which feed the library.
- Models: at least 3 sensors; deployment is blocked above one estimated false alert per
  model-week; the AAKR bandwidth minimises the mean relative deviation.
- Registry: alarm limits on screen, API and workbook; re-imports keep values a blank cell
  leaves out (`-` clears) and list each field change; tags in use by models cannot move and
  unit changes need confirmation and are refused once a tag has history (register a new tag
  for a signal in another unit); a single tag can be registered from Tags and mapping before
  its data arrives; Add equipment is all or nothing; duplicate types and
  roles are refused on screen.
- One plant-wide role catalogue: a role means one measurement in one quantity on every
  type. Units come from a units list grouped by quantity; equipment types carry their ISO
  14224 class and failure modes their ISO 14224 code, both from a reference list. Run
  `make migrate` (0027): roles move into the catalogue and the log lists anything to review.
- Names and codes: asset codes, type codes and tag names are unique regardless of case; a
  new role or type that looks like an existing one must be confirmed as different; tags
  name a registered gateway source (Ingestion health, or a `sources` sheet in the registry
  file). Migration 0028 registers the sources in use and stops if two entries differ only
  in capitals.
- The equipment library: equipment types and their sensor roles now ship with PMP and are
  the same at every site. Nobody adds, edits or deletes them in a running system; a new
  type or role comes with a PMP release. `make migrate` loads the library and stops,
  listing them, if the database holds types or roles the library does not. Equipment
  takes a library type; tags map to its roles. A site may retire a type (no new equipment
  takes it) or a role (no new tag maps to it). The registry import no longer takes
  `asset_types`, `roles` or `role_catalogue` sheets, and an equipment pack names a library
  type rather than creating one. This release's library is a starter set (the demo
  plant's six types), to be checked against ISO 14224:2016 Annex A. Gateway sources are
  edited on Ingestion health. Migration 0029 adds retiring a type.
- History is protected in the database too: deleting a type, an asset or a failure mode
  can no longer remove failure-mode history, templates, roles or cases with it; alert rules
  need a persistence of at least 2 cycles; a case's status, priority and outcome are
  checked. Run `make migrate` (0030); if existing rows break a rule, it lists them and
  stops without changing anything.
- Moving work between sites: the library's roles export as CSV for preparing tag files;
  the failure-mode library exports and imports as one file for every type (Failure modes screen, or
  `pmp library export` / `pmp library import --preview`). Library imports are now checked
  first and saved all or nothing, and report each mode as created, updated, unchanged or
  refused. Models and alerts keep their history in the database too (migration 0031).
- False alerts: one estimate everywhere. The validation report, the limits screen and the
  deploy check count the same rules on the same hold-out (before, the report counted the
  DI rule alone and could show 0 a week for limits the deploy check then refused). The
  limits screen shows each rule's false alerts as you set them, and **Suggest limits**
  raises only the noisy rules, just enough to meet PHI-001 §7.6, for you to apply or not.
  Versions trained from now on report the proposed DI and sensor rules together.
- Fixed: a registry file that registered a new gateway source failed when imported.
- Evidence at the moment it was seen (PHI-001 §13.1): a case's snapshot, and diagnosis,
  come from the last cycle that had usable data, and say when it was; when data has
  stopped they no longer come back empty. Diagnosis can also be run at an open alert's
  moment. A case says when most of its alert was outside the operating range the model
  was trained on (PHI-001 §15).
- Forecasts: only an alert's own forecast (its DI or most important sensor, or its sensor)
  sets the alert's urgency; exploring another sensor no longer changes it. A sensor alert
  opens the forecast on its sensor; a crossing under an hour away reads "under 1 h".
- Loading is not "no data": the setup overview, historical data and the model builder say
  they are checking stored data until it has arrived, instead of "No data stored" or
  "No history". When scoring has stopped (gateways silent, or the scoring service down),
  Overview and Sensor health say so with when the last cycle was; the Overview shows
  that time with its date.
- Fixed: the limits step showed the 15 / 25 % defaults, not the proposed limits, when the
  engineer left the page while the model trained. Limits already saved are never replaced
  by a proposal.
- Fixed: a history file with a frozen (flatlined) sensor stopped the worker, and with it
  scoring for the whole plant. The worker now survives any error around a job; a job
  whose result cannot be stored fails at once with the reason; failed jobs show as an
  operational alert; a check or import waiting to retry shows why on the upload page.
- History imports warn about historian compression per tag.
- Times leave the database in UTC whatever the database server's time zone is.
- Equipment packs carry the type's ISO 14224 class and each role's quantity, and a pack from
  another equipment-library release is refused; the import preview shows each changed
  field before and after and what the change reaches at this site.
- A case action's owner can mark it done without the case being assigned to them.
- A password set by an administrator (new user, reset) is temporary: the user chooses their
  own at the next sign-in before anything else. Everyone can change their password from the
  account menu.
- Sign-ins of known users, failed and refused ones included, and refused deployments are in
  the audit trail; the audit filter lists every kind of record the trail holds.
- A refusal says why: the role does not include the action, it covers another part of the
  plant, or the case is not assigned to the user.
- The administrator chooses the plant time zone on screen (System → Plant settings; PDS
  §3.3). Every screen shows times in it and reads typed times in it, whatever the zone of
  the viewer's computer; quiet hours and the daily digest follow it.
- Cases show each linked alert's state now (the snapshot keeps the state at creation), and
  status changes in the activity log read "from → to", with the reason.
- Reports export as CSV; a case cycle under an hour shows in minutes. CSV exports keep
  formula-like text as text.
- History imports keep what they refused: one reject-log entry per reason and the unknown
  tag names in the unmapped list, as for live data.
- A failure mode is checked whole: the ISO code's problem is listed with the others.
- Long table cells wrap, so pages fit a 1440-pixel screen; example values in empty fields
  read "For example …"; date fields name the time zone they are read in.
- Values the database cannot store (too long, out of range) and duplicates are answered
  with 400 or 409 and the reason, not a server error; user names, display names and
  e-mail addresses are checked first.
- Training applies the flatline and spike rules against the training range, as runtime does:
  steady signals such as pressures at constant load are no longer dropped as flatlined.
- Large history imports no longer slow down as the table grows: the check for rows that
  already exist looks each staged row up by its key.
- The demo history is 430 days and the demo models train on a full year before the
  hold-out, so every season is covered (PHI-001 §7.2).
- Independent PHI-001 check, fixed: out-of-envelope flag at runtime; outliers judged within
  each operating state, so a rare normal state such as turndown stays in training; a required confirmation that the training period was healthy;
  a Reports screen with the five case-history indicators; Euclidean AAKR distance; x_ref
  after calibration; forecasts re-run while viewed, 24 h / 3 d / 7 d windows; faulty-value
  rules always on; persistence of at least two cycles; default sensor |z| rules counted in
  the deploy estimate; refused REST batches logged; unencrypted brokers flagged.

## PMP 0.1.0 (November 2026)

The first release of the Predictive Maintenance Platform for Lean Automation FZE: PRD
Release 1 and Release 2. Image `pmp:0.1.0`, database migrations 0001 to 0021.

### What it does

- **Data in:** live samples from the OT gateway over REST (API key, batches up to 10,000
  samples, late data up to 7 days, OPC UA quality), history imports (CSV, Parquet), an
  asset and tag registry with asset types and roles, and NE 107 data-quality rules per
  sensor with manual exclusions. Ingestion health per source and tag, with stale-source and
  clock-skew warnings.
- **Models:** normal-behaviour models (AAKR by default, a median baseline) built in a
  six-step wizard with data cleansing, validation and proposed limits; versions with a
  lifecycle (deploy, pause, retire), asset-type templates to create many at once, and
  re-scoring of past periods.
- **Scoring:** every model every 60 s: Deviation Index, Health, band, per-sensor
  contributions, operating modes and coverage, with the runtime status always visible.
- **Alerts:** ISA-18.2 lifecycle with persistence, deadband, escalation, priority from
  criticality and severity, acknowledge and shelve.
- **Diagnosis and prognosis:** failure-mode library (ISO 14224 codes) with symptom
  matching, and time-to-limit forecasts with an urgency.
- **Work:** cases from alert to closed work with an evidence snapshot, actions,
  attachments and outcomes; a false alert asks for a model review.
- **People:** five roles scoped to the hierarchy, audit trail, e-mail notifications with
  throttling and an hourly summary.
- **Plant systems:** current health of every model in one call (`/results/health`).
- **Operations:** Docker images behind a Caddy reverse proxy with TLS, nightly backups with
  restore, Prometheus metrics, built-in operational alerts, SBOM and vulnerability scan
  per build, a documented upgrade sequence.

### Measured

On the reference load (100 models, 5,000 tags, 60 s cycle): scoring 13.2 s per cycle,
ingestion 37,600 samples/s, a new score in the browser within one cycle plus 4 s, a
30-day trend of 20 sensors in 1.4 s from the API. Measured on a development machine;
to be confirmed on the client's host. Details in [acceptance.md](acceptance.md).

### Known limitations

- **False alerts on the demo data:** 11.5 per model-week against a proposed 0.5, mostly
  from per-sensor rules; detection was 5 of 5 faults with a median 2.9 days' warning. To
  be tuned on the client's event history (AC-04).
- **Passwords are not checked against breach lists** (ASVS 2.1.7): the host has no
  internet access. Length and lockout rules apply.
- **MQTT ingestion is not built** in this release; REST is the transport. It was added
  afterwards (see [gateway-icd.md](gateway-icd.md) §3).
- **One scoring leader:** a second worker takes over if the first stops but does not share
  the scoring.
- **Missed cycles are not back-filled** automatically after an outage; re-score the period.
  They are since the release after this one.
- Accessibility: automated WCAG 2.1 AA checks pass; a screen-reader and zoom review is
  still to do ([accessibility.md](accessibility.md)).

### Not in this release

Release 3 items: webhooks and the daily digest, single sign-on (OIDC), scheduled
re-forecasts, case search, similar cases and fault trees, library proposals from closed
cases, the PCA algorithm, alert KPIs and reports, asset comparison, calculated tags and
publishing results over MQTT. Release 4 items are out of scope.

### Before going live

- Agree the gateway interface ([gateway-icd.md](gateway-icd.md), section 7).
- Install on the client's host by [deploy/README.md](../deploy/README.md) (AC-08).
- Import the registry, build the pilot models (AC-02) and run 7 days of live data (AC-01).
- Run the evaluation on the client's event history and agree the alert targets (AC-04).
