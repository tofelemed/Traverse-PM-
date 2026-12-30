"""The registry's tag guard, answered from the models (PHI-001 §5.3, §7).

A tag that models in service read may not move to other equipment, and a change of its
unit makes their learnt behaviour meaningless, so each such model gets a request to
retrain. The registry calls these through the hook it exposes, so every route that
changes a tag is guarded without the registry depending on modelling.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from pmp.core import Actor
from pmp.modelling.definitions import VersionStatus
from pmp.modelling.models import ModelSensor, ModelVersion
from pmp.modelling.reviews import ReviewAction, ReviewSource, request_review
from pmp.modelling.service import get_model_by_id
from pmp.registry import TagGuard, set_tag_guard

IN_SERVICE = (VersionStatus.DEPLOYED.value, VersionStatus.PAUSED.value)


def _versions_using(session: Session, tag_id: int) -> list[ModelVersion]:
    return list(
        session.scalars(
            select(ModelVersion)
            .join(ModelSensor, ModelSensor.version_id == ModelVersion.id)
            .where(ModelSensor.tag_id == tag_id, ModelVersion.status.in_(IN_SERVICE))
            .order_by(ModelVersion.model_id, ModelVersion.version)
        )
    )


def models_in_service(session: Session, tag_id: int) -> list[str]:
    """One label per model version in service that reads the tag: "AG-101 / main v2"."""
    labels = []
    for version in _versions_using(session, tag_id):
        model = get_model_by_id(session, version.model_id)
        labels.append(f"{model.asset_code} / {model.name} v{version.version}")
    return labels


def unit_changed(session: Session, actor: Actor, tag_id: int, old: str, new: str) -> None:
    """Open a retrain request on every model in service that reads the tag."""
    now = datetime.now(UTC)
    for model_id in sorted({v.model_id for v in _versions_using(session, tag_id)}):
        request_review(
            session,
            actor,
            model_id,
            f"The unit of a sensor it uses changed from {old or 'none'} to {new or 'none'}; "
            "retrain the model on data in the new unit.",
            now=now,
            action=ReviewAction.RETRAIN,
            source=ReviewSource.USER,
            permission=None,
        )


def install() -> None:
    set_tag_guard(TagGuard(models_in_service=models_in_service, unit_changed=unit_changed))
