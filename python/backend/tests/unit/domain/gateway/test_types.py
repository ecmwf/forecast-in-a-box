from datetime import UTC, datetime

from forecastbox.domain.gateway.types import (
    GatewayId,
    gateway_launch_token,
    is_local_gateway_id,
    local_gateway_id,
    remote_gateway_id,
    split_gateway_id,
    unmanaged_gateway_id,
)

_TS = datetime(2026, 5, 15, 10, 11, 13, tzinfo=UTC)


def test_formats() -> None:
    assert local_gateway_id(_TS) == "localhost:20260515T101113Z"
    assert remote_gateway_id("hpc-login1", _TS) == "hpc-login1:20260515T101113Z"
    assert unmanaged_gateway_id("tcp://gw.example.org:1234") == "gw.example.org:unmanaged"
    assert unmanaged_gateway_id("tcp://localhost:1234") == "localhost:unmanaged"


def test_split() -> None:
    assert split_gateway_id(local_gateway_id(_TS)) == ("localhost", "20260515T101113Z")
    assert split_gateway_id(GatewayId("gw.example.org:unmanaged")) == ("gw.example.org", "unmanaged")


def test_launch_token_and_locality() -> None:
    local = local_gateway_id(_TS)
    remote = remote_gateway_id("hpc-login1", _TS)
    unmanaged = unmanaged_gateway_id("tcp://localhost:1234")
    assert gateway_launch_token(local) == "20260515T101113Z"
    assert gateway_launch_token(remote) == "20260515T101113Z"
    assert gateway_launch_token(unmanaged) is None
    assert is_local_gateway_id(local)
    assert not is_local_gateway_id(remote)
    assert not is_local_gateway_id(unmanaged)
