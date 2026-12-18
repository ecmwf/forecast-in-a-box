import io
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from cascade.controller.report import JobId
from cascade.low.serde import json_dumps, json_loads

from forecastbox.domain.gateway.logs import BackendId, LogSession, LogSessionNotInitialized, scan_log_root
from forecastbox.domain.gateway.types import GatewayId
from forecastbox.domain.run import logs
from forecastbox.domain.run.exceptions import OutputPathNotFound
from forecastbox.utility.concurrency.manager import execution_manager
from forecastbox.utility.config import ConcurrentPools


def test_fetch_gateway_job_state_timeout() -> None:
    with (
        patch.object(logs.client, "request_response", side_effect=TimeoutError()),
        patch.object(logs, "get_gateway_url", return_value="tcp://gw"),
    ):
        assert logs.fetch_gateway_job_state(JobId("j1")) == {"progresses": {}, "datasets": {}, "error": "TimeoutError"}


def test_fetch_gateway_job_state_generic_error() -> None:
    with (
        patch.object(logs.client, "request_response", side_effect=ValueError("boom")),
        patch.object(logs, "get_gateway_url", return_value="tcp://gw"),
    ):
        state = logs.fetch_gateway_job_state(JobId("j1"))
    assert state["error"] == repr(ValueError("boom"))


B1 = "20260515T100000Z"
B2 = "20260516T100000Z"
B3 = "20260517T100000Z"
G1 = "20260515T100001Z"


def _session(root: Path, backend: str = B2) -> LogSession:
    return LogSession(root=root, backend_id=BackendId(backend), started_at=datetime(2026, 5, 16, 10, tzinfo=UTC))


def _populate(root: Path) -> None:
    (root / f"backend-{B1}.logs.txt").write_text("b1")
    (root / f"backend-{B2}.logs.txt").write_text("b2")
    (root / f"backend-{B3}.logs.txt").write_text("b3")
    (root / f"gateway-{G1}-{B1}.logs.txt").write_text("g1")
    job = root / f"job-20260515T100002Z-j1-{B1}"
    job.mkdir()
    (job / "controller.controller.logs.txt").write_text("c")
    (job / "host_0.worker_0.logs.txt").write_text("w")
    other = root / f"job-20260515T100003Z-j2-{B1}"
    other.mkdir()
    (other / "controller.controller.logs.txt").write_text("c2")
    for backend in (B1, B2, B3):
        lens = root / f"lens-abc-{backend}"
        lens.mkdir()
        (lens / "stdout.txt").write_text("o")
    (root / "foreign.txt").write_text("x")


def _select(root: Path, job: str = "j1", gateway: str | None = f"localhost:{G1}") -> logs.LogSelection:
    return logs.select_log_files(scan_log_root(root), JobId(job), None if gateway is None else GatewayId(gateway), _session(root))


def test_select_complete(tmp_path: Path) -> None:
    _populate(tmp_path)
    selection = _select(tmp_path)
    names = sorted(name for _, name in selection.files)
    assert names == sorted(
        [
            "job_j1.controller.controller.logs.txt",
            "job_j1.host_0.worker_0.logs.txt",
            f"gateway-{G1}-{B1}.logs.txt",
            f"backend-{B1}.logs.txt",
            f"backend-{B2}.logs.txt",
            f"lens-abc-{B1}.stdout.txt",
            f"lens-abc-{B2}.stdout.txt",
        ]
    )
    assert selection.notes == ()
    assert selection.manifest["submission_backend_id"] == B1
    assert selection.manifest["cascade_gateway_id"] == f"localhost:{G1}"


def test_select_submission_backend_equals_current_has_no_duplicates(tmp_path: Path) -> None:
    _populate(tmp_path)
    selection = logs.select_log_files(scan_log_root(tmp_path), JobId("j1"), GatewayId(f"localhost:{G1}"), _session(tmp_path, B1))
    names = [name for _, name in selection.files]
    assert len(names) == len(set(names))
    assert f"backend-{B2}.logs.txt" not in names


def test_select_job_missing_uses_gateway_backend(tmp_path: Path) -> None:
    _populate(tmp_path)
    selection = _select(tmp_path, job="nope")
    names = {name for _, name in selection.files}
    assert f"gateway-{G1}-{B1}.logs.txt" in names
    assert f"backend-{B1}.logs.txt" in names
    assert not any(n.startswith("job_") for n in names)
    assert any("job directory not found" in n for n in selection.notes)
    assert selection.manifest["submission_backend_id"] == B1


def test_select_both_missing(tmp_path: Path) -> None:
    _populate(tmp_path)
    selection = _select(tmp_path, job="nope", gateway="localhost:20200101T000000Z")
    names = {name for _, name in selection.files}
    assert names == {f"backend-{B2}.logs.txt", f"lens-abc-{B2}.stdout.txt"}
    assert "submission backend unknown" in selection.notes
    assert any("gateway log not found" in n for n in selection.notes)


@pytest.mark.parametrize("gateway", [None, "host:unmanaged", "otherhost:20260515T100001Z"])
def test_select_non_local_gateway(tmp_path: Path, gateway: str | None) -> None:
    _populate(tmp_path)
    selection = _select(tmp_path, gateway=gateway)
    names = {name for _, name in selection.files}
    assert not any(n.startswith("gateway-") for n in names)
    assert "job_j1.controller.controller.logs.txt" in names
    assert any("not a local gateway" in n for n in selection.notes)


def test_build_logs_archive_contents(tmp_path: Path) -> None:
    _populate(tmp_path)
    with patch.object(logs, "get_log_session", return_value=_session(tmp_path)):
        data = logs.build_logs_archive(JobId("j1"), GatewayId(f"localhost:{G1}"), b"{}", {"a": 1})
    zf = zipfile.ZipFile(io.BytesIO(data))
    names = set(zf.namelist())
    assert names == {
        "db_entity.json",
        "gw_state.json",
        "logs_selection.json",
        "job_j1.controller.controller.logs.txt",
        "job_j1.host_0.worker_0.logs.txt",
        f"gateway-{G1}-{B1}.logs.txt",
        f"backend-{B1}.logs.txt",
        f"backend-{B2}.logs.txt",
        f"lens-abc-{B1}.stdout.txt",
        f"lens-abc-{B2}.stdout.txt",
    }
    manifest = json_loads(zf.read("logs_selection.json"))
    assert manifest["errors"] == []
    assert {f["archive_name"] for f in manifest["files"]} == names - {"db_entity.json", "gw_state.json", "logs_selection.json"}


def test_build_logs_archive_file_vanishing_is_reported(tmp_path: Path) -> None:
    _populate(tmp_path)
    session = _session(tmp_path)
    real_select = logs.select_log_files

    def select_then_delete(*args: Any, **kwargs: Any) -> logs.LogSelection:
        selection = real_select(*args, **kwargs)
        (tmp_path / f"backend-{B1}.logs.txt").unlink()
        return selection

    with patch.object(logs, "get_log_session", return_value=session), patch.object(logs, "select_log_files", select_then_delete):
        data = logs.build_logs_archive(JobId("j1"), GatewayId(f"localhost:{G1}"), b"{}", {})
    zf = zipfile.ZipFile(io.BytesIO(data))
    manifest = json_loads(zf.read("logs_selection.json"))
    assert [e["archive_name"] for e in manifest["errors"]] == [f"backend-{B1}.logs.txt"]
    assert "job_j1.controller.controller.logs.txt" in zf.namelist()


def test_build_logs_archive_missing_session() -> None:
    with patch.object(logs, "get_log_session", side_effect=LogSessionNotInitialized("nope")):
        data = logs.build_logs_archive(JobId("j1"), None, b"{}", {})
    assert b"nope" in zipfile.ZipFile(io.BytesIO(data)).read("logs_directory.error.txt")


@pytest.mark.asyncio
async def test_get_run_logs_archive_pools(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, str]] = []

    async def fake(pool: Any, name: Any, task: Any) -> Any:
        calls.append((pool, str(name)))
        return task()

    monkeypatch.setattr(execution_manager, "awaitable_submit", fake)
    monkeypatch.setattr(logs, "fetch_gateway_job_state", MagicMock(return_value={"x": 1}))
    monkeypatch.setattr(logs, "build_logs_archive", MagicMock(return_value=b"zip"))
    run = SimpleNamespace(cascade_job_id="j1", cascade_gateway_id="localhost:20260515T100001Z")
    with patch.object(logs, "asdict", return_value={"a": 1}):
        assert await logs.get_run_logs_archive(run) == b"zip"  # ty: ignore[invalid-argument-type]
    assert calls == [(ConcurrentPools.General, "run.logs.gateway-state"), (ConcurrentPools.Io, "run.logs.build-archive")]
    logs.build_logs_archive.assert_called_once_with("j1", "localhost:20260515T100001Z", json_dumps({"a": 1}), {"x": 1})  # ty: ignore[missing-attribute]


def test_build_output_archive_directory(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.txt").write_text("a")
    (tmp_path / "b.txt").write_text("b")
    data = logs.build_output_archive(tmp_path, "root")
    names = set(zipfile.ZipFile(io.BytesIO(data)).namelist())
    assert names == {"root/", "root/sub/", "root/sub/a.txt", "root/b.txt"}


@pytest.mark.asyncio
async def test_get_output_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, str]] = []

    async def fake(pool: Any, name: Any, task: Any) -> Any:
        calls.append((pool, str(name)))
        return task()

    monkeypatch.setattr(execution_manager, "awaitable_submit", fake)
    f = tmp_path / "x.txt"
    f.write_text("x")
    data, root = await logs.get_output_archive(f)
    assert root == "x.txt"
    assert zipfile.ZipFile(io.BytesIO(data)).namelist() == ["x.txt"]
    assert calls == [(ConcurrentPools.Io, "run.output.build-archive")]
    with pytest.raises(OutputPathNotFound):
        await logs.get_output_archive(tmp_path / "missing")
