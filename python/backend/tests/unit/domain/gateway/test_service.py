from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

import pybase64
import pytest
from cascade.deployment.logging import LoggingConfig

import forecastbox.domain.gateway.service as gateway_service
from forecastbox.domain.gateway.exceptions import GatewayExited, GatewayNotRunning, GatewayNotStarted
from forecastbox.domain.gateway.logs import LogSession
from forecastbox.utility.config import GatewayStartupParams, LocalGateway, RemoteGateway, UnmanagedGateway, config
from forecastbox.utility.structural import frozendc


def test_local_process_entrypoint_passes_shared_path(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def _fake_serve(**kwargs: Any) -> None:
        captured.update(kwargs)

    monkeypatch.setattr(gateway_service, "serve", _fake_serve)

    gateway_service._local_process_entrypoint("tcp://localhost:1234", "ser", 2, "/mnt/shared")

    assert captured["url"] == "tcp://localhost:1234"
    assert captured["shared_path"] == "/mnt/shared"
    assert captured["max_concurrent_jobs"] == 2
    assert captured["loggingConfigSer"] == "ser"


@frozendc
class _FakeHandle:
    remote_port: int

    def as_local_url(self) -> str:
        return "tcp://localhost:7777"


def test_launch_gateway_local_forwards_shared_path_to_process_args(monkeypatch: pytest.MonkeyPatch, log_session: LogSession) -> None:
    captured: dict[str, Any] = {}

    class _FakeProcess:
        def __init__(self, target: Any, args: tuple[Any, ...]) -> None:
            captured["target"] = target
            captured["args"] = args
            self.pid = 42
            self.exitcode = None

        def start(self) -> None:
            return None

    class _FakeCtx:
        def Process(self, target: Any, args: tuple[Any, ...]) -> _FakeProcess:  # noqa: N802
            return _FakeProcess(target=target, args=args)

    monkeypatch.setattr(
        config.cascade,
        "gateway",
        LocalGateway(
            gateway_type="local",
            startup_params=GatewayStartupParams(shared_path="/mnt/shared"),
        ),
    )
    monkeypatch.setattr(gateway_service.tunnel, "claim_free_port", lambda: 45678)
    monkeypatch.setattr(gateway_service, "_get_mp_ctx", lambda: _FakeCtx())
    monkeypatch.setattr(gateway_service.GatewayConnectionManager, "gateway_connection", None)

    gateway_service.launch_gateway()

    assert captured["target"] is gateway_service._local_process_entrypoint
    assert captured["args"][3] == "/mnt/shared"
    gateway_service.GatewayConnectionManager.gateway_connection = None


def test_launch_gateway_unmanaged_is_a_no_op(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setattr(config.cascade, "gateway", UnmanagedGateway(gateway_type="unmanaged", cascade_url="tcp://remote:1234"))
    monkeypatch.setattr(gateway_service.GatewayConnectionManager, "gateway_connection", None)

    def _fail_get_mp_ctx(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("local gateway process must not be spawned for an unmanaged gateway")

    def _fail_tunnel_setup(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("remote tunnel must not be set up for an unmanaged gateway")

    monkeypatch.setattr(gateway_service, "_get_mp_ctx", _fail_get_mp_ctx)
    monkeypatch.setattr(gateway_service.tunnel, "setup", _fail_tunnel_setup)

    with caplog.at_level("WARNING"):
        gateway_service.launch_gateway()

    assert gateway_service.GatewayConnectionManager.gateway_connection is None
    assert any("no-op" in record.message for record in caplog.records)


def test_ensure_gateway_returns_once_status_reports_running(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gateway_service, "status_gateway", lambda: gateway_service.GATEWAY_RUNNING)
    sleeps: list[float] = []
    monkeypatch.setattr(gateway_service.time, "sleep", sleeps.append)

    gateway_service.ensure_gateway()

    assert sleeps == []


def test_ensure_gateway_retries_on_not_started_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"count": 0}

    def _status_gateway() -> str:
        calls["count"] += 1
        if calls["count"] < 3:
            raise GatewayNotStarted("not yet")
        return gateway_service.GATEWAY_RUNNING

    monkeypatch.setattr(gateway_service, "status_gateway", _status_gateway)
    sleeps: list[float] = []
    monkeypatch.setattr(gateway_service.time, "sleep", sleeps.append)

    gateway_service.ensure_gateway(attempts=5, interval_seconds=0.1)

    assert calls["count"] == 3
    assert sleeps == [0.1, 0.1]


def test_ensure_gateway_raises_immediately_on_exited(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"count": 0}

    def _status_gateway() -> str:
        calls["count"] += 1
        raise GatewayExited(1)

    monkeypatch.setattr(gateway_service, "status_gateway", _status_gateway)
    monkeypatch.setattr(gateway_service.time, "sleep", lambda _: pytest.fail("must not retry after GatewayExited"))

    with pytest.raises(GatewayExited):
        gateway_service.ensure_gateway(attempts=5, interval_seconds=0.1)

    assert calls["count"] == 1


def test_ensure_gateway_raises_gateway_not_running_after_exhausting_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gateway_service, "status_gateway", lambda: (_ for _ in ()).throw(GatewayNotStarted("still not started")))
    sleeps: list[float] = []
    monkeypatch.setattr(gateway_service.time, "sleep", sleeps.append)

    with pytest.raises(GatewayNotRunning):
        gateway_service.ensure_gateway(attempts=3, interval_seconds=0.1)

    assert sleeps == [0.1, 0.1, 0.1]


def _local_connection(gateway_id: str, exitcode: int | None = None) -> gateway_service.LocalProcess:
    process = type("Process", (), {"pid": 42, "exitcode": exitcode})()
    return gateway_service.LocalProcess(
        process=process,  # ty: ignore[invalid-argument-type]
        gateway_url="tcp://localhost:1234",
        gateway_id=cast(Any, gateway_id),
        launched_at=datetime(2026, 5, 15, 10, 11, 13, tzinfo=UTC),
    )


def test_get_current_gateway_id_returns_local_id(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _local_connection("localhost:20260515T101113Z")
    monkeypatch.setattr(gateway_service.GatewayConnectionManager, "gateway_connection", connection)

    assert gateway_service.get_current_gateway_id() == "localhost:20260515T101113Z"


def test_get_current_gateway_id_raises_for_exited_local(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _local_connection("localhost:20260515T101113Z", exitcode=1)
    monkeypatch.setattr(gateway_service.GatewayConnectionManager, "gateway_connection", connection)

    with pytest.raises(GatewayExited):
        gateway_service.get_current_gateway_id()


def test_get_current_gateway_id_for_unmanaged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config.cascade, "gateway", UnmanagedGateway(gateway_type="unmanaged", cascade_url="tcp://gw.example.org:1234"))
    monkeypatch.setattr(gateway_service.GatewayConnectionManager, "gateway_connection", gateway_service._initial_connection())

    assert gateway_service.get_current_gateway_id() == "gw.example.org:unmanaged"


def _tunnel_connection() -> gateway_service.RemoteTunnel:
    handle = gateway_service.tunnel.ConnectionHandle(
        host="gateway.example",
        control_path="/tmp/control",
        local_port=1234,
        remote_port=5678,
    )
    return gateway_service.RemoteTunnel(
        handle=handle,
        gateway_id=cast(Any, "hpc-login1:20260515T101113Z"),
        launched_at=datetime(2026, 5, 15, 10, 11, 13, tzinfo=UTC),
    )


def test_get_current_gateway_id_for_remote_tunnel(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gateway_service.GatewayConnectionManager, "gateway_connection", _tunnel_connection())
    monkeypatch.setattr(gateway_service.tunnel, "status", lambda _: True)

    assert gateway_service.get_current_gateway_id() == "hpc-login1:20260515T101113Z"


def test_get_current_gateway_id_raises_when_tunnel_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gateway_service.GatewayConnectionManager, "gateway_connection", _tunnel_connection())
    monkeypatch.setattr(gateway_service.tunnel, "status", lambda _: False)

    with pytest.raises(GatewayExited):
        gateway_service.get_current_gateway_id()


def test_launch_gateway_same_second_relaunch_sleeps_and_gets_distinct_id(monkeypatch: pytest.MonkeyPatch, log_session: LogSession) -> None:
    class _FakeProcess:
        def __init__(self, target: Any, args: tuple[Any, ...]) -> None:
            self.pid = 42
            self.exitcode = None

        def start(self) -> None:
            return None

    class _FakeCtx:
        def Process(self, target: Any, args: tuple[Any, ...]) -> _FakeProcess:  # noqa: N802
            return _FakeProcess(target=target, args=args)

    clock = [
        datetime(2026, 5, 15, 10, 11, 13, 100000, tzinfo=UTC),
        datetime(2026, 5, 15, 10, 11, 13, 900000, tzinfo=UTC),
        datetime(2026, 5, 15, 10, 11, 14, 100000, tzinfo=UTC),
    ]
    sleeps: list[float] = []

    def _sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(config.cascade, "gateway", LocalGateway(gateway_type="local", startup_params=GatewayStartupParams()))
    monkeypatch.setattr(gateway_service.tunnel, "claim_free_port", lambda: 45678)
    monkeypatch.setattr(gateway_service, "_get_mp_ctx", lambda: _FakeCtx())
    monkeypatch.setattr(gateway_service, "current_time", lambda reason: clock.pop(0))
    monkeypatch.setattr(gateway_service.time, "sleep", _sleep)
    monkeypatch.setattr(gateway_service.GatewayConnectionManager, "gateway_connection", None)
    monkeypatch.setattr(gateway_service.GatewayConnectionManager, "last_launched_at", None)

    gateway_service.launch_gateway()
    first = gateway_service.get_current_gateway_id()
    assert sleeps == []
    # stop clears the connection but not the last launch time
    gateway_service.GatewayConnectionManager.gateway_connection = None
    gateway_service.launch_gateway()
    second = gateway_service.get_current_gateway_id()

    assert sleeps == [1]
    assert first == "localhost:20260515T101113Z"
    assert second == "localhost:20260515T101114Z"
    gateway_service.GatewayConnectionManager.gateway_connection = None


def _launch_local_capturing_args(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, ...]:
    captured: dict[str, Any] = {}

    class _FakeProcess:
        def __init__(self, target: Any, args: tuple[Any, ...]) -> None:
            captured["args"] = args
            self.pid = 42
            self.exitcode = None

        def start(self) -> None:
            return None

    class _FakeCtx:
        def Process(self, target: Any, args: tuple[Any, ...]) -> _FakeProcess:  # noqa: N802
            return _FakeProcess(target=target, args=args)

    monkeypatch.setattr(config.cascade, "gateway", LocalGateway(gateway_type="local", startup_params=GatewayStartupParams()))
    monkeypatch.setattr(gateway_service.tunnel, "claim_free_port", lambda: 45678)
    monkeypatch.setattr(gateway_service, "_get_mp_ctx", lambda: _FakeCtx())
    monkeypatch.setattr(gateway_service.GatewayConnectionManager, "gateway_connection", None)
    monkeypatch.setattr(gateway_service.GatewayConnectionManager, "last_launched_at", None)
    gateway_service.launch_gateway()
    gateway_service.GatewayConnectionManager.gateway_connection = None
    return captured["args"]


def _deserialize(ser: str) -> LoggingConfig:
    return LoggingConfig.model_validate_json(pybase64.b64decode(ser.encode("utf-8")))


def test_launch_gateway_local_logging_config(monkeypatch: pytest.MonkeyPatch, log_session: LogSession) -> None:
    monkeypatch.delenv("FIAB_LOGSTDOUT", raising=False)
    args = _launch_local_capturing_args(monkeypatch)
    logging_config = _deserialize(args[1])
    root = str(log_session.root)
    backend = log_session.backend_id
    assert logging_config.gateway_path_template is not None
    assert logging_config.gateway_path_template.startswith(f"{root}/gateway-")
    assert logging_config.gateway_path_template.endswith(f"-{backend}")
    assert logging_config.job_path_template == f"{root}/job-{{createdAt}}-{{jobId}}-{backend}/{{host}}.{{role}}"


def test_launch_gateway_local_logstdout_disables_paths(monkeypatch: pytest.MonkeyPatch, log_session: LogSession) -> None:
    monkeypatch.setenv("FIAB_LOGSTDOUT", "yea")
    logging_config = _deserialize(_launch_local_capturing_args(monkeypatch)[1])
    assert logging_config.gateway_path_template is None
    assert logging_config.job_path_template is None


@pytest.mark.parametrize(("base", "expected_root"), [(None, "/tmp/fiabLogs"), ("/home/u/logs", "/home/u/logs")])
def test_launch_gateway_remote_uses_remote_root(
    monkeypatch: pytest.MonkeyPatch, log_session: LogSession, base: str | None, expected_root: str
) -> None:
    monkeypatch.setattr(
        config.cascade,
        "gateway",
        RemoteGateway(gateway_type="remote", cascade_url="ssh://host1:22", startup_params=GatewayStartupParams(cascade_logging_base=base)),
    )
    monkeypatch.setattr(gateway_service.tunnel, "setup", lambda host, remote_port: _FakeHandle(remote_port=7777))
    executed: list[tuple[Any, str]] = []

    def _execute(handle: Any, command: Any, output_path: str = "/dev/null") -> None:
        executed.append((command, output_path))

    monkeypatch.setattr(gateway_service.tunnel, "execute", _execute)
    monkeypatch.setattr(gateway_service.GatewayConnectionManager, "gateway_connection", None)
    monkeypatch.setattr(gateway_service.GatewayConnectionManager, "last_launched_at", None)

    gateway_service.launch_gateway()
    gateway_service.GatewayConnectionManager.gateway_connection = None

    assert executed[0] == (["mkdir", "-p", expected_root], "/dev/null")
    cmd, output_path = executed[1]
    token = output_path.removeprefix(f"{expected_root}/gateway-").removesuffix(f"-{log_session.backend_id}.stdouterr.txt")
    assert output_path == f"{expected_root}/gateway-{token}-{log_session.backend_id}.stdouterr.txt"
    logging_config = _deserialize(cmd[cmd.index("--loggingConfigSer") + 1])
    assert logging_config.gateway_path_template == f"{expected_root}/gateway-{token}-{log_session.backend_id}"
    assert logging_config.job_path_template == f"{expected_root}/job-{{createdAt}}-{{jobId}}-{log_session.backend_id}/{{host}}.{{role}}"
