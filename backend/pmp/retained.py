"""What the nightly clean-up looks after, gathered from the modules that own it (ARC §4:
core never names another module's tables)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from pmp.alerting import ALERT_RECORDS
from pmp.cases import CASE_RECORDS
from pmp.core import KeptPeriod, RetainedFiles, RetainedFolders, RetainedRecords, RetentionPlan
from pmp.ingestion import SAMPLES, series_name
from pmp.loops import INSTRUMENT_CONDITION_RECORDS, LOOP_RESULT_RECORDS
from pmp.modelling import training_data_in_service
from pmp.notifications import NOTIFICATION_RECORDS
from pmp.prognostics import FORECAST_RECORDS
from pmp.scoring import SCORE_TABLES

REJECT_RECORDS = RetainedRecords("rejects", "reject_log", "received_at")
# The function never removes an entry younger than seven years (migration 0054).
AUDIT_RECORDS = RetainedRecords(
    "audit", "audit_log", "ts", remove_with="pmp_remove_old_audit_entries"
)
# What only grows otherwise. The last good backup stays, whatever its age.
WORK_RECORDS = (
    RetainedRecords("work", "job", "finished_at"),
    RetainedRecords("work", "user_session", "last_seen_at"),
    RetainedRecords("work", "unmapped_tag", "last_seen"),
    RetainedRecords(
        "work",
        "backup_run",
        "finished_at",
        "id <> (SELECT coalesce(max(id), 0) FROM backup_run WHERE status = 'succeeded')",
    ),
)


def _training_data(session: Session) -> list[KeptPeriod]:
    return [
        KeptPeriod(SAMPLES.raw, series_name(d.tag_id), d.start, d.end)
        for d in training_data_in_service(session)
    ]


def retention_plan(artefact_dir: Path) -> RetentionPlan:
    return RetentionPlan(
        tables=(SAMPLES,),
        scores=SCORE_TABLES,
        kept=_training_data,
        records=(
            FORECAST_RECORDS,
            ALERT_RECORDS,
            CASE_RECORDS,
            NOTIFICATION_RECORDS,
            LOOP_RESULT_RECORDS,
            INSTRUMENT_CONDITION_RECORDS,
            REJECT_RECORDS,
            *WORK_RECORDS,
            AUDIT_RECORDS,
        ),
        files=(RetainedFiles("uploads", Path(artefact_dir) / "uploads"),),
        folders=(RetainedFolders(Path(artefact_dir) / "cases", "case"),),
    )
