"""What the nightly clean-up looks after, gathered from the modules that own it (ARC §4:
core never names another module's tables)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from pmp.alerting import ALERT_RECORDS
from pmp.cases import CASE_RECORDS
from pmp.core import KeptPeriod, RetainedFiles, RetainedRecords, RetentionPlan
from pmp.ingestion import SAMPLES, series_name
from pmp.loops import INSTRUMENT_CONDITION_RECORDS, LOOP_RESULT_RECORDS
from pmp.modelling import training_data_in_service
from pmp.notifications import NOTIFICATION_RECORDS
from pmp.prognostics import FORECAST_RECORDS
from pmp.scoring import SCORE_TABLES

REJECT_RECORDS = RetainedRecords("rejects", "reject_log", "received_at")
AUDIT_RECORDS = RetainedRecords("audit", "audit_log", "ts")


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
            AUDIT_RECORDS,
        ),
        files=(RetainedFiles("uploads", Path(artefact_dir) / "uploads"),),
    )
