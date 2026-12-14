"""Result types shared by the executor, the audit and the report."""

from typing import Literal

from forecastbox.utility.structural import frozendc

from .context import StepResult

Status = Literal["passed", "failed", "timeout", "skipped"]


@frozendc
class ScenarioResult:
    name: str
    status: Status
    duration_s: float
    exclusive: bool
    steps: tuple[StepResult, ...] = ()
    failing_step: str | None = None
    error: str | None = None
