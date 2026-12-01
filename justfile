py_root := "python"

default:
    @just --list

dbuild:
    docker build -t forecast-in-a-box -f Dockerfile .

drun-mongo:
    docker run --rm -it --network host mongo:8.0

drun:
    docker run --rm -it --network host --name forecast-in-a-box forecast-in-a-box

fiabfrontend:
    #!/usr/bin/env bash
    set -euo pipefail
    pushd frontend
    npm ci
    npm run prodbuild
    git rev-parse HEAD > dist/.git-commit
    popd

    pushd {{py_root}}/backend
    rm -rf src/forecastbox/static
    ln -s ../../../../frontend/dist src/forecastbox/static
    popd

fiabwheel:
    #!/usr/bin/env bash
    set -euo pipefail
    just fiabfrontend

    pushd {{py_root}}/backend
    find src/forecastbox/static/ -type f ! -name .git-commit | sed 's/.*/include &/' > MANIFEST.in
    python -m build --installer uv .
    popd

clean:
	find {{py_root}} -name '*.egg-info' -exec rm -fr {} +
	find {{py_root}} -name '__pycache__' -exec rm -fr {} +
	find {{py_root}} -name 'dist' -type d -exec rm -rf {} +

val-cicd-scripts:
    bash scripts/cicd/test_scripts.sh

val:
    #!/usr/bin/env bash
    set -euo pipefail
    export UV_PROJECT="$(pwd)/{{py_root}}/workspace"
    uv lock --check --project "$UV_PROJECT"
    uv lock --check --project {{py_root}}/backend
    for d in {{py_root}}/fiab-* ; do
        if [[ -f "$d/justfile" ]] ; then
            just -f "$d/justfile" -d "$d" val
        fi
    done

    just -f {{py_root}}/backend/justfile -d {{py_root}}/backend val

f2:
    echo "f2"

dev *args:
    #!/usr/bin/env bash
    set -euo pipefail

    args=({{args}})
    REPO_ROOT="$(pwd)"
    export UV_PROJECT="$REPO_ROOT/{{py_root}}/workspace"
    FIAB_FIRSTRUN_MARKER="${FIAB_ROOT:-.fiab}"/firstrun

    # NOTE on MacOS, empty array fails to expand in a for-safe way, hence we need
    # conditional expansion into itself (${var+"$var"} basically)
    for arg in ${args[@]+"${args[@]}"} ; do
        if [ "$arg" == "reinstall" ] ; then
            echo "reinstall! Will drop the db and sync the venv"
            uv sync --project "$UV_PROJECT" --extra runtime
            pushd {{py_root}}/backend
            rm -rf .fiab/*db
            rm -f $FIAB_FIRSTRUN_MARKER
            popd
        fi
    done

    frontend_build_marker=frontend/dist/.git-commit
    frontend_build_needed=false
    if [[ ! -e frontend ]] ; then
        # exotic scenario during docker dev
        frontend_build_needed=false
    elif [[ ! -L {{py_root}}/backend/src/forecastbox/static ||
        ! -d {{py_root}}/backend/src/forecastbox/static ||
        ! -f "$frontend_build_marker" ]] ; then
        frontend_build_needed=true
    else
        frontend_build_commit=$(< "$frontend_build_marker")
        if ! git cat-file -e "${frontend_build_commit}^{commit}" 2>/dev/null ||
            ! git diff --quiet "$frontend_build_commit" HEAD -- frontend; then
            frontend_build_needed=true
        fi
    fi

    if [[ "$frontend_build_needed" == true ]] ; then
        if ! read -r -p "The frontend build is missing or out of date. Build it now? [y/N] " response ; then
            response=y
        fi
        case "$response" in
            y|Y|yes|Yes|YES)
                just fiabfrontend
                ;;
            *)
                echo "Skipping frontend build; the backend will use the existing frontend files."
                ;;
        esac
    fi

    if [[ ! -d "$UV_PROJECT/.venv" ]] ; then uv sync --project "$UV_PROJECT" --extra runtime ; fi

    pushd {{py_root}}/backend
    if [[ -z "${FIAB_ROOT-}" ]] ; then
        export FIAB_ROOT=.fiab
        if [[ ! -d .fiab ]] ; then mkdir -p .fiab/data_dir ; fi
        echo "1761908420:d0.0.1" > .fiab/pylock.toml.timestamp
    fi
    if [ -f "$FIAB_FIRSTRUN_MARKER" ] ; then
        >&2 echo ".fiab firstrun found, assuming this is not first run"
        export FIAB_FIRSTRUN="false"
    else
        >&2 echo ".fiab firstrun not found, assuming this is first run"
        export FIAB_FIRSTRUN="true"
        touch "$FIAB_FIRSTRUN_MARKER" # TODO create this in the python command instead!
    fi

    if [[ ! -f "${FIAB_ROOT}/config.toml" ]] ; then
        echo "copying example config"
        cp ../../docs/developer/guidelines/example_dev_config.toml "${FIAB_ROOT}"/config.toml
    fi

    export EARTHKIT_DATA_CACHE_POLICY=${EARTHKIT_DATA_CACHE_POLICY:-"user"}
    export EARTHKIT_DATA_MAXIMUM_CACHE_SIZE=${EARTHKIT_DATA_MAXIMUM_CACHE_SIZE:-"50G"}
    uv run --no-sync python -m forecastbox.entrypoint.main
    popd
