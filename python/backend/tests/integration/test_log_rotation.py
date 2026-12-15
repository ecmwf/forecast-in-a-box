# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Integration test for log rotation and its admin trigger. The session runs with `max_entity_count = 0`."""

# TODO very fragile and affecting others -- pay exclusive care and attention when migratitng to tests/runner

import io
import json
import os
import zipfile
from typing import Any

import httpx
import pytest

import forecastbox.utility.config as fiab_config
from forecastbox.domain.blueprint.service import BlueprintSaveCommand

from .test_blueprint import _make_builder_source_and_two_sinks, ensure_completed_v2
from .utils import retry_until

_THREAD = "log-rotation"


def _rotation(client: httpx.Client) -> dict:
    response = client.get("/status", timeout=10)
    response.raise_for_status()
    return response.json()["concurrency"]["threads"][_THREAD]


def _bundle_names(client: httpx.Client, run_id: str) -> tuple[list[str], dict]:
    response = client.get("/run/logs", params={"run_id": run_id}, timeout=30)
    assert response.is_success, response.text
    with zipfile.ZipFile(io.BytesIO(response.content), "r") as zf:
        return zf.namelist(), json.loads(zf.read("logs_selection.json"))


@pytest.mark.skipif(os.getenv("FIAB_LOGSTDOUT", "nay") == "yea", reason="no log files with stdout logging")
def test_trigger_log_rotation(tmpdir: Any, backend_client_admin: httpx.Client) -> None:
    client = backend_client_admin
    thread = _rotation(client)
    assert thread["alive"] is True
    assert thread["stage"] == 2
    assert thread["component_status"]["state"] in ("idle", "rotating")

    builder = _make_builder_source_and_two_sinks(str(tmpdir))
    save = client.post("/blueprint/create", json=BlueprintSaveCommand(builder=builder).model_dump())
    assert save.is_success, save.text
    run = client.post("/run/create", json={"blueprint_id": save.json()["blueprint_id"]})
    assert run.is_success, run.text
    run_id = run.json()["run_id"]
    ensure_completed_v2(client, run_id, deadline_s=120)

    before_names, _ = _bundle_names(client, run_id)
    assert any(n.startswith("job_") for n in before_names)
    assert len([n for n in before_names if n.startswith("backend-")]) == 1
    assert len([n for n in before_names if n.startswith("gateway-")]) == 1

    before = _rotation(client)["component_status"]["last_success_at"]
    client.post("/admin/triggerLogRotation").raise_for_status()

    def _done(_: object) -> dict | None:
        status = _rotation(client)["component_status"]
        success = status["last_success_at"]
        if success is not None and (before is None or success > before):
            return status
        return None

    status = retry_until(lambda: None, _done, deadline_s=30, error_msg="log rotation did not complete")
    assert status is not None
    assert status["last_failure"] is None

    after_names, selection = _bundle_names(client, run_id)
    assert not any(n.startswith("job_") for n in after_names)
    assert any("job directory not found" in note for note in selection["notes"])
    assert len([n for n in after_names if n.startswith("backend-")]) == 1
    assert len([n for n in after_names if n.startswith("gateway-")]) == 1

    # NOTE the session fixture sets the logs directory to `<fiab_home>/logs` on its own config instance
    root = str(fiab_config.fiab_home / "logs")
    entries = os.listdir(root)
    assert len([e for e in entries if e.startswith("backend-")]) == 1
    assert len([e for e in entries if e.startswith("gateway-")]) == 1
    assert not any(e.startswith("job-") for e in entries)


def test_trigger_log_rotation_forbidden_for_user(backend_client_user: httpx.Client) -> None:
    assert backend_client_user.post("/admin/triggerLogRotation").status_code == 403
