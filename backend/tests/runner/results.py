"""Result types shared by the executor, the audit and the report."""

from dataclasses import dataclass
from typing import Literal

from .context import StepResult

Status = Literal["passed", "failed", "timeout", "skipped"]


@dataclass(frozen=True, eq=True, slots=True)
class ScenarioResult:
    name: str
    status: Status
    duration_s: float
    exclusive: bool
    steps: tuple[StepResult, ...] = ()
    failing_step: str | None = None
    error: str | None = None
