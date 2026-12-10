# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

from typing import Any

import pytest

from forecastbox.routes import admin as admin_route
from forecastbox.utility.config import FIABConfig, config


def _modified_settings() -> admin_route.ExposedSettings:
    settings = admin_route.ExposedSettings()
    backend = settings.backend.model_copy(update={"uvicorn_port": settings.backend.uvicorn_port + 1})
    return admin_route.ExposedSettings(backend=backend, external=settings.external, cascade=settings.cascade)


def _live_dump() -> dict[str, Any]:
    return config.model_dump()


@pytest.fixture
def saved(monkeypatch: pytest.MonkeyPatch) -> list[FIABConfig]:
    result: list[FIABConfig] = []
    monkeypatch.setattr(FIABConfig, "save_to_file", lambda self: result.append(self))
    return result


@pytest.mark.asyncio
async def test_patch_does_not_change_live_config(saved: list[FIABConfig]) -> None:
    before = _live_dump()
    response = await admin_route.update_settings(_modified_settings(), admin=None)
    assert response.status_code == 200
    assert _live_dump() == before
    assert len(saved) == 1


@pytest.mark.asyncio
async def test_patch_saves_submitted_sections(saved: list[FIABConfig]) -> None:
    settings = _modified_settings()
    await admin_route.update_settings(settings, admin=None)
    (result,) = saved
    assert result is not config
    saved_dump = result.model_dump()
    submitted = settings.model_dump()
    for key in ("backend", "external", "cascade"):
        assert saved_dump[key] == submitted[key]
    assert saved_dump["backend"] != config.backend.model_dump()
    live = _live_dump()
    for key in live.keys() - {"backend", "external", "cascade"}:
        assert saved_dump[key] == live[key]


@pytest.mark.asyncio
async def test_exposed_settings_after_patch_return_live_values(saved: list[FIABConfig]) -> None:
    # NOTE GET /admin/settings builds its form from ExposedSettings(), the export itself is not exercised here
    before = admin_route.ExposedSettings().model_dump()
    await admin_route.update_settings(_modified_settings(), admin=None)
    assert admin_route.ExposedSettings().model_dump() == before
    assert before["backend"] == config.backend.model_dump()


@pytest.mark.asyncio
async def test_failing_save_returns_500(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(self: FIABConfig) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(FIABConfig, "save_to_file", fail)
    before = _live_dump()
    response = await admin_route.update_settings(_modified_settings(), admin=None)
    assert response.status_code == 500
    assert _live_dump() == before
