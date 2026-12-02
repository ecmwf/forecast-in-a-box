"""Discovery and selection of scenario modules."""

import fnmatch
import importlib.util
import sys
from pathlib import Path

from .spec import Scenario, ScenarioSpec, check_consistent, parse_header


class DiscoveryError(RuntimeError):
    pass


def discover(directory: Path, pattern: str = "scenario_*.py") -> list[Scenario]:
    """Loads every module matching `pattern` in `directory`. Each must expose `SPEC`, `run` and a valid header."""
    scenarios: list[Scenario] = []
    errors: list[str] = []
    for path in sorted(directory.glob(pattern)):
        module_name = f"_scenario_{path.stem}"
        try:
            module_spec = importlib.util.spec_from_file_location(module_name, path)
            if module_spec is None or module_spec.loader is None:
                raise DiscoveryError("cannot create import spec")
            module = importlib.util.module_from_spec(module_spec)
            sys.modules[module_name] = module
            module_spec.loader.exec_module(module)
            spec = getattr(module, "SPEC", None)
            run = getattr(module, "run", None)
            if not isinstance(spec, ScenarioSpec):
                raise DiscoveryError("module has no SPEC = ScenarioSpec(...)")
            if not callable(run):
                raise DiscoveryError("module has no callable run(ctx)")
            header = parse_header(module.__doc__)
            problems = check_consistent(spec, header)
            if problems:
                raise DiscoveryError("; ".join(problems))
            scenarios.append(Scenario(spec=spec, header=header, run=run, path=str(path)))
        except Exception as e:
            errors.append(f"{path.name}: {e}")
    names = [s.spec.name for s in scenarios]
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        errors.append(f"duplicate scenario names {duplicates}")
    if errors:
        raise DiscoveryError("invalid scenarios:\n  " + "\n  ".join(errors))
    return scenarios


def select(scenarios: list[Scenario], keyword: str | None, tags: frozenset[str]) -> list[Scenario]:
    """Keeps scenarios whose name matches `keyword` (glob if it has wildcard characters, substring otherwise) and has all `tags`."""

    def matches(name: str) -> bool:
        if keyword is None:
            return True
        if any(c in keyword for c in "*?["):
            return fnmatch.fnmatch(name, keyword)
        return keyword in name

    return [s for s in scenarios if matches(s.spec.name) and tags <= s.spec.tags]
