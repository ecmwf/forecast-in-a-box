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


def test_list_active_cascade_job_ids(monkeypatch) -> None:  # noqa: ANN001
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    import forecastbox.schemata.jobs as jobs_module

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    jobs_module.Base.metadata.create_all(engine)
    maker = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(jobs_module, "sync_session_maker", maker)
    rows = [
        ("r1", "running", "j1", False),
        ("r2", "unknown", "j2", False),
        ("r3", "completed", "j3", False),
        ("r4", "failed", "j4", False),
        ("r5", "stopped", "j5", False),
        ("r6", "running", "j6", True),
        ("r7", "submitted", None, False),
        ("r8", "stopping", "j8", False),
    ]
    with maker() as session:
        for run_id, status, job_id, deleted in rows:
            row = _row(None)
            row.run_id = run_id  # ty: ignore[invalid-assignment]
            row.status = status  # ty: ignore[invalid-assignment]
            row.cascade_job_id = job_id  # ty: ignore[invalid-assignment]
            row.is_deleted = deleted  # ty: ignore[invalid-assignment]
            session.add(row)
        session.commit()
    assert db.list_active_cascade_job_ids() == frozenset({"j1", "j2", "j8"})
    engine.dispose()
