"""Optional, host-side solver integration contract. No auto-loading or MCP plugin dispatch."""

from pathlib import Path
from typing import Literal, Protocol

from pydantic import Field

from .ir import Strict


class Study(Strict):
    physics: Literal["static", "thermal", "fluid", "modal"]
    component: str
    material_properties_si: dict[str, float]
    # Named boundary conditions use semantic face selectors. All values are SI.
    boundaries: dict[str, dict]
    element_size_m: float = Field(gt=0)


class StudyResult(Strict):
    solver: str
    version: str
    converged: bool
    residual: float = Field(ge=0)
    quantities_si: dict[str, float]
    warnings: list[str]


class Solver(Protocol):
    def solve(self, step: Path, study: Study) -> StudyResult:
        """Implementations must document mesh convergence and reference-case validation."""
        ...
