import datetime as dt
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
from cascade.controller.report import JobId
from cascade.gateway import api
from cascade.low.core import DatasetId, TaskId
from fiab_core.fable import BlockInstanceId

from forecastbox.domain.run import service
from forecastbox.domain.run.cascade import RunOutputCharacteristic, RunOutputs
from forecastbox.domain.run.db import RunRecord
from forecastbox.domain.run.exceptions import RunConcurrencyIssue, RunNotFound


def test_get_characteristic_of_output_returns_declared_mime() -> None:
    execution = cast(
        RunRecord,
        SimpleNamespace(
            run_id="run-1",
            cascade_gateway_id=None,
            outputs=RunOutputs(
                outputs={
                    TaskId("task-a"): RunOutputCharacteristic(
                        original_block=BlockInstanceId("block-a"),
                        mime_type="text/plain",
                    )
                }
            ).model_dump(),
        ),
    )

    result = service.get_characteristic_of_output(execution, DatasetId(task=TaskId("task-a"), output="0"))

    assert result.t is not None
    assert result.t.mime_type == "text/plain"
    assert result.e is None


def test_get_characteristic_of_output_rejects_unknown_task() -> None:
    execution = cast(
        RunRecord,
        SimpleNamespace(
            run_id="run-1",
            cascade_gateway_id=None,
            outputs=RunOutputs(
                outputs={
                    TaskId("task-a"): RunOutputCharacteristic(
                        original_block=BlockInstanceId("block-a"),
                        mime_type="text/plain",
                    )
                }
            ).model_dump(),
        ),
    )

    result = service.get_characteristic_of_output(execution, DatasetId(task=TaskId("task-b"), output="0"))

    assert result.t is None
    assert result.e is not None
    assert "not found" in result.e


# ---------------------------------------------------------------------------
# poll_and_update — textual output value fetching
# ---------------------------------------------------------------------------


def _make_running_execution(outputs: RunOutputs | None) -> SimpleNamespace:
    return SimpleNamespace(
        run_id="run-1",
        attempt_count=1,
        status="running",
        created_at=dt.datetime(2026, 5, 12),
        updated_at=dt.datetime(2026, 5, 12),
        created_by="user-1",
        blueprint_id="bp-1",
        blueprint_version=1,
        error=None,
        progress=None,
        cascade_job_id="job-1",
        cascade_gateway_id=None,
        outputs=outputs.model_dump() if outputs is not None else None,
        compiler_runtime_context={},
    )


def _make_cascade_response(
    available_task_ids: list[TaskId],
    completed: bool = False,
    pct: str = "50.00",
) -> SimpleNamespace:
    return SimpleNamespace(
        progresses={JobId("job-1"): SimpleNamespace(completed=completed, pct=pct, failure=None)},
        datasets={JobId("job-1"): [DatasetId(task=tid, output="0") for tid in available_task_ids]},
        error=None,
        completed_task_ids=None,
        planned_task_ids=None,
    )


def _make_fetch_response(content: bytes) -> SimpleNamespace:
    resp = SimpleNamespace(error=None)
    resp._content = content
    return resp


def test_poll_and_update_fetches_textual_value_for_newly_available_task() -> None:
    outputs = RunOutputs(
        outputs={TaskId("task-text"): RunOutputCharacteristic(original_block=BlockInstanceId("sink"), mime_type="text/plain", value=None)}
    )
    execution = _make_running_execution(outputs)
    cascade_response = _make_cascade_response([TaskId("task-text")], pct="100.00", completed=True)
    text_bytes = b"hello world"

    call_count = 0

    def _fake_request_response(request: object, url: str) -> object:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            # First call: JobProgressRequest
            return cascade_response
        # Second call: ResultRetrievalRequest
        return SimpleNamespace(error=None)

    update_mock = MagicMock()

    with (
        patch("forecastbox.domain.run.service.client.request_response", side_effect=_fake_request_response),
        patch("forecastbox.domain.run.service.get_gateway_url", return_value="tcp://gw"),
        patch("forecastbox.domain.run.service.run_db.update_run_runtime", new=update_mock),
        patch("forecastbox.domain.run.service.api.decoded_result", return_value=text_bytes),
    ):
        detail = service.poll_and_update(cast(RunRecord, execution))

    assert detail.status == "completed"
    # The outputs kwarg passed to update_run_runtime must include the fetched value
    update_kwargs = update_mock.call_args.kwargs
    stored = RunOutputs.model_validate(update_kwargs["outputs"])
    assert stored.outputs[TaskId("task-text")].value == "hello world"


def test_poll_and_update_stores_large_output_in_separate_table() -> None:
    outputs = RunOutputs(
        outputs={TaskId("task-img"): RunOutputCharacteristic(original_block=BlockInstanceId("sink"), mime_type="image/png")}
    )
    execution = _make_running_execution(outputs)
    cascade_response = _make_cascade_response([TaskId("task-img")], pct="50.00")
    blob = b"x" * 5000
    update_mock = MagicMock()
    insert_mock = MagicMock(return_value="7")

    with (
        patch(
            "forecastbox.domain.run.service.client.request_response",
            side_effect=lambda request, url: (
                cascade_response if isinstance(request, api.JobProgressRequest) else SimpleNamespace(error=None)
            ),
        ),
        patch("forecastbox.domain.run.service.get_gateway_url", return_value="tcp://gw"),
        patch("forecastbox.domain.run.service.run_db.update_run_runtime", new=update_mock),
        patch("forecastbox.domain.run.service.run_db.insert_run_large_output", new=insert_mock),
        patch("forecastbox.domain.run.service.api.decoded_result", return_value=blob),
    ):
        service.poll_and_update(cast(RunRecord, execution))

    insert_mock.assert_called_once_with("run-1", 1, "user-1", blob)
    stored = RunOutputs.model_validate(update_mock.call_args.kwargs["outputs"]).outputs[TaskId("task-img")]
    assert stored.value is None
    assert stored.run_large_output_id == "7"


def test_store_output_small_png_goes_to_table_small_text_inline() -> None:
    execution = cast(RunRecord, _make_running_execution(None))
    png = RunOutputCharacteristic(original_block=BlockInstanceId("s"), mime_type="image/png")
    text = RunOutputCharacteristic(original_block=BlockInstanceId("s"), mime_type="text/plain")
    with patch("forecastbox.domain.run.service.run_db.insert_run_large_output", return_value="3") as insert_mock:
        service._store_output(execution, png, b"\x89PNG")
        service._store_output(execution, text, b"hi")
    insert_mock.assert_called_once_with("run-1", 1, "user-1", b"\x89PNG")
    assert (png.value, png.run_large_output_id) == (None, "3")
    assert (text.value, text.run_large_output_id) == ("hi", None)


def test_poll_and_update_does_not_store_output_above_size_limit() -> None:
    outputs = RunOutputs(
        outputs={TaskId("task-img"): RunOutputCharacteristic(original_block=BlockInstanceId("sink"), mime_type="image/png")}
    )
    execution = _make_running_execution(outputs)
    cascade_response = _make_cascade_response([TaskId("task-img")], pct="50.00")
    update_mock = MagicMock()

    with (
        patch(
            "forecastbox.domain.run.service.client.request_response",
            side_effect=lambda request, url: (
                cascade_response if isinstance(request, api.JobProgressRequest) else SimpleNamespace(error=None)
            ),
        ),
        patch("forecastbox.domain.run.service.get_gateway_url", return_value="tcp://gw"),
        patch("forecastbox.domain.run.service.run_db.update_run_runtime", new=update_mock),
        patch("forecastbox.domain.run.service.run_db.insert_run_large_output") as insert_mock,
        patch("forecastbox.domain.run.service.api.decoded_result", return_value=b"x" * (1024 * 1024 + 1)),
    ):
        service.poll_and_update(cast(RunRecord, execution))

    insert_mock.assert_not_called()
    stored = RunOutputs.model_validate(update_mock.call_args.kwargs["outputs"]).outputs[TaskId("task-img")]
    assert stored.uncacheable is True
    assert stored.value is None and stored.run_large_output_id is None

    # a further poll does not retrieve it again
    outputs2 = RunOutputs(outputs={TaskId("task-img"): stored})
    calls: list[object] = []
    with (
        patch(
            "forecastbox.domain.run.service.client.request_response",
            side_effect=lambda request, url: calls.append(request) or cascade_response,
        ),
        patch("forecastbox.domain.run.service.get_gateway_url", return_value="tcp://gw"),
        patch("forecastbox.domain.run.service.run_db.update_run_runtime", new=MagicMock()),
    ):
        service.poll_and_update(cast(RunRecord, _make_running_execution(outputs2)))
    assert len(calls) == 1


def test_poll_and_update_skips_non_storeable_output() -> None:
    outputs = RunOutputs(
        outputs={
            TaskId("task-bin"): RunOutputCharacteristic(
                original_block=BlockInstanceId("sink"), mime_type="application/octet-stream", value=None
            )
        }
    )
    execution = _make_running_execution(outputs)
    cascade_response = _make_cascade_response([TaskId("task-bin")], pct="50.00")

    call_count = 0

    def _fake_request_response(request: object, url: str) -> object:
        nonlocal call_count
        call_count += 1
        return cascade_response  # only the progress request should be made

    update_mock = MagicMock()

    with (
        patch("forecastbox.domain.run.service.client.request_response", side_effect=_fake_request_response),
        patch("forecastbox.domain.run.service.get_gateway_url", return_value="tcp://gw"),
        patch("forecastbox.domain.run.service.run_db.update_run_runtime", new=update_mock),
    ):
        service.poll_and_update(cast(RunRecord, execution))

    # Only the JobProgressRequest was made — no ResultRetrievalRequest
    assert call_count == 1
    # outputs kwarg not passed since nothing was fetched
    assert "outputs" not in update_mock.call_args.kwargs


def test_poll_and_update_does_not_refetch_already_cached_value() -> None:
    outputs = RunOutputs(
        outputs={
            TaskId("task-text"): RunOutputCharacteristic(
                original_block=BlockInstanceId("sink"), mime_type="text/plain", value="already cached"
            )
        }
    )
    execution = _make_running_execution(outputs)
    cascade_response = _make_cascade_response([TaskId("task-text")], pct="50.00")

    call_count = 0

    def _fake_request_response(request: object, url: str) -> object:
        nonlocal call_count
        call_count += 1
        return cascade_response

    update_mock = MagicMock()

    with (
        patch("forecastbox.domain.run.service.client.request_response", side_effect=_fake_request_response),
        patch("forecastbox.domain.run.service.get_gateway_url", return_value="tcp://gw"),
        patch("forecastbox.domain.run.service.run_db.update_run_runtime", new=update_mock),
    ):
        service.poll_and_update(cast(RunRecord, execution))

    # Only the JobProgressRequest, no ResultRetrievalRequest
    assert call_count == 1
    assert "outputs" not in update_mock.call_args.kwargs


def test_poll_and_update_handles_fetch_failure_gracefully() -> None:
    outputs = RunOutputs(
        outputs={TaskId("task-text"): RunOutputCharacteristic(original_block=BlockInstanceId("sink"), mime_type="text/plain", value=None)}
    )
    execution = _make_running_execution(outputs)
    cascade_response = _make_cascade_response([TaskId("task-text")], pct="50.00")

    call_count = 0

    def _fake_request_response(request: object, url: str) -> object:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return cascade_response
        raise TimeoutError("cascade unreachable")

    update_mock = MagicMock()

    with (
        patch("forecastbox.domain.run.service.client.request_response", side_effect=_fake_request_response),
        patch("forecastbox.domain.run.service.get_gateway_url", return_value="tcp://gw"),
        patch("forecastbox.domain.run.service.run_db.update_run_runtime", new=update_mock),
    ):
        detail = service.poll_and_update(cast(RunRecord, execution))

    # Polling itself must succeed — the fetch failure is non-fatal
    assert detail.status == "running"
    # No outputs update since nothing was successfully fetched
    assert "outputs" not in update_mock.call_args.kwargs


def test_poll_and_update_failed_job_exposes_cached_values_as_available() -> None:
    outputs = RunOutputs(
        outputs={
            TaskId("task-text"): RunOutputCharacteristic(
                original_block=BlockInstanceId("sink"), mime_type="text/plain", value="cached output"
            ),
            TaskId("task-bin"): RunOutputCharacteristic(original_block=BlockInstanceId("sink2"), mime_type="image/png", value=None),
        }
    )
    execution = cast(
        RunRecord,
        SimpleNamespace(
            run_id="run-1",
            attempt_count=1,
            status="failed",
            created_at=dt.datetime(2026, 5, 12),
            updated_at=dt.datetime(2026, 5, 12),
            created_by="user-1",
            blueprint_id="bp-1",
            blueprint_version=1,
            error="evicted from gateway",
            progress=None,
            cascade_job_id="job-1",
            cascade_gateway_id=None,
            outputs=outputs.model_dump(),
            compiler_runtime_context={},
        ),
    )

    detail = service.poll_and_update(execution)

    assert detail.status == "failed"
    # Only the task with a locally cached value is available
    assert detail.available_task_ids == [TaskId("task-text")]


def test_poll_and_update_completed_job_with_changed_gateway_exposes_cached_values_and_lost_tasks() -> None:
    outputs = RunOutputs(
        outputs={
            TaskId("task-text"): RunOutputCharacteristic(
                original_block=BlockInstanceId("sink"), mime_type="text/plain", value="cached output"
            ),
            TaskId("task-image"): RunOutputCharacteristic(original_block=BlockInstanceId("sink2"), mime_type="image/png", value=None),
        }
    )
    execution = _make_running_execution(outputs)
    execution.status = "completed"
    execution.cascade_gateway_id = "localhost:20260101T000000Z"

    with patch("forecastbox.domain.run.service.get_current_gateway_id", return_value="localhost:20260101T000001Z"):
        detail = service.poll_and_update(cast(RunRecord, execution))

    assert detail.status == "completed"
    assert detail.available_task_ids == [TaskId("task-text")]
    assert detail.lost_task_ids == {TaskId("task-image"): "Gateway Proc changed"}


def _stopping_execution() -> SimpleNamespace:
    execution = _make_running_execution(None)
    execution.status = "stopping"
    return execution


def test_poll_and_update_stopping_still_running_reissues_stop() -> None:
    response = _make_cascade_response([], pct="50.00")
    update_mock = MagicMock(return_value=True)
    submit_mock = MagicMock()
    with (
        patch("forecastbox.domain.run.service.client.request_response", return_value=response),
        patch("forecastbox.domain.run.service.get_gateway_url", return_value="tcp://gw"),
        patch("forecastbox.domain.run.service.run_db.update_run_runtime", new=update_mock),
        patch("forecastbox.domain.run.service.submit_stop_cascade", new=submit_mock),
    ):
        detail = service.poll_and_update(cast(RunRecord, _stopping_execution()))
    assert detail.status == "stopping"
    submit_mock.assert_called_once_with("run-1", 1, "job-1")
    update_mock.assert_not_called()


def test_poll_and_update_stopping_unknown_to_gateway_becomes_stopped() -> None:
    response = SimpleNamespace(progresses={}, datasets={}, error=None, completed_task_ids=None, planned_task_ids=None)
    update_mock = MagicMock(return_value=True)
    with (
        patch("forecastbox.domain.run.service.client.request_response", return_value=response),
        patch("forecastbox.domain.run.service.get_gateway_url", return_value="tcp://gw"),
        patch("forecastbox.domain.run.service.run_db.update_run_runtime", new=update_mock),
    ):
        detail = service.poll_and_update(cast(RunRecord, _stopping_execution()))
    assert detail.status == "stopped"
    assert update_mock.call_args.kwargs["expected_status"] == "stopping"
    assert update_mock.call_args.kwargs["status"] == "stopped"


def test_poll_and_update_stopping_completed_overrides_stopping() -> None:
    response = _make_cascade_response([], completed=True, pct="100.00")
    update_mock = MagicMock(return_value=True)
    with (
        patch("forecastbox.domain.run.service.client.request_response", return_value=response),
        patch("forecastbox.domain.run.service.get_gateway_url", return_value="tcp://gw"),
        patch("forecastbox.domain.run.service.run_db.update_run_runtime", new=update_mock),
    ):
        detail = service.poll_and_update(cast(RunRecord, _stopping_execution()))
    assert detail.status == "completed"
    assert update_mock.call_args.kwargs["expected_status"] == "stopping"


def test_poll_and_update_rereads_when_status_write_loses() -> None:
    """A lost compare-and-swap leads to re-reading the run and polling again on the fresh record."""
    response = _make_cascade_response([], pct="50.00")
    stale = _make_running_execution(None)
    fresh = _stopping_execution()
    update_mock = MagicMock(return_value=False)
    submit_mock = MagicMock()
    with (
        patch("forecastbox.domain.run.service.client.request_response", return_value=response),
        patch("forecastbox.domain.run.service.get_gateway_url", return_value="tcp://gw"),
        patch("forecastbox.domain.run.service.run_db.update_run_runtime", new=update_mock),
        patch("forecastbox.domain.run.service.run_db.get_run_unchecked", return_value=fresh),
        patch("forecastbox.domain.run.service.submit_stop_cascade", new=submit_mock),
    ):
        detail = service.poll_and_update(cast(RunRecord, stale))
    assert detail.status == "stopping"
    assert update_mock.call_args.kwargs["expected_status"] == "running"
    submit_mock.assert_called_once()


def test_poll_and_update_stopped_makes_no_gateway_call() -> None:
    execution = _stopping_execution()
    execution.status = "stopped"
    with patch("forecastbox.domain.run.service.client.request_response") as rr:
        detail = service.poll_and_update(cast(RunRecord, execution))
    assert detail.status == "stopped"
    rr.assert_not_called()


def test_poll_and_update_gives_up_when_status_write_keeps_losing() -> None:
    response = _make_cascade_response([], pct="50.00")
    execution = _make_running_execution(None)
    with (
        patch("forecastbox.domain.run.service.client.request_response", return_value=response),
        patch("forecastbox.domain.run.service.get_gateway_url", return_value="tcp://gw"),
        patch("forecastbox.domain.run.service.run_db.update_run_runtime", new=MagicMock(return_value=False)),
        patch("forecastbox.domain.run.service.run_db.get_run_unchecked", return_value=execution),
    ):
        with pytest.raises(RunConcurrencyIssue):
            service.poll_and_update(cast(RunRecord, execution))


def test_poll_and_update_raises_not_found_when_run_vanishes_during_retry() -> None:
    response = _make_cascade_response([], pct="50.00")
    with (
        patch("forecastbox.domain.run.service.client.request_response", return_value=response),
        patch("forecastbox.domain.run.service.get_gateway_url", return_value="tcp://gw"),
        patch("forecastbox.domain.run.service.run_db.update_run_runtime", new=MagicMock(return_value=False)),
        patch("forecastbox.domain.run.service.run_db.get_run_unchecked", return_value=None),
    ):
        with pytest.raises(RunNotFound):
            service.poll_and_update(cast(RunRecord, _make_running_execution(None)))


def test_submit_run_sync_marks_failed_when_submission_rejected() -> None:
    from forecastbox.utility.concurrency.manager import SubmissionRejected

    blueprint = SimpleNamespace(builder={"x": 1}, blueprint_id="bp", version=1)
    auth = SimpleNamespace(user_id="u")
    with (
        patch.object(service.run_db, "upsert_run", return_value=("rid", 1, dt.datetime.now())),
        patch.object(service.run_db, "update_run_runtime", return_value=True) as update,
        patch.object(service.execution_manager, "submit_monitored", side_effect=SubmissionRejected("full")),
    ):
        result = service.submit_run_sync(cast(Any, blueprint), cast(Any, auth))
    assert result.e is not None
    assert update.call_args.kwargs["expected_status"] == "submitted"
    assert update.call_args.kwargs["status"] == "failed"


def test_fetch_storeable_outputs_returns_only_fetched(caplog: pytest.LogCaptureFixture) -> None:
    def _fake(request: object, url: str) -> object:
        if request.dataset_id.task == "bad":  # ty: ignore[missing-attribute]
            raise TimeoutError("down")
        return SimpleNamespace(error=None)

    with (
        patch("forecastbox.domain.run.service.client.request_response", side_effect=_fake),
        patch("forecastbox.domain.run.service.get_gateway_url", return_value="tcp://gw"),
        patch("forecastbox.domain.run.service.api.decoded_result", return_value=b"hello", create=True),
        caplog.at_level("WARNING"),
    ):
        values, too_large = service._fetch_storeable_outputs(JobId("job-1"), {TaskId("ok"): "text/plain", TaskId("bad"): "text/plain"})
    assert values == {TaskId("ok"): b"hello"}
    assert too_large == set()
    assert "Failed to fetch value for task" in caplog.text


@pytest.mark.asyncio
async def test_run_route_polls_as_single_general_pool_task(monkeypatch: pytest.MonkeyPatch) -> None:
    from forecastbox.routes import run as run_route
    from forecastbox.utility.concurrency.manager import execution_manager
    from forecastbox.utility.config import ConcurrentPools

    calls: list[tuple[object, str]] = []

    async def _recording(pool: object, name: object, task: object) -> object:
        calls.append((pool, str(name)))
        return "detail"

    monkeypatch.setattr(execution_manager, "awaitable_submit", _recording)
    assert await run_route._poll_run(cast(RunRecord, _make_running_execution(None))) == "detail"
    assert calls == [(ConcurrentPools.General, "run.poll")]


@pytest.mark.asyncio
async def test_gateway_start_and_artifact_delete_routing(monkeypatch: pytest.MonkeyPatch) -> None:
    from forecastbox.domain.artifact.base import CompositeArtifactId
    from forecastbox.routes import artifacts as artifacts_route
    from forecastbox.routes import gateway as gateway_route
    from forecastbox.utility.concurrency.manager import execution_manager
    from forecastbox.utility.config import ConcurrentPools

    calls: list[tuple[object, str]] = []

    async def _recording(pool: object, name: object, task: object) -> object:
        calls.append((pool, str(name)))
        return SimpleNamespace(t=1, e=None) if str(name) == "artifact.delete" else None

    monkeypatch.setattr(execution_manager, "awaitable_submit", _recording)
    await gateway_route.start_gateway()
    await artifacts_route.delete_model_endpoint(cast(CompositeArtifactId, object()))
    assert calls == [(ConcurrentPools.General, "gateway.start"), (ConcurrentPools.ArtifactIo, "artifact.delete")]
