"""modelling.

Model definitions, training-data assembly, cleansing, algorithms, plug-in registry, validation,
artefacts and lifecycle.

Public interface of the module (ARC-001 §4.1). Other modules may import only
what this file exports, never the module's internal files.
"""

from pmp.modelling.acceptance import (
    FalseAlertEstimate,
    LimitSuggestion,
    RuleCount,
    RuleShape,
    count_on,
    estimate_false_alerts,
    require_acceptance,
    suggest_limits,
)
from pmp.modelling.algorithms.checks import ContractReport, check_detector
from pmp.modelling.algorithms.contract import Detector, DetectorError
from pmp.modelling.algorithms.median import MedianDetector
from pmp.modelling.algorithms.registry import (
    DEFAULT_DETECTOR,
    ENTRY_POINT_GROUP,
    DetectorInfo,
    available_detectors,
    default_detector,
    get_detector,
)
from pmp.modelling.artefacts import ArtefactError
from pmp.modelling.comparisons import SavedComparison, list_comparisons, save_comparison
from pmp.modelling.definitions import (
    MIN_SENSORS,
    ModelDefinition,
    ModelError,
    Period,
    SensorChoice,
    VersionStatus,
    check_definition,
    definition_from_dict,
)
from pmp.modelling.duty import outside_duty
from pmp.modelling.expressions import Expression, ExpressionError, parse_expression
from pmp.modelling.lifecycle import (
    Action,
    ActiveVersion,
    DeployCheck,
    ModelDeployed,
    ModelStatusChanged,
    ShadowVersion,
    change_status,
    list_active_versions,
    list_shadow_versions,
)
from pmp.modelling.loading import LoadedModel, ModelCache, load_version
from pmp.modelling.reviews import (
    ReviewAction,
    ReviewSource,
    ReviewView,
    list_reviews,
    open_review_counts,
    request_review,
    request_sensor_review,
    resolve_review,
)
from pmp.modelling.reviews import install as _install_review_listener
from pmp.modelling.scaling import (
    RANGE_FLOOR,
    SIGMA_FLOOR,
    ScaleError,
    SensorScale,
    scale_with_floors,
)
from pmp.modelling.service import (
    TRAIN_JOB,
    ModelSensorView,
    ModelView,
    SensorUse,
    TrainingDataPreview,
    VersionView,
    asset_path,
    find_model,
    get_model,
    get_model_by_id,
    list_models,
    make_training_failure_handler,
    make_training_handler,
    model_asset_code,
    model_assets,
    model_of_version,
    preview_training_data,
    run_training,
    save_draft,
    start_training,
    version_numbers,
)
from pmp.modelling.tag_guard import install as _install_tag_guard
from pmp.modelling.templates import (
    AssetResult,
    TemplateDraft,
    TemplateView,
    apply_template,
    delete_template,
    get_template,
    list_templates,
    save_template,
    template_from_dict,
    template_from_version,
)
from pmp.modelling.templates import Outcome as TemplateOutcome
from pmp.modelling.training import TrainingError
from pmp.modelling.training_data import TrainingData, training_data_in_service
from pmp.modelling.trials import Candidate, Trial, run_trials
from pmp.modelling.validation import MAX_FALSE_PER_WEEK, alert_raises

__all__ = [
    "DEFAULT_DETECTOR",
    "ENTRY_POINT_GROUP",
    "MAX_FALSE_PER_WEEK",
    "MIN_SENSORS",
    "RANGE_FLOOR",
    "SIGMA_FLOOR",
    "TRAIN_JOB",
    "Action",
    "ActiveVersion",
    "ArtefactError",
    "AssetResult",
    "Candidate",
    "ContractReport",
    "DeployCheck",
    "Detector",
    "DetectorError",
    "DetectorInfo",
    "Expression",
    "ExpressionError",
    "FalseAlertEstimate",
    "LimitSuggestion",
    "LoadedModel",
    "MedianDetector",
    "ModelCache",
    "ModelDefinition",
    "ModelDeployed",
    "ModelError",
    "ModelSensorView",
    "ModelStatusChanged",
    "ModelView",
    "Period",
    "ReviewAction",
    "ReviewSource",
    "ReviewView",
    "RuleCount",
    "RuleShape",
    "SavedComparison",
    "ScaleError",
    "SensorChoice",
    "SensorScale",
    "SensorUse",
    "ShadowVersion",
    "TemplateDraft",
    "TemplateOutcome",
    "TemplateView",
    "TrainingData",
    "TrainingDataPreview",
    "TrainingError",
    "Trial",
    "VersionStatus",
    "VersionView",
    "alert_raises",
    "apply_template",
    "asset_path",
    "available_detectors",
    "change_status",
    "check_definition",
    "check_detector",
    "count_on",
    "default_detector",
    "definition_from_dict",
    "delete_template",
    "estimate_false_alerts",
    "find_model",
    "get_detector",
    "get_model",
    "get_model_by_id",
    "get_template",
    "list_active_versions",
    "list_comparisons",
    "list_models",
    "list_reviews",
    "list_shadow_versions",
    "list_templates",
    "load_version",
    "make_training_failure_handler",
    "make_training_handler",
    "model_asset_code",
    "model_assets",
    "model_of_version",
    "open_review_counts",
    "outside_duty",
    "parse_expression",
    "preview_training_data",
    "request_review",
    "request_sensor_review",
    "require_acceptance",
    "resolve_review",
    "run_training",
    "run_trials",
    "save_comparison",
    "save_draft",
    "save_template",
    "scale_with_floors",
    "start_training",
    "suggest_limits",
    "template_from_dict",
    "template_from_version",
    "training_data_in_service",
    "version_numbers",
]

_install_tag_guard()
_install_review_listener()
