import os
import pathlib
from datetime import UTC, datetime

import pytest

from forecastbox.domain.gateway import logs
from forecastbox.domain.gateway.logs import (
    BackendId,
    LogDirectoryUnusable,
    LogEntityKind,
    LogSession,
    backend_log_path,
    entity_files,
    gateway_log_path,
    job_logging_template,
    lens_log_dir,
    scan_log_root,
)

B = "20260515T100000Z"
G = "20260515T100001Z"
C = "20260515T100002Z"


def _session(root: pathlib.Path) -> LogSession:
    return LogSession(root=root, backend_id=BackendId(B), started_at=datetime(2026, 5, 15, 10, tzinfo=UTC))


def test_round_trip_all_kinds(tmp_path: pathlib.Path) -> None:
    session = _session(tmp_path)
    backend_log_path(session).write_text("")
    (tmp_path / f"gateway-{G}-{B}.logs.txt").write_text("")
    # job names as produced by the cascade template
    job_name = job_logging_template(str(tmp_path), session.backend_id).split("/")[-2].format(createdAt=C, jobId="my-job-1")
    (tmp_path / job_name).mkdir()
    lens_log_dir(session, "uuid-1").mkdir()

    entities = {e.kind: e for e in scan_log_root(tmp_path)}
    assert set(entities) == set(LogEntityKind)
    assert entities[LogEntityKind.backend].backend_id == B
    assert entities[LogEntityKind.gateway].gateway_token == G
    assert entities[LogEntityKind.gateway].backend_id == B
    job = entities[LogEntityKind.job]
    assert (job.job_id, job.backend_id, job.created_at) == ("my-job-1", B, datetime(2026, 5, 15, 10, 0, 2, tzinfo=UTC))
    lens = entities[LogEntityKind.lens]
    assert (lens.lens_instance_id, lens.backend_id) == ("uuid-1", B)


def test_foreign_and_wrong_types_rejected(tmp_path: pathlib.Path) -> None:
    (tmp_path / f"backend-{B}.logs.txt").mkdir()  # dir instead of file
    (tmp_path / f"job-{C}-j-{B}").write_text("")  # file instead of dir
    (tmp_path / f"lens-x-{B}").write_text("")
    (tmp_path / f"gateway-{G}-{B}.logs.txt").mkdir()
    (tmp_path / "backend.logs.txt").write_text("")
    (tmp_path / "random").mkdir()
    (tmp_path / "job-bad-j-bad").mkdir()
    assert scan_log_root(tmp_path) == []


def test_symlinks_ignored(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir()
    root = tmp_path / "root"
    root.mkdir()
    os.symlink(target, root / f"job-{C}-j-{B}")
    f = tmp_path / "f.txt"
    f.write_text("")
    os.symlink(f, root / f"backend-{B}.logs.txt")
    assert scan_log_root(root) == []


def test_entity_files_skips_symlinks_and_sorts(tmp_path: pathlib.Path) -> None:
    d = tmp_path / f"job-{C}-j-{B}"
    d.mkdir()
    (d / "b.txt").write_text("")
    (d / "a.txt").write_text("")
    outside = tmp_path / "out.txt"
    outside.write_text("")
    os.symlink(outside, d / "link.txt")
    (entity,) = scan_log_root(tmp_path)
    assert [p.name for p in entity_files(entity)] == ["a.txt", "b.txt"]


def test_templates_escape_braces_in_root() -> None:
    root = "/tmp/we{ird}"
    job = job_logging_template(root, BackendId(B)).format(createdAt=C, jobId="j", host="host_0", role="executor")
    assert job == f"/tmp/we{{ird}}/job-{C}-j-{B}/host_0.executor"
    assert gateway_log_path(root, G, BackendId(B)).format(createdAt="x") == f"/tmp/we{{ird}}/gateway-{G}-{B}"


@pytest.fixture
def fresh_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(logs, "_session", None)


def test_init_log_session_creates_nested_root_and_rejects_second_call(tmp_path: pathlib.Path, fresh_session: None) -> None:
    root = tmp_path / "a" / "b"
    session = logs.init_log_session(root)
    assert root.is_dir()
    assert list(root.iterdir()) == []
    assert logs.get_log_session() is session
    with pytest.raises(RuntimeError):
        logs.init_log_session(root)


def test_get_log_session_uninitialized(fresh_session: None) -> None:
    with pytest.raises(logs.LogSessionNotInitialized):
        logs.get_log_session()


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_init_log_session_unwritable(tmp_path: pathlib.Path, fresh_session: None) -> None:
    root = tmp_path / "ro"
    root.mkdir()
    root.chmod(0o500)
    try:
        with pytest.raises(LogDirectoryUnusable):
            logs.init_log_session(root)
    finally:
        root.chmod(0o700)
