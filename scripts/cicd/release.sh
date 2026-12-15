#!/usr/bin/env bash
# Releases a component of the repository. Executed by the cd-* workflows, and locally via `just release`.
#
# Usage: release.sh <component> <mode> [version]
#   component -- one of
#     core      -- fiab-core and fiab-plugin-test, tag cX.Y.Z.0
#     plugins   -- fiab-plugin-ecmwf and fiab-plugin-demo, tag pX.Y.Z
#     backend   -- forecast-in-a-box including the frontend, and install/pylock.toml, tag vX.Y.Z
#     major     -- all of the above at once with a new major version, all three tags
#     artifacts -- install/artifacts.json catalog update, tag cX.Y.Z.N; version is the base tag cX.Y.Z and is required
#   mode -- one of
#     dry      -- build and test only, no upload, no commit, no tag
#     testpypi -- as dry, plus upload to testpypi
#     publish  -- upload to pypi, commit the version bump, tag and push
#   version -- X.Y.Z to release. Defaults to the current version with patch+1, or major+1 for the major component.
#     All components but major refuse a version with a different major.
#
# Phases: version (bump _version.py), build (into a wheelhouse), test (each wheel in an isolated venv, see testDists
# in scripts.sh), upload, commit & tag. Each component is a composition of per-group phase functions below.
#
# Plugins and backend are tested against fiab-core from pypi. As they declare compatibility with every fiab-core of
# their major version, a dependency on unreleased core changes requires the major component, which tests everything
# against the wheelhouse instead.

set -euo pipefail

COMPONENT=${1:?component required}
MODE=${2:?mode required}
INPUT=${3:-}

case "$MODE" in
    dry|testpypi|publish) ;;
    *) echo "unknown mode $MODE" >&2 ; exit 1 ;;
esac

REPO_ROOT=$(git rev-parse --show-toplevel)
cd "$REPO_ROOT"
# shellcheck source=scripts/cicd/scripts.sh
source scripts/cicd/scripts.sh

CORE=python/fiab-core
PLUGIN_TEST=python/fiab-plugin-test
PLUGIN_ECMWF=python/fiab-plugin-ecmwf
PLUGIN_DEMO=python/fiab-plugin-demo
BACKEND=python/backend

WORKDIR=$(mktemp -d)
trap 'rm -rf "$WORKDIR"' EXIT
WH="$WORKDIR/wheelhouse"
mkdir -p "$WH"

### core: fiab-core and fiab-plugin-test

coreVersion() { # $1 allowmajor $2 input
    CORE_VERSION=$(nextVersion "$CORE" "$1" "$2")
    validateTagFree "c${CORE_VERSION}.0"
    setVersion "$CORE_VERSION" "$CORE" "$PLUGIN_TEST"
}

coreBuild() {
    buildDists "$CORE" "$WH"
    buildDists "$PLUGIN_TEST" "$WH"
}

coreTest() {
    local coreWhl testWhl
    coreWhl=$(wheelPath "$WH" fiab-core "$CORE_VERSION")
    testWhl=$(wheelPath "$WH" fiab-plugin-test "$CORE_VERSION")
    testDists "$CORE" "" "$coreWhl"
    testDists "$PLUGIN_TEST" "" "$coreWhl" "$testWhl"
}

### plugins: fiab-plugin-ecmwf and fiab-plugin-demo

pluginsVersion() { # $1 allowmajor $2 input
    PLUGINS_VERSION=$(nextVersion "$PLUGIN_ECMWF" "$1" "$2")
    validateTagFree "p${PLUGINS_VERSION}"
    setVersion "$PLUGINS_VERSION" "$PLUGIN_ECMWF" "$PLUGIN_DEMO"
}

pluginsBuild() {
    buildDists "$PLUGIN_ECMWF" "$WH"
    buildDists "$PLUGIN_DEMO" "$WH"
}

pluginsTest() { # $@ extra install args, eg the fiab-core wheel. Without, fiab-core comes from pypi
    local ecmwfWhl demoWhl
    ecmwfWhl=$(wheelPath "$WH" fiab-plugin-ecmwf "$PLUGINS_VERSION")
    demoWhl=$(wheelPath "$WH" fiab-plugin-demo "$PLUGINS_VERSION")
    testDists "$PLUGIN_ECMWF" "" "${ecmwfWhl}[runtime]" "$@"
    testDists "$PLUGIN_DEMO" "" "$demoWhl" "$@"
}

### backend: forecast-in-a-box and install/pylock.toml

backendVersion() { # $1 allowmajor $2 input
    BACKEND_VERSION=$(nextVersion "$BACKEND" "$1" "$2")
    validateTagFree "v${BACKEND_VERSION}"
    setVersion "$BACKEND_VERSION" "$BACKEND"
}

backendBuild() {
    just fiabwheel "$WH"
}

backendPylockPublish() { # $1 expected fiab-core version, optional. Exports the pylock with fiab-core into install/
    local expected=${1:-} out="$WORKDIR/final/pylock.toml" attempt
    mkdir -p "$(dirname "$out")"
    for attempt in 1 2 3 4 5 6 7 8 9 10 ; do
        exportPylock "$BACKEND" "$out" true
        if [[ -z "$expected" || "$(pylockVersion "$out" fiab-core)" == "$expected" ]] ; then
            cp "$out" install/pylock.toml
            git add install/pylock.toml
            return
        fi
        # NOTE a freshly uploaded fiab-core may take a while to appear in the index
        echo "pylock has fiab-core $(pylockVersion "$out" fiab-core), expected $expected, attempt $attempt" >&2
        sleep 30
    done
    echo "fiab-core $expected did not appear in the index" >&2
    exit 1
}

backendTest() { # tests against the pylock as published, ie, with fiab-core from pypi
    backendPylockPublish
    local coreVersion backendWhl
    coreVersion=$(pylockVersion install/pylock.toml fiab-core)
    backendWhl=$(wheelPath "$WH" forecast-in-a-box "$BACKEND_VERSION")
    testDists "$BACKEND" "$REPO_ROOT/install/pylock.toml" "$backendWhl" "fiab-plugin-test==$coreVersion"
}

backendTestWheelhouse() { # tests against the pylock without fiab-core, with fiab-core and fiab-plugin-test from the wheelhouse
    local pylock="$WORKDIR/nocore/pylock.toml" backendWhl coreWhl testWhl
    mkdir -p "$(dirname "$pylock")"
    exportPylock "$BACKEND" "$pylock" false
    backendWhl=$(wheelPath "$WH" forecast-in-a-box "$BACKEND_VERSION")
    coreWhl=$(wheelPath "$WH" fiab-core "$CORE_VERSION")
    testWhl=$(wheelPath "$WH" fiab-plugin-test "$CORE_VERSION")
    testDists "$BACKEND" "$pylock" "$backendWhl" "$coreWhl" "$testWhl"
}

### artifacts

artifactsRelease() { # $1 base tag cX.Y.Z
    local base=$1 newTag highestTag changed
    newTag=$(nextArtifactsTag "$base")
    highestTag="${base}.$(( ${newTag##*.} - 1 ))"
    changed=$(git diff --name-only "$highestTag" HEAD)
    if [[ -z "$changed" ]] ; then
        echo "expected install/artifacts.json to differ from $highestTag" >&2
        exit 1
    fi
    if printf '%s\n' "$changed" | grep -vx 'install/artifacts.json' > /dev/null ; then
        echo "unexpected files changed relative to $highestTag:" >&2
        printf '%s\n' "$changed" >&2
        exit 1
    fi
    # catalog must parse, every checkpoint url must resolve and its disk_size_bytes must match the actual download
    uv run --no-project --with "fiab-core==${base#c}" python python/fiab-core/scripts/parse_test_artifacts_catalog.py install/artifacts.json
    if [[ "$MODE" == "publish" ]] ; then
        git tag "$newTag"
        git push origin "$newTag"
    else
        echo "$MODE run, not tagging $newTag"
    fi
}

### components

case "$COMPONENT" in
    core)
        coreVersion false "$INPUT"
        coreBuild
        coreTest
        uploadPypi "$MODE" "$WH"
        commitTagPush "$MODE" "Core Release c${CORE_VERSION}.0" "c${CORE_VERSION}.0"
        ;;
    plugins)
        pluginsVersion false "$INPUT"
        pluginsBuild
        pluginsTest
        uploadPypi "$MODE" "$WH"
        commitTagPush "$MODE" "Plugin Release p${PLUGINS_VERSION}" "p${PLUGINS_VERSION}"
        ;;
    backend)
        backendVersion false "$INPUT"
        backendBuild
        backendTest
        uploadPypi "$MODE" "$WH"
        commitTagPush "$MODE" "Release v${BACKEND_VERSION}" "v${BACKEND_VERSION}"
        ;;
    major)
        currentMajor=$(majorFromVersion "$(readVersion "$CORE")")
        VERSION=$(nextVersion "$CORE" true "$INPUT")
        MAJOR=$(majorFromVersion "$VERSION")
        if [[ "$MAJOR" -le "$currentMajor" ]] ; then
            echo "major release requires a new major version, got $VERSION while core is at major $currentMajor" >&2
            exit 1
        fi
        coreVersion true "$VERSION"
        pluginsVersion true "$VERSION"
        backendVersion true "$VERSION"
        for pkg in "$PLUGIN_TEST" "$PLUGIN_ECMWF" "$PLUGIN_DEMO" "$BACKEND" ; do
            patchFiabCoreDep "$pkg" "$MAJOR"
        done
        coreBuild
        pluginsBuild
        backendBuild
        coreTest
        coreWhl=$(wheelPath "$WH" fiab-core "$CORE_VERSION")
        pluginsTest "$coreWhl"
        backendTestWheelhouse
        uploadPypi "$MODE" "$WH"
        if [[ "$MODE" == "publish" ]] ; then
            backendPylockPublish "$CORE_VERSION"
        fi
        commitTagPush "$MODE" "Major Release ${VERSION}" "c${CORE_VERSION}.0" "p${PLUGINS_VERSION}" "v${BACKEND_VERSION}"
        ;;
    artifacts)
        artifactsRelease "${INPUT:?base tag cX.Y.Z required}"
        ;;
    *)
        echo "unknown component $COMPONENT" >&2
        exit 1
        ;;
esac
