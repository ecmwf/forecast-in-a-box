#!/bin/bash
# Reusable functions for the release workflows, see README.md in this directory.
# Sourcing this file has no side effects. All package directory arguments are paths to a python package
# directory, ie, one containing pyproject.toml and src/<module>/_version.py.

### general

function gitSetupForCd() {
    # behaviour -- configures the bot identity and fetches all tags, for a fresh clone in a workflow
    git config user.name "github-actions[bot]"
    git config user.email "github-actions[bot]@users.noreply.github.com"
    git fetch --tags origin # NOTE dont use with: fetch-tags: true, the clone is still shallow
}

### versions and tags

function versionFile() {
    # args
    # $1 <pkgdir>
    # behaviour -- echoes the path of the single src/*/_version.py in pkgdir, fails if not exactly one
    local pkgdir=$1
    local files
    files=$(ls "$pkgdir"/src/*/_version.py 2>/dev/null || true)
    if [[ -z "$files" || $(echo "$files" | wc -l) -ne 1 ]] ; then
        echo "versionFile: expected exactly one src/*/_version.py in $pkgdir" >&2
        exit 1
    fi
    echo "$files"
}

function readVersion() {
    # args
    # $1 <pkgdir>
    # behaviour -- echoes the X.Y.Z version from the package's _version.py
    local file version
    file=$(versionFile "$1")
    version=$(sed -nE 's/^__version__ = "([0-9]+\.[0-9]+\.[0-9]+)"$/\1/p' "$file")
    if [[ -z "$version" ]] ; then
        echo "readVersion: no X.Y.Z __version__ found in $file" >&2
        exit 1
    fi
    echo "$version"
}

function majorFromVersion() {
    # args
    # $1 <version> -- X.Y.Z with optional letter prefix and optional fourth number, eg "2.1.0" or "v1.2.3.0"
    # behaviour -- echoes the major version integer, eg "2"
    local version="$1"
    local major
    major=$(echo "$version" | sed -nE 's/^([a-zA-Z]+)?([0-9]+)\.[0-9]+\.[0-9]+(\.[0-9]+)?$/\2/p')
    if [[ -z "$major" ]]; then
        echo "majorFromVersion: cannot extract major from version: $version" >&2
        exit 1
    fi
    echo "$major"
}

function nextVersion() {
    # args
    # $1 <pkgdir> -- package whose current version is the base
    # $2 true|false -- allowmajor, whether the result may have a different major than the current version
    # $3 [input] -- explicit X.Y.Z version, optional
    # behaviour -- echoes the version to release. With input, validates that it is X.Y.Z, strictly greater than
    # the current version, and of the same major unless allowmajor. Without input, increments the patch of the
    # current version if not allowmajor, and the major (resetting minor and patch) if allowmajor.
    local pkgdir=$1 allowmajor=$2 input=${3:-}
    if [[ "$allowmajor" != "true" && "$allowmajor" != "false" ]] ; then
        echo "nextVersion: allowmajor must be true or false, got: $allowmajor" >&2
        exit 1
    fi
    local current major minor patch
    current=$(readVersion "$pkgdir")
    IFS='.' read -r major minor patch <<< "$current"
    if [[ -z "$input" ]] ; then
        if [[ "$allowmajor" == "true" ]] ; then
            echo "$((major + 1)).0.0"
        else
            echo "${major}.${minor}.$((patch + 1))"
        fi
        return
    fi
    if ! echo "$input" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$' ; then
        echo "nextVersion: expected version in the form X.Y.Z, got: $input" >&2
        exit 1
    fi
    if [[ "$input" == "$current" || "$(printf '%s\n%s\n' "$current" "$input" | sort -V | tail -n1)" != "$input" ]] ; then
        echo "nextVersion: $input is not greater than the current version $current of $pkgdir" >&2
        exit 1
    fi
    if [[ "$allowmajor" == "false" && "$(majorFromVersion "$input")" != "$major" ]] ; then
        echo "nextVersion: $input changes the major version of $pkgdir ($current), use the cd-major workflow" >&2
        exit 1
    fi
    echo "$input"
}

function setVersion() {
    # args
    # $1 <version> -- X.Y.Z
    # $2.. <pkgdir>...
    # behaviour -- writes the version into each package's _version.py and stages the file in git
    local version=$1
    shift
    local pkgdir file
    for pkgdir in "$@" ; do
        file=$(versionFile "$pkgdir")
        readVersion "$pkgdir" > /dev/null
        sed -i -E 's/^__version__ = "[^"]*"$/__version__ = "'"$version"'"/' "$file"
        git add "$file"
    done
}

function validateTagFree() {
    # args
    # $1 <tag>
    # behaviour -- fails if the tag already exists in git
    local tag=$1
    if git tag -l "$tag" | grep -qx "$tag" ; then
        echo "validateTagFree: tag $tag already exists in git" >&2
        exit 1
    fi
}

function nextArtifactsTag() {
    # args
    # $1 <base tag> -- cX.Y.Z, a core release
    # behaviour -- echoes cX.Y.Z.(N+1) where cX.Y.Z.N is the highest existing tag of the base tag.
    # Fails if the base tag is malformed or no cX.Y.Z.N tag exists.
    local base=$1
    if ! echo "$base" | grep -Eq '^c[0-9]+\.[0-9]+\.[0-9]+$' ; then
        echo "nextArtifactsTag: expected tag in the form cX.Y.Z, got: $base" >&2
        exit 1
    fi
    local highest
    highest=$(git tag -l "${base}.*" | grep -E "^${base//./\\.}\.[0-9]+$" | sort -V | tail -n1 || true)
    if [[ -z "$highest" ]] ; then
        echo "nextArtifactsTag: no tag ${base}.N found -- has the core been released?" >&2
        exit 1
    fi
    echo "${base}.$(( ${highest##*.} + 1 ))"
}

function patchFiabCoreDep() {
    # args
    # $1 <pkgdir>
    # $2 <major> -- integer major version, eg "2"
    # behaviour -- rewrites the fiab-core dependency constraint in the package's pyproject.toml
    # to "fiab-core>=${major},<${major+1} # SENTINEL", and stages the file in git.
    # MATCH requires the fiab-core dep to precede the sentinel, so only the actual dependency line is ever modified.
    # Fails hard if pyproject.toml does not contain exactly one line matching MATCH.
    local pkgdir=$1 major=$2
    local next_major=$(( major + 1 ))
    local pyproject="$pkgdir/pyproject.toml"

    local SENTINEL="auto-updateable"
    local MATCH='"fiab-core[^"]*".*'"$SENTINEL"
    local REPLACE_WITH="\"fiab-core>=${major},<${next_major}\", # ${SENTINEL} -- do not remove this comment"

    local count
    count=$(grep -cE "$MATCH" "$pyproject" || true)
    if [[ "$count" -ne 1 ]]; then
        echo "patchFiabCoreDep: expected exactly 1 ${SENTINEL} fiab-core line in $pyproject, found $count" >&2
        exit 1
    fi
    sed -i -E "s|${MATCH}.*|${REPLACE_WITH}|" "$pyproject"
    git add "$pyproject"
}

### build and test

function buildDists() {
    # args
    # $1 <pkgdir>
    # $2 <wheelhouse> -- directory where the sdist and wheel are put
    # behaviour -- checks the lock and builds the package, without the local uv sources
    local pkgdir=$1 wheelhouse=$2
    uv lock --check --project "$pkgdir"
    uv build --no-sources -o "$wheelhouse" "$pkgdir"
}

function exportPylock() {
    # args
    # $1 <pkgdir> -- the backend package
    # $2 <out> -- path of the resulting pylock, its file name must be pylock.toml
    # $3 true|false -- whether to include fiab-core
    # behaviour -- exports the locked runtime dependencies of the package. With fiab-core included, the local
    # source of fiab-core is replaced by the highest matching version from the index, the remaining pins stay
    # those of uv.lock. Without fiab-core, the export is from the unmodified uv.lock.
    local pkgdir=$1 out=$2 withCore=$3
    local args=(--no-emit-project --all-extras --no-dev --project "$pkgdir" -o "$out")
    if [[ "$withCore" == "true" ]] ; then
        # NOTE --no-sources is exclusive with --frozen, ie, it relocks the fiab-core entry, so we restore the lock
        local backup
        backup=$(mktemp)
        cp "$pkgdir/uv.lock" "$backup"
        uv export --no-sources --refresh-package fiab-core "${args[@]}" > /dev/null || { cp "$backup" "$pkgdir/uv.lock"; rm -f "$backup"; return 1; }
        cp "$backup" "$pkgdir/uv.lock"
        rm -f "$backup"
    else
        uv export --frozen --no-emit-package fiab-core "${args[@]}" > /dev/null
    fi
}

function pylockVersion() {
    # args
    # $1 <pylock> -- path to a pylock.toml
    # $2 <package name>
    # behaviour -- echoes the version of the package in the pylock, fails if not present
    local version
    version=$(awk -v name="name = \"$2\"" '$0 == name { found = 1; next } found && /^version = / { gsub(/version = |"/, ""); print; exit }' "$1")
    if [[ -z "$version" ]] ; then
        echo "pylockVersion: package $2 not found in $1" >&2
        exit 1
    fi
    echo "$version"
}

function testDists() {
    # args
    # $1 <pkgdir> -- the package whose tests are run
    # $2 <pylock> -- a pylock.toml to install first, or empty
    # $3.. <install args> -- passed to `uv pip install`, eg the wheel and `--find-links <wheelhouse>`
    # behaviour -- in a fresh venv, installs the pylock, then the install args, then the dev group of the package,
    # and runs the `test` recipe of the package's justfile, followed by the `test-release` recipe if defined.
    # `uv run` is pointed at the venv without syncing it, and without uv sources, so that the tests import the
    # installed wheels, and any `uv pip` call within the tests resolves against them.
    # Runs in a subshell, the caller's environment is unaffected.
    local pkgdir=$1 pylock=$2
    shift 2
    (
        set -euo pipefail
        local venv
        venv="$(mktemp -d)/venv"
        trap 'rm -rf "$(dirname "$venv")"' EXIT
        cd "$pkgdir"
        unset UV_PROJECT UV_NO_PROJECT
        uv venv "$venv"
        export VIRTUAL_ENV="$venv"
        export PATH="$venv/bin:$PATH"
        if [[ -n "$pylock" ]] ; then
            # NOTE a pylock must be installed alone, it cannot be combined with other requirements
            uv pip install -r "$pylock"
        fi
        uv pip install "$@"
        uv pip install --group dev
        export UV_PROJECT_ENVIRONMENT="$venv" UV_NO_SYNC=1 UV_NO_SOURCES=1
        just test
        if just --summary | tr ' ' '\n' | grep -qx test-release ; then
            just test-release
        fi
    )
}

function wheelPath() {
    # args
    # $1 <wheelhouse>
    # $2 <distribution name>, eg fiab-core
    # $3 <version>
    # behaviour -- echoes the path of the single matching wheel in the wheelhouse, fails if not exactly one
    local wheels
    wheels=$(ls "$1/${2//-/_}-$3-"*.whl 2>/dev/null || true)
    if [[ -z "$wheels" || $(echo "$wheels" | wc -l) -ne 1 ]] ; then
        echo "wheelPath: expected exactly one wheel of $2==$3 in $1" >&2
        exit 1
    fi
    echo "$wheels"
}

### publish

function uploadPypi() {
    # args
    # $1 dry|testpypi|publish
    # $2 <wheelhouse> -- directory with the distributions
    # env
    # TWINE_PASSWORD_TEST, TWINE_PASSWORD_PROD
    # behaviour -- checks the distributions, and unless dry, uploads them
    local mode=$1 wheelhouse=$2
    uvx twine check "$wheelhouse"/*
    case "$mode" in
        dry)
            echo "dry run, not uploading: $(ls "$wheelhouse" | tr "\n" " ")" ;;
        testpypi)
            TWINE_PASSWORD="$TWINE_PASSWORD_TEST" uvx twine upload --disable-progress-bar --verbose --non-interactive --repository testpypi --skip-existing "$wheelhouse"/* ;;
        publish)
            TWINE_PASSWORD="$TWINE_PASSWORD_PROD" uvx twine upload --disable-progress-bar --verbose --non-interactive "$wheelhouse"/* ;;
        *)
            echo "uploadPypi: unknown mode $mode" >&2 ; exit 1 ;;
    esac
}

function commitTagPush() {
    # args
    # $1 dry|testpypi|publish
    # $2 <commit message>
    # $3.. <tag>...
    # behaviour -- in publish mode, commits the staged changes, tags the commit and pushes both. In other modes, only
    # prints what would be done, as the version bump must not land for test releases
    local mode=$1 message=$2
    shift 2
    if [[ "$mode" != "publish" ]] ; then
        echo "$mode run, not committing '$message', not tagging: $*"
        git status --short
        return
    fi
    git commit -m "$message"
    git push origin HEAD
    local tag
    for tag in "$@" ; do
        git tag "$tag"
        git push origin "$tag"
    done
}
