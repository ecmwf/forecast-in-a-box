# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Unit tests for the jobs schema and CRUD helpers.

All tests use an in-memory SQLite engine so no filesystem state is required.

Blueprint, ExperimentDefinition, ExperimentNext, and Run tests
patch the corresponding domain-module ``_jobs_module.sync_session_maker``
references so that all tables share a single connection pool and FK constraints
work in-memory.  The ``mem_session_maker_all`` fixture applies all patches at once.
"""

import datetime as dt
from collections.abc import Generator
from typing import Any, cast

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import forecastbox.domain.blueprint.db as blueprint_db
import forecastbox.domain.experiment.db as experiment_db
import forecastbox.domain.experiment.scheduling.db as scheduling_db
import forecastbox.domain.run.db as run_db
import forecastbox.domain.run.stop as stop
from forecastbox.domain.blueprint.exceptions import BlueprintAccessDenied, BlueprintNotFound
from forecastbox.domain.blueprint.types import BlueprintId
from forecastbox.domain.experiment.exceptions import ExperimentAccessDenied, ExperimentNotFound
from forecastbox.domain.run.db import CompilerRuntimeContext
from forecastbox.domain.run.exceptions import RunAccessDenied, RunNotDeletable, RunNotFound, RunNotStoppable
from forecastbox.domain.run.types import ExperimentDefinitionId, RunId
from forecastbox.schemata.jobs import Base
from forecastbox.utility.auth import PASSTHROUGH_USER_ID, AuthContext, UserId


@pytest.fixture
def mem_session_maker() -> Generator[sessionmaker[Session], None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    maker = sessionmaker(engine, expire_on_commit=False)
    yield maker
    engine.dispose()


@pytest.fixture
def mem_session_maker_both(
    mem_session_maker: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> Generator[sessionmaker[Session], None, None]:
    """Patch blueprint_db, experiment_db, scheduling_db, and run_db to the same in-memory session maker."""
    monkeypatch.setattr(blueprint_db._jobs_module, "sync_session_maker", mem_session_maker)
    monkeypatch.setattr(experiment_db._jobs_module, "sync_session_maker", mem_session_maker)
    monkeypatch.setattr(scheduling_db._jobs_module, "sync_session_maker", mem_session_maker)
    monkeypatch.setattr(run_db._jobs_module, "sync_session_maker", mem_session_maker)
    yield mem_session_maker


# alias for clarity in newer tests
mem_session_maker_all = mem_session_maker_both


_admin = AuthContext(user_id=UserId("admin"), is_admin=True)
_user1 = AuthContext(user_id=UserId("user1"), is_admin=False)
_user2 = AuthContext(user_id=UserId("user2"), is_admin=False)
_anon = AuthContext(user_id=PASSTHROUGH_USER_ID, is_admin=True)


# ---------------------------------------------------------------------------
# Blueprint
# ---------------------------------------------------------------------------


def test_jobs_blueprint_insert_and_get(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, v1 = blueprint_db.upsert_blueprint(
        auth_context=_user1,
        source="user_defined",
        created_by=UserId("user1"),
        display_name="My job",
        builder={"blocks": {"source1": {}}, "environment": None, "local_glyphs": {}},
        tags=[{"tag1": None}],
    )
    assert v1 == 1

    result = blueprint_db.get_blueprint(job_id)
    assert result is not None
    assert result.blueprint_id == job_id
    assert result.version == 1
    assert result.source == "user_defined"
    assert result.display_name == "My job"
    assert result.tags == [{"tag1": None}]


def test_jobs_blueprint_latest_version(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, v1 = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    _, v2 = blueprint_db.upsert_blueprint(auth_context=_user1, blueprint_id=job_id, source="user_defined", created_by=UserId("user1"))
    _, v3 = blueprint_db.upsert_blueprint(auth_context=_user1, blueprint_id=job_id, source="user_defined", created_by=UserId("user1"))

    assert v1 == 1
    assert v2 == 2
    assert v3 == 3

    latest = blueprint_db.get_blueprint(job_id)
    assert latest is not None
    assert latest.version == 3

    specific = blueprint_db.get_blueprint(job_id, version=1)
    assert specific is not None
    assert specific.version == 1


def test_jobs_blueprint_soft_delete(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, _ = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))

    blueprint_db.soft_delete_blueprint(job_id, expected_version=1, auth_context=_user1)

    assert blueprint_db.get_blueprint(job_id) is None

    definitions = list(blueprint_db.list_blueprints(auth_context=_admin))
    assert all(d.blueprint.blueprint_id != job_id for d in definitions)


def test_jobs_list_blueprints_latest_only(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, _ = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    blueprint_db.upsert_blueprint(auth_context=_user1, blueprint_id=job_id, source="user_defined", created_by=UserId("user1"))
    blueprint_db.upsert_blueprint(auth_context=_user1, blueprint_id=job_id, source="user_defined", created_by=UserId("user1"))

    other_id, _ = blueprint_db.upsert_blueprint(auth_context=_user2, source="oneoff_execution", created_by=UserId("user2"))

    definitions = list(blueprint_db.list_blueprints(auth_context=_admin))
    ids = [d.blueprint.blueprint_id for d in definitions]
    assert job_id in ids
    assert other_id in ids

    matching = [d for d in definitions if d.blueprint.blueprint_id == job_id]
    assert len(matching) == 1
    assert matching[0].blueprint.version == 3


def test_jobs_list_blueprints_ownership_filter(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Non-admin users see only their own definitions and plugin templates."""
    id_u1, _ = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    id_u2, _ = blueprint_db.upsert_blueprint(auth_context=_user2, source="user_defined", created_by=UserId("user2"))
    id_tmpl, _ = blueprint_db.upsert_blueprint(auth_context=_admin, source="plugin_template", created_by=UserId("admin"))

    u1_defs = {d.blueprint.blueprint_id for d in blueprint_db.list_blueprints(auth_context=_user1)}
    assert id_u1 in u1_defs
    assert id_tmpl in u1_defs
    assert id_u2 not in u1_defs

    anon_defs = {d.blueprint.blueprint_id for d in blueprint_db.list_blueprints(auth_context=_anon)}
    assert id_u1 in anon_defs
    assert id_u2 in anon_defs
    assert id_tmpl in anon_defs

    admin_defs = {d.blueprint.blueprint_id for d in blueprint_db.list_blueprints(auth_context=_admin)}
    assert {id_u1, id_u2, id_tmpl}.issubset(admin_defs)


def test_jobs_upsert_blueprint_unknown_id_raises(mem_session_maker_both: sessionmaker[Session]) -> None:
    with pytest.raises(BlueprintNotFound):
        blueprint_db.upsert_blueprint(
            auth_context=_user1, blueprint_id=BlueprintId("nonexistent-id"), source="user_defined", created_by=UserId("user1")
        )


def test_jobs_upsert_blueprint_wrong_owner_raises(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Non-owner cannot update a blueprint they don't own."""
    job_id, _ = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))

    with pytest.raises(BlueprintAccessDenied):
        blueprint_db.upsert_blueprint(
            auth_context=_user2,
            blueprint_id=job_id,
            source="user_defined",
            created_by=UserId("user2"),
        )


def test_jobs_upsert_blueprint_admin_can_update_any(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Admin can update a blueprint owned by another user."""
    job_id, _ = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))

    _, v2 = blueprint_db.upsert_blueprint(
        auth_context=_admin,
        blueprint_id=job_id,
        source="user_defined",
        created_by=UserId("admin"),
    )
    assert v2 == 2


def test_jobs_soft_delete_wrong_owner_raises(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Non-owner cannot delete a blueprint they don't own."""
    job_id, _ = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))

    with pytest.raises(BlueprintAccessDenied):
        blueprint_db.soft_delete_blueprint(job_id, expected_version=1, auth_context=_user2)


def test_jobs_soft_delete_not_found_raises(mem_session_maker_both: sessionmaker[Session]) -> None:
    with pytest.raises(BlueprintNotFound):
        blueprint_db.soft_delete_blueprint(BlueprintId("no-such-id"), expected_version=1, auth_context=_admin)


# ---------------------------------------------------------------------------
# ExperimentDefinition
# ---------------------------------------------------------------------------


def test_jobs_experiment_definition_versioning(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))

    exp_id, v1 = experiment_db.upsert_experiment_definition(
        auth_context=_user1,
        blueprint_id=job_id,
        blueprint_version=job_v,
        experiment_type="cron_schedule",
        created_by=UserId("user1"),
        experiment_definition={"cron": "0 * * * *"},
    )
    assert v1 == 1

    _, v2 = experiment_db.upsert_experiment_definition(
        auth_context=_user1,
        experiment_definition_id=exp_id,
        blueprint_id=job_id,
        blueprint_version=job_v,
        experiment_type="cron_schedule",
        created_by=UserId("user1"),
        experiment_definition={"cron": "30 * * * *"},
    )
    assert v2 == 2

    latest = experiment_db.get_experiment_definition(exp_id)
    assert latest is not None
    assert latest.version == 2
    assert latest.experiment_definition == {"cron": "30 * * * *"}


def test_jobs_experiment_definition_soft_delete(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exp_id, _ = experiment_db.upsert_experiment_definition(
        auth_context=_user1,
        blueprint_id=job_id,
        blueprint_version=job_v,
        experiment_type="cron_schedule",
        created_by=UserId("user1"),
    )

    experiment_db.soft_delete_experiment_definition(exp_id, expected_version=1, auth_context=_user1)

    assert experiment_db.get_experiment_definition(exp_id) is None
    experiments = list(experiment_db.list_experiment_definitions(auth_context=_admin))
    assert all(e.experiment_definition_id != exp_id for e in experiments)  # ty: ignore[missing-attribute]


def test_experiment_create_anon_allowed(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Passthrough callers may create experiments; created_by is stored as the passthrough sentinel."""
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exp_id, v1 = experiment_db.upsert_experiment_definition(
        auth_context=_anon,
        blueprint_id=job_id,
        blueprint_version=job_v,
        experiment_type="cron_schedule",
        created_by=PASSTHROUGH_USER_ID,
    )
    assert v1 == 1
    result = experiment_db.get_experiment_definition(exp_id)
    assert result is not None
    assert result.created_by == PASSTHROUGH_USER_ID


def test_experiment_update_non_owner_raises(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exp_id, _ = experiment_db.upsert_experiment_definition(
        auth_context=_user1,
        blueprint_id=job_id,
        blueprint_version=job_v,
        experiment_type="cron_schedule",
        created_by=UserId("user1"),
    )
    with pytest.raises(ExperimentAccessDenied):
        experiment_db.upsert_experiment_definition(
            auth_context=_user2,
            experiment_definition_id=exp_id,
            blueprint_id=job_id,
            blueprint_version=job_v,
            experiment_type="cron_schedule",
            created_by=UserId("user2"),
        )


def test_experiment_update_admin_bypasses_ownership(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exp_id, _ = experiment_db.upsert_experiment_definition(
        auth_context=_user1,
        blueprint_id=job_id,
        blueprint_version=job_v,
        experiment_type="cron_schedule",
        created_by=UserId("user1"),
    )
    _, v2 = experiment_db.upsert_experiment_definition(
        auth_context=_admin,
        experiment_definition_id=exp_id,
        blueprint_id=job_id,
        blueprint_version=job_v,
        experiment_type="cron_schedule",
        created_by=UserId("user1"),
    )
    assert v2 == 2


def test_experiment_delete_non_owner_raises(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exp_id, _ = experiment_db.upsert_experiment_definition(
        auth_context=_user1,
        blueprint_id=job_id,
        blueprint_version=job_v,
        experiment_type="cron_schedule",
        created_by=UserId("user1"),
    )
    with pytest.raises(ExperimentAccessDenied):
        experiment_db.soft_delete_experiment_definition(exp_id, expected_version=1, auth_context=_user2)


def test_experiment_list_filters_by_actor(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))

    experiment_db.upsert_experiment_definition(
        auth_context=_user1,
        blueprint_id=job_id,
        blueprint_version=job_v,
        experiment_type="cron_schedule",
        created_by=UserId("user1"),
    )
    experiment_db.upsert_experiment_definition(
        auth_context=_user2,
        blueprint_id=job_id,
        blueprint_version=job_v,
        experiment_type="cron_schedule",
        created_by=UserId("user2"),
    )

    user1_exps = list(experiment_db.list_experiment_definitions(auth_context=_user1))
    user2_exps = list(experiment_db.list_experiment_definitions(auth_context=_user2))
    admin_exps = list(experiment_db.list_experiment_definitions(auth_context=_admin))
    anon_exps = list(experiment_db.list_experiment_definitions(auth_context=_anon))

    assert len(user1_exps) == 1 and user1_exps[0].experiment.created_by == "user1"
    assert len(user2_exps) == 1 and user2_exps[0].experiment.created_by == "user2"
    assert len(admin_exps) == 2
    assert len(anon_exps) == 2


# ---------------------------------------------------------------------------
# Passthrough / anonymous regime (user_id=None) — treated as admin
# ---------------------------------------------------------------------------


def test_anon_list_blueprints_sees_all(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Passthrough caller sees all blueprints, not only plugin templates."""
    id_u1, _ = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    id_u2, _ = blueprint_db.upsert_blueprint(auth_context=_user2, source="user_defined", created_by=UserId("user2"))
    id_tmpl, _ = blueprint_db.upsert_blueprint(auth_context=_admin, source="plugin_template", created_by=UserId("admin"))

    anon_defs = {d.blueprint.blueprint_id for d in blueprint_db.list_blueprints(auth_context=_anon)}
    assert {id_u1, id_u2, id_tmpl}.issubset(anon_defs)


def test_anon_update_blueprint_bypasses_ownership(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Passthrough caller may update a blueprint owned by another user."""
    job_id, _ = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    _, v2 = blueprint_db.upsert_blueprint(
        auth_context=_anon,
        blueprint_id=job_id,
        source="user_defined",
        created_by=PASSTHROUGH_USER_ID,
    )
    assert v2 == 2


def test_anon_list_experiments_sees_all(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Passthrough caller sees all experiments, not an empty result."""
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    experiment_db.upsert_experiment_definition(
        auth_context=_user1,
        blueprint_id=job_id,
        blueprint_version=job_v,
        experiment_type="cron_schedule",
        created_by=UserId("user1"),
    )
    experiment_db.upsert_experiment_definition(
        auth_context=_user2,
        blueprint_id=job_id,
        blueprint_version=job_v,
        experiment_type="cron_schedule",
        created_by=UserId("user2"),
    )
    anon_exps = list(experiment_db.list_experiment_definitions(auth_context=_anon))
    assert len(anon_exps) == 2


def test_anon_update_experiment_bypasses_ownership(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Passthrough caller may update an experiment owned by another user."""
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exp_id, _ = experiment_db.upsert_experiment_definition(
        auth_context=_user1,
        blueprint_id=job_id,
        blueprint_version=job_v,
        experiment_type="cron_schedule",
        created_by=UserId("user1"),
    )
    _, v2 = experiment_db.upsert_experiment_definition(
        auth_context=_anon,
        experiment_definition_id=exp_id,
        blueprint_id=job_id,
        blueprint_version=job_v,
        experiment_type="cron_schedule",
        created_by=PASSTHROUGH_USER_ID,
    )
    assert v2 == 2


def test_anon_delete_experiment_bypasses_ownership(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Passthrough caller may delete an experiment owned by another user."""
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exp_id, _ = experiment_db.upsert_experiment_definition(
        auth_context=_user1,
        blueprint_id=job_id,
        blueprint_version=job_v,
        experiment_type="cron_schedule",
        created_by=UserId("user1"),
    )
    experiment_db.soft_delete_experiment_definition(exp_id, expected_version=1, auth_context=_anon)
    assert experiment_db.get_experiment_definition(exp_id) is None


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------


def test_jobs_run_latest_attempt(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))

    exec_id, a1, _ = run_db.upsert_run(
        blueprint_id=job_id,
        blueprint_version=job_v,
        created_by=UserId("user1"),
        status="submitted",
    )
    assert a1 == 1

    _, a2, __ = run_db.upsert_run(
        run_id=exec_id,
        blueprint_id=job_id,
        blueprint_version=job_v,
        created_by=UserId("user1"),
        status="submitted",
    )
    assert a2 == 2

    # Latest attempt returned by default
    latest = run_db.get_run(exec_id, auth_context=_admin)
    assert latest is not None
    assert latest.attempt_count == 2

    # Explicit attempt lookup works
    first = run_db.get_run(exec_id, attempt_count=1, auth_context=_admin)
    assert first is not None
    assert first.attempt_count == 1


def test_jobs_update_run_runtime(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exec_id, attempt, _ = run_db.upsert_run(
        blueprint_id=job_id,
        blueprint_version=job_v,
        created_by=UserId("user1"),
        status="submitted",
    )

    run_db.update_run_runtime(
        exec_id, attempt, expected_status="submitted", status="success", cascade_job_id="job-abc", outputs={"url": "s3://bucket/out"}
    )

    execution = run_db.get_run(exec_id, attempt_count=attempt, auth_context=_admin)
    assert execution is not None
    assert execution.status == "success"
    assert execution.cascade_job_id == "job-abc"
    assert execution.outputs == {"url": "s3://bucket/out"}


def test_jobs_run_soft_delete(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exec_id, _, __ = run_db.upsert_run(
        blueprint_id=job_id,
        blueprint_version=job_v,
        created_by=UserId("user1"),
        status="submitted",
    )

    run_db.update_run_runtime(exec_id, 1, expected_status="submitted", status="completed")
    stop.soft_delete_run_cas(exec_id, 1, auth_context=_admin)

    with pytest.raises(RunNotFound):
        run_db.get_run(exec_id, auth_context=_admin)
    executions = list(run_db.list_runs(auth_context=_admin))
    assert all(e.run_id != exec_id for e in executions)


def test_jobs_list_runs_latest_only(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exec_id, _, __ = run_db.upsert_run(blueprint_id=job_id, blueprint_version=job_v, created_by=UserId("user1"), status="submitted")

    executions = list(run_db.list_runs(auth_context=_admin))
    matching = [e for e in executions if e.run_id == exec_id]
    assert len(matching) == 1
    assert matching[0].attempt_count == 1


# ---------------------------------------------------------------------------
# ExperimentNext
# ---------------------------------------------------------------------------


def test_jobs_experiment_next_upsert(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exp_id, _ = experiment_db.upsert_experiment_definition(
        auth_context=_user1,
        blueprint_id=job_id,
        blueprint_version=job_v,
        experiment_type="cron_schedule",
        created_by=UserId("user1"),
    )

    t1 = dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.timezone.utc)
    scheduling_db.upsert_experiment_next(experiment_id=exp_id, scheduled_at=t1)

    result = scheduling_db.get_experiment_next(exp_id)
    assert result is not None
    assert result.scheduled_at == t1

    # Upsert again should update the scheduled_at
    t2 = dt.datetime(2026, 1, 2, 12, 0, tzinfo=dt.timezone.utc)
    scheduling_db.upsert_experiment_next(experiment_id=exp_id, scheduled_at=t2)

    result2 = scheduling_db.get_experiment_next(exp_id)
    assert result2 is not None
    assert result2.scheduled_at == t2

    # Only one row per experiment_id
    assert result2.experiment_next_id == result.experiment_next_id


# ---------------------------------------------------------------------------
# id-provided guard (ExperimentDefinition and Run only;
# Blueprint guard is covered in the auth tests above)
# ---------------------------------------------------------------------------


def test_jobs_upsert_experiment_definition_unknown_id_raises(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))

    with pytest.raises(ExperimentNotFound):
        experiment_db.upsert_experiment_definition(
            auth_context=_user1,
            experiment_definition_id=ExperimentDefinitionId("nonexistent-id"),
            blueprint_id=job_id,
            blueprint_version=job_v,
            experiment_type="cron_schedule",
            created_by=UserId("user1"),
        )


def test_jobs_upsert_run_pregenerated_id(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Supplying a run_id that does not exist raises RunNotFound."""
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))

    with pytest.raises(RunNotFound, match="pregenerated-id"):
        run_db.upsert_run(
            run_id=RunId("pregenerated-id"),
            blueprint_id=job_id,
            blueprint_version=job_v,
            created_by=UserId("user1"),
            status="submitted",
        )


def test_jobs_run_compiler_runtime_context_roundtrip(mem_session_maker_both: sessionmaker[Session]) -> None:
    """compiler_runtime_context is persisted and retrieved as a CompilerRuntimeContext."""
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    context = CompilerRuntimeContext(
        glyphs={"runId": "test-run-id", "date": "20260101T00"},
    )

    exec_id, attempt, _ = run_db.upsert_run(
        blueprint_id=job_id,
        blueprint_version=job_v,
        created_by=UserId("user1"),
        status="submitted",
        compiler_runtime_context=context,
    )

    row = run_db.get_run(exec_id, attempt_count=attempt, auth_context=_admin)
    raw = row.compiler_runtime_context
    assert raw == {
        "glyphs": {"runId": "test-run-id", "date": "20260101T00"},
    }

    restored = CompilerRuntimeContext.model_validate(cast(dict, raw))
    assert restored == context


# ---------------------------------------------------------------------------
# Run — auth / ownership tests
# ---------------------------------------------------------------------------


def test_run_get_own(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Owner can retrieve their own execution."""
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exec_id, _, __ = run_db.upsert_run(blueprint_id=job_id, blueprint_version=job_v, created_by=UserId("user1"), status="submitted")
    result = run_db.get_run(exec_id, auth_context=_user1)
    assert result is not None
    assert result.run_id == exec_id


def test_run_get_other_user_denied(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Non-owner cannot access another user's execution."""
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exec_id, _, __ = run_db.upsert_run(blueprint_id=job_id, blueprint_version=job_v, created_by=UserId("user1"), status="submitted")
    with pytest.raises(RunAccessDenied):
        run_db.get_run(exec_id, auth_context=_user2)


def test_run_get_admin_sees_all(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Admin can access any execution."""
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exec_id, _, __ = run_db.upsert_run(blueprint_id=job_id, blueprint_version=job_v, created_by=UserId("user1"), status="submitted")
    result = run_db.get_run(exec_id, auth_context=_admin)
    assert result is not None


def test_run_get_anon_sees_all(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Anonymous actor (unauthenticated regime) can access all executions."""
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exec_id, _, __ = run_db.upsert_run(blueprint_id=job_id, blueprint_version=job_v, created_by=UserId("user1"), status="submitted")
    result = run_db.get_run(exec_id, auth_context=_anon)
    assert result is not None


def test_run_get_not_found(mem_session_maker_both: sessionmaker[Session]) -> None:
    """get_run raises RunNotFound for missing id."""
    with pytest.raises(RunNotFound):
        run_db.get_run(RunId("nonexistent-id"), auth_context=_admin)


def test_run_list_filters_by_owner(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Non-admin users see only their own executions in list."""
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exec_u1, _, __ = run_db.upsert_run(blueprint_id=job_id, blueprint_version=job_v, created_by=UserId("user1"), status="submitted")
    exec_u2, _, __ = run_db.upsert_run(blueprint_id=job_id, blueprint_version=job_v, created_by=UserId("user2"), status="submitted")

    u1_execs = {e.run_id for e in run_db.list_runs(auth_context=_user1)}
    assert exec_u1 in u1_execs
    assert exec_u2 not in u1_execs

    admin_execs = {e.run_id for e in run_db.list_runs(auth_context=_admin)}
    assert exec_u1 in admin_execs
    assert exec_u2 in admin_execs


def test_run_delete_own(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Owner can delete their own execution."""
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exec_id, _, __ = run_db.upsert_run(blueprint_id=job_id, blueprint_version=job_v, created_by=UserId("user1"), status="submitted")
    run_db.update_run_runtime(exec_id, 1, expected_status="submitted", status="failed")
    stop.soft_delete_run_cas(exec_id, 1, auth_context=_user1)
    with pytest.raises(RunNotFound):
        run_db.get_run(exec_id, auth_context=_admin)


def test_run_delete_other_user_denied(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Non-owner cannot delete another user's execution."""
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exec_id, _, __ = run_db.upsert_run(blueprint_id=job_id, blueprint_version=job_v, created_by=UserId("user1"), status="submitted")
    with pytest.raises(RunAccessDenied):
        stop.soft_delete_run_cas(exec_id, 1, auth_context=_user2)


def test_run_delete_admin_can_delete_any(mem_session_maker_both: sessionmaker[Session]) -> None:
    """Admin can delete any execution."""
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exec_id, _, __ = run_db.upsert_run(blueprint_id=job_id, blueprint_version=job_v, created_by=UserId("user1"), status="submitted")
    run_db.update_run_runtime(exec_id, 1, expected_status="submitted", status="completed")
    stop.soft_delete_run_cas(exec_id, 1, auth_context=_admin)
    with pytest.raises(RunNotFound):
        run_db.get_run(exec_id, auth_context=_admin)


def _new_run(status: str = "submitted") -> RunId:
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exec_id, _, __ = run_db.upsert_run(blueprint_id=job_id, blueprint_version=job_v, created_by=UserId("user1"), status=cast(Any, status))
    return exec_id


def test_run_update_status_is_compare_and_swap(mem_session_maker_both: sessionmaker[Session]) -> None:
    exec_id = _new_run("running")
    assert not run_db.update_run_runtime(exec_id, 1, expected_status="submitted", status="failed")
    assert run_db.get_run(exec_id, auth_context=_admin).status == "running"
    assert run_db.update_run_runtime(exec_id, 1, expected_status="running", status="completed")
    assert run_db.get_run(exec_id, auth_context=_admin).status == "completed"
    with pytest.raises(ValueError):
        run_db.update_run_runtime(exec_id, 1, status="failed")


@pytest.mark.parametrize("status", ["submitted", "preparing", "running"])
def test_run_stop_marks_stopping(mem_session_maker_both: sessionmaker[Session], status: str) -> None:
    exec_id = _new_run(status)
    record = stop.stop_run(exec_id, 1, auth_context=_user1)
    assert record.status == "stopping"
    # idempotent
    assert stop.stop_run(exec_id, 1, auth_context=_user1).status == "stopping"
    run_db.update_run_runtime(exec_id, 1, expected_status="stopping", status="stopped")
    assert stop.stop_run(exec_id, 1, auth_context=_user1).status == "stopped"


@pytest.mark.parametrize("status", ["completed", "failed", "unknown"])
def test_run_stop_refused_for_terminal(mem_session_maker_both: sessionmaker[Session], status: str) -> None:
    exec_id = _new_run(status)
    with pytest.raises(RunNotStoppable):
        stop.stop_run(exec_id, 1, auth_context=_user1)
    assert run_db.get_run(exec_id, auth_context=_admin).status == status


def test_run_stop_access_and_not_found(mem_session_maker_both: sessionmaker[Session]) -> None:
    exec_id = _new_run("running")
    with pytest.raises(RunAccessDenied):
        stop.stop_run(exec_id, 1, auth_context=_user2)
    with pytest.raises(RunNotFound):
        stop.stop_run(RunId("nonexistent"), 1, auth_context=_admin)


def test_run_stop_rereads_when_losing_the_race(mem_session_maker_both: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch) -> None:
    """Between the select and the update the run completes: the stop must be refused, not applied."""
    exec_id = _new_run("running")
    real_get_run = run_db.get_run
    calls = 0

    def racing_get_run(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        record = real_get_run(*args, **kwargs)
        if calls == 1:
            run_db.update_run_runtime(exec_id, 1, expected_status="running", status="completed")
        return record

    monkeypatch.setattr(run_db, "get_run", racing_get_run)
    with pytest.raises(RunNotStoppable):
        stop.stop_run(exec_id, 1, auth_context=_user1)
    assert calls == 2
    assert real_get_run(exec_id, auth_context=_admin).status == "completed"


@pytest.mark.parametrize("status", ["submitted", "preparing", "running", "stopping", "unknown"])
def test_run_delete_refused_for_non_terminal(mem_session_maker_both: sessionmaker[Session], status: str) -> None:
    exec_id = _new_run(status)
    with pytest.raises(RunNotDeletable):
        stop.soft_delete_run_cas(exec_id, 1, auth_context=_user1)
    assert run_db.get_run(exec_id, auth_context=_admin).status == status


def test_run_delete_keeps_non_terminal_attempts(mem_session_maker_both: sessionmaker[Session]) -> None:
    job_id, job_v = blueprint_db.upsert_blueprint(auth_context=_user1, source="user_defined", created_by=UserId("user1"))
    exec_id, _, __ = run_db.upsert_run(blueprint_id=job_id, blueprint_version=job_v, created_by=UserId("user1"), status="completed")
    run_db.upsert_run(run_id=exec_id, blueprint_id=job_id, blueprint_version=job_v, created_by=UserId("user1"), status="running")
    stop.soft_delete_run_cas(exec_id, 1, auth_context=_user1)
    assert run_db.get_run(exec_id, auth_context=_admin).attempt_count == 2
