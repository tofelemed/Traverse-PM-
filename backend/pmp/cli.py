"""Command line: `pmp web | worker | migrate | registry | ingest | dq | algorithms | model |
score | alert | health | user | audit | retention | demo | apikey`.

See ARC-001 §10.1 and §12.

One image runs both roles. `pmp registry import` and `pmp dq` stand in for the REST
endpoints (5.2) and screens (6.6) until they arrive. `pmp backup` is added in sub-phase 9.1.
"""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import os
import re
import signal
import sys
import threading
import urllib.error
from collections import Counter
from collections.abc import Sequence
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from types import FrameType

import uvicorn
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

import pmp
from pmp.alerting import (
    DEPLOY_CHECKS,
    AlertChanged,
    AlertError,
    AlertRuleError,
    AlertState,
    AlertView,
    RuleKind,
    Severity,
    acknowledge,
    alert_history,
    apply_approval,
    get_alert,
    get_priority_matrix,
    list_alert_rules,
    list_alerts,
    rule_states,
    rules_from_dict,
    set_alert_rules,
    set_priority,
    shelve,
    template_rules_setter,
    unshelve,
)
from pmp.api import create_app
from pmp.calculated import CALCULATE_JOB, make_past_handler
from pmp.comparison import as_record, compare, format_comparison, scored_period
from pmp.content import TO_DECIDE, list_standard, prepare_content
from pmp.core import (
    RETENTION_JOB,
    AccountError,
    Actor,
    ApiKeyError,
    ApiKeyScope,
    ApiKeyView,
    AuditFilter,
    BackupError,
    Database,
    JobRegistry,
    NewerDatabaseError,
    RetentionError,
    Role,
    RoleAssignment,
    Settings,
    TimeSeriesError,
    UserError,
    Worker,
    application_password,
    apply_retention,
    audit_change,
    audit_csv,
    configure_logging,
    create_user,
    get_retention,
    get_settings,
    get_user,
    issue_api_key,
    list_api_keys,
    list_users,
    open_database,
    pending_migrations,
    prepare_application_account,
    query_audit,
    reset_password,
    restore,
    restore_series,
    revoke_api_key,
    rotate_api_key,
    run_backup,
    run_migrations,
    seconds_until,
    set_active,
    set_key_sources,
    set_retention,
    set_roles,
    time_series_store,
)
from pmp.dataquality import (
    DEFAULTS,
    PARAM_NAMES,
    DataQualityError,
    RuleScope,
    effective_params,
    evaluate_sensors,
    get_rule_set,
    get_sensor_statuses,
    list_rule_versions,
    preview_rules,
    save_rule_set,
)
from pmp.demo import (
    DEFAULT_SEED,
    FLEET,
    VALVES,
    DataSetError,
    PlantSimulator,
    blind_fleet,
    blind_valves,
    demo_tags,
    draft_machine_models,
    draft_valve_models,
    export_history,
    fetch_rig,
    load_history,
    load_loop_results,
    load_loops,
    load_machines,
    load_rig,
    load_valves,
    monitored_fleet,
    publish_loops,
    publish_machines,
    register_machines,
    register_test_equipment,
    register_valves,
    replay,
    valve_messages,
    write_events,
)
from pmp.demo_story import back_score, latest_sample_time, setup_models
from pmp.diagnostics import Need, diagnose, export_library, import_library, list_modes
from pmp.evaluation import EvaluationError, evaluate, format_report, read_events
from pmp.ingestion import (
    BACKFILL_JOB,
    HISTORY_JOB,
    MAX_GRACE_S,
    SECRET_VARIABLES,
    BackfillError,
    BackfillOptions,
    BrokerConfig,
    HistoryError,
    HistoryRequest,
    IngestError,
    KafkaReader,
    Layout,
    OverlapMode,
    Subscriber,
    broker_config,
    find_connection,
    kafka_config,
    keep_rollup,
    load_connections,
    make_backfill_handler,
    make_history_handler,
    open_source,
    run_backfill,
    run_history_import,
    set_source_grace,
    withheld_secrets,
)
from pmp.library_backtest import backtest_library, format_backtest
from pmp.loops import MessageError
from pmp.loops import as_lines as read_messages
from pmp.loops import handle_message as handle_loop_message
from pmp.modelling import (
    TRAIN_JOB,
    Action,
    ActiveVersion,
    Candidate,
    DetectorError,
    MedianDetector,
    ModelCache,
    ModelError,
    ModelView,
    TrainingError,
    apply_template,
    available_detectors,
    change_status,
    definition_from_dict,
    find_model,
    get_model,
    list_active_versions,
    list_models,
    list_templates,
    make_training_failure_handler,
    make_training_handler,
    run_training,
    save_comparison,
    save_draft,
    save_template,
    start_training,
    template_from_dict,
)
from pmp.notifications import NotificationError, Notifier, SmtpSender, configure_tuning, send_test
from pmp.prognostics import (
    DEFAULT_WINDOW_DAYS,
    ForecastError,
    ForecastRequest,
    Target,
    ThresholdKind,
    UrgencyBands,
    describe,
    keep_alert_forecasts,
    run_forecast,
)
from pmp.registry import (
    ImportFailedError,
    ImportReport,
    RegistryError,
    TagView,
    equipment_library,
    find_asset,
    get_asset_by_id,
    get_tags,
    import_files,
    list_tags,
    outside_library,
    registered_sources,
    sync_library,
)
from pmp.retained import retention_plan
from pmp.scoring import (
    DRIFT_JOB,
    RECOVER_JOB,
    RESCORE_JOB,
    RETAINED_TABLES,
    SHADOW_JOB,
    WORST_FIRST,
    CycleResult,
    NodeHealth,
    RescoreError,
    RescoreRequest,
    Scheduler,
    deployed_references,
    get_runtime_statuses,
    health_tree,
    latest_due_cycle,
    make_drift_handler,
    make_rescore_handler,
    make_retention_handler,
    make_shadow_handler,
    refresh_scores,
    rescore_period,
    score_models,
)

logger = logging.getLogger(__name__)


def _date(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def _when(value: str) -> datetime:
    match = re.fullmatch(r"-(\d+)([mhd])", value.strip())
    if match:
        amount, unit = int(match.group(1)), match.group(2)
        delta = {
            "m": timedelta(minutes=amount),
            "h": timedelta(hours=amount),
            "d": timedelta(days=amount),
        }[unit]
        return datetime.now(UTC) - delta
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


_TIME_OPTIONS = ("--from", "--to", "--at")
_RELATIVE = re.compile(r"-\d+[mhd]")
REPLAY_KEY = "PMP_REPLAY_KEY"  # the environment variable with the key of `pmp demo replay`


_DURATION = re.compile(r"^(\d+)([mhd])$")


def _duration(value: str) -> timedelta:
    """A duration such as 30m, 8h or 2d."""
    match = _DURATION.match(value.strip())
    if not match:
        raise argparse.ArgumentTypeError(f"{value!r} is not a duration such as 30m, 8h or 2d")
    unit = {"m": "minutes", "h": "hours", "d": "days"}[match.group(2)]
    return timedelta(**{unit: int(match.group(1))})


def _attach_relative_times(argv: Sequence[str]) -> list[str]:
    """Turn `--from -2h` into `--from=-2h`: argparse reads a bare -2h as an option."""
    args = list(argv)
    joined: list[str] = []
    i = 0
    while i < len(args):
        if args[i] in _TIME_OPTIONS and i + 1 < len(args) and _RELATIVE.fullmatch(args[i + 1]):
            joined.append(f"{args[i]}={args[i + 1]}")
            i += 2
        else:
            joined.append(args[i])
            i += 1
    return joined


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pmp", description="Predictive Maintenance Platform")
    parser.add_argument(
        "--version",
        action="version",
        version=f"pmp {pmp.__version__}" + (f" ({pmp.REVISION[:12]})" if pmp.REVISION else ""),
    )
    commands = parser.add_subparsers(dest="command", required=True)

    web = commands.add_parser("web", help="run the web role (REST API, live events, front end)")
    web.add_argument("--host", help="bind address (default: PMP_WEB_HOST)")
    web.add_argument("--port", type=int, help="port (default: PMP_WEB_PORT)")
    web.add_argument(
        "--no-migrate", action="store_true", help="skip running database migrations on start"
    )

    commands.add_parser("worker", help="run the worker role (jobs; scheduler from phase 4)")
    commands.add_parser("migrate", help="upgrade the database to the latest migration")
    commands.add_parser(
        "upgrade-check",
        help="whether this release can take over the database; changes nothing",
    )
    backup = commands.add_parser(
        "backup",
        help="database, artefacts and time series; keeps 14 daily and 8 weekly copies",
    )
    backup.add_argument("--dir", type=Path, help="where to write (default: PMP_BACKUP_DIR)")
    backup.add_argument(
        "--at", help="keep running and back up every day at HH:MM UTC (the backup service)"
    )
    restore_cmd = commands.add_parser(
        "restore",
        help="load a backup into an empty database, with its artefacts and time series",
    )
    restore_cmd.add_argument("dump", type=Path, help="a pmp-<time>.dump file")
    restore_cmd.add_argument(
        "--artefacts", type=Path, help="its pmp-<time>-artefacts.tar.gz (default: alongside)"
    )
    restore_cmd.add_argument(
        "--keep-series",
        action="store_true",
        help="leave the time series as they are, to go back after an upgrade",
    )
    commands.add_parser(
        "restore-series",
        help="load only a backup's time series, after a restore that stopped part way",
    ).add_argument("list", type=Path, help="a pmp-<time>-series.json file")

    registry = commands.add_parser("registry", help="asset and tag registry")
    registry_commands = registry.add_subparsers(dest="registry_command", required=True)
    registry_import = registry_commands.add_parser(
        "import",
        help="import asset types, roles, assets and tags from an .xlsx workbook or .csv files",
    )
    registry_import.add_argument("files", nargs="+", type=Path, help=".xlsx or <sheet>.csv files")
    registry_import.add_argument(
        "--dry-run", action="store_true", help="validate only; change nothing"
    )

    ingest = commands.add_parser("ingest", help="data ingestion")
    ingest_commands = ingest.add_subparsers(dest="ingest_command", required=True)
    backfill = ingest_commands.add_parser(
        "backfill", help="import a history file (CSV or Parquet, long or wide) directly"
    )
    backfill.add_argument("file", type=Path)
    backfill.add_argument("--source", required=True, help="gateway source the tags belong to")
    backfill.add_argument("--layout", choices=[x.value for x in Layout], help="default: detect")
    backfill.add_argument(
        "--mode",
        choices=[m.value for m in OverlapMode],
        default=OverlapMode.SKIP.value,
        help="what to do with samples that already exist (default: skip)",
    )
    backfill.add_argument(
        "--naive-as-utc", action="store_true", help="read timestamps without an offset as UTC"
    )
    backfill.add_argument("--preview", action="store_true", help="validate only; store nothing")
    history = commands.add_parser(
        "history", help="read history from a historian or another connected system"
    )
    history_commands = history.add_subparsers(dest="history_command", required=True)
    history_commands.add_parser("list", help="the connections in PMP_HISTORY_FILE")
    check = history_commands.add_parser("check", help="sign in to a connection and report")
    check.add_argument("connection")
    find = history_commands.add_parser("tags", help="search the system's tags")
    find.add_argument("connection")
    find.add_argument("pattern", help="with * as the wildcard, in the system's own naming")
    find.add_argument("--limit", type=int, default=50)
    take = history_commands.add_parser("import", help="import a period of history")
    take.add_argument("connection")
    take.add_argument("--from", dest="start", type=_when, required=True, help="ISO 8601 or -90d")
    take.add_argument("--to", dest="end", type=_when, required=True, help="ISO 8601 or -1h")
    take.add_argument("--tag", action="append", default=[], help="default: every tag")
    take.add_argument(
        "--every", type=float, metavar="SECONDS", help="averages per interval (default: raw)"
    )
    take.add_argument(
        "--mode",
        choices=[m.value for m in OverlapMode],
        default=OverlapMode.SKIP.value,
        help="what to do with samples that already exist (default: skip)",
    )
    take.add_argument("--preview", action="store_true", help="read and validate; store nothing")

    grace = ingest_commands.add_parser(
        "grace", help="how long scoring waits for a source's late samples (ARC §5.1)"
    )
    grace.add_argument("source", help="gateway source")
    grace.add_argument("seconds", help=f"0 to {MAX_GRACE_S}, or 'default'")

    dq = commands.add_parser("dq", help="sensor data-quality rules and NE 107 status (UC-04)")
    dq_commands = dq.add_subparsers(dest="dq_command", required=True)
    for name, text in (
        ("show", "show the overrides and effective parameters for a scope"),
        ("set", "save overrides for a scope as a new version (previews first)"),
        ("preview", "show the effect of the rules (optionally changed) on recent data"),
    ):
        command = dq_commands.add_parser(name, help=text)
        where = command.add_mutually_exclusive_group()
        where.add_argument("--role", metavar="TYPE/ROLE", help="an asset-type role")
        where.add_argument("--tag", metavar="NAME", help="a tag's source name")
        command.add_argument("--source", help="the tag's source, if the name is not unique")
        if name != "show":
            command.add_argument(
                "params",
                nargs="*",
                metavar="NAME=VALUE",
                help=f"e.g. spike_pct=30 flatline=off; VALUE 'default' removes an override. "
                f"Names: {', '.join(PARAM_NAMES)}",
            )
            command.add_argument("--days", type=int, default=30, help="preview length (30)")
    dq_commands.choices["set"].add_argument("--comment", default="", help="why it changed")
    dq_commands.choices["set"].add_argument(
        "--yes", action="store_true", help="save even if more than 20 %% would be excluded"
    )
    dq_status = dq_commands.add_parser("status", help="evaluate the rules now and list statuses")
    dq_status.add_argument("--asset", help="only this asset's tags")
    dq_status.add_argument("--at", type=_when, help="cycle time: e.g. -1h or ISO 8601 (now)")

    algorithms = commands.add_parser("algorithms", help="normal-behaviour algorithms (detectors)")
    algorithm_commands = algorithms.add_subparsers(dest="algorithms_command", required=True)
    algorithm_commands.add_parser(
        "list", help="list detectors found and whether they passed the contract suite"
    )

    model = commands.add_parser("model", help="model definitions and alert rules (UC-05)")
    model_commands = model.add_subparsers(dest="model_command", required=True)
    model_create = model_commands.add_parser(
        "create",
        help="create a model, or update its draft, from a JSON definition file "
        "(see data/demo/models/k101.json)",
    )
    model_create.add_argument("file", type=Path)
    model_show = model_commands.add_parser("show", help="show a model, its versions and rules")
    model_show.add_argument("asset")
    model_show.add_argument("name")
    model_train = model_commands.add_parser(
        "train", help="train the model's Draft version (a job for the worker, or --now)"
    )
    model_train.add_argument("asset")
    model_train.add_argument("name")
    model_train.add_argument(
        "--now", action="store_true", help="train here and wait, instead of queuing a job"
    )
    model_train.add_argument(
        "--confirm-healthy",
        action="store_true",
        help="confirm the equipment was healthy in the training periods (required)",
    )
    for action, text in (
        ("deploy", "put a Validated version in service (the previous one is superseded)"),
        ("pause", "pause the version in service"),
        ("resume", "resume a paused version"),
        ("retire", "take the version in service out of service for good"),
        ("reject", "send a Validated version back to Draft"),
    ):
        command = model_commands.add_parser(action, help=text)
        command.add_argument("asset")
        command.add_argument("name")
        command.add_argument("--version", type=int, help="a specific version number")
        if action == "deploy":
            command.add_argument(
                "--without-approval",
                action="store_true",
                help="deploy without a second engineer's approval; the audit log records it",
            )
    model_list = model_commands.add_parser("list", help="list models")
    model_list.add_argument("--asset", help="only this asset's models")

    score = commands.add_parser("score", help="scoring: run a cycle by hand, show statuses")
    score_commands = score.add_subparsers(dest="score_command", required=True)
    score_once = score_commands.add_parser(
        "once", help="score one cycle of a deployed model now (or --at a past cycle)"
    )
    score_once.add_argument("asset")
    score_once.add_argument("name")
    score_once.add_argument("--at", type=_when, help="cycle time: e.g. -5m or ISO 8601")
    score_commands.add_parser("status", help="each model's runtime status and latest score")
    score_rescore = score_commands.add_parser(
        "rescore", help="replace a past period's scores (no alerts, no e-mails; FR-RUN-05)"
    )
    score_rescore.add_argument("asset")
    score_rescore.add_argument("name")
    score_rescore.add_argument("--days", type=float, default=30.0, help="period length (30)")
    score_rescore.add_argument("--end", type=_when, help="period end (default: now)")
    score_rescore.add_argument("--version", type=int, help="version number (default: in service)")

    alert = commands.add_parser("alert", help="alerts: list, acknowledge, shelve; priority matrix")
    alert_commands = alert.add_subparsers(dest="alert_command", required=True)
    alert_list = alert_commands.add_parser("list", help="open alerts (or --all)")
    alert_list.add_argument("--all", action="store_true", help="include closed (Normal) alerts")
    alert_show = alert_commands.add_parser("show", help="one alert with its trace and history")
    alert_show.add_argument("id", type=int)
    alert_ack = alert_commands.add_parser("ack", help="acknowledge one or more alerts")
    alert_ack.add_argument("ids", type=int, nargs="+")
    alert_ack.add_argument("--comment")
    alert_shelve = alert_commands.add_parser("shelve", help="shelve alerts for a limited time")
    alert_shelve.add_argument("ids", type=int, nargs="+")
    alert_shelve.add_argument("--reason", required=True)
    alert_shelve.add_argument(
        "--for",
        dest="duration",
        type=_duration,
        required=True,
        help="how long: e.g. 30m, 8h, 2d (at most PMP_ALERT_MAX_SHELVE_DAYS, default 7)",
    )
    alert_unshelve = alert_commands.add_parser("unshelve", help="end shelving early")
    alert_unshelve.add_argument("ids", type=int, nargs="+")
    matrix = alert_commands.add_parser("matrix", help="priority matrix (FR-ALM-04)")
    matrix_commands = matrix.add_subparsers(dest="matrix_command", required=True)
    matrix_commands.add_parser("show", help="criticality x severity -> priority")
    matrix_set = matrix_commands.add_parser("set", help="change one cell")
    matrix_set.add_argument("criticality", choices=["A", "B", "C"])
    matrix_set.add_argument("severity", choices=[s.value for s in Severity])
    matrix_set.add_argument("priority", choices=["P1", "P2", "P3", "P4"])

    health = commands.add_parser("health", help="health roll-up over the asset hierarchy")
    health_commands = health.add_subparsers(dest="health_command", required=True)
    health_tree_cmd = health_commands.add_parser(
        "tree", help="band, Health and counts for every asset (or one asset's subtree)"
    )
    health_tree_cmd.add_argument("asset", nargs="?", help="only this asset and below")

    commands.add_parser(
        "content", help="the release's failure modes and templates against the plant's"
    )
    library = commands.add_parser("library", help="the failure-mode library (UC-16)")
    library_commands = library.add_subparsers(dest="library_command", required=True)
    library_import = library_commands.add_parser(
        "import",
        help="import a library file (JSON), all or nothing; unchanged modes are left as they are",
    )
    library_import.add_argument("file", type=Path)
    library_import.add_argument("--comment", default="imported", help="kept with each version")
    library_import.add_argument(
        "--preview", action="store_true", help="check the file and report; nothing is saved"
    )
    library_export = library_commands.add_parser(
        "export", help="write the current failure modes as a library file (JSON)"
    )
    library_export.add_argument("file", type=Path)
    library_export.add_argument("--type", dest="asset_type", help="only this asset type")
    library_backtest = library_commands.add_parser(
        "backtest",
        help="how often the library names the right failure mode for known faults; stores nothing",
    )
    library_backtest.add_argument(
        "events", type=Path, help="CSV as for `pmp evaluate`, with a failure_mode column"
    )
    library_backtest.add_argument(
        "--candidate", type=_candidate, default=Candidate("aakr"), metavar="ALGORITHM[:JSON]"
    )
    library_backtest.add_argument("--model", default="main", help="name of the models (main)")
    library_backtest.add_argument(
        "--end", type=_when, help="score until here (default: just after the newest sample)"
    )
    library_list = library_commands.add_parser("list", help="current failure modes")
    library_list.add_argument("--type", dest="asset_type", help="only this asset type")

    diagnose_cmd = commands.add_parser(
        "diagnose", help="failure-mode match scores for a model's latest cycle (UC-09 step 4)"
    )
    diagnose_cmd.add_argument("asset")
    diagnose_cmd.add_argument("--name", default="main", help="model name (main)")

    template_cmd = commands.add_parser("template", help="asset-type model templates (UC-07)")
    template_commands = template_cmd.add_subparsers(dest="template_command", required=True)
    template_import = template_commands.add_parser(
        "import", help='save the templates of a file (JSON: {"templates": [...]})'
    )
    template_import.add_argument("file", type=Path)
    template_apply = template_commands.add_parser(
        "apply", help="create and train a model per asset of the type; gaps are reported"
    )
    template_apply.add_argument("asset_type")
    template_apply.add_argument("name", help="the template's name")
    template_apply.add_argument("assets", nargs="*", help="asset codes (default: every one)")
    template_apply.add_argument("--preview", action="store_true", help="report only")
    template_apply.add_argument(
        "--confirm-healthy",
        action="store_true",
        help="confirm the equipment was healthy in the training periods (required to apply)",
    )

    notify_cmd = commands.add_parser("notify", help="notifications (UC-15)")
    notify_commands = notify_cmd.add_subparsers(dest="notify_command", required=True)
    notify_test = notify_commands.add_parser("test", help="send a test e-mail through the relay")
    notify_test.add_argument("to", help="an e-mail address")
    notify_commands.add_parser("run", help="one notification pass now (the worker runs them)")

    forecast_cmd = commands.add_parser(
        "forecast", help="time to threshold for a model's DI or a sensor (UC-11, UCS §6.8)"
    )
    forecast_cmd.add_argument("asset")
    forecast_cmd.add_argument("--name", default="main", help="model name (main)")
    forecast_cmd.add_argument(
        "--target", choices=[t.value for t in Target], default="di", help="di (default)"
    )
    forecast_cmd.add_argument("--tag", help="the sensor's source name, for actual and residual")
    forecast_cmd.add_argument(
        "--threshold",
        default="alert",
        help="alert or warning (the model's DI limits), alarm, zone or trip (the tag's), or a "
        "value in the target's units",
    )
    forecast_cmd.add_argument("--direction", choices=["up", "down"], help="custom thresholds")
    forecast_cmd.add_argument(
        "--window", type=float, choices=(1, 3, 7), default=DEFAULT_WINDOW_DAYS, help="days"
    )

    testdata = commands.add_parser(
        "testdata", help="realistic test data: a pump test rig, simulated valve loops and machines"
    )
    testdata_commands = testdata.add_subparsers(dest="testdata_command", required=True)
    rig = testdata_commands.add_parser(
        "pump-rig", help="download the public SKAB pump data (GPL-3.0) and load it"
    )
    rig.add_argument("--dir", type=Path, help="where the files are kept (default: artefact folder)")
    loops = testdata_commands.add_parser("loops", help="simulate valve loops and load the history")
    loops.add_argument("--days", type=float, default=1.0, help="history length (1)")
    loops.add_argument("--seed", type=int, default=DEFAULT_SEED)
    machines = testdata_commands.add_parser(
        "machines", help="simulate pumps, compressors and a boiler with faults and load the history"
    )
    machines.add_argument("--days", type=float, default=90.0, help="history length (90)")
    machines.add_argument("--seed", type=int, default=DEFAULT_SEED)
    which = machines.add_mutually_exclusive_group()
    which.add_argument(
        "--monitored",
        action="store_true",
        help="other machines with more sensors, one for each fault; --seed also draws the faults",
    )
    which.add_argument(
        "--blind",
        type=int,
        metavar="SEED",
        help="other machines with faults drawn from this seed, which only --events tells",
    )
    valves = testdata_commands.add_parser(
        "valves", help="simulate control valves with slow faults and load the history"
    )
    valves.add_argument("--days", type=float, default=90.0, help="history length (90)")
    valves.add_argument("--seed", type=int, default=DEFAULT_SEED)
    valves.add_argument(
        "--blind",
        type=int,
        metavar="SEED",
        help="other valves with faults drawn from this seed, which only --events tells",
    )
    valves.add_argument(
        "--messages",
        type=Path,
        help="also write the loop results and instrument states, one message per line",
    )
    for command in (rig, loops, machines, valves):
        command.add_argument("--events", type=Path, help="also write the faults for `pmp evaluate`")
    publish = testdata_commands.add_parser(
        "publish", help="publish simulated values live, as the Traverse OT gateway does"
    )
    publish.add_argument(
        "--what", choices=["loops", "machines"], default="loops", help="(default: loops)"
    )
    publish.add_argument("--url", required=True, help="a TEST broker, e.g. mqtt://localhost:1883")
    publish.add_argument("--username")
    publish.add_argument(
        "--password-env", metavar="NAME", help="environment variable with the password"
    )
    publish.add_argument("--ca-file", type=Path)
    publish.add_argument("--seconds", type=int, help="stop after this many seconds")
    publish.add_argument("--seed", type=int, default=DEFAULT_SEED)

    loop_results = commands.add_parser(
        "loops", help="control-loop results and instrument health of the plant's applications"
    )
    loop_commands = loop_results.add_subparsers(dest="loops_command", required=True)
    loop_load = loop_commands.add_parser(
        "load", help="read files of messages (.json, or .jsonl with one per line)"
    )
    loop_load.add_argument("files", type=Path, nargs="+")

    demo = commands.add_parser("demo", help="synthetic demo plant data (development and demos)")
    demo_commands = demo.add_subparsers(dest="demo_command", required=True)
    for name, text in (
        ("history", "generate and import 1-minute history for every registered tag"),
        ("replay", f"play the OT gateway with the ingest key in {REPLAY_KEY}: send live samples"),
        ("export", "write one asset's history as a historian CSV export, to upload"),
    ):
        command = demo_commands.add_parser(name, help=text)
        command.add_argument("--seed", type=int, default=DEFAULT_SEED)
        command.add_argument(
            "--anchor", type=_date, help="the story's reference day (default: today, UTC)"
        )
    demo_history = demo_commands.choices["history"]
    demo_history.add_argument("--days", type=int, default=430, help="history length (430)")
    demo_export = demo_commands.choices["export"]
    demo_export.add_argument("asset", help="asset code, e.g. P-104C")
    demo_export.add_argument("--days", type=int, default=430, help="history length (430)")
    demo_export.add_argument("--out", type=Path, help="CSV file (default: <asset>-history.csv)")
    demo_replay = demo_commands.choices["replay"]
    demo_replay.add_argument("--url", default="http://127.0.0.1:8000")
    demo_replay.add_argument(
        "--from", dest="start", type=_when, help="start time: e.g. -6h, -30m, -2d or ISO 8601"
    )
    demo_replay.add_argument(
        "--speed", type=float, default=60.0, help="catch-up speed: minutes per second (60)"
    )
    demo_replay.add_argument("--minutes", type=int, help="stop after this many minutes")
    demo_models = demo_commands.add_parser(
        "models", help="create, train and deploy the demo models (skips models in service)"
    )
    demo_models.add_argument(
        "folder",
        nargs="?",
        type=Path,
        default=Path("../data/demo/models"),
        help="folder of model definition files (../data/demo/models)",
    )
    demo_score = demo_commands.add_parser(
        "score",
        help="score the last hours of data, oldest first, as the worker would have live",
    )
    demo_score.add_argument("--hours", type=float, default=24.0, help="how far back (24)")

    evaluate = commands.add_parser(
        "evaluate",
        help="AC-04: compare the alerts raised in a period with an event history (CSV)",
    )
    evaluate.add_argument(
        "events", type=Path, help="CSV: asset, start, end, description[, detectable]"
    )
    evaluate.add_argument("--days", type=float, default=30.0, help="period to evaluate (30)")
    evaluate.add_argument(
        "--anchor",
        type=_when,
        help="end of the period and the reference for relative event times "
        "(default: just after the newest sample)",
    )

    compare_parser = commands.add_parser(
        "compare",
        help="train several algorithms on the same models and compare what they find; "
        "raises no alert; the result is shown on the models' pages",
    )
    compare_parser.add_argument("events", type=Path, help="CSV as for `pmp evaluate`")
    compare_parser.add_argument(
        "--candidate",
        dest="candidates",
        action="append",
        type=_candidate,
        metavar="ALGORITHM[:JSON]",
        help="e.g. aakr or 'pca:{\"variance\": 0.99}' (repeat; default: every algorithm)",
    )
    compare_parser.add_argument(
        "--asset", dest="assets", action="append", help="(repeat; default: every asset)"
    )
    compare_parser.add_argument("--model", default="main", help="name of the models (main)")
    compare_parser.add_argument(
        "--start", type=_when, help="score from here (default: the end of each hold-out)"
    )
    compare_parser.add_argument(
        "--end", type=_when, help="score until here (default: just after the newest sample)"
    )
    compare_parser.add_argument(
        "--no-save", action="store_true", help="only print the result; do not store it"
    )

    user = commands.add_parser("user", help="user accounts and roles (UC-17)")
    user_commands = user.add_subparsers(dest="user_command", required=True)
    roles_help = (
        f"role, optionally scoped: {', '.join(Role)}; e.g. analyst@SITE-A (repeat for several)"
    )
    user_create = user_commands.add_parser("create", help="create a user (password prompted)")
    user_create.add_argument("username")
    user_create.add_argument("--name", default="", help="display name")
    user_create.add_argument("--email")
    user_create.add_argument(
        "--role", dest="roles", action="append", required=True, help=roles_help
    )
    user_commands.add_parser("list", help="list users with their roles")
    user_roles = user_commands.add_parser("set-roles", help="replace a user's roles")
    user_roles.add_argument("username")
    user_roles.add_argument("--role", dest="roles", action="append", required=True, help=roles_help)
    for name, text in (
        ("reset-password", "set a new password (prompted); unlocks the account, ends sessions"),
        ("deactivate", "a leaver: no sign-in, sessions end (the account is kept for the audit)"),
        ("activate", "allow a deactivated user to sign in again"),
    ):
        user_commands.add_parser(name, help=text).add_argument("username")

    audit = commands.add_parser("audit", help="search or export the audit trail (UC-19)")
    audit.add_argument("--from", dest="since", type=_when, help="e.g. -7d or ISO 8601")
    audit.add_argument("--to", dest="until", type=_when)
    audit.add_argument("--user", help="username")
    audit.add_argument("--entity", help="entity type, e.g. alert, model_version, user")
    audit.add_argument("--entity-id")
    audit.add_argument("--limit", type=int, default=50)
    audit.add_argument("--csv", type=Path, help="write a CSV file instead of printing")

    retention = commands.add_parser("retention", help="how long data is kept (NFR-DATA-01)")
    retention_commands = retention.add_subparsers(dest="retention_command", required=True)
    retention_commands.add_parser("show", help="the policy and the last run")
    retention_set = retention_commands.add_parser("set", help="change the policy")
    retention_set.add_argument("--raw-months", type=int, required=True)
    retention_set.add_argument("--aggregate-months", type=int, required=True)
    retention_commands.add_parser("run", help="apply it now (the worker does this daily)")

    apikey = commands.add_parser("apikey", help="machine API keys for the gateway (FR-SEC-02)")
    apikey_commands = apikey.add_subparsers(dest="apikey_command", required=True)
    create = apikey_commands.add_parser("create", help="issue a key (shown once)")
    create.add_argument("--name", required=True, help="who uses it, e.g. 'Site A gateway'")
    create.add_argument(
        "--scope", required=True, choices=[s.value for s in ApiKeyScope], help="what it may do"
    )
    create.add_argument(
        "--source",
        action="append",
        dest="sources",
        help="a gateway source it may send for; repeat for more (default: all sources)",
    )
    sources = apikey_commands.add_parser("sources", help="change what an ingest key may send for")
    sources.add_argument("id", type=int)
    sources.add_argument("sources", nargs="*", help="gateway sources; none: all sources")
    apikey_commands.add_parser("list", help="list keys (never shows the secret)")
    revoke = apikey_commands.add_parser("revoke", help="revoke a key immediately")
    revoke.add_argument("id", type=int)
    rotate = apikey_commands.add_parser(
        "rotate", help="issue a replacement; revoke the old key once the gateway has switched"
    )
    rotate.add_argument("id", type=int)
    return parser


def _migrate(settings: Settings) -> None:
    """The schema to the latest migration, then the equipment library into the database
    (data governance G14): the only way types and roles come to exist. Last the rights of the
    application's own account, if it has one."""
    if not settings.is_owner:
        # An upgrade by the pmpctl of an older release asks the web role. The stack's migrate
        # service, which alone knows the owner's account, runs next (deploy/compose.yaml).
        print("This account may not migrate: the stack's migrate service does it at the start.")
        return
    url = settings.owner_url
    run_migrations(url)
    _sync_library(url)
    _prepare_content(url)
    store = time_series_store(settings)
    store.prepare()
    logger.info("Time series: %s", store.check())
    _prepare_account(settings)


def _prepare_account(settings: Settings) -> None:
    if settings.owner_database_url is None:
        return
    application = make_url(settings.database_url.get_secret_value())
    try:
        if settings.database_password_file is not None:
            password = application_password(settings.database_password_file)
            application = application.set(password=password)
        prepare_application_account(
            settings.owner_url, application.render_as_string(hide_password=False)
        )
    except AccountError as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)


def _run_upgrade_check(settings: Settings) -> int:
    """Asked of the new release before an upgrade stops anything (deploy/pmpctl)."""
    url = settings.database_url.get_secret_value()
    problems = []
    try:
        pending = pending_migrations(url)
        print(f"Release {pmp.__version__}: {len(pending)} migrations to run")
    except NewerDatabaseError as error:
        problems.append(str(error))
    database = Database(url)
    try:
        with database.session() as session:
            outside = outside_library(session)
    finally:
        database.dispose()
    if outside:
        problems.append(
            f"This release's equipment library ({equipment_library().release}) lacks what the "
            "database holds: " + "; ".join(outside)
        )
    try:
        print(f"Time series: {time_series_store(settings).check()}")
    except TimeSeriesError as error:
        problems.append(f"Time series: {error}")
    try:
        withheld = withheld_secrets(settings.history_file)
    except HistoryError as error:
        problems.append(str(error))
    else:
        if withheld:
            problems.append(
                f"The history connections name {', '.join(withheld)}, which the stack does not "
                f"pass on. Rename them, in {settings.history_file} and in .env, to one of "
                + ", ".join(SECRET_VARIABLES)
            )
    for problem in problems:
        print(f"Error: {problem}", file=sys.stderr)
    return 1 if problems else 0


def _sync_library(url: str) -> None:
    database = Database(url)
    try:
        with database.session() as session:
            report = sync_library(session)
    except RegistryError as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
    finally:
        database.dispose()
    logger.info(
        "Equipment library %s: %d types, %d roles and %d type roles added",
        report.release,
        report.types_added,
        report.roles_added,
        report.type_roles_added,
    )


def _prepare_content(url: str) -> None:
    database = Database(url)
    try:
        with database.session() as session:
            waiting = prepare_content(session)
    finally:
        database.dispose()
    if waiting:
        logger.info(
            "Standard content: %d items for a model engineer to decide on "
            "(Equipment library, Standard content)",
            len(waiting),
        )


def _run_content(settings: Settings) -> int:
    database = open_database(settings)
    try:
        with database.session() as session:
            items = list_standard(session)
    finally:
        database.dispose()
    for i in items:
        print(f"  {i.key.kind:<13} {i.key.asset_type:<24} {i.key.code:<28} {i.state}")
    waiting = sum(i.state in TO_DECIDE for i in items)
    print(f"Release {pmp.__version__}: {len(items)} standard items, {waiting} to decide on")
    return 0


def _run_web(settings: Settings, args: argparse.Namespace) -> None:
    if not settings.is_owner:
        pending = pending_migrations(settings.owner_url)
        if pending:
            print(
                f"Error: {len(pending)} migrations have not run. Start the stack's migrate service",
                file=sys.stderr,
            )
            sys.exit(1)
    elif not args.no_migrate:
        _migrate(settings)
    host, port = args.host or settings.web_host, args.port or settings.web_port
    if settings.web_workers == 1:
        uvicorn.run(create_app(settings=settings), host=host, port=port, log_config=None)
        return
    # Several processes (ARC §10.1): each builds its app from the same environment.
    uvicorn.run(
        "pmp.api:create_app_from_env",
        factory=True,
        workers=settings.web_workers,
        host=host,
        port=port,
        log_config=None,
    )


def _backup_once(settings: Settings, target: Path) -> int:
    url = settings.owner_url
    database = Database(url)
    try:
        result = run_backup(
            database,
            url,
            settings.artefact_dir,
            target,
            keep_daily=settings.backup_keep_daily,
            keep_weekly=settings.backup_keep_weekly,
            store=time_series_store(settings),
            tables=RETAINED_TABLES,
        )
    except BackupError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    finally:
        database.dispose()
    files = [str(f) for f in (result.dump, result.artefacts, result.series)]
    print(f"Backed up to {', '.join(files)}; {len(result.removed)} removed")
    return 0


def _run_backup(settings: Settings, args: argparse.Namespace) -> int:
    target = args.dir or settings.backup_dir
    if not args.at:
        return _backup_once(settings, target)
    try:
        at = datetime.strptime(args.at, "%H:%M").time()
    except ValueError:
        print("Error: --at takes HH:MM (UTC)", file=sys.stderr)
        return 2
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    logger.info("Backups every day at %s UTC into %s", args.at, target)
    while not stop.wait(seconds_until(at, datetime.now(UTC))):
        _backup_once(settings, target)  # a failure is recorded; try again tomorrow
    return 0


def _run_restore(settings: Settings, args: argparse.Namespace) -> int:
    dump: Path = args.dump
    artefacts = args.artefacts
    if artefacts is None:
        beside = dump.with_name(dump.name.removesuffix(".dump") + "-artefacts.tar.gz")
        artefacts = beside if beside.exists() else None
    try:
        result = restore(
            settings.owner_url,
            dump,
            artefacts,
            settings.artefact_dir,
            None if args.keep_series else time_series_store(settings),
        )
    except BackupError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(
        f"Restored {result['tables']} tables, {result['artefact_files']} artefact files and "
        f"{result['series_rows']} rows of time series. "
        "Start PMP: that applies any newer migrations."
    )
    return 0


def _run_restore_series(settings: Settings, args: argparse.Namespace) -> int:
    try:
        rows = restore_series(time_series_store(settings), args.list)
    except BackupError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(f"Restored {rows} rows of time series.")
    return 0


# The health check of the worker in deploy/compose.yaml looks at the age of this file.
HEARTBEAT = Path("/tmp/pmp-worker-alive")


def _heartbeat() -> None:
    """Scoring goes on, also where the file cannot be written."""
    with suppress(OSError):
        HEARTBEAT.touch()


def _run_worker(settings: Settings) -> None:
    database = open_database(settings)
    registry = JobRegistry()
    uploads = Path(settings.artefact_dir) / "uploads"
    registry.register(BACKFILL_JOB, make_backfill_handler(database, uploads))
    registry.register(HISTORY_JOB, make_history_handler(database, settings.history_file))
    registry.register(
        RETENTION_JOB, make_retention_handler(database, retention_plan(settings.artefact_dir))
    )
    registry.register(RESCORE_JOB, make_rescore_handler(database))
    registry.register(RECOVER_JOB, make_rescore_handler(database, only_missing=True))
    registry.register(CALCULATE_JOB, make_past_handler(database))
    registry.register(DRIFT_JOB, make_drift_handler(database))
    registry.register(SHADOW_JOB, make_shadow_handler(database))
    registry.register(
        TRAIN_JOB,
        make_training_handler(database, Path(settings.artefact_dir)),
        on_failed=make_training_failure_handler(database),
    )
    stop = threading.Event()
    threads = []
    if settings.smtp_host:
        notifier = Notifier(database, SmtpSender(settings), settings.public_url)
        threads.append(
            threading.Thread(
                target=notifier.run_forever, args=(stop,), name="notifier", daemon=True
            )
        )
    else:
        logger.info("Notifications are off: no SMTP host (PMP_SMTP_HOST)")
    configure_tuning(settings.notify_per_alert_minutes, settings.plant_timezone)
    subscriber = None
    broker = broker_config(settings)
    if broker is not None:
        subscriber = Subscriber(
            database,
            broker,
            late_window=timedelta(days=settings.late_data_days),
        )
        threads.append(threading.Thread(target=subscriber.run, name="mqtt", daemon=True))
    else:
        logger.info("Live MQTT subscription is off: no broker (PMP_MQTT_URL)")
    reader = None
    cluster = kafka_config(settings)
    if cluster is not None:
        store = partial(handle_loop_message, site=settings.kafka_site)
        reader = KafkaReader(database, cluster, store)
        threads.append(threading.Thread(target=reader.run, name="kafka", daemon=True))
    else:
        logger.info("Results of other applications are not read: no Kafka (PMP_KAFKA_SERVERS)")
    threads.append(
        threading.Thread(
            target=keep_rollup,
            args=(database, timedelta(days=settings.late_data_days), stop, [refresh_scores]),
            name="rollup",
            daemon=True,
        )
    )
    bands = UrgencyBands(
        settings.forecast_immediate_h, settings.forecast_high_h, settings.forecast_medium_h
    )
    threads.append(
        threading.Thread(
            target=keep_alert_forecasts,
            args=(database, stop, bands),
            name="alert-forecasts",
            daemon=True,
        )
    )
    scheduler = Scheduler(
        database,
        grace_s=settings.scoring_grace_s,
        retention_months=settings.retention_months,
        alive=_heartbeat,
    )
    scheduler_thread = threading.Thread(
        target=scheduler.run_forever, args=(stop,), name="scoring-scheduler", daemon=True
    )

    def _request_stop(signum: int, _frame: FrameType | None) -> None:
        logger.info("Received signal %s, finishing the current job", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    scheduler_thread.start()
    for thread in threads:
        thread.start()
    try:
        Worker(database, registry).run_forever(stop)
    finally:
        stop.set()
        if subscriber is not None:
            subscriber.stop()
        if reader is not None:
            reader.stop()
        scheduler_thread.join(timeout=30)
        for thread in threads:
            thread.join(timeout=30)
        database.dispose()


def _run_registry_import(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    report: ImportReport
    try:
        with database.session() as session:
            report = import_files(session, Actor.system(), args.files, dry_run=args.dry_run)
    except ImportFailedError as failure:  # raised inside the transaction, so nothing was written
        report = failure.report
    finally:
        database.dispose()
    print(report.summary())
    return 0 if report.ok else 1


def _parse_roles(session: Session, specs: Sequence[str]) -> list[RoleAssignment]:
    assignments = []
    for spec in specs:
        role_name, _, scope = spec.partition("@")
        try:
            role = Role(role_name.strip().lower())
        except ValueError:
            raise UserError(
                f"Unknown role {role_name!r}; use one of {', '.join(r.value for r in Role)}"
            ) from None
        scope_id = None
        if scope:
            asset = find_asset(session, scope.strip())
            if asset is None:
                raise UserError(f"Asset {scope!r} does not exist")
            scope_id = asset.id
        assignments.append(RoleAssignment(role, scope_id))
    return assignments


def _roles_text(session: Session, assignments: Sequence[RoleAssignment]) -> str:
    return ", ".join(
        a.role.label
        + (f" @ {get_asset_by_id(session, a.scope_asset_id).code}" if a.scope_asset_id else "")
        for a in assignments
    )


def _ask_password(username: str) -> str:
    first = getpass.getpass(f"New password for {username}: ")
    if getpass.getpass("Repeat it: ") != first:
        raise UserError("The passwords do not match")
    return first


def _run_user(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    actor = Actor.system()  # the command line is trusted: whoever runs it runs the server
    try:
        with database.session() as session:
            command = args.user_command
            if command == "create":
                assignments = _parse_roles(session, args.roles)
                password = _ask_password(args.username)
                view = create_user(
                    session,
                    actor,
                    username=args.username,
                    display_name=args.name,
                    password=password,
                    assignments=assignments,
                    email=args.email,
                )
                print(f"Created {view.username}: {_roles_text(session, view.assignments)}")
            elif command == "list":
                for u in list_users(session, actor):
                    state = "active" if u.active else "deactivated"
                    if u.locked_until and u.locked_until > datetime.now(UTC):
                        state = f"locked until {u.locked_until:%H:%M} UTC"
                    last = f"{u.last_login_at:%Y-%m-%d %H:%M}" if u.last_login_at else "never"
                    print(
                        f"{u.id:>4}  {u.username:<20} {u.display_name:<24} {state:<20} "
                        f"last sign-in {last:<16}  {_roles_text(session, u.assignments)}"
                    )
            elif command == "set-roles":
                view = set_roles(session, actor, args.username, _parse_roles(session, args.roles))
                print(f"{view.username}: {_roles_text(session, view.assignments)}")
            elif command == "reset-password":
                reset_password(session, actor, args.username, _ask_password(args.username))
                print(f"Password reset for {args.username}; their sessions have ended.")
            else:
                view = set_active(session, actor, args.username, command == "activate")
                print(f"{view.username} is now {'active' if view.active else 'deactivated'}.")
    except UserError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    finally:
        database.dispose()
    return 0


def _run_audit(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    try:
        with database.session() as session:
            user_id = get_user(session, args.user).id if args.user else None
            filters = AuditFilter(args.since, args.until, user_id, args.entity, args.entity_id)
            limit = 10_000 if args.csv else args.limit
            rows = query_audit(session, Actor.system(), filters, limit=limit)
        if args.csv:
            args.csv.write_text(audit_csv(rows), encoding="utf-8")
            print(f"Wrote {len(rows)} entries to {args.csv}")
            return 0
        for r in rows:
            who = r.user_id if r.user_id is not None else r.actor_type
            print(f"{r.ts:%Y-%m-%d %H:%M:%S}  {r.entity}:{r.entity_id:<10} {r.action:<16} by {who}")
        return 0
    except UserError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    finally:
        database.dispose()


def _run_retention(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    default = settings.retention_months
    try:
        with database.session() as session:
            if args.retention_command == "set":
                set_retention(
                    session,
                    Actor.system(),
                    raw_months=args.raw_months,
                    aggregate_months=args.aggregate_months,
                    default_raw_months=default,
                )
            elif args.retention_command == "run":
                plan = retention_plan(settings.artefact_dir)
                print(
                    apply_retention(
                        session,
                        datetime.now(UTC),
                        default,
                        plan.tables,
                        scores=plan.scores,
                        records=plan.records,
                        files=plan.files,
                        folders=plan.folders,
                        kept=plan.kept(session),
                    )
                )
            policy = get_retention(session, default)
        last = f"{policy.last_run_at:%Y-%m-%d %H:%M} UTC" if policy.last_run_at else "never"
        print(
            f"Raw data kept {policy.raw_months} months, hourly aggregates "
            f"{policy.aggregate_months} months. Last run: {last}"
        )
        return 0
    except RetentionError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    finally:
        database.dispose()


def _run_apikey(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    actor = Actor.system()
    try:
        with database.session() as session:
            if args.apikey_command == "create":
                issued = issue_api_key(
                    session,
                    actor,
                    name=args.name,
                    scope=ApiKeyScope(args.scope),
                    sources=registered_sources(session, args.sources) if args.sources else None,
                )
                print(f"Key {issued.id} ({args.scope}). Copy it now; it is not shown again:")
                print(issued.key)
            elif args.apikey_command == "sources":
                chosen = registered_sources(session, args.sources) if args.sources else None
                set_key_sources(session, actor, args.id, chosen)
                print(f"Key {args.id} may send for {', '.join(chosen or ['all sources'])}.")
            elif args.apikey_command == "rotate":
                issued = rotate_api_key(session, actor, args.id)
                print(f"Replacement key {issued.id}. Copy it now; it is not shown again:")
                print(issued.key)
                print(f"Revoke key {args.id} once the gateway uses the new key.")
            elif args.apikey_command == "revoke":
                revoke_api_key(session, actor, args.id)
                print(f"Key {args.id} revoked.")
            else:
                for key in list_api_keys(session, actor):
                    status = "active" if key.active else f"revoked {key.revoked_at:%Y-%m-%d}"
                    used = f"{key.last_used_at:%Y-%m-%d %H:%M}" if key.last_used_at else "never"
                    print(
                        f"{key.id:>4}  pmp_{key.prefix}_…  {key.scope.value:<12} "
                        f"{status:<20} last used {used}  {key.name}{_key_sources(key)}"
                    )
    except (ApiKeyError, RegistryError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    finally:
        database.dispose()
    return 0


def _key_sources(key: ApiKeyView) -> str:
    if key.scope is not ApiKeyScope.INGEST:
        return ""
    return f" ({', '.join(key.sources) if key.sources else 'all sources'})"


def _run_grace(settings: Settings, args: argparse.Namespace) -> int:
    seconds = None if args.seconds == "default" else args.seconds
    if seconds is not None and not seconds.isdigit():
        print(f"Error: give whole seconds (0 to {MAX_GRACE_S}) or 'default'", file=sys.stderr)
        return 2
    database = open_database(settings)
    try:
        with database.session() as session:
            set_source_grace(
                session, Actor.system(), args.source, int(seconds) if seconds else None
            )
    except IngestError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    finally:
        database.dispose()
    shown = f"{seconds} s" if seconds is not None else f"the default ({settings.scoring_grace_s} s)"
    print(f"Scoring now waits {shown} for {args.source}'s late samples.")
    return 0


def _run_backfill(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    options = BackfillOptions(
        source=args.source,
        layout=Layout(args.layout) if args.layout else None,
        mode=OverlapMode(args.mode),
        naive_as_utc=args.naive_as_utc,
    )
    last = [-10.0]

    def show(percent: float) -> None:
        if percent - last[0] >= 5 or percent >= 100:
            last[0] = percent
            print(f"  {percent:5.1f} %", flush=True)

    try:
        report = run_backfill(database, args.file, options, preview=args.preview, on_progress=show)
    except BackfillError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    finally:
        database.dispose()
    print(report.summary())
    return 0 if report.reconciles else 1


def _run_history(settings: Settings, args: argparse.Namespace) -> int:
    try:
        if args.history_command == "list":
            connections = load_connections(settings.history_file)
            for c in connections.values():
                print(f"{c.name}  {c.kind}  source {c.source}")
            if not connections:
                print("No history connection is configured (PMP_HISTORY_FILE).")
        elif args.history_command == "import":
            return _import_history(settings, args)
        else:
            system = open_source(find_connection(settings.history_file, args.connection))
            try:
                if args.history_command == "check":
                    print(f"Connected: {system.check()}")
                else:
                    for tag in system.find(args.pattern, args.limit):
                        print("  ".join(x for x in (tag.name, tag.unit, tag.description) if x))
            finally:
                system.close()
    except (HistoryError, BackfillError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


def _import_history(settings: Settings, args: argparse.Namespace) -> int:
    request = HistoryRequest(
        args.connection,
        args.start,
        args.end,
        tuple(args.tag),
        timedelta(seconds=args.every) if args.every is not None else None,
        OverlapMode(args.mode),
    )
    database = open_database(settings)
    try:
        report = run_history_import(database, settings.history_file, request, preview=args.preview)
    finally:
        database.dispose()
    print(report.summary())
    return 1 if report.failed_tags or (report.load and not report.load.reconciles) else 0


def _pairs(items: Sequence[str]) -> dict[str, str]:
    pairs = {}
    for item in items:
        name, sep, value = item.partition("=")
        if not sep or not name:
            raise DataQualityError(f"Expected NAME=VALUE, got {item!r}")
        pairs[name.strip()] = value.strip()
    return pairs


def _find_tag(tags: Sequence[TagView], name: str, source: str | None) -> TagView:
    found = [t for t in tags if t.source_name == name and (source is None or t.source == source)]
    if not found:
        raise DataQualityError(f"Tag {name!r} is not registered")
    if len(found) > 1:
        raise DataQualityError(f"Tag {name!r} exists in several sources; add --source")
    return found[0]


def _scope(tags: Sequence[TagView], args: argparse.Namespace) -> RuleScope:
    if args.role:
        asset_type, sep, role = args.role.partition("/")
        if not sep:
            raise DataQualityError("--role must be TYPE/ROLE, e.g. centrifugal_pump/motor_current")
        return RuleScope.role(asset_type, role)
    if args.tag:
        return RuleScope.tag(_find_tag(tags, args.tag, args.source).id)
    return RuleScope.everywhere()


def _run_dq(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    try:
        with database.session() as session:
            references = deployed_references(session, ModelCache())
            if args.dq_command == "status":
                # evaluated with the deployed models' training statistics, as the scoring
                # cycle does, and shown without storing: the scheduler owns stored statuses
                tags = list_tags(session, args.asset)
                at = args.at or datetime.now(UTC)
                states = evaluate_sensors(
                    session, at, [t.id for t in tags], references=references, store=False
                )
                stored = {v.tag_id: v for v in get_sensor_statuses(session, states)}
                print(f"Sensor status at {at:%Y-%m-%d %H:%M:%S} UTC")
                for t in sorted(tags, key=lambda t: (t.asset_code, t.source_name)):
                    state = states[t.id]
                    known = stored.get(t.id)
                    since = (
                        f"since {known.since:%Y-%m-%d %H:%M}"
                        if known and (known.status, known.rule) == (state.status, state.rule)
                        else ""
                    )
                    print(
                        f"{t.asset_code:<10} {t.source_name:<28} {state.status.value:<22} "
                        f"{state.rule.value:<18} {state.effect.value:<16} {since}"
                    )
                return 0

            tags = list_tags(session)
            scope = _scope(tags, args)
            current = get_rule_set(session, scope)
            if args.dq_command == "show":
                print(f"Scope: {scope}  (version {current.version or 'none saved'})")
                print(f"Overrides: {current.overrides or 'none'}")
                for older in list_rule_versions(session, scope)[1:]:
                    when = f"{older.created_at:%Y-%m-%d %H:%M}" if older.created_at else ""
                    print(f"  v{older.version} {when}  {older.overrides}")
                if scope.kind == "tag":
                    effective = effective_params(session, int(scope.key))
                else:  # defaults, then global, then this role's overrides
                    base = get_rule_set(session, RuleScope.everywhere()).overrides
                    effective = DEFAULTS.with_overrides(base).with_overrides(current.overrides)
                print("Effective parameters:")
                for name, value in effective.as_dict().items():
                    print(f"  {name:<20} {value}")
                return 0

            proposed = dict(current.overrides)
            for name, value in _pairs(args.params).items():
                if value.lower() == "default":
                    proposed.pop(name, None)
                else:
                    proposed[name] = value
            report = preview_rules(session, scope, proposed, days=args.days, references=references)
            print(report.summary())
            if args.dq_command == "preview":
                return 0
            if report.warning and not args.yes:
                print("Not saved. Re-run with --yes to save anyway.", file=sys.stderr)
                return 1
            saved = save_rule_set(session, Actor.system(), scope, proposed, args.comment)
            print(f"Saved {scope} as version {saved.version}: {saved.overrides or 'no overrides'}")
            return 0
    except DataQualityError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    finally:
        database.dispose()


def _run_algorithms() -> int:
    detectors = available_detectors()
    for info in detectors:
        state = "enabled" if info.enabled else "REFUSED"
        print(f"{info.name:<16} {info.version:<10} {state:<9} {info.source}")
        for failure in info.failures:
            print(f"    - {failure}")
    return 0 if all(d.enabled for d in detectors) else 1


def _print_model(session: Session, model: ModelView) -> None:
    latest = model.latest
    print(f"{model.asset_code} / {model.name}  (model {model.id})  {model.description}")
    for v in model.versions:
        note = f"  error: {v.error}" if v.error else ""
        if v.metrics:
            note += (
                f"  trained on {v.metrics['training_retained']:,} of "
                f"{v.metrics['training_cycles']:,} cycles, validated on "
                f"{v.metrics['validation_retained']:,}"
            )
        created = f"{v.created_at:%Y-%m-%d %H:%M}"
        print(f"  v{v.version}  {v.status.value:<10} {v.algorithm:<8} {created}{note}")
    if latest.artefact_path:
        print(f"Artefact: {latest.artefact_path}  (SHA-256 {latest.artefact_sha256})")
        floored = (latest.metrics or {}).get("floored_sensors") or []
        if floored:
            print(f"  scale floored for: {', '.join(floored)}")
    print(f"Version {latest.version} definition:")
    required = sum(s.required for s in latest.sensors)
    print(f"  sensors ({len(latest.sensors)}, {required} required):")
    for s in latest.sensors:
        print(f"    {'*' if s.required else ' '} {s.source_name:<20} {s.description}")
    for i, period in enumerate(latest.training_periods, start=1):
        print(f"  training period {i}: {period}")
    if latest.validation_period:
        print(f"  validation period:  {latest.validation_period}")
    for text in latest.mode_filters:
        print(f"  operating mode:     {text}")
    names = {s.tag_id: s.source_name for s in latest.sensors}
    print("Alert rules:")
    states = rule_states(session, model.id)
    for rule in list_alert_rules(session, model.id):
        spec = rule.spec
        target = (
            "DI (%)"
            if spec.kind is RuleKind.DI
            else f"|z| {names.get(spec.tag_id or 0, spec.tag_id)}"
        )
        print(
            f"  {target:<24} warning {spec.warning:g}  alert {spec.alert:g}  "
            f"{spec.persistence_n} of {spec.persistence_m}  on-delay {spec.on_delay_s} s  "
            f"deadband {spec.deadband:.0%} for {spec.clear_cycles}  "
            f"[{states.get(rule.id, AlertState.NORMAL).value}]"
            + ("" if spec.enabled else "  (disabled)")
        )


def _approval_for_deploy(session: Session, actor: Actor, args: argparse.Namespace) -> None:
    """The approval step of `pmp model deploy`: set the approved limits, or with
    --without-approval keep the model's own and record that nobody approved."""
    model = get_model(session, args.asset, args.name)
    version = next((v for v in model.versions if v.version == args.version), model.latest)
    if not args.without_approval:
        apply_approval(session, actor, version.id)
        return
    audit_change(
        session,
        actor,
        entity="model_version",
        entity_id=version.id,
        action="deploy_without_approval",
        after={"version": version.version},
    )


def _run_model(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    actor = Actor.system()
    try:
        with database.session() as session:
            if args.model_command == "create":
                try:
                    data = json.loads(args.file.read_text(encoding="utf-8"))
                except (OSError, ValueError) as error:
                    raise ModelError(f"Cannot read {args.file}: {error}") from None
                definition = definition_from_dict(data, datetime.now(UTC))
                model = save_draft(session, actor, definition)
                set_alert_rules(
                    session,
                    actor,
                    model.id,
                    rules_from_dict(
                        data.get("alert_rules"),
                        {x.source_name: x.tag_id for x in model.latest.sensors},
                    ),
                    needs_approval=settings.model_approval,
                )
                version = model.latest.version
                print(f"Saved {model.asset_code} / {model.name} version {version} (Draft)")
                _print_model(session, model)
            elif args.model_command == "show":
                _print_model(session, get_model(session, args.asset, args.name))
            elif args.model_command == "train":
                view, job_id = start_training(
                    session,
                    actor,
                    args.asset,
                    args.name,
                    confirmed_healthy=args.confirm_healthy,
                    queue=not args.now,
                )
                if job_id is not None:
                    print(
                        f"Version {view.version} is Training: job {job_id} queued. "
                        "The worker runs it (`make worker`)."
                    )
            elif args.model_command in {a.value for a in Action}:
                if args.model_command == Action.DEPLOY.value and settings.model_approval:
                    _approval_for_deploy(session, actor, args)
                model = change_status(
                    session,
                    actor,
                    args.asset,
                    args.name,
                    Action(args.model_command),
                    version=args.version,
                    deploy_checks=DEPLOY_CHECKS,
                )
                print(f"{args.model_command.capitalize()}: done.")
                _print_model(session, model)
            else:
                for m in list_models(session, args.asset):
                    v = m.latest
                    print(
                        f"{m.id:>4}  {m.asset_code:<10} {m.name:<20} v{v.version} "
                        f"{v.status.value:<10} {len(v.sensors)} sensors  {v.algorithm}"
                    )
        if args.model_command == "train" and args.now:
            print(f"Training {args.asset} / {args.name} ...", flush=True)
            result = run_training(database, view.id, Path(settings.artefact_dir))
            with database.session() as session:
                _print_model(session, get_model(session, args.asset, args.name))
            return 0 if result.get("status") == "Validated" else 1
    except (ModelError, AlertRuleError) as error:
        message = "\n  ".join(getattr(error, "problems", None) or [str(error)])
        print(f"Error: {message}", file=sys.stderr)
        return 1
    finally:
        database.dispose()
    return 0


def _print_cycle(result: CycleResult) -> None:
    output = result.output
    head = f"{result.ts:%Y-%m-%d %H:%M:%S} UTC  {result.status.value}"
    if output is not None and output.di is not None:
        head += f"  DI {output.di:.1f} %  Health {output.health:.0f}  {output.band.value}"
    if result.reason:
        head += f"  ({result.reason})"
    if not result.written:
        head += "  [already scored; nothing written]"
    print(head)
    if output is not None and output.di is not None:
        print("  top contributors:")
        for s in output.top_contributors():
            print(
                f"    {s.tag:<20} {(s.contribution or 0):6.1%}  z {s.z:+.1f}  "
                f"actual {s.actual:.2f}  predicted {s.predicted:.2f}"
            )
        excluded = [s.tag for s in output.sensors if not s.usable]
        if excluded:
            print(f"  excluded: {', '.join(excluded)}")
    for change in result.alerts:
        _print_change(change)


def _print_change(change: AlertChanged) -> None:
    previous = change.previous.value if change.previous else "-"
    print(
        f"  alert {change.alert_id}: {change.action}  {previous} -> {change.state.value}  "
        f"{change.severity.value} {change.priority}"
    )


def _alert_line(alert: AlertView, models: dict[int, str], tags: dict[int, str]) -> str:
    what = "DI" if alert.tag_id is None else tags.get(alert.tag_id, f"tag {alert.tag_id}")
    condition = "active" if alert.condition_active else "cleared"
    shelved = f"  until {alert.shelved_until:%Y-%m-%d %H:%M}" if alert.shelved_until else ""
    return (
        f"{alert.id:>5}  {alert.priority or '—':<2}  {alert.severity.value:<7} "
        f"{alert.state.value:<24} "
        f"{models.get(alert.model_id, alert.model_id)!s:<20} {what:<18} "
        f"raised {alert.raised_at:%Y-%m-%d %H:%M}  {condition}{shelved}"
    )


def _print_node(node: NodeHealth, depth: int = 0) -> None:
    band = node.band.value if node.band else "No model"
    health = f"{node.health:3.0f}" if node.health is not None else "  -"
    counts = " · ".join(f"{b.value} {node.counts[b]}" for b in WORST_FIRST if node.counts.get(b))
    label = f"{'  ' * depth}{node.code}"
    worst = f"  worst: {node.worst}" if node.children and node.worst else ""
    print(f"{label:<28} {band:<14} {health}  {counts}{worst}")
    for model in node.models:
        detail = model.why or (model.status.value if model.status else "")
        print(f"{'  ' * (depth + 1)}- model {model.name}: {model.band.value} ({detail})")
    for child in node.children:
        _print_node(child, depth + 1)


def _run_health(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    try:
        with database.session() as session:
            roots = health_tree(session, args.asset)
        if not roots:
            print("No assets.")
        print(f"{'Asset':<28} {'Band':<14} Health  Assets by band")
        for root in roots:
            _print_node(root)
        return 0
    except RegistryError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    finally:
        database.dispose()


def _run_alert(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    actor = Actor.system()
    now = datetime.now(UTC)
    try:
        with database.session() as session:
            command = args.alert_command
            changes: list[AlertChanged] = []
            if command in ("list", "show"):
                models = {m.id: f"{m.asset_code} / {m.name}" for m in list_models(session)}
                alerts = (
                    list_alerts(session, open_only=not args.all)
                    if command == "list"
                    else [get_alert(session, args.id)]
                )
                tag_ids = {a.tag_id for a in alerts if a.tag_id is not None}
                tags = {t.id: t.source_name for t in get_tags(session, tag_ids)}
                if not alerts:
                    print("No open alerts.")
                for a in alerts:
                    print(_alert_line(a, models, tags))
                if command == "show":
                    print(json.dumps(alerts[0].trace, indent=2, default=str))
                    for e in alert_history(session, args.id):
                        print(
                            f"  {e.ts:%Y-%m-%d %H:%M:%S}  {e.action:<14} "
                            f"{e.from_state or '-'} -> {e.to_state}  {e.comment or ''}"
                        )
            elif command == "ack":
                changes = acknowledge(session, actor, args.ids, now, args.comment)
            elif command == "shelve":
                changes = shelve(
                    session,
                    actor,
                    args.ids,
                    now,
                    reason=args.reason,
                    duration=args.duration,
                    max_duration=timedelta(days=settings.alert_max_shelve_days),
                )
            elif command == "unshelve":
                changes = unshelve(session, actor, args.ids, now)
            elif args.matrix_command == "set":
                changes = set_priority(
                    session, actor, args.criticality, Severity(args.severity), args.priority, now
                )
                print(f"{args.criticality} / {args.severity} -> {args.priority}")
            else:
                matrix = get_priority_matrix(session)
                print("Criticality  Warning  Alert")
                for c in ("A", "B", "C"):
                    warning = matrix.get((c, Severity.WARNING), "-")
                    alarm = matrix.get((c, Severity.ALERT), "-")
                    print(f"{c:<12} {warning:<8} {alarm}")
            for change in changes:
                _print_change(change)
    except AlertError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    finally:
        database.dispose()
    return 0


def _run_score(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    try:
        with database.session() as session:
            if args.score_command == "status":
                names = {m.id: f"{m.asset_code} / {m.name}" for m in list_models(session)}
                for v in get_runtime_statuses(session):
                    score = (
                        f"DI {v.di:5.1f} %  Health {v.health:3.0f}"
                        if v.di is not None and v.health is not None
                        else " " * 23
                    )
                    last = f"{v.last_cycle:%Y-%m-%d %H:%M}" if v.last_cycle else "-"
                    print(
                        f"{names.get(v.model_id, v.model_id)!s:<20} {v.status.value:<22} "
                        f"{v.band.value:<8} {score}  last cycle {last}  {v.reason or ''}"
                    )
                return 0
            model = get_model(session, args.asset, args.name)
            active = [a for a in list_active_versions(session) if a.model_id == model.id]
        if args.score_command == "rescore":
            return _rescore(database, model, active, args)
        if not active:
            print(f"Error: {args.asset} / {args.name} has no version in service", file=sys.stderr)
            return 1
        if args.at:
            at = latest_due_cycle(args.at, active[0].cycle_s, 0)
        else:
            at = latest_due_cycle(datetime.now(UTC), active[0].cycle_s, settings.scoring_grace_s)
        for result in score_models(database, at, active, ModelCache()):
            _print_cycle(result)
        return 0
    except ModelError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    finally:
        database.dispose()


def _rescore(
    database: Database, model: ModelView, active: list[ActiveVersion], args: argparse.Namespace
) -> int:
    if args.version is not None:
        found = [v.id for v in model.versions if v.version == args.version]
    else:
        found = [a.version_id for a in active]
    if not found:
        print("Error: no such version (give --version)", file=sys.stderr)
        return 1
    end = args.end or datetime.now(UTC)
    request = RescoreRequest(found[0], end - timedelta(days=args.days), end)
    try:
        request.check(datetime.now(UTC))
        result = rescore_period(
            database,
            request,
            progress=lambda percent, **_: print(f"  {percent:5.1f} %", end="\r", flush=True),
        )
    except RescoreError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(
        f"Re-scored {result.cycles} cycles from {result.start:%Y-%m-%d %H:%M} to "
        f"{result.end:%Y-%m-%d %H:%M} UTC; {result.replaced} replaced"
    )
    return 0


def _run_library_backtest(database: Database, args: argparse.Namespace) -> int:
    newest = args.end or latest_sample_time(database)
    if newest is None:
        print("Error: no data to test on", file=sys.stderr)
        return 1
    end = args.end or newest.replace(second=0, microsecond=0) + timedelta(minutes=1)
    try:
        with database.session() as session:
            models = [(m.asset_code, m.name) for m in list_models(session) if m.name == args.model]
        result = backtest_library(
            database,
            models,
            args.candidate,
            read_events(args.events, end),
            end,
            progress=lambda asset: print(f"  {asset} done", file=sys.stderr),
        )
    except (EvaluationError, ModelError, TrainingError, DetectorError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    if not result.results and not result.unknown:
        print("Error: no detectable event names a failure mode on these models", file=sys.stderr)
        return 1
    print("\n".join(format_backtest(result)))
    return 0


def _run_library(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    try:
        if args.library_command == "backtest":
            return _run_library_backtest(database, args)
        with database.session() as session:
            if args.library_command == "import":
                try:
                    data = json.loads(args.file.read_text(encoding="utf-8"))
                    report = import_library(
                        session, Actor.system(), data, args.comment, preview=args.preview
                    )
                except (OSError, ValueError) as error:  # LibraryError is a ValueError
                    print(f"Error: {error}", file=sys.stderr)
                    return 1
                for item in report.items:
                    problem = f": {item.problem}" if item.problem else ""
                    print(f"  {item.asset_type:<26} {item.code:<32} {item.action}{problem}")
                refused = sum(i.action == "refused" for i in report.items)
                if refused:
                    print(f"Rejected: {refused} mode(s) refused; nothing was saved.")
                    return 1
                print("Valid (preview); nothing was saved." if args.preview else "Imported.")
                return 0
            if args.library_command == "export":
                data = export_library(session, args.asset_type)
                args.file.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
                print(f"{len(data['modes'])} failure modes written to {args.file}")
                return 0
            modes = list_modes(session, args.asset_type)
            for m in modes:
                symptoms = ", ".join(
                    f"{s.role} {s.direction.value} x{s.weight:g}"
                    + ("" if s.need is Need.USUAL else f" ({s.need.value})")
                    for s in m.spec.symptoms
                )
                print(f"  {m.asset_type:<26} {m.spec.name:<32} v{m.version}  {symptoms}")
        return 0
    finally:
        database.dispose()


def _run_diagnose(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    try:
        with database.session() as session:
            model = find_model(session, args.asset, args.name)
            if model is None:
                print(f"Error: no model {args.asset} / {args.name}", file=sys.stderr)
                return 1
            result = diagnose(session, model.id)
        if result.at is None:
            print("Not scored yet.")
            return 0
        print(f"{result.asset_code} ({result.asset_type}) at {result.at:%Y-%m-%d %H:%M} UTC")
        print("Relative match, not probability (UCS §6.7.2):")
        for d in result.modes:
            score = (
                "insufficient evidence"
                if d.match.insufficient or d.match.score is None
                else f"{d.match.score:5.1f} %"
            )
            print(f"  {d.mode.spec.name:<34} {score}")
        named = [result.cause.match, *result.cause.equal] if result.cause else []
        print(f"Likely cause: {' or '.join(m.spec.name for m in named) or 'no clear match'}")
        return 0
    finally:
        database.dispose()


def _run_template(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    actor = Actor.system()
    try:
        with database.session() as session:
            if args.template_command == "import":
                data = json.loads(args.file.read_text(encoding="utf-8"))
                for raw in data.get("templates", []) if isinstance(data, dict) else []:
                    t = template_from_dict(raw)
                    view = save_template(
                        session,
                        actor,
                        str(t["asset_type"]),
                        str(t["name"]),
                        t,
                        model_name=str(t.get("model_name", "main")),
                        description=str(t.get("description", "")),
                    )
                    print(f"{view.asset_type} / {view.name}: saved (model {view.model_name})")
                return 0
            found = [t for t in list_templates(session, args.asset_type) if t.name == args.name]
            if not found:
                print(f"Error: no template {args.asset_type} / {args.name}", file=sys.stderr)
                return 1
            results = apply_template(
                session,
                actor,
                found[0].id,
                args.assets or None,
                now=datetime.now(UTC),
                preview=args.preview,
                confirmed_healthy=args.confirm_healthy,
                on_created=template_rules_setter(actor, settings.model_approval),
            )
        for r in results:
            gaps = f"; gaps: {', '.join(r.missing_optional)}" if r.missing_optional else ""
            print(f"  {r.asset_code:<12} {r.outcome.value:<8} {r.reason or ''}{gaps}")
        made = sum(r.outcome.value == "created" for r in results)
        print(f"{made} created, {len(results) - made} not" if not args.preview else "Preview only")
        return 0
    except (ModelError, OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    finally:
        database.dispose()


def _run_notify(settings: Settings, args: argparse.Namespace) -> int:
    try:
        sender = SmtpSender(settings)
    except NotificationError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    if args.notify_command == "test":
        try:
            send_test(sender, args.to, settings.public_url)
        except OSError as error:
            print(f"Error: the relay refused: {error}", file=sys.stderr)
            return 1
        print(f"Sent a test e-mail to {args.to} through {settings.smtp_host}:{settings.smtp_port}")
        return 0
    database = open_database(settings)
    try:
        result = Notifier(database, sender, settings.public_url).run_once()
    finally:
        database.dispose()
    print(
        f"Queued {result.queued}, summaries {result.summaries}, "
        f"sent {result.sent}, failed {result.failed}"
    )
    return 0


def _run_forecast(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    try:
        with database.session() as session:
            model = find_model(session, args.asset, args.name)
            if model is None:
                print(f"Error: no model {args.asset} / {args.name}", file=sys.stderr)
                return 1
            tag_id = None
            if args.tag:
                tag_id = next(
                    (s.tag_id for v in model.versions for s in v.sensors
                     if s.source_name == args.tag),
                    None,
                )  # fmt: skip
                if tag_id is None:
                    print(f"Error: {args.tag} is not a sensor of the model", file=sys.stderr)
                    return 1
            if args.threshold in ("alert", "warning", "alarm", "zone", "trip"):
                kind, value = ThresholdKind(args.threshold), None
            else:
                try:
                    kind, value = ThresholdKind.CUSTOM, float(args.threshold)
                except ValueError:
                    print(
                        "Error: --threshold is alert, warning, alarm, zone, trip or a number",
                        file=sys.stderr,
                    )
                    return 1
            request = ForecastRequest(
                model_id=model.id,
                target=Target(args.target),
                tag_id=tag_id,
                threshold_kind=kind,
                threshold=value,
                direction=None if args.direction is None else (1 if args.direction == "up" else -1),
                window_days=args.window,
            )
            bands = UrgencyBands(
                settings.forecast_immediate_h, settings.forecast_high_h, settings.forecast_medium_h
            )
            try:
                view = run_forecast(session, Actor.system(), request, bands)
            except ForecastError as error:
                print(f"Error: {error}", file=sys.stderr)
                return 1
        print(f"{model.asset_code} {args.target} at {view.at:%Y-%m-%d %H:%M} UTC, "
              f"{view.window_days:g}-day window, {view.points} points")  # fmt: skip
        if view.method:
            print(f"Fit: {view.method}, R² {view.r2:.2f}")
        print(describe(view))
        print(f"Urgency: {view.urgency}" + (f" (alert {view.alert_id})" if view.alert_id else ""))
        return 0
    finally:
        database.dispose()


def _run_evaluate(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    try:
        anchor = args.anchor
        if anchor is None:
            newest = latest_sample_time(database)
            if newest is None:
                print("Error: no data to evaluate", file=sys.stderr)
                return 1
            anchor = newest.replace(second=0, microsecond=0) + timedelta(minutes=1)
        try:
            events = read_events(args.events, anchor)
        except EvaluationError as error:
            print(f"Error: {error}", file=sys.stderr)
            return 1
        with database.session() as session:
            result = evaluate(session, events, anchor - timedelta(days=args.days), anchor)
        for line in format_report(result):
            print(line)
        return 0
    finally:
        database.dispose()


def _candidate(text: str) -> Candidate:
    """ALGORITHM or ALGORITHM:{parameters as JSON}."""
    algorithm, _, params = text.partition(":")
    try:
        values = json.loads(params) if params else {}
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r}: not valid JSON ({error})") from None
    if not algorithm or not isinstance(values, dict):
        raise argparse.ArgumentTypeError(f"{text!r} is not ALGORITHM or ALGORITHM:{{...}}")
    return Candidate(algorithm, values)


def _run_compare(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    try:
        newest = args.end or latest_sample_time(database)
        if newest is None:
            print("Error: no data to compare on", file=sys.stderr)
            return 1
        end = args.end or newest.replace(second=0, microsecond=0) + timedelta(minutes=1)
        with database.session() as session:
            chosen = [
                m
                for m in list_models(session)
                if m.name == args.model and (not args.assets or m.asset_code in args.assets)
            ]
        if not chosen:
            print(f"Error: no model named {args.model!r} on these assets", file=sys.stderr)
            return 1
        candidates = args.candidates or [
            Candidate(d.name)
            for d in available_detectors()
            if d.enabled and d.name != MedianDetector.name
        ]
        result = compare(
            database,
            [(m.asset_code, m.name) for m in chosen],
            candidates,
            read_events(args.events, end),
            end,
            args.start,
            progress=lambda asset: print(f"  {asset} done", file=sys.stderr),
        )
        period = scored_period(result)
        if period and not args.no_save:
            with database.session() as session:
                save_comparison(session, [m.id for m in chosen], *period, as_record(result))
    except (EvaluationError, ModelError, TrainingError, DetectorError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    finally:
        database.dispose()
    print("\n".join(format_comparison(result)))
    return 0


def _run_loops(settings: Settings, args: argparse.Namespace) -> int:
    """Refused messages are listed and the others stored: a file may hold several kinds."""
    database = open_database(settings)
    counts: Counter[str] = Counter()
    try:
        for file in args.files:
            try:
                messages = read_messages(file.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                print(f"Error: {file}: {error}", file=sys.stderr)
                return 1
            for number, (topic, payload) in enumerate(messages, start=1):
                try:
                    with database.session() as session:
                        outcome = handle_loop_message(
                            session,
                            topic,
                            json.dumps(payload),
                            datetime.now(UTC),
                            site=settings.kafka_site,
                        )
                    counts[outcome.value] += 1
                except MessageError as error:
                    counts["refused"] += 1
                    if counts["refused"] <= 20:
                        print(f"{file}, message {number}: {error}", file=sys.stderr)
    finally:
        database.dispose()
    print(
        f"{counts['stored']:,} stored, {counts['older']:,} already known or older, "
        f"{counts['ignored']:,} of other windows or purposes, {counts['refused']:,} refused."
    )
    return 1 if counts["refused"] else 0


def _run_testdata(settings: Settings, args: argparse.Namespace) -> int:
    if args.testdata_command == "publish":
        config = BrokerConfig(
            args.url,
            username=args.username,
            password=os.environ.get(args.password_env) if args.password_env else None,
            ca_file=args.ca_file,
            client_id="pmp-testdata",
        )
        print(f"Publishing SIMULATED {args.what} to {config.display_url}; stop with Ctrl+C.")
        play = publish_loops if args.what == "loops" else publish_machines
        try:
            sent = play(config, seconds=args.seconds, seed=args.seed)
        except KeyboardInterrupt:
            print("Stopped.")
            return 0
        except OSError as error:
            print(f"Error: cannot reach {config.display_url} ({error})", file=sys.stderr)
            return 1
        print(f"Published {sent:,} messages.")
        return 0
    blind = getattr(args, "blind", None)
    if blind is not None and not args.events:
        print("Error: --blind needs --events: the faults are written nowhere else", file=sys.stderr)
        return 1
    fleet = FLEET if blind is None else blind_fleet(blind)
    if getattr(args, "monitored", False):
        fleet = monitored_fleet(args.seed)
    valve_fleet = VALVES if blind is None else blind_valves(blind)
    database = open_database(settings)
    end = datetime.now(UTC).replace(second=0, microsecond=0)
    try:
        if args.testdata_command == "pump-rig":
            folder = args.dir or Path(settings.artefact_dir) / "testdata" / "skab"
            fetch_rig(folder)
        with database.session() as session:
            if args.testdata_command == "machines":
                register_machines(session, Actor.system(), fleet)
            elif args.testdata_command == "valves":
                register_valves(session, Actor.system(), valve_fleet)
            else:
                register_test_equipment(session, Actor.system())
        if args.testdata_command == "pump-rig":
            loaded = load_rig(database, folder, end)
        elif args.testdata_command == "machines":
            seed = args.seed if blind is None else blind
            loaded = load_machines(database, fleet, end, args.days, seed)
            with database.session() as session:
                draft_machine_models(session, Actor.system(), fleet, end, args.days)
        elif args.testdata_command == "valves":
            seed = args.seed if blind is None else blind
            loaded = load_valves(database, valve_fleet, end, args.days, seed)
            messages = valve_messages(valve_fleet, end, args.days, seed)
            count = load_loop_results(database, valve_fleet, messages, end)
            print(f"Read {count:,} loop results and instrument states.")
            if args.messages:
                lines = (json.dumps(m, separators=(",", ":")) for m in messages)
                args.messages.write_text("\n".join(lines) + "\n", encoding="utf-8")
            with database.session() as session:
                draft_valve_models(session, Actor.system(), valve_fleet, end, args.days)
        else:
            loaded = load_loops(database, end, args.days, args.seed)
    except (DataSetError, RegistryError, BackfillError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    finally:
        database.dispose()
    print(loaded.report.summary())
    if args.events:
        write_events(loaded.events, args.events)
        print(f"Wrote {len(loaded.events)} faults to {args.events}")
    return 0 if loaded.report.reconciles else 1


def _run_demo_story(settings: Settings, args: argparse.Namespace) -> int:
    database = open_database(settings)
    try:
        if args.demo_command == "models":
            files = sorted(args.folder.glob("*.json"))
            if not files:
                print(f"Error: no .json model definitions in {args.folder}", file=sys.stderr)
                return 1
            print(f"Demo models from {args.folder} ({len(files)} definitions):")
            results = setup_models(database, files, Path(settings.artefact_dir))
            return 0 if all(r.ok for r in results) else 1
        if args.hours <= 0:
            print("Error: --hours must be more than 0", file=sys.stderr)
            return 1
        print(f"Scoring the last {args.hours:g} h of data, oldest cycle first:")
        result = back_score(database, args.hours)
        if result.start is None:
            print("Nothing to score: no model in service or no data (run `pmp demo models`).")
            return 1
        print(
            f"Done: {result.cycles} cycles ({result.start:%Y-%m-%d %H:%M} to "
            f"{result.end:%H:%M} UTC), {result.scored} model cycles written, "
            f"{result.alert_changes} alert changes."
        )
        return 0
    finally:
        database.dispose()


def _run_demo(settings: Settings, args: argparse.Namespace) -> int:
    if args.demo_command in {"models", "score"}:
        return _run_demo_story(settings, args)
    if args.demo_command == "replay" and not os.environ.get(REPLAY_KEY):
        # Not an option: a command line can be read by every user of the host.
        print(f"Error: put an API key with scope 'ingest' in {REPLAY_KEY}", file=sys.stderr)
        return 2
    database = open_database(settings)
    try:
        with database.session() as session:
            tags = demo_tags(session)
        if args.demo_command == "export":
            tags = [t for t in tags if t.asset_code == args.asset]
            if not tags:
                print(
                    f"No tags registered on {args.asset}. Add the equipment and its tags first.",
                    file=sys.stderr,
                )
                return 1
        if not tags:
            print(
                "No tags registered. Import the demo registry first:\n"
                "  uv run pmp registry import ../data/demo/registry/registry.xlsx",
                file=sys.stderr,
            )
            return 1
        simulator = PlantSimulator(tags, seed=args.seed, anchor=args.anchor)
        print(
            f"SYNTHETIC demo data: {len(tags)} tags, seed {args.seed}, "
            f"story anchored at {simulator.anchor:%Y-%m-%d %H:%M} UTC"
        )
        if args.demo_command == "export":
            out = args.out or Path(f"{args.asset}-history.csv")
            end = simulator.anchor
            written = export_history(simulator, end - timedelta(days=args.days), end, out)
            print(f"Wrote {written:,} rows for {len(tags)} tags to {out}")
            print(f"Upload it on Setup > Historical data, source {tags[0].source}.")
            return 0
        if args.demo_command == "history":
            last: dict[str, float] = {}

            def show(stage: str, percent: float) -> None:
                if percent - last.get(stage, -100) >= 10 or percent >= 100:
                    last[stage] = percent
                    print(f"  {stage:<22} {percent:5.1f} %", flush=True)

            reports = load_history(
                database,
                simulator,
                days=args.days,
                work_dir=Path(settings.artefact_dir) / "demo",
                on_progress=show,
            )
            for source, report in reports.items():
                print(f"[{source}]")
                print(report.summary())
            return 0 if all(r.reconciles for r in reports.values()) else 1
        stats = replay(
            simulator,
            url=args.url.rstrip("/") + "/api/v1/ingest/samples",
            key=os.environ[REPLAY_KEY],
            start=args.start,
            speed=args.speed,
            minutes=args.minutes,
        )
        print(
            f"Replay finished: {stats.minutes} minutes, {stats.accepted} samples accepted, "
            f"{stats.rejected} rejected, {stats.failed_batches} failed batches"
        )
        return 0 if stats.failed_batches == 0 else 1
    except urllib.error.URLError as error:  # refused, not an HTTP error response
        print(
            f"Error: cannot reach {args.url} ({error.reason}). Is the web role running "
            "(`make web` in another terminal)?",
            file=sys.stderr,
        )
        return 1
    except KeyboardInterrupt:
        print("Stopped.")
        return 0
    finally:
        database.dispose()


def main(argv: Sequence[str] | None = None) -> None:
    args = build_parser().parse_args(_attach_relative_times(sys.argv[1:] if argv is None else argv))
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)

    if args.command == "migrate":
        _migrate(settings)
    elif args.command == "upgrade-check":
        sys.exit(_run_upgrade_check(settings))
    elif args.command == "backup":
        sys.exit(_run_backup(settings, args))
    elif args.command == "restore":
        sys.exit(_run_restore(settings, args))
    elif args.command == "restore-series":
        sys.exit(_run_restore_series(settings, args))
    elif args.command == "web":
        _run_web(settings, args)
    elif args.command == "content":
        sys.exit(_run_content(settings))
    elif args.command == "worker":
        _run_worker(settings)
    elif args.command == "registry" and args.registry_command == "import":
        sys.exit(_run_registry_import(settings, args))
    elif args.command == "loops":
        sys.exit(_run_loops(settings, args))
    elif args.command == "testdata":
        sys.exit(_run_testdata(settings, args))
    elif args.command == "history":
        sys.exit(_run_history(settings, args))
    elif args.command == "ingest" and args.ingest_command == "backfill":
        sys.exit(_run_backfill(settings, args))
    elif args.command == "ingest" and args.ingest_command == "grace":
        sys.exit(_run_grace(settings, args))
    elif args.command == "dq":
        sys.exit(_run_dq(settings, args))
    elif args.command == "algorithms":
        sys.exit(_run_algorithms())
    elif args.command == "model":
        sys.exit(_run_model(settings, args))
    elif args.command == "score":
        sys.exit(_run_score(settings, args))
    elif args.command == "health":
        sys.exit(_run_health(settings, args))
    elif args.command == "alert":
        sys.exit(_run_alert(settings, args))
    elif args.command == "demo":
        sys.exit(_run_demo(settings, args))
    elif args.command == "retention":
        sys.exit(_run_retention(settings, args))
    elif args.command == "library":
        sys.exit(_run_library(settings, args))
    elif args.command == "diagnose":
        sys.exit(_run_diagnose(settings, args))
    elif args.command == "template":
        sys.exit(_run_template(settings, args))
    elif args.command == "notify":
        sys.exit(_run_notify(settings, args))
    elif args.command == "forecast":
        sys.exit(_run_forecast(settings, args))
    elif args.command == "evaluate":
        sys.exit(_run_evaluate(settings, args))
    elif args.command == "compare":
        sys.exit(_run_compare(settings, args))
    elif args.command == "audit":
        sys.exit(_run_audit(settings, args))
    elif args.command == "user":
        sys.exit(_run_user(settings, args))
    elif args.command == "apikey":
        sys.exit(_run_apikey(settings, args))


if __name__ == "__main__":
    main()
