"""Alert rule services: set and list a model's rules (FR-ALM-01, UC-05 step 9).

Rules belong to the model, not to a version, so the active limits stay editable after a
version is Validated (implementation plan, decision on alert limits). Every created,
changed or removed rule is audited.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pmp.alerting.alerts import close_rule_alerts
from pmp.alerting.domain import (
    DEFAULT_SENSOR_ALERT,
    DEFAULT_SENSOR_WARNING,
    AlertRuleError,
    AlertRuleSpec,
    RuleKind,
)
from pmp.alerting.models import AlertRule
from pmp.core import Actor, Permission, audit_change, authorize
from pmp.modelling import (
    FalseAlertEstimate,
    LimitSuggestion,
    ModelError,
    RuleShape,
    asset_path,
    estimate_false_alerts,
    get_model_by_id,
    require_acceptance,
    suggest_limits,
    up_to_three_figures,
)

_FIELDS = (
    "warning",
    "alert",
    "persistence_n",
    "persistence_m",
    "on_delay_s",
    "deadband",
    "clear_cycles",
    "enabled",
)


@dataclass(frozen=True)
class AlertRuleView:
    id: int
    model_id: int
    spec: AlertRuleSpec


def _spec(row: AlertRule) -> AlertRuleSpec:
    return AlertRuleSpec(
        kind=RuleKind(row.kind),
        tag_id=row.tag_id,
        **{name: getattr(row, name) for name in _FIELDS},
    )


def _snapshot(spec: AlertRuleSpec) -> dict[str, Any]:
    data = asdict(spec)
    data["kind"] = spec.kind.value
    return data


def list_alert_rules(session: Session, model_id: int) -> list[AlertRuleView]:
    """The DI rule first, then sensor rules by tag."""
    rows = session.scalars(
        select(AlertRule)
        .where(AlertRule.model_id == model_id)
        .order_by(AlertRule.kind, AlertRule.tag_id)
    ).all()
    return [AlertRuleView(r.id, r.model_id, _spec(r)) for r in rows]


def di_alert_limits(session: Session, model_ids: Iterable[int]) -> dict[int, float]:
    """The alert limit of each model's Deviation Index; models without a rule are left out."""
    rows = session.execute(
        select(AlertRule.model_id, AlertRule.alert).where(
            AlertRule.kind == RuleKind.DI.value, AlertRule.model_id == func.any(list(model_ids))
        )
    ).all()
    return {int(m): float(limit) for m, limit in rows}


def set_alert_rules(
    session: Session,
    actor: Actor,
    model_id: int,
    rules: Sequence[AlertRuleSpec],
    *,
    needs_approval: bool = False,
) -> list[AlertRuleView]:
    """Replace a model's rules: create, change or remove so they match `rules`.

    `needs_approval` (PMP_MODEL_APPROVAL): the limits of a model in service change only with
    a second engineer's approval (pmp.alerting.approval), so a change here is refused."""
    try:
        model = get_model_by_id(session, model_id)
    except ModelError as error:
        raise AlertRuleError(str(error)) from None
    authorize(
        actor,
        Permission.MODELS,
        asset_path(session, model.asset_code),
        what=f"alert limits on {model.asset_code}",
    )
    keys = [r.key for r in rules]
    if sum(1 for r in rules if r.kind is RuleKind.DI) > 1:
        raise AlertRuleError("A model has at most one DI rule")
    if len(set(keys)) != len(keys):
        raise AlertRuleError("Two sensor rules for the same tag")
    sensors = {s.tag_id: s.source_name for s in model.latest.sensors}
    foreign = [r.tag_id for r in rules if r.kind is RuleKind.SENSOR and r.tag_id not in sensors]
    if foreign:
        raise AlertRuleError(f"Sensor rules on tags that are not model sensors: {foreign}")

    existing = {
        (RuleKind(r.kind), r.tag_id): r
        for r in session.scalars(select(AlertRule).where(AlertRule.model_id == model_id)).all()
    }
    wanted = {r.key: r for r in rules}
    live = model.in_service
    if needs_approval and live is not None and wanted != {k: _spec(r) for k, r in existing.items()}:
        raise AlertRuleError(
            f"Version {live.version} is in service: its alert limits change only with the "
            "approval of a second engineer. Request it for that version"
        )

    def audit(action: str, key: tuple[RuleKind, int | None], before: Any, after: Any) -> None:
        kind, tag_id = key
        entity_id = f"{model_id}:{kind.value}" + (f":{tag_id}" if tag_id is not None else "")
        audit_change(
            session,
            actor,
            entity="alert_rule",
            entity_id=entity_id,
            action=action,
            before=before,
            after=after,
        )

    now = datetime.now(UTC)
    for key, row in existing.items():
        if key not in wanted:
            close_rule_alerts(session, [row.id], actor, now, "alert rule removed")
            audit("remove", key, _snapshot(_spec(row)), None)
            session.delete(row)
        elif row.enabled and not wanted[key].enabled:
            close_rule_alerts(session, [row.id], actor, now, "alert rule switched off")
    for key, spec in wanted.items():
        current = existing.get(key)
        if current is None:
            session.add(
                AlertRule(
                    model_id=model_id,
                    kind=spec.kind.value,
                    tag_id=spec.tag_id,
                    **{name: getattr(spec, name) for name in _FIELDS},
                )
            )
            audit("create", key, None, _snapshot(spec))
        elif _spec(current) != spec:
            before = _snapshot(_spec(current))
            for name in _FIELDS:
                setattr(current, name, getattr(spec, name))
            audit("update", key, before, _snapshot(spec))
    session.flush()
    return list_alert_rules(session, model_id)


def require_di_rule(session: Session, model_id: int, version_id: int) -> None:
    """Deploy check: the Health Score needs the DI alert limit (DIref = 2 x alert)."""
    rules = list_alert_rules(session, model_id)
    if not any(r.spec.kind is RuleKind.DI and r.spec.enabled for r in rules):
        raise ModelError(
            "Set the DI alert rule first: the Health Score is measured against its alert limit"
        )


def rule_shape(spec: AlertRuleSpec) -> RuleShape:
    return RuleShape(
        warning=spec.warning,
        persistence_n=spec.persistence_n,
        persistence_m=spec.persistence_m,
        deadband=spec.deadband,
        clear_cycles=spec.clear_cycles,
        tag_id=spec.tag_id if spec.kind is RuleKind.SENSOR else None,
    )


def estimate_rules(
    session: Session, version_id: int, specs: Sequence[AlertRuleSpec]
) -> FalseAlertEstimate:
    """The false alerts the enabled rules would raise on the version's hold-out, in all
    and per rule (PHI-001 §7.6): what the limits screen shows and the deploy check uses."""
    return estimate_false_alerts(session, version_id, [rule_shape(s) for s in specs if s.enabled])


def suggest_rules(
    session: Session, version_id: int, specs: Sequence[AlertRuleSpec]
) -> tuple[list[AlertRuleSpec], LimitSuggestion]:
    """The rules with their warning limits raised just enough to meet PHI-001 §7.6. An
    alert limit rises with its warning, keeping their ratio, so it stays above it."""
    enabled = [s for s in specs if s.enabled]
    suggestion = suggest_limits(session, version_id, [rule_shape(s) for s in enabled])
    raised = dict(zip((id(s) for s in enabled), suggestion.warnings, strict=True))
    out = []
    for spec in specs:
        warning = raised.get(id(spec), spec.warning)
        if warning == spec.warning:
            out.append(spec)
            continue
        alert = max(spec.alert, up_to_three_figures(warning * spec.alert / spec.warning))
        out.append(replace(spec, warning=warning, alert=alert))
    return out, suggestion


def require_false_alert_acceptance(session: Session, model_id: int, version_id: int) -> None:
    """Deploy check (PHI-001 §7.6): at most one estimated false alert per model-week on the
    version's hold-out, with the DI and sensor rules it is deployed with."""
    specs = [r.spec for r in list_alert_rules(session, model_id)]
    require_acceptance(estimate_rules(session, version_id, specs))


# Every route that deploys runs these, in order.
DEPLOY_CHECKS = (require_di_rule, require_false_alert_acceptance)


def rules_from_dict(raw: object, sensor_ids: Mapping[str, int]) -> list[AlertRuleSpec]:
    """The alert_rules part of a model definition (file or API): {"di": {...},
    "sensors": [{"tag": source name, ...}]}. `sensor_ids` maps the model's sensors."""
    if raw is None:
        return []
    if not isinstance(raw, dict):
        raise AlertRuleError("alert_rules must be an object")
    options = (
        "persistence_n",
        "persistence_m",
        "on_delay_s",
        "deadband",
        "clear_cycles",
        "enabled",
    )

    def extra(rule: dict[str, object]) -> dict[str, object]:
        return {k: rule[k] for k in options if k in rule}

    rules: list[AlertRuleSpec] = []
    try:
        if raw.get("di") is not None:
            di = raw["di"]
            rules.append(
                AlertRuleSpec(
                    RuleKind.DI,
                    float(di["warning"]),
                    float(di["alert"]),
                    **extra(di),  # type: ignore[arg-type]
                )
            )
        # PHI-001 §7.6, §16: sensor |z| warning 3 and alert 5 by default, on every model
        # sensor, unless the definition lists its sensor rules (an empty list: none).
        listed = raw.get("sensors")
        if listed is None:
            listed = [{"tag": name} for name in sensor_ids]
        for rule in listed:
            name = str(rule["tag"])
            if name not in sensor_ids:
                raise AlertRuleError(f"Sensor rule on {name}, which is not a model sensor")
            rules.append(
                AlertRuleSpec(
                    RuleKind.SENSOR,
                    float(rule.get("warning", DEFAULT_SENSOR_WARNING)),
                    float(rule.get("alert", DEFAULT_SENSOR_ALERT)),
                    tag_id=sensor_ids[name],
                    **extra(rule),  # type: ignore[arg-type]
                )
            )
    except (KeyError, TypeError, ValueError) as error:
        if isinstance(error, AlertRuleError):
            raise
        raise AlertRuleError(f"alert_rules is malformed: {error}") from None
    return rules


def template_rules_setter(
    actor: Actor, needs_approval: bool = False
) -> Callable[[Session, int, Mapping[str, Any], Mapping[str, int]], None]:
    """Sets a model template's alert rules on each model it creates (UC-07 step 3); a
    refused rule is reported as a model error, so the asset is skipped."""

    def set_rules(
        session: Session, model_id: int, rules: Mapping[str, Any], tag_ids: Mapping[str, int]
    ) -> None:
        try:
            set_alert_rules(
                session,
                actor,
                model_id,
                rules_from_dict(dict(rules), tag_ids),
                needs_approval=needs_approval,
            )
        except AlertRuleError as error:
            raise ModelError(f"alert rules: {error}") from None

    return set_rules
