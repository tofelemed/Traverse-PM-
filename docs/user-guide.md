# Traverse PM user guide

A guide to Traverse PM, the predictive maintenance platform, for the people who use it
every day. Open it in a browser at the address your administrator gives you and sign in
with your user name and password. What you can do depends on your role (section 9).

## 1. The idea in one paragraph

Each monitored piece of equipment has a model that learnt its normal behaviour from
history. Every cycle the platform compares the live sensors with what the model expects.
The difference becomes the **Deviation Index (DI)**, about 3 to 8 % when the equipment behaves
normally, and a **Health** score from 100 down to 0; 50 means that the DI or a sensor is at
its alert limit. The **band** sums it up: **Healthy**, **Watch** (past a warning limit),
**Alert** (past an alert limit), **Unknown** (the model cannot judge, for example because data
is missing) or **Not running** (the machine is stopped, so there is nothing to judge). A band
always has a word and a shape as well as a colour. With the usual cycle of one minute a new
measurement shows in the figures after little more than a minute, without loading the page again.

## 2. Finding your way

The side bar has six modules, and shows the ones your role works with:

| Module | Question it answers | Screens |
| ------ | ------------------- | ------- |
| Monitor | What needs attention now? | Overview, Units, Equipment, Alerts, Sensor health |
| Work | What must be done, by whom and by when? | Cases, Action plan |
| Performance | Is the programme working? | Performance |
| Models | Can the models be trusted? | Models, Reviews and approvals, Failure modes |
| Plant data | Is the plant described and are data arriving? | Setup checklist, Plant and equipment, Equipment library, Tags and mapping, Historical data, Live data |
| Administration | Who may do what, and what is kept? | Administration: users, API keys, roles, notification log, priority matrix, retention, plant settings, audit log |

Operators see Monitor and Work; viewers, managers and maintenance planners also Performance;
reliability analysts also Models; model engineers also Plant data; administrators everything.
After sign-in an operator starts on Units (or on the unit itself, when the account covers one),
a maintenance planner on the Action plan, a manager on Performance, a model engineer on Reviews and approvals,
and everyone else on the Overview. The product name at the top left returns there. A page outside your menu
still opens from a link when your role may read it. Links and bookmarks from the earlier menu
open the new pages.

- The menu and the buttons show what your role allows (section 9). A page outside your role
  says so and names who can open it.
- On a tablet held upright the menu opens from the button at the top left, and a table leaves out
  the columns that the page of the row shows too.
- **Plant scope** (top bar) limits every screen to one site, area or unit.
- **Search** (top bar) finds equipment by code or name, tags, cases by number (C-0006) or title and
  alerts by number (A-49).
- Where the figures need explaining, the **?** at the top right of the page or panel does so.
- The **back arrow** beside a page's title returns to the page you came from, with its filters.
  Pages of the menu have none. The line under the title says where the equipment or unit is.
- **⋯** at the end of a table row opens the actions for that row. In a list with check boxes,
  the actions appear once you select a row.
- Links keep the screen's filters and time window, so a link you send shows the same thing.
- A figure shown as "—" could not be read; it does not mean zero. **Try again** reads it once more.
  When the connection to the server is lost, the page keeps its figures and says from when they
  are.
- **Scoring has stopped** at the top of a page means that no new score has come for 10 minutes: the
  states below are those of the time it names. Models then reads **Stopped** instead of Running.
- If your session ends while you save, enter your password in the window that opens and save
  again: what you typed is still there.
- If someone else changed the same record while you were editing it, the page says what changed and
  keeps your entry; save again to replace it. Leaving a form with changes asks first.
- Numbers take a decimal point or a decimal comma.

## 3. Finding problems

- **Overview** opens first: the fleet figures, **Equipment needing attention** (worst first,
  with the likely cause), the deviation trend of the selected row and **Latest alerts**.
- **Units** lists every unit, the one that needs attention first. A unit opens to show its
  health, open alerts and cases, the Deviation Index of each piece of equipment and the open
  alerts over time.
- **Equipment** lists every piece of equipment with its band, deviation, criticality, open
  alerts and coverage; filter by type and criticality. Point at a class, or move to it with the
  keyboard, to read why the equipment has it.
- A unit, area or site takes the worst band beneath it and the lowest Health beneath it,
  so an alert on one pump is never hidden by healthy neighbours. A stopped spare does not
  change the band of its unit.

### Planned outages

- Before a unit or an equipment is taken out, open its page and choose **⋯**, **Plan an outage**:
  the start, the planned end (at most 90 days later) and the reason. The start may lie up to 24 hours
  back. An outage of a unit covers everything in it.
- While it lasts, the equipment reads **Not running**. No new alert is raised and no alert e-mail is
  sent. Alerts that were active stay in the list, marked **Held**, without an urgency; open cases go
  on as usual.
- **Planned outages**, under **Units**, lists the current and the coming ones. Its **⋯** menu extends
  an outage, ends it when the equipment is back early, or cancels it before it starts.
- After the end, alerts are evaluated again once the equipment runs and the settling time of its
  model has passed. An alert that is gone by then needs no judgement. Models learn nothing from the
  time of an outage.

## 4. Checking equipment (the equipment page)

- **Conclusion** stands first: the state, the likely cause, the time to limit and what to do,
  with the open alert and its case. An open case that is for another alert is named as such. The
  tabs below hold the evidence. When the model cannot score, it says so and why, instead of naming
  a cause. "No clear match" means that no
  failure mode has a symptom that deviates clearly (3 sigma) in the expected direction; the
  sensor that deviates most is named instead. "Possibly" stands before a cause whose symptoms
  are mostly not measured, and "or" between causes that the readings support equally well. If several models score the
  equipment, the worst is shown; choose another at the top right of the panel. **Vibration zone**
  names the worst zone (A to D) of the readings now, for tags that have zone limits.
- **Settling until** stands in place of the band after a start: the model judges the machine again
  from then. Until then a sensor past its DCS alarm limit, or in vibration zone C or D, still
  raises an alert or a warning.
- The **period** (at the end of the row of tabs) can be set from 1 hour to 90 days, or to your own dates. The
  time zone is shown with it: the plant time zone, which the administrator chooses under
  **Administration → Plant settings**. Every time on screen is shown in it, and every time you type
  is read in it, whatever the time zone of your own computer.
- The **Deviation Index** and **Health** charts share one cursor and one zoom. Hover (or
  focus a chart and use the arrow keys) to read every value at a moment; drag across a
  chart, or use **+** and **−**, to zoom; the strip below shows where the zoom sits in the
  whole window. Markers above the plot show alerts, cases and model changes; **Events in this
  period** lists them in words. Every chart has **View data**.
- Shading on the charts:
  - **Grey bands**: periods that were not scored normally (stopped, paused, out of
    service) or where the machine ran outside the operating states seen in training.
  - **Hatching** on a sensor chart: periods that sensor was not used in scoring, with the
    reason.
  - **Magenta ticks** on the time axis: bad data (a data-quality failure).
- **Model version shown** picks which version's scores you see: all versions as they
  scored at the time, or one version only.
- **Largest contributors now** are the sensors that drive the deviation; the sensor table gives
  each sensor's value, prediction, deviation and data quality.
- **Diagnosis** ranks likely failure modes by how well the symptoms match, and by how much of
  the equipment's whole deviation those symptoms explain, and lists their
  recommended tasks. A mode with too little measured comes behind one that accounts for what is
  seen. The score is a ranking, not a probability.
- **Similar past cases** appear while an alert is active: closed cases in which its likely cause
  was confirmed, on this equipment first and then on others of its type, with what was learnt.
- Every open alert is **forecast by itself** when it is raised and every 6 hours after: a
  warning against the alert limit, an alert on its most important sensor that nears an alarm
  limit. When a warning grows into an alert, the forecast moves on to the alarm limit,
  and past the alarm limit to the trip limit, if the tag has one. If you
  run a forecast for the alert with other settings, the repeats keep yours. A forecast on
  another target, or to a value you enter, is a trial: it is shown on this tab only. While the
  equipment stands or settles after a start there is no forecast.
- The hours and the urgency **count from now**, on every page. A forecast older than 12 hours says
  of when it is.
- **Time to limit** forecasts when the DI, or a sensor, reaches its limit. It opens on the
  sensor that matters most: an alert's own sensor, else the one contributing most to the
  deviation. A sensor is trended **load-corrected** by default, at a reference load (the
  median of the model's estimate over training, or its P90 for a high-load view); the
  result states the reference used. The fit window is 24 hours, 3 days or 7 days, and the
  forecast on screen is re-run every scoring cycle. The forecast starts from the moment the
  change began, which it states, and weighs straight, accelerating and levelling-off growth
  by how well each explains the data. The range is where the crossing falls with 80 %
  probability if the change goes on in the same way; early in a fault it is wide. "At the
  earliest" means that the limit is more likely not reached within 30 days. The limit is the tag's DCS alarm or trip limit
  (high for a rising value, low for a falling one), vibration zone D, or a value you enter,
  within the range of the tag. A forecast to the trip limit is a trial while the alarm limit is still ahead. Forecasts look 30 days ahead; beyond
  that they read "not reached within 30 d". Run with an alert open, a forecast of
  the DI or of the sensor the tab opens on is stored with the alert and sets its urgency
  (Immediate, High, Medium, Low) from the earliest end of the range.
- **Start-up** compares a start with the earlier ones, sensor by sensor, over the time since the
  start. The shaded range holds the middle 90 % of the starts the model learnt from. A sensor
  outside the warning limits for 15 minutes raises a warning, unless the machine stood for less
  than an hour. The tab is there only when the model learnt from at least 5 complete starts; the
  page of the model version says how many there were.
- **Control loop** shows what the plant's other applications say about this equipment: the
  verdict on its control loop for the last 12 hours, whether the valve sticks, and the
  condition of its instruments (NE 107) with when each began and ended. It stands beside the
  model's conclusion and does not change it: an instrument with a failure may explain a
  deviation that is none of the machine. "Not assessed" means that the loop could not be judged,
  for example in manual, not that it is healthy. Each point of the evidence trend covers the
  12 hours before it and is not a probability of failure. A model engineer chooses the loops and
  instruments with **Link loops**.
- **Maintenance** lists the work done on the equipment, and **Record maintenance** adds to it.
  Enter since when the equipment was not normal, if a fault came first: models learn nothing from
  then to the end of the work. **The work changed what is normal** leaves out everything before it
  too and asks for a retrain. Closing a case as a true finding records its repair. The trends mark
  each piece of work.
- **Compare** shows this machine beside up to three others of its type, those of the same unit
  first: Health, and one measurement chosen by its role, over the period of the page. A line stops
  while the machine was not in the operating mode of its model. The address of the page keeps the
  choice, so it can be sent to a colleague. PMP draws no conclusion from the difference: two
  machines may differ because they carry a different load.
- **Request a model review**, under **⋯** at the top right, asks the model engineers to review
  the alert limits or retrain the model, with your reason (section 8).

**Sensor health** lists each sensor's data-quality status (NE 107: Good, Failure, Out of
specification, Maintenance required, Function check) and the rule behind it. Excluding a
sensor puts it in Function check, out of every model, until the end you set.

## 5. Alerts

- An alert is raised when the DI or a sensor stays past its limit long enough. Its
  **priority** (P1 highest to P4) comes from the equipment's criticality and the severity;
  an administrator sets it under Administration, **Priority matrix**.
- A **fixed limit** raises an alert beside the model: vibration zone D, or a DCS alarm limit during
  a start. Zone C and a start outside its usual range give a warning. One sensor has one alert; it
  takes the higher severity, and its details name every reason.
  The zones count as long as the machine runs, also at a load the model is not for, on a value that
  does not move and on one just above the instrument range. They rest when its running signal is near zero, in a
  planned outage, and while no model of the equipment is in service, as when its only model is paused.
- **Alerts** lists what needs a response. The **Watch list** beside it holds warnings: the
  deviation is past the warning limit but not the alert limit. A warning sends no e-mail,
  needs no acknowledgement and closes by itself. If it passes the alert limit it moves to
  Alerts, and subscribers are told then. The counts on the overview and in the menu are
  those of alerts.
- **Acknowledge** says you have seen it, with a comment.
- **Shelve** silences it for a set time with a reason, for example during known work; it
  comes back when the time ends. If the alert is an operating condition the model was not
  trained on, tick the box to ask the model engineers to retrain.
- The alerts of one equipment are grouped under the most urgent one. Selecting a closed group
  selects all of them; each action applies to the selected alerts that take it. A filter takes back
  the selection of what it hides.
- Filter by priority, state, rule, forecast urgency or whether it has a case. **View** sets the
  order and saves filters you use often.
- An alert returns to normal by itself when the condition clears; an unacknowledged one
  stays in the list until it is acknowledged, also when it comes back at warning level.
- **To judge** lists the alerts that ended without a case. Select those with the same cause and say
  what it was: a real problem, a false alert, a sensor issue, a known condition, or a stop, start
  or maintenance. The false-alert rate counts only alerts that someone judged. The outcome of a
  case judges its alerts, and when you acknowledge an alert that has already ended you can judge
  it at once. **Change judgement** in the details of the alert corrects it, unless a case gave it.

## 6. Cases: from alert to recorded outcome

1. **Create case** from an alert, the equipment page or a diagnosis. For a failure that no alert
   announced, use **Report a failure** on the Cases page. The case keeps a
   snapshot of the evidence (trend, contributors, diagnosis, forecast) as it was, and
   acknowledges its alerts.
   The case page shows this evidence beside the actions; the record of everything done is below.
2. Assign it, set the priority and due date, and add the likely failure mode. The date offered
   follows the priority (3, 7 or 14 days), or the latest date to act if that is earlier.
   **Days for parts and crew** says how long the work takes to prepare; **Act by** is the earliest
   the limit may be reached, less these days. Of several failure modes whose tasks you copy, the
   longest days count, unless you set them yourself. It turns red when the day has come, and amber when
   the due date lies after it.
   If someone else changed the case while you were editing it, the page says what changed and keeps
   your entry; save again to apply it.
3. Add **actions** (inspect, replace, adjust), or copy a failure mode's recommended tasks;
   record what was found and done; attach photos or reports; add the work order number.
   **Plan** on an action sets its owner and date, who does the work, whether the equipment must be
   running or stopped, the parts and the hours. Copied tasks bring these from the failure mode.
   An action's owner can mark it done even when the case is assigned to someone else.
   **Similar past cases** lists closed cases of the same failure mode, with the lesson of each. It
   follows the confirmed failure mode or, before there is one, the likely cause.
4. When the work is done the case is under **Monitoring**. **Deviation before and after the work**
   shows whether it helped; 24 running hours are enough to tell, and closing earlier, or while an
   alert is still active, shows a warning. Only now can the case **Close**, with the outcome. Each outcome asks the model engineers for something:
   - **True finding**: the confirmed failure mode, and when the DCS alarm and the
     functional failure came, if they did, also if they came before the alert. These give the
     early-warning lead time. If the library does not have the failure mode, describe it, and the
     model engineers are asked to add it. Say if a part was replaced or the machine realigned, which
     asks for a retrain, and whether the work avoided a failure.
   - **False alert**: review the model's alert limits and training coverage.
   - **Known condition**: add the condition to the training data or operating mode, and
     retrain.
   - **Sensor issue**: tune the sensor's data-quality rules (choose the sensor).

   The value of a finding is in the plant's currency, which the administrator chooses under
   **Administration → Plant settings**. It is shown as it will be stored; write 42000 or 42000.50,
   without a comma between the thousands.

Maintenance users see and work on the cases assigned to them.

**Action plan** lists the open actions of all cases, the most pressing first: by due date or, if
earlier, by the day to **Act by**. It shows the equipment, the owner and the parts of each. The figures at the top show those overdue,
due in 7 days, without a date and without an owner; choose one to see only those. An action
without a date of its own takes the date of its case. **Needs** lists only the work that needs the
equipment running, or stopped, for example to prepare a stop; **By** lists the work of operators,
maintenance or engineering. **Hours** at the top adds up the actions listed and says how many have
no hours yet. **Plan** sets the owner, the date and these details;
**Mark done** finishes the action; **Undo**, or **Reopen** on the case page, takes that back.

**Performance** opens with the value of the findings, the avoided events, the failures announced
and the open risks. **Open risk** lists the equipment with an active alert by criticality and by how
soon a limit may be reached, or without a forecast; choose a figure to list only that equipment.
**Act by** and the case are those of the alert with the nearest limit. A limit ahead without a case
is marked, also when another alert of the equipment has one.

**Alert quality** shows which alerts help nobody, with the equipment of each. **Frequent** lists the
sources of more than one alert in the window; **Come and go** those that were back 3 times or more within
24 hours; **Standing** the alerts that have been active for more than 7 days now. **⋯** leads a model
engineer to the alert limits of that model. Warnings are not counted.

**Indicators** follow PHI-001, from the case history, for the plant scope and a window you choose: false alerts per model-week (aim: at most one) with how many alerts were
judged, warnings, early-warning lead time from the alert and from the first deviation, diagnostic
accuracy and case cycle time. A lead time "6 h late" means that the alert came after the DCS alarm or
the failure. **Export CSV** saves all
figures with their scope and window. Below, **Month by month** shows the last twelve calendar
months, **Where it works** gives the same figures by unit, equipment type or month, and
**Repeated findings** lists equipment on which the same failure mode was confirmed more than
once, a candidate for a root cause analysis.

## 7. E-mail notifications

**My notifications** (user menu, or the bell in the top bar): choose which events e-mail you (alert raised,
escalated to an alert, case assigned to you, case overdue), the minimum priority and a part of
the plant. At most one e-mail per alert every 30 minutes and 20 an hour are sent; the rest
come together in one summary. Shelved alerts are not e-mailed, nor are those of equipment in a
planned outage: an e-mail that was waiting when the outage began is sent after its end. While the mail server is away,
e-mails about open alerts wait and are sent when it is back.

## 8. Setting up and models

**Setup checklist** walks through the order, each step building on the one before:

1. **Plant tree** (Plant and equipment): enterprise, site, area, unit and equipment positions (ISA-95).
2. **Equipment**: add equipment with its type and criticality (A, B, C), or import the
   register. Say how serious a failure is for safety, environment, production and repair cost, and
   whether a spare is installed, and PMP proposes the class: **A** when safety or environment is
   high, or production is high without a spare; **B** when production is high with a spare or medium
   without one, repair cost is high, or safety or environment is medium; otherwise **C**. Another
   class needs a reason. The answers are optional. In the workbook they are the columns `safety`,
   `environment`, `production`, `repair_cost` (High, Medium, Low), `spare` (yes, no) and
   `criticality_reason`. Each piece of equipment takes a type from the **equipment library**: the
   types and their sensor roles PMP ships with, classified to ISO 14224 and the same at
   every site. **Equipment library** shows them, with the **Role catalogue** on its second tab; nobody
   adds, renames or deletes them, and a new one comes with a PMP release. Its third tab,
   **Standard content**, is for model engineers: the failure modes and model templates of the
   installed release beside your own. Open a row to compare the two; what differs is marked. Take
   over what is new, or keep your version; an upgrade changes neither by itself. A site can
   retire a type (no new equipment takes it) or a role (no new tag maps to it); what
   already uses it is kept. The roles export as CSV for preparing tag files. **Failure
   modes** exports and imports the whole library as one file; an import is checked first
   and saved only when no mode is refused. **Version history** opens the earlier versions of a
   mode; **Restore this version** saves one again as the newest. A new mode needs a name that its
   type does not have yet, also among the retired ones.
3. **Tags**: the plant tags, imported or registered one at a time (**Register a tag** on
   Tags and mapping), with their DCS alarm and trip limits. A tag that measures vibration
   or shaft displacement also takes **Vibration zone limits**: enter those of your licensed copy of
   the standard or of the machine's manual. **⋯** on a tag removes one registered by mistake,
   as long as it has no stored history and no model uses it. A tag that models in service use cannot
   move to other equipment; changing its unit needs confirming, and those models are asked
   to retrain. Once a tag has history its unit is fixed: a signal in another unit is
   registered as a new tag and mapped to the role.
4. **Tag mapping**: each tag mapped to an equipment role.
5. **Historical data**: upload history in four steps; it trains the models. Live data
   then keeps arriving over MQTT (see **Live data**). Files from another system
   (other column names, a semicolon separator, a decimal comma, local times, its own tag
   names or other units) are read with an **import profile** (below). Choose **None: all samples
   are good** when the file has no quality column.
6. **Models**: build one in the **Model builder** (Asset and sensors, Training period,
   Cleanse data, Train and validate, Alert limits, Deploy), or apply a template to many
   pieces of equipment of one type. A model needs at least 3 sensors. Below
   them, **Failure modes these sensors can detect** shows what the choice leaves out: a mode is
   **Possible only** when less than half the weight of its symptoms is measured, and an
   **Optional** sensor would only make it sharper. Drafts save as you go. Before training you
   confirm the equipment was healthy in the training periods:
   anything in training is learnt as normal. When recorded maintenance leaves nothing of a period,
   the page says after which date to choose. Training runs in the background and the
   validation report proposes limits. Every sensor gets an alert rule at |z| 3 and 5
   unless you change it; an alert is raised when 3 of the last 5 cycles are past its
   limit. **Alert limits** counts, as you set them, the false alerts each rule would raise
   on the validation period (normal operation), and deployment is refused above one a
   week; a validation period under a week makes that estimate uncertain. On real plant
   data the proposed limits often raise more than that: **Suggest limits** raises only the
   noisy rules, just far enough, and lists each change before you apply it. A sensor that
   needs a warning above |z| 5 is fitted poorly by the model; it is named so you can
   improve the model rather than rely on a rule that will rarely fire.
   Once validated, the version runs **in shadow**: it is scored on live data once an hour,
   beside the version in service, without alerts or e-mails, for up to 30 days. Its page
   shows how long it has run, the alerts its limits would have raised and those the version
   in service raised in the same time. At least 7 days are recommended before approval.
   A **second model engineer approves** a version before it is deployed. In step 6 choose
   **Request approval**; the version and its limits then show **Awaiting approval** on
   **Models** and on **Reviews and approvals**, which lists every version that waits for a
   decision and every open review request. The second engineer opens the version, reviews its training periods,
   validation report and limits, and chooses **Approve**. It cannot be someone who saved the
   version, confirmed its training periods or made the request. Deploying sets exactly the
   approved limits; if you change a limit first, request approval again. An administrator
   can switch the step off for a plant with one model engineer (`PMP_MODEL_APPROVAL=false`).
   The **limits of a version in service** change the same way: open the version, choose
   **Change limits** and then **Request approval**. The second engineer sees each limit that
   changes, and **Approve limits** puts them in force at once; **Decline** leaves them as
   they are.
   The **Algorithm comparison** tab of a version shows, for each algorithm tried on this model,
   the faults found, the warning time and the false alerts, as deployed and at equal false
   alerts, and the warning before each past fault of this equipment. An administrator runs a
   comparison on the server with `pmp compare` and a list of past faults.

**Calculated values.** **Tags and mapping**, **Add a calculated value** makes a tag from other tags,
such as the efficiency of a pump from its flow, pressures and power. Trends, models, alerts and
forecasts then use it as any other tag.

- Choose the equipment and what to calculate. PMP fills in the inputs by their role; a tag in a
  unit the formula cannot use is named. Enter the constants from the data sheet, and the limit
  above which the machine runs, in the unit of the running signal.
- **Calculate the last 7 days** shows the result and how often there was none, and why. It is
  needed before **Save**. An efficiency above 100 % means that a constant or a unit is wrong.
- After saving, the past is calculated in the background, the newest first and at most two years
  back; the list of tags shows the progress. New values follow at most once a minute.
- There is no value while the machine does not run, while an input is missing or no longer comes,
  or where the formula has no meaning (a pressure ratio close to 1). The quality is that of the
  worst input. Samples that arrive late are taken in within about ten minutes.
- What is normal for the inputs is learnt once the machine has run for a week within 30 days; what was
  calculated before is then calculated again. Until then a steady input is not taken for a frozen one.
- **⋯**, **Change the calculation** calculates all of it again and asks the models in service that
  use it to retrain. **Remove** deletes it, as long as no model and no other calculated value uses
  it.
- A head or efficiency **against the design curve** needs that head or efficiency as a calculated
  value first. The flow coefficient of a valve leaves out reducers and viscous liquids.

**Importing the registry again** updates records by code. A blank optional cell, or an
optional column left out, keeps what is stored; `-` clears it. The check lists every field
it would change. **History checks** warn when a tag's values look exported with historian
compression; export interpolated 1-minute values instead.

**Model templates** build the same model for every piece of equipment of a type. Make one
on **Equipment library** with **New template**: the roles the models use (required
or optional), the training and validation periods in days before the day it is applied,
the operating-mode filters written with roles in braces (`{motor_current} > 90`) and the
alert limits. Or open a model version that works well and choose **Save as template**: its
sensors become roles and its periods become relative; anything that cannot be carried over
is listed. **Apply template** on **Models** then makes and trains the models.

**Import profiles** (on **Historical data**) say how one data source writes its files: the
columns, separator, decimal mark, time format, the time zone of times written without an
offset, the file's names for tags (aliases) and the units it records them in. Values are
converted to the tag's registry unit (°F to °C, psi to bar and so on, or a custom scale and
offset). Pick the profile in the first step of **Upload history**. When a check finds tag
names that are not registered, **Add these names** opens the profile with them listed, to
map each one to its registry tag; the file is then checked again.

**History connections** (second tab of **Historical data**) read history straight from the
plant's historian, or from another system that keeps it: AVEVA PI, Apache IoTDB or an SQL
database. The system administrator sets each one up on the server (interface document, section
4.1). **Test** signs in; **Find a tag** searches the system; **Import** reads a period, of all
registered tags or those you choose. **Check first** reads it without storing anything. A site
without such a system uploads files instead.

**Equipment packs** carry an equipment type to another site: its roles, model templates,
failure modes and role-level data-quality rules. **Export pack** on **Equipment
library** saves it as a file; **Import a pack** checks the file, lists every change (new,
changed, unchanged or refused) and imports it only if nothing is refused. A changed item
shows each field before and after, and what it reaches here: a role's data-quality rule
reaches the tags mapped to that role on equipment of the type; a failure mode reaches
diagnosis on that equipment. A pack from a site on another equipment-library release (a
different ISO 14224 class, or a role measured in another quantity or unit) is refused.

On **Models**, a **Review requested** label marks a model with open review requests, and
**Fewer than 3 sensors** a model made before that minimum. The **Model version** page
shows the version's definition, validation, scores, history and its **Review requests**:
what to do (review the limits or retrain), who asked, why (a case outcome, an alert
shelved for an untrained condition, the daily drift check, or a request by hand) and the
reason. The **drift check** looks at the last 7 days of each model in service. It asks for
retraining when a fifth or more of the running time was at conditions the model was not
trained on, or when the typical Deviation Index has risen above its validation level without
an alert. Rule out a slowly developing fault first: a model trained on one learns it as
normal, which is why nothing is retrained automatically. Deploying a new
version closes every open request; a model engineer can also close one with a note of what
was done. Requests to tune a sensor's data-quality rules are on **Sensor health**, tab **Data-quality rules**, and
close when rules covering that sensor are saved. **Re-score** computes a past period again,
with the DI limits and vibration zones set now, without raising alerts or sending e-mail.

**Failure modes** holds the library of failure modes per equipment type, with their
symptoms and recommended tasks, and what closed cases have confirmed. A task can say who does it,
whether the equipment must be running or stopped, and its hours and parts. **Parts and crew**, under **⋯**, sets the
days a repair needs; the page compares them with the time from the first deviation to the failure
in closed cases, and a new case of this failure mode starts with them. **If not measured** says what
a missing sensor means for the mode: *Less certain*; *Not judged* when none of the symptoms marked
so is measured, because the others fit other modes as well; or *Left out*, where the mode is judged
as if it did not name the sensor.

**Vibration bands.** Imbalance and misalignment both raise the overall vibration. To tell them
apart, register the trended amplitudes of your vibration monitoring system as ordinary tags and map
them to the roles for 1x and 2x vibration, the bearing band and the axial vibration. Imbalance
raises 1x and leaves 2x; misalignment raises 2x; a worn rolling bearing raises its band well before
the overall value. Misalignment that is mostly at 1x still looks like imbalance, and looseness or a
worn coupling like misalignment: these need a spectrum. The 1x phase can be trended beside them,
but no model or failure mode takes it, because 359° is next to 1°. A trend over weeks averages its
values, so read a phase near 0° over a short period.

**Data-quality
rules** (a tab of **Sensor health**) sets the checks run on every sample before any analytics. The stale, out-of-range
and spike checks are always on; only their thresholds change. After a step to a new level the
spike check leaves out three samples before it accepts it. A genuinely constant sensor
can be kept in scoring despite the flatline rule, with a reason and an end date.

## 9. Roles

| Role | Can |
| ---- | --- |
| Viewer | See everything in their part of the plant |
| Operator | See everything in their part of the plant; acknowledge and shelve alerts, add observations to alerts and comments to cases, record maintenance, plan outages, and request model reviews |
| Manager | See everything in their part of the plant |
| Reliability analyst | Also add observations, acknowledge and shelve alerts, run forecasts, exclude sensors, record maintenance, plan outages, request model reviews, create and work on cases |
| Maintenance planner | See everything; record maintenance; plan outages; work on cases assigned to them |
| Model engineer | Everything an analyst can, and set up the plant, build, deploy, pause and retire models, set alert limits, data-quality rules and the failure-mode library, and close review requests |
| Administrator | Everything, including users and access, retention, ingestion, notifications and the audit log |

Access can be limited to part of the plant: everything outside it answers as if it did not
exist. Five failed sign-ins lock your account for 15 minutes at that computer, and twenty in
all lock it everywhere. A password has at least 12 characters, and common words, sequences and
repeated characters are refused: several unrelated words make a good one. Five wrong entries of
your current password, when you change it, end the session.

Administrators choose for each ingest key (**Administration**, **API keys**) the gateway sources it may
send for; data for another source is refused. **Change sources** in the key's menu alters the list and
the gateway keeps its key. **All sources** means no limit.

## 10. Help

Something looks wrong (equipment stuck on Unknown, an alert that should not be there, a
sensor reading nonsense): note the equipment, the time and what you expected, and tell
your model engineer or administrator, or use **Request a model review** on its page.
