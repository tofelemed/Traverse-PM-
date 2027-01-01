"""calculated.

Values PMP calculates from measured tags with a fixed library of engineering formulas: the
efficiency of a pump, the polytropic head of a compressor, the heat transfer of a boiler, the
flow coefficient of a valve. Each is an ordinary tag, so everything built on tags takes it.

Public interface of the module (ARC-001 §4.1). Other modules may import only
what this file exports, never the module's internal files.
"""

from pmp.calculated.domain import (
    MAX_POINTS,
    RUNNING_ABOVE,
    CalculationError,
    Choice,
    Constant,
    Curve,
    Formula,
    Input,
)
from pmp.calculated.formulas import FORMULAS, GROUPS, get_formula
from pmp.calculated.service import (
    CALCULATE_JOB,
    CalculatedSpec,
    CalculatedView,
    Preview,
    calculated_from,
    change_calculated,
    create_calculated,
    get_calculated,
    list_calculated,
    made_from_calculated,
    preview,
    remove_calculated,
)
from pmp.calculated.worker import (
    calculate_due,
    calculated_graces,
    make_past_handler,
)
from pmp.calculated.worker import install as _install_listener
from pmp.registry import set_calculation_check

set_calculation_check(calculated_from)  # an input of a calculated value is in use
_install_listener()

__all__ = [
    "CALCULATE_JOB",
    "FORMULAS",
    "GROUPS",
    "MAX_POINTS",
    "RUNNING_ABOVE",
    "CalculatedSpec",
    "CalculatedView",
    "CalculationError",
    "Choice",
    "Constant",
    "Curve",
    "Formula",
    "Input",
    "Preview",
    "calculate_due",
    "calculated_from",
    "calculated_graces",
    "change_calculated",
    "create_calculated",
    "get_calculated",
    "get_formula",
    "list_calculated",
    "made_from_calculated",
    "make_past_handler",
    "preview",
    "remove_calculated",
]
