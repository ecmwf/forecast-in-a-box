# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Unit tests for the lens domain manager."""

import subprocess
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import pytest
from pyrsistent import pmap

from forecastbox.domain.gateway.logs import LogSession
from forecastbox.domain.lens.exceptions import LensStartFailed, NoLensFound
from forecastbox.domain.lens.manager import (
    LensInstance,
    LensInstanceDetail,
    LensInstanceId,
    LensInstanceManager,
    _compute_status,
    check_server_ready,
    get_status,
    list_instances,
    shutdown_all_lens_instances,
    start_skinny_wms,
    stop_instance,
)
from forecastbox.utility.concurrency.ports import FreePortsManager, NoFreePortsException
from forecastbox.utility.config import LensSettings, config


@pytest.fixture(autouse=True)
def reset_lens_manager() -> Iterator[None]:
    """Reset manager state and port pool between tests."""
    original_instances = LensInstanceManager.instances
    original_ports = FreePortsManager.free_ports.copy()
    yield
    LensInstanceManager.instances = original_instances
    FreePortsManager.free_ports = original_ports


@pytest.fixture(autouse=True)
def assume_ports_bound() -> Iterator[None]:
    """By default, pretend every lens port is bound (server finished starting).

    Individual tests exercising the "process alive but port not bound yet" path
    override this via `patch("forecastbox.domain.lens.manager.check_server_ready", ...)`.
    """
    with patch("forecastbox.domain.lens.manager.check_server_ready", return_value=True):
        yield


def _make_instance(process: subprocess.Popen | None = None, returncode: int | None = None) -> LensInstance:
    if process is None and returncode is not None:
        mock_proc = MagicMock(spec=subprocess.Popen)
        mock_proc.poll.return_value = returncode
        mock_proc.returncode = returncode
        process = mock_proc
    return LensInstance(
        process=process,
        lens_params={"local_path": "/data"},
        lens_name="skinnyWMS",
        ports={19000},
    )


class TestComputeStatus:
    def test_no_process_is_starting(self) -> None:
        instance = _make_instance(process=None)
        status = _compute_status(instance)
        assert status.status == "starting"
        assert status.lens_name == "skinnyWMS"
        assert status.lens_params == {"local_path": "/data"}

    def test_running_process_is_running(self) -> None:
        mock_proc = MagicMock(spec=subprocess.Popen)
        mock_proc.poll.return_value = None  # still alive
        instance = _make_instance(process=mock_proc)
        assert _compute_status(instance).status == "running"

    def test_running_process_with_unbound_port_is_starting(self) -> None:
        mock_proc = MagicMock(spec=subprocess.Popen)
        mock_proc.poll.return_value = None  # still alive
        instance = _make_instance(process=mock_proc)
        with patch("forecastbox.domain.lens.manager.check_server_ready", return_value=False):
            assert _compute_status(instance).status == "starting"

    def test_bound_lens_is_probed_once(self) -> None:
        mock_proc = MagicMock(spec=subprocess.Popen)
        mock_proc.poll.return_value = None  # still alive
        instance = _make_instance(process=mock_proc)
        with patch("forecastbox.domain.lens.manager.check_server_ready", return_value=True) as probe:
            assert _compute_status(instance).status == "running"
            assert _compute_status(instance).status == "running"
        # Each probe connection would wait in a busy lens's accept queue
        probe.assert_called_once()

    def test_bound_lens_that_exits_is_failed(self) -> None:
        mock_proc = MagicMock(spec=subprocess.Popen)
        mock_proc.poll.return_value = None
        instance = _make_instance(process=mock_proc)
        assert _compute_status(instance).status == "running"
        mock_proc.poll.return_value = -9
        mock_proc.returncode = -9
        assert _compute_status(instance).status == "failed"

    def test_process_exited_zero_is_terminated(self) -> None:
        instance = _make_instance(returncode=0)
        assert _compute_status(instance).status == "terminated"

    def test_process_exited_nonzero_is_failed(self) -> None:
        instance = _make_instance(returncode=1)
        assert _compute_status(instance).status == "failed"

    def test_process_exited_negative_is_failed(self) -> None:
        instance = _make_instance(returncode=-15)
        assert _compute_status(instance).status == "failed"


class TestGetStatus:
    def test_raises_no_lens_found_for_unknown_id(self) -> None:
        with pytest.raises(NoLensFound):
            get_status(LensInstanceId("no-such-id"))

    def test_returns_status_for_known_id(self) -> None:
        iid = LensInstanceId("test-id")
        instance = _make_instance(process=None)
        LensInstanceManager.instances = pmap({iid: instance})
        result = get_status(iid)
        assert isinstance(result, LensInstanceDetail)
        assert result.status == "starting"


class TestListInstances:
    def test_empty_returns_empty_list(self) -> None:
        LensInstanceManager.instances = pmap()
        assert list_instances() == []

    def test_returns_all_instances_with_status(self) -> None:
        iid1 = LensInstanceId("id-1")
        iid2 = LensInstanceId("id-2")
        mock_alive = MagicMock(spec=subprocess.Popen)
        mock_alive.poll.return_value = None
        LensInstanceManager.instances = pmap(
            {
                iid1: _make_instance(process=None),
                iid2: _make_instance(process=mock_alive),
            }
        )
        results = list_instances()
        assert len(results) == 2
        statuses = {iid: s.status for iid, s in results}
        assert statuses[iid1] == "starting"
        assert statuses[iid2] == "running"


class TestStopInstance:
    def test_raises_no_lens_found_for_unknown_id(self) -> None:
        LensInstanceManager.instances = pmap()
        with pytest.raises(NoLensFound):
            stop_instance(LensInstanceId("ghost"))

    def test_removes_instance_from_manager(self) -> None:
        iid = LensInstanceId("to-stop")
        LensInstanceManager.instances = pmap({iid: _make_instance(process=None)})
        FreePortsManager.free_ports = set()
        stop_instance(iid)
        assert iid not in LensInstanceManager.instances

    def test_releases_port_on_success(self) -> None:
        iid = LensInstanceId("port-release")
        instance = _make_instance(process=None)
        port = next(iter(instance.ports))
        LensInstanceManager.instances = pmap({iid: instance})
        FreePortsManager.free_ports = set()
        stop_instance(iid)
        assert port in FreePortsManager.free_ports

    def test_shuts_down_running_process(self) -> None:
        iid = LensInstanceId("with-process")
        mock_proc = MagicMock(spec=subprocess.Popen)
        mock_proc.poll.return_value = None
        instance = LensInstance(
            process=mock_proc,
            lens_params={"local_path": "/data"},
            lens_name="skinnyWMS",
            ports={19005},
        )
        LensInstanceManager.instances = pmap({iid: instance})
        FreePortsManager.free_ports = set()
        with patch("forecastbox.domain.lens.manager.shutdown_popen") as mock_shutdown:
            stop_instance(iid)
        mock_shutdown.assert_called_once_with(mock_proc)

    def test_releases_port_even_when_shutdown_raises(self) -> None:
        iid = LensInstanceId("error-case")
        mock_proc = MagicMock(spec=subprocess.Popen)
        mock_proc.poll.return_value = None
        instance = LensInstance(
            process=mock_proc,
            lens_params={"local_path": "/data"},
            lens_name="skinnyWMS",
            ports={19010},
        )
        LensInstanceManager.instances = pmap({iid: instance})
        FreePortsManager.free_ports = set()
        with patch("forecastbox.domain.lens.manager.shutdown_popen", side_effect=RuntimeError("boom")):
            with pytest.raises(RuntimeError):
                stop_instance(iid)
        assert 19010 in FreePortsManager.free_ports


class TestShutdownAllInstances:
    def test_stops_all_instances(self) -> None:
        iid1 = LensInstanceId("all-1")
        iid2 = LensInstanceId("all-2")
        LensInstanceManager.instances = pmap(
            {
                iid1: _make_instance(process=None),
                iid2: _make_instance(process=None),
            }
        )
        FreePortsManager.free_ports = set()
        shutdown_all_lens_instances()
        assert LensInstanceManager.instances == pmap()

    def test_continues_after_individual_failure(self) -> None:
        iid1 = LensInstanceId("fail-1")
        iid2 = LensInstanceId("ok-2")
        LensInstanceManager.instances = pmap(
            {
                iid1: _make_instance(process=None),
                iid2: _make_instance(process=None),
            }
        )
        FreePortsManager.free_ports = set()

        original_stop = stop_instance
        call_count = [0]

        def flaky_stop(iid: LensInstanceId) -> None:
            call_count[0] += 1
            if call_count[0] == 1:
                raise RuntimeError("transient failure")
            original_stop(iid)

        with patch("forecastbox.domain.lens.manager.stop_instance", side_effect=flaky_stop):
            shutdown_all_lens_instances()  # should not raise


class TestStartSkinnyWms:
    def test_preloads_the_indexed_app_and_recycles_the_worker(self, log_session: LogSession, monkeypatch: pytest.MonkeyPatch) -> None:
        with patch("forecastbox.domain.lens.manager.subprocess.Popen") as mock_popen:
            start_skinny_wms("/data/run")
        cmd = mock_popen.call_args.args[0]
        # The master indexes the data folder once; workers fork from it
        assert "--preload" in cmd
        assert cmd[-1] == "forecastbox.domain.lens.skinnywms_app:application"
        # Magics leaks every rendered image: by default the worker must not live forever
        assert 0 < int(cmd[cmd.index("--max-requests") + 1]) <= 50
        assert int(cmd[cmd.index("--max-requests-jitter") + 1]) > 0

    def test_lens_output_goes_to_its_own_log_directory(self, log_session: LogSession) -> None:
        with patch("forecastbox.domain.lens.manager.subprocess.Popen") as mock_popen:
            start_skinny_wms("/data/run")
        stdout = mock_popen.call_args.kwargs["stdout"]
        lens_dirs = list(log_session.root.glob(f"lens-*-{log_session.backend_id}"))
        assert len(lens_dirs) == 1
        assert stdout.name == str(lens_dirs[0] / "stdout.txt")
        assert (lens_dirs[0] / "stderr.txt").exists()

    def test_recycles_the_worker_as_configured(self, log_session: LogSession, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(config.backend, "lens", LensSettings(worker_max_requests=0, worker_max_requests_jitter=0))
        with patch("forecastbox.domain.lens.manager.subprocess.Popen") as mock_popen:
            start_skinny_wms("/data/run")
        cmd = mock_popen.call_args.args[0]
        assert cmd[cmd.index("--max-requests") + 1] == "0"
        assert cmd[cmd.index("--max-requests-jitter") + 1] == "0"

    @pytest.mark.parametrize(("platform", "expected"), [("darwin", "YES"), ("linux", None)])
    def test_lifts_the_macos_fork_check_for_preloaded_workers(
        self, platform: str, expected: str | None, log_session: LogSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", raising=False)
        monkeypatch.setattr("forecastbox.domain.lens.manager.sys.platform", platform)
        with patch("forecastbox.domain.lens.manager.subprocess.Popen") as mock_popen:
            start_skinny_wms("/data/run")
        # Workers drawing text crash on macOS otherwise; Linux has no such check
        assert mock_popen.call_args.kwargs["env"].get("OBJC_DISABLE_INITIALIZE_FORK_SAFETY") == expected

    def test_failing_popen_raises_start_failed_and_cleans_up(self, log_session: LogSession, monkeypatch: pytest.MonkeyPatch) -> None:
        ports_before = FreePortsManager.free_ports.copy()
        LensInstanceManager.instances = pmap()
        with patch("forecastbox.domain.lens.manager.subprocess.Popen", side_effect=OSError("boom")):
            with pytest.raises(LensStartFailed):
                start_skinny_wms("/data/run")
        assert len(LensInstanceManager.instances) == 0
        assert FreePortsManager.free_ports == ports_before


class TestCheckServerReady:
    def test_returns_false_when_nothing_listening(self) -> None:
        # port 1 is a privileged, virtually-never-bound port; connecting should fail fast.
        assert check_server_ready(port=1, timeout=0.05) is False


class TestFreePortsManager:
    def test_claim_returns_port(self) -> None:
        FreePortsManager.free_ports = {19050}
        port = FreePortsManager.claim_port()
        assert port == 19050
        assert 19050 not in FreePortsManager.free_ports

    def test_claim_raises_when_empty(self) -> None:
        FreePortsManager.free_ports = set()
        with pytest.raises(NoFreePortsException):
            FreePortsManager.claim_port()

    def test_release_adds_port_back(self) -> None:
        FreePortsManager.free_ports = set()
        FreePortsManager.release_port(19055)
        assert 19055 in FreePortsManager.free_ports


def test_list_live_lens_instance_ids() -> None:
    from forecastbox.domain.lens.manager import list_live_lens_instance_ids

    instance = LensInstance(process=None, lens_params={}, lens_name="x", ports=set())  # ty: ignore[invalid-argument-type]
    LensInstanceManager.instances = pmap({LensInstanceId("a"): instance, LensInstanceId("b"): instance})
    assert list_live_lens_instance_ids() == frozenset({"a", "b"})
