"""Predictive Maintenance Platform (PMP) back end."""

import os
from importlib.metadata import version

__version__ = version("pmp")  # set in pyproject.toml, nowhere else

# The commit an image was built from (deploy/Dockerfile); empty when run from the source.
REVISION = os.environ.get("PMP_REVISION", "")
