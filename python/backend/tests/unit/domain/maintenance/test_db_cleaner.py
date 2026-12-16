# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Unit tests for the periodic db cleaner thread and its queries."""

import threading
import time
from collections.abc import Callable, Generator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, delete
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import forecastbox.domain.blueprint.db as blueprint_db
import forecastbox.domain.experiment.db as experiment_db
import forecastbox.domain.maintenance.db_cleaner as gc
import forecastbox.domain.run.db as run_db
import forecastbox.schemata.jobs as _jobs_module
from forecastbox.domain.blueprint.exceptions import BlueprintAccessDenied
from forecastbox.domain.blueprint.types import BlueprintId
from forecastbox.domain.experiment.exceptions import ExperimentAccessDenied
from forecastbox.domain.maintenance.exceptions import CleanupNotRunning
from forecastbox.domain.run.exceptions import RunAccessDenied
from forecastbox.domain.run.types import RunId
from forecastbox.routes.admin import trigger_cleanup_endpoint
from forecastbox.schemata.jobs import Base
from forecastbox.schemata.run import RunLargeOutput
from forecastbox.utility.auth import AuthContext, UserId


@pytest.fixture
def mem_session_maker(monkeypatch: pytest.MonkeyPatch) -> Generator[sessionmaker[Session], None, None]:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    maker = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(_jobs_module, "sync_session_maker", maker)
    yield maker
    engine.dispose()


@pytest.fixture(autouse=True)
def reset_runtime() -> Generator[None, None, None]:
    gc.DbCleanerRuntime.status = gc.DbCleanerStatus(state=gc.DbCleanerState.stopped)
    gc.DbCleanerRuntime.wake.clear()
    yield
    gc.DbCleanerRuntime.status = gc.DbCleanerStatus(state=gc.DbCleanerState.stopped)
    gc.DbCleanerRuntime.wake.clear()


def _wait_for(predicate: Callable[[], bool], timeout: float = 2.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def _fake_categories(calls: list[str], fail: bool = False) -> tuple[gc.CleanupCategory, ...]:
    def first(auth: AuthContext) -> int:
        assert auth.has_admin()
        calls.append("first")
        if fail:
            raise RuntimeError("boom")
        return 3

    def second(auth: AuthContext) -> int:
        calls.append("second")
        return 0

    return (gc.CleanupCategory("First", first), gc.CleanupCategory("Second", second))


def test_entrypoint_lifecycle(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(gc, "CATEGORIES", _fake_categories(calls))
    stop = threading.Event()
    thread = threading.Thread(target=gc.db_cleaner_entrypoint, args=(stop,))
    thread.start()
    try:
        assert _wait_for(lambda: gc.db_cleaner_status().state == gc.DbCleanerState.idle)
        time.sleep(0.1)
        assert calls == []
        gc.trigger_cleanup()
        assert _wait_for(lambda: gc.db_cleaner_status().last_success_at is not None)
        assert calls == ["first", "second"]
        assert _wait_for(lambda: gc.db_cleaner_status().next_wake_at is not None)
    finally:
        stop.set()
        gc.db_cleaner_stop_request(1.0)
        thread.join(2)
    assert not thread.is_alive()
    assert gc.db_cleaner_status().state == gc.DbCleanerState.stopped


def test_failing_category_does_not_block_others(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(gc, "CATEGORIES", _fake_categories(calls, fail=True))
    stop = threading.Event()
    thread = threading.Thread(target=gc.db_cleaner_entrypoint, args=(stop,))
    thread.start()
    try:
        assert _wait_for(lambda: gc.db_cleaner_status().state == gc.DbCleanerState.idle)
        gc.trigger_cleanup()
        assert _wait_for(lambda: gc.db_cleaner_status().last_failure is not None)
        assert _wait_for(lambda: gc.db_cleaner_status().state == gc.DbCleanerState.idle)
        status = gc.db_cleaner_status()
        assert status.last_failed_categories == ["First"]
        assert calls == ["first", "second"]
        assert status.last_success_at is None
        assert thread.is_alive()
    finally:
        stop.set()
        gc.db_cleaner_stop_request(1.0)
        thread.join(2)


def test_real_categories_run_on_empty_db(mem_session_maker: sessionmaker[Session]) -> None:
    auth = AuthContext(user_id=UserId("u"), is_admin=True)
    assert [c.run(auth) for c in gc.CATEGORIES] == [0, 0, 0, 0, 0, 0]


def test_orphaned_blueprints_deleted(mem_session_maker: sessionmaker[Session]) -> None:
    auth = AuthContext(user_id=UserId("u"), is_admin=True)
    bid, _ = blueprint_db.upsert_blueprint(auth_context=auth, source="user_defined", created_by=UserId("u"), display_name="a")
    blueprint_db.upsert_blueprint(auth_context=auth, blueprint_id=bid, source="user_defined", created_by=UserId("u"), display_name="a")
    assert blueprint_db.maintenance_delete_orphaned_blueprints(auth_context=auth) == 1
    assert blueprint_db.maintenance_delete_orphaned_blueprints(auth_context=auth) == 0


def test_orphaned_run_outputs_deleted(mem_session_maker: sessionmaker[Session]) -> None:
    auth = AuthContext(user_id=UserId("u"), is_admin=True)
    run_id, attempt, _ = run_db.upsert_run(blueprint_id=BlueprintId("bp"), blueprint_version=1, created_by=UserId("u"), status="completed")
    kept = run_db.insert_run_large_output(run_id, attempt, UserId("u"), b"kept")
    run_db.insert_run_large_output(run_id, attempt + 1, UserId("u"), b"orphan")
    run_db.insert_run_large_output(RunId("gone"), 1, UserId("u"), b"orphan")
    assert run_db.maintenance_delete_orphaned_run_outputs(auth_context=auth) == 2
    assert run_db.maintenance_delete_orphaned_run_outputs(auth_context=auth) == 0
    assert run_db.get_run_large_output(run_id, attempt, kept) == b"kept"


def test_maintenance_queries_require_admin(mem_session_maker: sessionmaker[Session]) -> None:
    user = AuthContext(user_id=UserId("u"), is_admin=False)
    with pytest.raises(BlueprintAccessDenied):
        blueprint_db.maintenance_delete_orphaned_blueprints(auth_context=user)
    with pytest.raises(RunAccessDenied):
        run_db.maintenance_delete_old_runs(auth_context=user, max_age_days=1)
    with pytest.raises(RunAccessDenied):
        run_db.maintenance_delete_orphaned_run_outputs(auth_context=user)
    with pytest.raises(ExperimentAccessDenied):
        experiment_db.maintenance_delete_orphaned_experiments(auth_context=user)
    with pytest.raises(ExperimentAccessDenied):
        experiment_db.maintenance_delete_old_experiment_runs(auth_context=user, max_runs_per_experiment=1)


def test_trigger_when_stopped() -> None:
    with pytest.raises(CleanupNotRunning):
        gc.trigger_cleanup()


@pytest.mark.asyncio
async def test_route_maps_to_409(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import HTTPException

    import forecastbox.routes.admin as admin

    def raiser() -> None:
        raise CleanupNotRunning("nope")

    monkeypatch.setattr(admin, "trigger_cleanup", raiser)
    with pytest.raises(HTTPException) as e:
        await trigger_cleanup_endpoint(None)
    assert e.value.status_code == 409


def test_incremental_vacuum_shrinks_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'j.db'}", connect_args={"check_same_thread": False})
    monkeypatch.setattr(_jobs_module, "sync_engine", engine)
    monkeypatch.setattr(_jobs_module, "sync_session_maker", sessionmaker(engine, expire_on_commit=False))
    _jobs_module.create_db_and_tables()
    _jobs_module.create_db_and_tables()
    run_db.insert_run_large_output(RunId("r"), 1, UserId("u"), b"x" * 200_000)
    with _jobs_module.sync_session_maker() as session:
        session.execute(delete(RunLargeOutput))
        session.commit()
    size_before = (tmp_path / "j.db").stat().st_size
    monkeypatch.setattr(gc, "VACUUM_CHUNK_PAGES", 10)
    auth = AuthContext(user_id=UserId("u"), is_admin=True)
    assert gc._incremental_vacuum(auth) == 10
    monkeypatch.setattr(gc, "VACUUM_CHUNK_PAGES", 4096)
    assert gc._incremental_vacuum(auth) > 0
    assert (tmp_path / "j.db").stat().st_size < size_before
    engine.dispose()
