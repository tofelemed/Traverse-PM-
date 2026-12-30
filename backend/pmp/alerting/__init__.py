"""alerting.

Alert rules, persistence, ISA-18.2 lifecycle, shelving, priority and KPIs.

Public interface of the module (ARC-001 §4.1). Other modules may import only
what this file exports, never the module's internal files.
"""

from pmp.alerting.alerts import (
    MAX_SHELVE,
    RANKED,
    SORTS,
    AlertChanged,
    AlertEventView,
    AlertQuery,
    AlertView,
    acknowledge,
    acknowledge_with_case,
    active_sensor_alerts,
    alert_counts,
    alert_events_since,
    alert_history,
    alerts_raised_since,
    cleared_times,
    evaluate_cycle,
    expire_shelves,
    get_alert,
    get_alerts,
    get_priority_matrix,
    last_alert_event_id,
    list_alerts,
    open_alerts_by_model,
    persistence,
    rule_states,
    search_alerts,
    set_priority,
    shelve,
    sync_out_of_service,
    unshelve,
)
from pmp.alerting.approval import (
    ApprovalView,
    apply_approval,
    approve_version,
    cannot_approve,
    request_approval,
    version_approvals,
)
from pmp.alerting.domain import (
    DEFAULT_SENSOR_ALERT,
    DEFAULT_SENSOR_WARNING,
    AlertRuleError,
    AlertRuleSpec,
    RuleKind,
)
from pmp.alerting.engine import AlertError, AlertState, Severity, replay
from pmp.alerting.service import (
    DEPLOY_CHECKS,
    AlertRuleView,
    estimate_rules,
    list_alert_rules,
    require_di_rule,
    require_false_alert_acceptance,
    rules_from_dict,
    set_alert_rules,
    suggest_rules,
    template_rules_setter,
)
from pmp.core import RetainedRecords

# Closed alerts past their period; alerts still in a case are kept with the case.
ALERT_RECORDS = RetainedRecords(
    "alerts", "alert", "closed_at", "id NOT IN (SELECT alert_id FROM case_alert)"
)

__all__ = [
    "ALERT_RECORDS",
    "DEFAULT_SENSOR_ALERT",
    "DEFAULT_SENSOR_WARNING",
    "DEPLOY_CHECKS",
    "MAX_SHELVE",
    "RANKED",
    "SORTS",
    "AlertChanged",
    "AlertError",
    "AlertEventView",
    "AlertQuery",
    "AlertRuleError",
    "AlertRuleSpec",
    "AlertRuleView",
    "AlertState",
    "AlertView",
    "ApprovalView",
    "RuleKind",
    "Severity",
    "acknowledge",
    "acknowledge_with_case",
    "active_sensor_alerts",
    "alert_counts",
    "alert_events_since",
    "alert_history",
    "alerts_raised_since",
    "apply_approval",
    "approve_version",
    "cannot_approve",
    "cleared_times",
    "estimate_rules",
    "evaluate_cycle",
    "expire_shelves",
    "get_alert",
    "get_alerts",
    "get_priority_matrix",
    "last_alert_event_id",
    "list_alert_rules",
    "list_alerts",
    "open_alerts_by_model",
    "persistence",
    "replay",
    "request_approval",
    "require_di_rule",
    "require_false_alert_acceptance",
    "rule_states",
    "rules_from_dict",
    "search_alerts",
    "set_alert_rules",
    "set_priority",
    "shelve",
    "suggest_rules",
    "sync_out_of_service",
    "template_rules_setter",
    "unshelve",
    "version_approvals",
]
