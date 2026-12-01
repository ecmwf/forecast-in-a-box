"""Scenario contract: the `ScenarioSpec` declared by each scenario module and the structured docstring header."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from .context import ScenarioContext

ROLES = frozenset({"user", "admin"})


@dataclass(frozen=True, eq=True, slots=True)
class ScenarioSpec:
    """Declaration exposed by a scenario module as `SPEC`.

    `exclusive` scenarios run alone, after all shared ones. `roles` lists the authenticated clients the context
    provides. `timeout_s` is the deadline of the whole scenario.
    """

    name: str
    timeout_s: float
    roles: frozenset[str] = frozenset({"user"})
    tags: frozenset[str] = frozenset()
    exclusive: bool = False


@dataclass(frozen=True, eq=True, slots=True)
class ScenarioHeader:
    journey: str
    actors: frozenset[str]
    class_: Literal["shared", "exclusive"]
    covers: tuple[str, ...]
    not_here: str


ScenarioFn = Callable[["ScenarioContext"], None]

HEADER_KEYS = ("Journey", "Actors", "Class", "Covers", "Not here")
_KEY_RE = re.compile(r"^(" + "|".join(HEADER_KEYS) + r"):\s*(.*)$")
_ACTORS = frozenset({"user", "admin", "anonymous"})


class HeaderError(ValueError):
    pass


def parse_header(docstring: str | None) -> ScenarioHeader:
    """Parses the module docstring of a scenario. Each key starts a line, continuation lines are indented."""
    if not docstring:
        raise HeaderError("missing module docstring")
    fields: dict[str, str] = {}
    current: str | None = None
    for line in docstring.splitlines():
        match = _KEY_RE.match(line)
        if match:
            current = match.group(1)
            if current in fields:
                raise HeaderError(f"duplicate key {current!r}")
            fields[current] = match.group(2).strip()
        elif current is not None and line[:1] in (" ", "\t") and line.strip():
            fields[current] += " " + line.strip()
        elif not line.strip():
            current = None
    missing = [k for k in HEADER_KEYS if not fields.get(k)]
    if missing:
        raise HeaderError(f"missing or empty header keys: {missing}")

    actors = frozenset(a.strip() for a in fields["Actors"].split(",") if a.strip())
    unknown_actors = actors - _ACTORS
    if unknown_actors:
        raise HeaderError(f"unknown actors {sorted(unknown_actors)}, allowed: {sorted(_ACTORS)}")
    class_name = fields["Class"]
    class_: Literal["shared", "exclusive"]
    if class_name == "shared":
        class_ = "shared"
    elif class_name == "exclusive":
        class_ = "exclusive"
    else:
        raise HeaderError(f"Class must be shared or exclusive, got {class_name!r}")
    covers = tuple(c.strip() for c in fields["Covers"].split(",") if c.strip())
    return ScenarioHeader(journey=fields["Journey"], actors=actors, class_=class_, covers=covers, not_here=fields["Not here"])


def check_consistent(spec: ScenarioSpec, header: ScenarioHeader) -> list[str]:
    """Returns the disagreements between the machine-read spec and the human-read header."""
    errors = []
    if not spec.roles <= ROLES:
        errors.append(f"SPEC.roles has unknown roles {sorted(spec.roles - ROLES)}, allowed: {sorted(ROLES)}")
    if (header.class_ == "exclusive") != spec.exclusive:
        errors.append(f"header Class={header.class_} contradicts SPEC.exclusive={spec.exclusive}")
    header_roles = header.actors & ROLES
    if header_roles != spec.roles:
        errors.append(f"header Actors={sorted(header_roles)} contradict SPEC.roles={sorted(spec.roles)}")
    return errors


@dataclass(frozen=True, eq=True, slots=True)
class Scenario:
    spec: ScenarioSpec
    header: ScenarioHeader
    run: ScenarioFn
    path: str
