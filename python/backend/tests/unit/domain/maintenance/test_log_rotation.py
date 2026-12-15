# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Unit tests for log rotation."""

import os
import pathlib
import shutil
import threading
import time
from collections.abc import Callable, Generator

import pytest

import forecastbox.domain.maintenance.log_rotation as lr
from forecastbox.domain.gateway.logs import BackendId, LogEntity, LogSession, scan_log_root
from forecastbox.domain.gateway.types import GatewayId
from forecastbox.domain.maintenance.exceptions import LogRotationNotRunning
from forecastbox.utility.time import current_time

DAY = 86400
NOW = 1_800_000_000.0
CUR = "20260101T000000Z"
OLD = "20250101T000000Z"
GW = "20260101T000100Z"


@pytest.fixture(autouse=True)
def reset_runtime() -> Generator[None, None, None]:
    lr.LogRotationRuntime.status = lr.LogRotationStatus(state=lr.LogRotationState.stopped)
    lr.LogRotationRuntime.wake.clear()
    yield
    lr.LogRotationRuntime.status = lr.LogRotationStatus(state=lr.LogRotationState.stopped)
    lr.LogRotationRuntime.wake.clear()


def _touch(path: pathlib.Path, age_days: float) -> pathlib.Path:
    t = NOW - age_days * DAY
    os.utime(path, (t, t))
    return path


def _file(root: pathlib.Path, name: str, age_days: float) -> pathlib.Path:
    p = root / name
    p.write_text("x")
    return _touch(p, age_days)


def _dir(root: pathlib.Path, name: str, age_days: float) -> pathlib.Path:
    p = root / name
    p.mkdir()
    f = p / "a.txt"
    f.write_text("x")
    _touch(f, age_days)
    _touch(p, 0)
    return p


def _rotate(
    root: pathlib.Path,
    protected: lr.Protection = lambda e, a: False,
    max_age_days: int | None = None,
    max_entity_count: int | None = None,
    stop: threading.Event | None = None,
) -> lr.RotationResult:
    return lr._rotate_once(root, NOW, protected, max_age_days, max_entity_count, stop or threading.Event())


def _names(root: pathlib.Path) -> set[str]:
    return {p.name for p in root.iterdir()}


def test_age_rule(tmp_path: pathlib.Path) -> None:
    _file(tmp_path, f"backend-{OLD}.logs.txt", 10)
    _dir(tmp_path, f"job-{OLD}-j1-{OLD}", 8)
    _dir(tmp_path, f"lens-l1-{OLD}", 6)
    _file(tmp_path, f"gateway-{GW}-{OLD}.logs.txt", 1)
    result = _rotate(tmp_path, max_age_days=7)
    assert result.deleted == 2
    assert _names(tmp_path) == {f"lens-l1-{OLD}", f"gateway-{GW}-{OLD}.logs.txt"}


def test_directory_age_is_newest_file(tmp_path: pathlib.Path) -> None:
    d = _dir(tmp_path, f"job-{OLD}-j1-{OLD}", 20)
    _touch(_file(d, "b.txt", 1), 1)
    _rotate(tmp_path, max_age_days=7)
    assert d.exists()


def test_empty_directory_uses_own_mtime(tmp_path: pathlib.Path) -> None:
    d = tmp_path / f"lens-l1-{OLD}"
    d.mkdir()
    _touch(d, 30)
    _rotate(tmp_path, max_age_days=7)
    assert not d.exists()


def test_count_rule_oldest_first(tmp_path: pathlib.Path) -> None:
    for i in range(5):
        _file(tmp_path, f"backend-2025010{i + 1}T000000Z.logs.txt", i)
    result = _rotate(tmp_path, max_entity_count=2)
    assert result.deleted == 3
    assert _names(tmp_path) == {"backend-20250101T000000Z.logs.txt", "backend-20250102T000000Z.logs.txt"}


def test_count_zero_deletes_all_unprotected(tmp_path: pathlib.Path) -> None:
    keep = _file(tmp_path, f"backend-{CUR}.logs.txt", 0)
    _file(tmp_path, f"backend-{OLD}.logs.txt", 0)
    _dir(tmp_path, f"job-{OLD}-j1-{OLD}", 0)
    _rotate(tmp_path, protected=lambda e, a: e.path == keep, max_entity_count=0)
    assert _names(tmp_path) == {keep.name}


def test_count_accounts_for_age_deleted(tmp_path: pathlib.Path) -> None:
    _file(tmp_path, "backend-20250101T000000Z.logs.txt", 30)
    _file(tmp_path, "backend-20250102T000000Z.logs.txt", 2)
    _file(tmp_path, "backend-20250103T000000Z.logs.txt", 1)
    result = _rotate(tmp_path, max_age_days=7, max_entity_count=2)
    assert result.deleted == 1


def test_none_disables_rules(tmp_path: pathlib.Path) -> None:
    _file(tmp_path, f"backend-{OLD}.logs.txt", 1000)
    assert _rotate(tmp_path).deleted == 0
    assert _rotate(tmp_path, max_age_days=None, max_entity_count=None).deleted == 0
    assert _rotate(tmp_path, max_entity_count=5).deleted == 0
    assert _rotate(tmp_path, max_age_days=7).deleted == 1


def test_foreign_entries_untouched(tmp_path: pathlib.Path) -> None:
    (tmp_path / "foreign.txt").write_text("x")
    (tmp_path / "foreigndir").mkdir()
    target = tmp_path.parent / (tmp_path.name + "-target")
    target.mkdir()
    (tmp_path / f"lens-l1-{OLD}").symlink_to(target, target_is_directory=True)
    (tmp_path / f"job-{OLD}-j1-{OLD}").write_text("file where dir expected")
    (tmp_path / f"backend-{OLD}.logs.txt").mkdir()
    for p in tmp_path.iterdir():
        _touch(p, 1000) if not p.is_symlink() else None
    before = _names(tmp_path)
    result = _rotate(tmp_path, max_age_days=1, max_entity_count=0)
    assert result.deleted == 0
    assert _names(tmp_path) == before
    assert target.exists()
    shutil.rmtree(target)


def test_vanished_entity_and_oserror(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _file(tmp_path, f"backend-{OLD}.logs.txt", 10)
    _file(tmp_path, "backend-20250102T000000Z.logs.txt", 10)
    _file(tmp_path, "backend-20250103T000000Z.logs.txt", 10)
    seen: list[LogEntity] = []

    def fake_delete(entity: LogEntity) -> None:
        seen.append(entity)
        if len(seen) == 1:
            raise FileNotFoundError
        if len(seen) == 2:
            raise PermissionError
        os.unlink(entity.path)

    monkeypatch.setattr(lr, "_delete", fake_delete)
    result = _rotate(tmp_path, max_age_days=1)
    assert len(seen) == 3
    assert result.deleted == 1
    assert result.failed == 1


def test_stop_event_stops_deleting(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for i in range(3):
        _file(tmp_path, f"backend-2025010{i + 1}T000000Z.logs.txt", 10)
    stop = threading.Event()
    original = lr._delete

    def deleting(entity: LogEntity) -> None:
        original(entity)
        stop.set()

    monkeypatch.setattr(lr, "_delete", deleting)
    result = _rotate(tmp_path, max_age_days=1, stop=stop)
    assert result.deleted == 1
    assert len(_names(tmp_path)) == 2


def _setup_predicate(
    monkeypatch: pytest.MonkeyPatch,
    root: pathlib.Path,
    *,
    gateway: str | None = None,
    jobs: frozenset[str] = frozenset(),
    lenses: frozenset[str] = frozenset(),
) -> lr.Protection:
    session = LogSession(root=root, backend_id=BackendId(CUR), started_at=current_time("dbref"))
    monkeypatch.setattr(lr, "get_log_session", lambda: session)

    def current() -> GatewayId:
        if gateway is None:
            raise RuntimeError("no gateway")
        return GatewayId(f"localhost:{gateway}")

    monkeypatch.setattr(lr, "get_current_gateway_id", current)
    monkeypatch.setattr(lr, "list_active_cascade_job_ids", lambda: jobs)
    monkeypatch.setattr(lr, "list_live_lens_instance_ids", lambda: lenses)
    return lr._protection_predicate()


def _entity(root: pathlib.Path, name: str) -> LogEntity:
    return next(e for e in scan_log_root(root) if e.path.name == name)


def test_protection_current_backend(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _file(tmp_path, f"backend-{CUR}.logs.txt", 100)
    p = _setup_predicate(monkeypatch, tmp_path)
    assert p(_entity(tmp_path, f"backend-{CUR}.logs.txt"), 100 * DAY)


def test_protection_current_gateway(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _file(tmp_path, f"gateway-{GW}-{CUR}.logs.txt", 100)
    _file(tmp_path, f"gateway-{OLD}-{CUR}.logs.txt", 100)
    p = _setup_predicate(monkeypatch, tmp_path, gateway=GW)
    assert p(_entity(tmp_path, f"gateway-{GW}-{CUR}.logs.txt"), 100 * DAY)
    assert not p(_entity(tmp_path, f"gateway-{OLD}-{CUR}.logs.txt"), 100 * DAY)
    p = _setup_predicate(monkeypatch, tmp_path)
    assert not p(_entity(tmp_path, f"gateway-{GW}-{CUR}.logs.txt"), 100 * DAY)


def test_protection_active_job(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _dir(tmp_path, f"job-{OLD}-j1-{CUR}", 100)
    _dir(tmp_path, f"job-{OLD}-j2-{CUR}", 100)
    p = _setup_predicate(monkeypatch, tmp_path, jobs=frozenset({"j1"}))
    assert p(_entity(tmp_path, f"job-{OLD}-j1-{CUR}"), 100 * DAY)
    assert not p(_entity(tmp_path, f"job-{OLD}-j2-{CUR}"), 100 * DAY)


def test_protection_live_lens(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _dir(tmp_path, f"lens-l1-{CUR}", 100)
    _dir(tmp_path, f"lens-l2-{CUR}", 100)
    p = _setup_predicate(monkeypatch, tmp_path, lenses=frozenset({"l1"}))
    assert p(_entity(tmp_path, f"lens-l1-{CUR}"), 100 * DAY)
    assert not p(_entity(tmp_path, f"lens-l2-{CUR}"), 100 * DAY)


def test_protection_foreign_backend_grace(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _file(tmp_path, f"backend-{OLD}.logs.txt", 0)
    p = _setup_predicate(monkeypatch, tmp_path)
    e = _entity(tmp_path, f"backend-{OLD}.logs.txt")
    assert p(e, lr.FOREIGN_BACKEND_GRACE_SECONDS - 1)
    assert not p(e, lr.FOREIGN_BACKEND_GRACE_SECONDS + 1)


def _wait_for(predicate: Callable[[], bool], timeout: float = 2.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_entrypoint_lifecycle(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def fake_run(stop_event: threading.Event) -> None:
        calls.append(1)
        lr._publish(last_success_at=current_time("liveness"), last_deleted_count=0)

    monkeypatch.setattr(lr, "_run_once", fake_run)
    monkeypatch.setattr(lr, "INITIAL_DELAY_SECONDS", 0.3)
    stop = threading.Event()
    thread = threading.Thread(target=lr.log_rotation_entrypoint, args=(stop,))
    thread.start()
    try:
        assert _wait_for(lambda: lr.log_rotation_status().state == lr.LogRotationState.idle)
        time.sleep(0.1)
        assert calls == []
        assert _wait_for(lambda: len(calls) == 1)
        assert lr.log_rotation_status().last_success_at is not None
        monkeypatch.setattr(lr, "ROTATION_INTERVAL_SECONDS", 3600)
        lr.trigger_log_rotation()
        assert _wait_for(lambda: len(calls) == 2)
    finally:
        stop.set()
        lr.log_rotation_stop_request(1.0)
        thread.join(timeout=5)
    assert lr.log_rotation_status().state == lr.LogRotationState.stopped
    with pytest.raises(LogRotationNotRunning):
        lr.trigger_log_rotation()


def test_trigger_early_wake(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(lr, "_run_once", lambda stop_event: calls.append(1))
    monkeypatch.setattr(lr, "INITIAL_DELAY_SECONDS", 3600)
    stop = threading.Event()
    thread = threading.Thread(target=lr.log_rotation_entrypoint, args=(stop,))
    thread.start()
    try:
        assert _wait_for(lambda: lr.log_rotation_status().state == lr.LogRotationState.idle)
        lr.trigger_log_rotation()
        assert _wait_for(lambda: len(calls) == 1)
    finally:
        stop.set()
        lr.log_rotation_stop_request(1.0)
        thread.join(timeout=5)
