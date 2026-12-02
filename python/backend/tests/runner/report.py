"""Human-readable summary and junit xml."""

import xml.etree.ElementTree as ET
from pathlib import Path

from .results import ScenarioResult


def summary_table(results: list[ScenarioResult]) -> str:
    rows = [("scenario", "class", "status", "seconds", "failing step")]
    for r in sorted(results, key=lambda r: (r.exclusive, r.name)):
        rows.append((r.name, "exclusive" if r.exclusive else "shared", r.status, f"{r.duration_s:.1f}", r.failing_step or "-"))
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    lines = ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in rows]
    lines.insert(1, "  ".join("-" * w for w in widths))
    return "\n".join(lines)


def failure_details(results: list[ScenarioResult]) -> str:
    blocks = [f"=== {r.name} ({r.status}) ===\n{r.error}" for r in results if r.status != "passed" and r.error]
    return "\n\n".join(blocks)


def write_junit(results: list[ScenarioResult], path: Path) -> None:
    failures = [r for r in results if r.status in ("failed", "timeout")]
    suite = ET.Element(
        "testsuite",
        name="service",
        tests=str(len(results)),
        failures=str(len(failures)),
        time=f"{sum(r.duration_s for r in results):.3f}",
    )
    for r in results:
        case = ET.SubElement(suite, "testcase", classname="service", name=r.name, time=f"{r.duration_s:.3f}")
        if r.status in ("failed", "timeout"):
            failure = ET.SubElement(case, "failure", message=f"{r.status} in step {r.failing_step}")
            failure.text = r.error
        elif r.status == "skipped":
            ET.SubElement(case, "skipped")
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)
