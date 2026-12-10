import datetime as dt

from forecastbox.domain.run import db
from forecastbox.schemata.run import Run


def _row(gateway_id: str | None) -> Run:
    now = dt.datetime(2026, 5, 15, tzinfo=dt.UTC)
    return Run(
        run_id="r1",
        attempt_count=1,
        created_by="u",
        created_at=now,
        updated_at=now,
        blueprint_id="b",
        blueprint_version=1,
        compiler_runtime_context={},
        status="completed",
        cascade_gateway_id=gateway_id,
        is_deleted=False,
    )


def test_cascade_gateway_id_is_converted_to_record() -> None:
    assert db._to_run_record(_row("localhost:20260515T101113Z")).cascade_gateway_id == "localhost:20260515T101113Z"
    assert db._to_run_record(_row(None)).cascade_gateway_id is None
