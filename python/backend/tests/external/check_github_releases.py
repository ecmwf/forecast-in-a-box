"""Checks that the default `releases_endpoint_url` serves data compatible with the static snapshot
used by the fake GitHub service of the integration tests."""

import asyncio
import json
import sys
from pathlib import Path

import httpx

from forecastbox.domain.admin import Release, get_most_recent_release
from forecastbox.utility.config import config

SNAPSHOT_PATH = Path(__file__).parent / "github_releases_snapshot.json"


async def main() -> None:
    snapshot = json.loads(SNAPSHOT_PATH.read_text())
    snapshot_release = Release.from_string(snapshot[0]["tag_name"])
    url = config.external.releases_endpoint_url

    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        release = await get_most_recent_release(client, url)
        response = await client.get(url)
        response.raise_for_status()
        actual = response.json()

    # NOTE the real latest release moves on, so we compare the shape of the data and not the exact version
    assert isinstance(actual, list) and len(actual) == 1, f"expected exactly one release, got {actual!r:.200}"
    missing = set(snapshot[0]) - set(actual[0])
    assert not missing, f"fields of the static snapshot missing in the real response: {sorted(missing)}"
    for key, value in snapshot[0].items():
        assert type(actual[0][key]) is type(value), f"type of field {key} differs: {type(actual[0][key])} vs {type(value)}"
    assert Release.from_string(actual[0]["tag_name"]) == release
    assert (release.major, release.minor, release.patch) >= (snapshot_release.major, snapshot_release.minor, snapshot_release.patch), (
        f"most recent release {release} older than the snapshot {snapshot_release}"
    )
    print(f"ok: {url} -> {release}")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as e:
        print(f"external check failed: {e!r}", file=sys.stderr)
        sys.exit(1)
