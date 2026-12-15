#!/usr/bin/env bash
# Test suite for scripts/cicd/scripts.sh
#
# Strategy: prepend scripts/cicd/test_mocks/ to PATH so that external tools
# (git, uvx) are intercepted by mock scripts. Mocks record every call to
# $MOCK_CALLS_FILE and return data controlled by environment variables.
# Functions which build, test or export via uv are not covered here, they are
# exercised end to end by `just release <component>`.
#
# Run directly:   bash scripts/cicd/test_scripts.sh
# Run via just:   just val-cicd-scripts

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MOCKS_DIR="$SCRIPT_DIR/test_mocks"

export PATH="$MOCKS_DIR:$PATH"

# shellcheck source=scripts/cicd/scripts.sh
source "$SCRIPT_DIR/scripts.sh"

# ---------------------------------------------------------------------------
# Minimal test framework
# ---------------------------------------------------------------------------
TESTS_RUN=0
TESTS_FAILED=0

MOCK_CALLS_FILE=$(mktemp)
export MOCK_CALLS_FILE
TMP_ROOT=$(mktemp -d)
trap 'rm -f "$MOCK_CALLS_FILE"; rm -rf "$TMP_ROOT"' EXIT

_pass() { echo "  PASS: $1"; ((TESTS_RUN++)); }
_fail() { echo "  FAIL: $1 -- $2"; ((TESTS_RUN++)); ((TESTS_FAILED++)); }

assert_eq() {
    local desc="$1" expected="$2" actual="$3"
    if [[ "$expected" == "$actual" ]]; then
        _pass "$desc"
    else
        _fail "$desc" "expected='$expected' actual='$actual'"
    fi
}

assert_contains() {
    local desc="$1" pattern="$2" actual="$3"
    if echo "$actual" | grep -qF -- "$pattern"; then
        _pass "$desc"
    else
        _fail "$desc" "expected to contain '$pattern', got: $actual"
    fi
}

assert_not_contains() {
    local desc="$1" pattern="$2" actual="$3"
    if ! echo "$actual" | grep -qF -- "$pattern"; then
        _pass "$desc"
    else
        _fail "$desc" "expected NOT to contain '$pattern', got: $actual"
    fi
}

# assert_fails <desc> <cmd> [args...]  -- passes if the command exits non-zero
assert_fails() {
    local desc="$1"; shift
    if ( "$@" ) > /dev/null 2>&1; then
        _fail "$desc" "expected command to fail but it succeeded"
    else
        _pass "$desc"
    fi
}

# assert_succeeds <desc> <cmd> [args...]  -- passes if the command exits zero
assert_succeeds() {
    local desc="$1"; shift
    if ( "$@" ) > /dev/null 2>&1; then
        _pass "$desc"
    else
        _fail "$desc" "expected command to succeed but it failed"
    fi
}

reset_mocks() {
    : > "$MOCK_CALLS_FILE"
    unset MOCK_GIT_TAGS_LIST 2>/dev/null || true
}

# make_pkg <name> <version> -- creates a fake package dir with src/<name>/_version.py and a pyproject.toml, echoes its path
make_pkg() {
    local dir="$TMP_ROOT/$1"
    rm -rf "$dir"
    mkdir -p "$dir/src/$1"
    printf '# NOTE bumped by the release scripts\n__version__ = "%s"\n' "$2" > "$dir/src/$1/_version.py"
    cat > "$dir/pyproject.toml" <<'EOF'
[project]
dependencies = [
    "fiab-core>=1,<2", # auto-updateable -- do not remove this comment
    "other-package",
]
EOF
    echo "$dir"
}

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
test_major_from_version() {
    echo "--- majorFromVersion ---"
    assert_eq "plain version" "2" "$(majorFromVersion "2.1.0")"
    assert_eq "with prefix" "1" "$(majorFromVersion "v1.2.3")"
    assert_eq "with 4th number" "3" "$(majorFromVersion "c3.0.0.4")"
    assert_eq "multi-digit major" "12" "$(majorFromVersion "12.0.0")"
    assert_fails "malformed fails" majorFromVersion "notaversion"
}

test_read_version() {
    echo "--- readVersion / versionFile ---"
    local pkg
    pkg=$(make_pkg pkg_a 7.1.2)
    assert_eq "reads version" "7.1.2" "$(readVersion "$pkg")"
    assert_eq "finds version file" "$pkg/src/pkg_a/_version.py" "$(versionFile "$pkg")"

    mkdir -p "$pkg/src/second" && touch "$pkg/src/second/_version.py"
    assert_fails "two version files fail" versionFile "$pkg"

    pkg=$(make_pkg pkg_b 7.1.2)
    echo '__version__ = "7.1"' > "$pkg/src/pkg_b/_version.py"
    assert_fails "non X.Y.Z version fails" readVersion "$pkg"
    assert_fails "missing package fails" readVersion "$TMP_ROOT/nonexistent"
}

test_next_version() {
    echo "--- nextVersion ---"
    local pkg
    pkg=$(make_pkg pkg_n 7.1.2)
    assert_eq "default patch bump" "7.1.3" "$(nextVersion "$pkg" false)"
    assert_eq "default patch bump, empty input" "7.1.3" "$(nextVersion "$pkg" false "")"
    assert_eq "default major bump" "8.0.0" "$(nextVersion "$pkg" true)"
    assert_eq "explicit minor" "7.2.0" "$(nextVersion "$pkg" false 7.2.0)"
    assert_eq "explicit patch" "7.1.10" "$(nextVersion "$pkg" false 7.1.10)"
    assert_eq "explicit major allowed" "8.0.0" "$(nextVersion "$pkg" true 8.0.0)"
    assert_eq "explicit same-major with allowmajor" "7.3.0" "$(nextVersion "$pkg" true 7.3.0)"
    assert_fails "explicit major refused" nextVersion "$pkg" false 8.0.0
    assert_fails "equal version refused" nextVersion "$pkg" false 7.1.2
    assert_fails "lower version refused" nextVersion "$pkg" false 7.0.9
    assert_fails "lower version refused with allowmajor" nextVersion "$pkg" true 6.9.0
    assert_fails "prefixed input refused" nextVersion "$pkg" false v7.2.0
    assert_fails "4-number input refused" nextVersion "$pkg" false 7.2.0.0
    assert_fails "missing allowmajor refused" nextVersion "$pkg" "" 7.2.0
}

test_set_version() {
    echo "--- setVersion ---"
    reset_mocks
    local pkg1 pkg2
    pkg1=$(make_pkg pkg_s1 7.1.2)
    pkg2=$(make_pkg pkg_s2 7.0.0)
    setVersion 7.2.0 "$pkg1" "$pkg2"
    assert_eq "first package bumped" "7.2.0" "$(readVersion "$pkg1")"
    assert_eq "second package bumped" "7.2.0" "$(readVersion "$pkg2")"
    assert_contains "comment preserved" "# NOTE bumped" "$(cat "$pkg1/src/pkg_s1/_version.py")"
    assert_contains "stages first file" "git add $pkg1/src/pkg_s1/_version.py" "$(cat "$MOCK_CALLS_FILE")"
    assert_contains "stages second file" "git add $pkg2/src/pkg_s2/_version.py" "$(cat "$MOCK_CALLS_FILE")"
    assert_fails "package without version file fails" setVersion 7.2.0 "$TMP_ROOT/nonexistent"
}

test_validate_tag_free() {
    echo "--- validateTagFree ---"
    reset_mocks
    export MOCK_GIT_TAGS_LIST=""
    assert_succeeds "free tag passes" validateTagFree v7.1.0
    export MOCK_GIT_TAGS_LIST="v7.1.0"
    assert_fails "existing tag fails" validateTagFree v7.1.0
    # NOTE the mock does not filter, so this checks that only the exact line counts
    export MOCK_GIT_TAGS_LIST="v7.1.01"
    assert_succeeds "prefix match is not a match" validateTagFree v7.1.0
}

test_next_artifacts_tag() {
    echo "--- nextArtifactsTag ---"
    reset_mocks
    export MOCK_GIT_TAGS_LIST=$'c7.0.0.0\nc7.0.0.2\nc7.0.0.10'
    assert_eq "increments highest" "c7.0.0.11" "$(nextArtifactsTag c7.0.0)"
    assert_contains "queries base pattern" "git tag -l c7.0.0.*" "$(cat "$MOCK_CALLS_FILE")"
    export MOCK_GIT_TAGS_LIST=$'c7.0.0.0\nc7.0.00.5'
    assert_eq "ignores non-matching tags" "c7.0.0.1" "$(nextArtifactsTag c7.0.0)"
    export MOCK_GIT_TAGS_LIST=""
    assert_fails "no base release fails" nextArtifactsTag c7.0.0
    assert_fails "malformed base fails" nextArtifactsTag v7.0.0
    assert_fails "4-number base fails" nextArtifactsTag c7.0.0.1
}

test_patch_fiab_core_dep() {
    echo "--- patchFiabCoreDep ---"
    reset_mocks
    local pkg
    pkg=$(make_pkg pkg_p 7.0.0)
    patchFiabCoreDep "$pkg" 2
    assert_contains "constraint rewritten" '"fiab-core>=2,<3", # auto-updateable -- do not remove this comment' "$(cat "$pkg/pyproject.toml")"
    assert_contains "other deps untouched" '"other-package",' "$(cat "$pkg/pyproject.toml")"
    assert_contains "stages pyproject" "git add $pkg/pyproject.toml" "$(cat "$MOCK_CALLS_FILE")"

    patchFiabCoreDep "$pkg" 10
    assert_contains "idempotent re-patch" '"fiab-core>=10,<11"' "$(cat "$pkg/pyproject.toml")"

    sed -i 's/ # auto-updateable.*$//' "$pkg/pyproject.toml"
    assert_fails "missing sentinel fails" patchFiabCoreDep "$pkg" 2

    pkg=$(make_pkg pkg_p2 7.0.0)
    echo '"fiab-core-extra", # auto-updateable -- do not remove this comment' >> "$pkg/pyproject.toml"
    assert_fails "two sentinel lines fail" patchFiabCoreDep "$pkg" 2

    pkg=$(make_pkg pkg_p3 7.0.0)
    echo '# auto-updateable "fiab-core>=1,<2"' >> "$pkg/pyproject.toml"
    patchFiabCoreDep "$pkg" 3
    assert_contains "sentinel before dep untouched" '# auto-updateable "fiab-core>=1,<2"' "$(cat "$pkg/pyproject.toml")"
}

test_pylock_version() {
    echo "--- pylockVersion ---"
    local pylock="$TMP_ROOT/pylock.toml"
    cat > "$pylock" <<'EOF'
lock-version = "1.0"

[[packages]]
name = "fiab-core-other"
version = "1.0.0"

[[packages]]
name = "fiab-core"
version = "7.2.1"
index = "https://pypi.org/simple"
EOF
    assert_eq "finds exact package" "7.2.1" "$(pylockVersion "$pylock" fiab-core)"
    assert_eq "finds other package" "1.0.0" "$(pylockVersion "$pylock" fiab-core-other)"
    assert_fails "missing package fails" pylockVersion "$pylock" numpy
}

test_wheel_path() {
    echo "--- wheelPath ---"
    local wh="$TMP_ROOT/wheelhouse"
    mkdir -p "$wh"
    touch "$wh/fiab_core-7.1.0-py3-none-any.whl" "$wh/fiab_core-7.1.0.tar.gz" "$wh/forecast_in_a_box-7.1.0-py3-none-any.whl"
    assert_eq "normalizes name" "$wh/fiab_core-7.1.0-py3-none-any.whl" "$(wheelPath "$wh" fiab-core 7.1.0)"
    assert_eq "normalizes multi-dash name" "$wh/forecast_in_a_box-7.1.0-py3-none-any.whl" "$(wheelPath "$wh" forecast-in-a-box 7.1.0)"
    assert_fails "wrong version fails" wheelPath "$wh" fiab-core 7.1.1
}

test_upload_pypi() {
    echo "--- uploadPypi ---"
    export TWINE_PASSWORD_PROD="prodpass" TWINE_PASSWORD_TEST="testpass"
    local calls wh="$TMP_ROOT/upload"
    mkdir -p "$wh"

    reset_mocks
    uploadPypi dry "$wh" > /dev/null
    calls=$(cat "$MOCK_CALLS_FILE")
    assert_contains "dry checks" "twine check $wh/*" "$calls"
    assert_not_contains "dry does not upload" "twine upload" "$calls"

    reset_mocks
    uploadPypi testpypi "$wh"
    calls=$(cat "$MOCK_CALLS_FILE")
    assert_contains "testpypi uploads to testpypi" "--repository testpypi" "$calls"
    assert_contains "testpypi uses test password" "uvx[testpass] twine upload" "$calls"

    reset_mocks
    uploadPypi publish "$wh"
    calls=$(cat "$MOCK_CALLS_FILE")
    assert_contains "publish uses prod password" "uvx[prodpass] twine upload" "$calls"
    assert_not_contains "publish does not use testpypi" "testpypi" "$calls"

    assert_fails "unknown mode fails" uploadPypi pypi "$wh"
    unset TWINE_PASSWORD_PROD TWINE_PASSWORD_TEST
}

test_commit_tag_push() {
    echo "--- commitTagPush ---"
    local calls

    reset_mocks
    commitTagPush dry "Release v1" v1.0.0 > /dev/null
    calls=$(cat "$MOCK_CALLS_FILE")
    assert_not_contains "dry does not commit" "git commit" "$calls"
    assert_not_contains "dry does not push" "git push" "$calls"

    reset_mocks
    commitTagPush testpypi "Release v1" v1.0.0 > /dev/null
    assert_not_contains "testpypi does not commit" "git commit" "$(cat "$MOCK_CALLS_FILE")"

    reset_mocks
    commitTagPush publish "Release v1" c1.0.0.0 p1.0.0
    calls=$(cat "$MOCK_CALLS_FILE")
    assert_contains "publish commits" "git commit -m Release v1" "$calls"
    assert_contains "publish pushes branch" "git push origin HEAD" "$calls"
    assert_contains "publish tags first" "git tag c1.0.0.0" "$calls"
    assert_contains "publish pushes second tag" "git push origin p1.0.0" "$calls"
}

# ---------------------------------------------------------------------------
# Run all tests
# ---------------------------------------------------------------------------
echo "Running tests for scripts/cicd/scripts.sh"
echo ""

test_major_from_version
test_read_version
test_next_version
test_set_version
test_validate_tag_free
test_next_artifacts_tag
test_patch_fiab_core_dep
test_pylock_version
test_wheel_path
test_upload_pypi
test_commit_tag_push

echo ""
if [[ $TESTS_FAILED -gt 0 ]]; then
    echo "FAILED: $TESTS_FAILED/$TESTS_RUN tests failed"
    exit 1
else
    echo "OK: $TESTS_RUN/$TESTS_RUN tests passed"
fi
