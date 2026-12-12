"""Parametric, dimensioned mechanical parts and reference mechanisms."""

# Import the finite list of generators to populate the registry.
from . import conveyor, engines, gears, housings, parts, robots  # noqa: F401
from ._common import build, catalog, kinematics
from .fasteners import fastener_catalog, fastener_schedule
from .housings import sheet_blanks

__all__ = ["build", "catalog", "kinematics", "sheet_blanks", "fastener_catalog", "fastener_schedule"]
