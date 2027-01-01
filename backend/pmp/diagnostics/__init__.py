"""diagnostics.

Signal contributions, failure-mode signature matching and similar cases.

Public interface of the module (ARC-001 §4.1). Other modules may import only
what this file exports, never the module's internal files.
"""

from pmp.diagnostics.domain import (
    DEFAULT_Z_REF,
    Direction,
    LibraryError,
    LikelyCause,
    ModeMatch,
    ModeSpec,
    Reading,
    Symptom,
    SymptomMatch,
    SymptomResult,
    agreement,
    check_mode,
    largest_deviation,
    likely_cause,
    match_mode,
    rank,
)
from pmp.diagnostics.service import (
    LIBRARY_FORMAT,
    LIBRARY_KIND,
    Diagnosis,
    LibraryItem,
    LibraryReport,
    ModeDiagnosis,
    ModeView,
    diagnose,
    export_library,
    import_library,
    list_modes,
    mode_from_dict,
    mode_history,
    mode_to_dict,
    retire_mode,
    save_mode,
)

__all__ = [
    "DEFAULT_Z_REF",
    "LIBRARY_FORMAT",
    "LIBRARY_KIND",
    "Diagnosis",
    "Direction",
    "LibraryError",
    "LibraryItem",
    "LibraryReport",
    "LikelyCause",
    "ModeDiagnosis",
    "ModeMatch",
    "ModeSpec",
    "ModeView",
    "Reading",
    "Symptom",
    "SymptomMatch",
    "SymptomResult",
    "agreement",
    "check_mode",
    "diagnose",
    "export_library",
    "import_library",
    "largest_deviation",
    "likely_cause",
    "list_modes",
    "match_mode",
    "mode_from_dict",
    "mode_history",
    "mode_to_dict",
    "rank",
    "retire_mode",
    "save_mode",
]
