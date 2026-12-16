# Application runtime, deployment, and release pipeline: design

## Status

Proposal (step 1 of the [changeSpecs workflow](README.md)), open for feedback.

Merges and supersedes two earlier designs, which grew into each other and duplicated their context:

- `deployment-runtimeAndDockerV3-design.md` -- became **Track A: runtime and deployment**.
- `ci-repoLayoutAndRelease-design.md` -- became **Track B: CI, release and version management**.

The document is organised as two tracks plus a deferred area. Track B is deliberately separated so that work on the runtime and containers does not wait on the release pipeline, and so the two can be reviewed by different people. They touch each other only at a single seam: what gets published, at which address, and where code lives on disk. That seam is specified in [Governing decisions](#governing-decisions) and is the only thing both tracks must agree on.

### What is not yet settled

Twelve goals (nine `agreed`, three `deferred`) and fifteen decisions live in the [decision ledger](#decision-ledger). Twelve decisions are `agreed` and three remain `pending`: *[decision:lock-in-wheel]*, *[decision:bootstrap-lifetime]* and *[decision:release-hosting]*. Each pending entry is recorded once, with its options, in the ledger, and argued at the point it bites as well as in [Unsettled choices](#unsettled-choices) at the end; nothing else here depends on how they are answered.

All three pending decisions sit in the standalone packaging and catalogue-hosting tail of Track B (*[task:catalog-hosting]*, *[task:installer]*, *[task:fiab-upgrade]* and *[task:launcher-retire]*). Immediate CD repair (*[task:cicd-scripts]*, *[task:cd-repair]*, *[task:cd-major]*) has already landed in PR #991 (`1e71e405`), and nothing in Track A, *[task:wheelhouse]*, *[task:tag-scheme]* or *[task:pretag-gate]* waits on any pending decision. Docker is treated as the primary tested deployment while `scripts/fiab.sh` retains its existing launch capability temporarily.

Related specs, unchanged by this one: [backend-db_migrations.md](backend-db_migrations.md), [plugins-candidate_venvs.md](plugins-candidate_venvs.md), [serverside-model_registry.md](serverside-model_registry.md) (which owns the eventual central server replacing `install/artifacts.json` and `install/plugins.json`), [ci-fiab_core.md](ci-fiab_core.md) (whose *Migration Scenario* stays valid; its *Release Scenario* is superseded here).

Work is expressed as **change-sets**: independently shippable units that each later get one implementation plan and one PR. Change-sets have mnemonic names, not numbers, and each is entered in the ledger as a `task`, which is what its plan cites instead of copying. Ordering comes only from recorded dependencies, shown in the [graph](#dependency-graph). No change-set is scheduled.

## Context

### Where the repository stands

The repository layout restructure is landed. Each Python package is a standalone project with its own `pyproject.toml`, `uv.lock` and venv, under `python/backend`, `python/fiab-core`, `python/fiab-plugin-ecmwf`, `python/fiab-plugin-demo`, `python/fiab-plugin-test` and `python/fiab-mcp-server`, with in-tree `fiab-core` consumed through `[tool.uv.sources]`. The workspace metapackage is gone. See [ci-repoLayoutAndRelease-phase1-result.md](ci-repoLayoutAndRelease-phase1-result.md). Immediate CD repair has also landed in PR #991 (`1e71e405`), replacing the `UV_NO_PROJECT=1` release scripts with `scripts/cicd/release.sh`, dropping `setuptools-scm` in favour of committed `_version.py` files, pinning `fiab-core` in `install/pylock.toml`, and adding `cd-major`.

What has not changed is the runtime above that layout: how the application is started, where it keeps things, and how containers, pre-tag rehearsals and standalone installs are built and served.

Deployments live outside this repository too. The production EWC stack ([forecast-in-a-box-deployment](https://github.com/ecmwf/forecast-in-a-box-deployment)) runs the v2 image with its whole `FIAB_ROOT` on a volume named after the release, `fiab-install-${FIAB_TAG}`, so changing the tag starts from an empty root that the entrypoint rebuilds, with databases and forecast output bind-mounted elsewhere to survive it. Its notes give the reason a code environment cannot be shared across releases: a venv built against one `fiab-core` fails `uv pip check` against another release's plugins.

### Four bootstraps

The runtime is started four ways, each reimplementing part of the bootstrap:

- **`scripts/fiab.sh`** creates `~/.fiab`, downloads `pylock.toml` and `config.toml` from a release tag, creates a venv *inside* `~/.fiab`, writes first-run and release markers, exports the `earthkit-data` cache defaults, and runs the backend by module path.
- **`just dev`** syncs a venv, points `FIAB_ROOT` at a local directory, fabricates a `pylock.toml.timestamp` and a release version, duplicates the first-run marker logic, copies an example config, and exports the same cache defaults.
- **`deployment/v2`** fetches `fiab.sh` from the default branch at image build time, runs the warmup through it, and uses it as the container entrypoint.
- **`deployment/ewc`** builds its own venv and reimplements the bootstrap again in a container entrypoint script.

Directory creation, config seeding, first-run detection, release identity and cache defaults therefore exist in four places, and the backend has implicit couplings to what `fiab.sh` exports, including the release-marker path, `pylock.toml.timestamp`, and a hard-coded release-asset URL shape inside the default artifact-store configuration.

### Release pipeline

- PR #991 (`1e71e405`) resolved the post-workspace CD breakages: `scripts/cicd/release.sh` replaced the `UV_NO_PROJECT=1` helper scripts, `setuptools-scm` was dropped for committed `_version.py` files, `install/pylock.toml` now pins `fiab-core` (exported with `--no-sources` from `python/backend/uv.lock`), and `cd-major` releases all components atomically after testing against a shared wheelhouse. PR #993 (`b3f00f02`) hardened workflow tokens, permissions and fork guards across CI/CD and left `cd-docker.yml` with open runner (`container:` on `platform-builder-docker`) and `eccr` credential TODOs.
- Release-only steps -- image build, warmup -- still run for the first time after the tag is pushed and the artifacts are on PyPI, so failures are discovered once they are already immutable.
- There is no supported way to install or test an unreleased branch through the paths users take (beyond local `just release <component>` rehearsals).
- `scripts/fiab.sh` depends on GitHub release pages and the releases API, which makes both pre-release testing and hosting anywhere else awkward.

### Release support policy

The public policy is to actively support the latest release; older branches are supported only by explicit agreement with named stakeholders. Locking and reproducibility exist to make environments recreatable and upgrades testable, not to carry independent security patches across every historical release.

## What this document deliberately does not specify

Mechanism belongs to the plan of each change-set that introduces it. Explicitly left out here: file-by-file inventories of legacy environment variables and marker files, `pylock.toml` export flags, Dockerfile stage contents, directory migration or detection code, release commit sequencing, and timings or freeze windows. Each of those is a bullet in some plan, not a decision in this design.

Three things are named here even though they look mechanical, because they cannot be undone cheaply once shipped: the names and directory shape of the storage classes, the meaning of `FIAB_ROOT` as their common parent, and the address scheme under which release artifacts are published.

Directions this change deliberately excludes, kept as prose because nothing cites them: choosing a version and state lifecycle policy, which is in-place upgrade versus per-version state, migration versus export/import, workstation version managers and rollback rules, deferred to its own spec; designing non-filesystem storage backends or a Kubernetes operator; task-level environment merging, plugin dependency constraint audits and checkpoint compatibility matrices; and prefix-safe serving under a subpath with Cascade gateway scoping, which multi-user deployments need but which is a separate follow-up.

## Decision ledger

Everything this document commits to, named rather than numbered, in one list: the goals it is judged by and the decisions it takes. An `agreed` entry is in force; a `pending` entry has no answer yet, and its options sit in its `Notes:` trailer, where amending them survives the day it is answered. The slot holds what an entry rests on, not what it says: `part-of` the item it belongs to, `waits-on` what must hold, close or be resolved before it can proceed. [Non-goals](#what-this-document-deliberately-does-not-specify) are deliberately not named: nothing cites them.

- **[goal:self-running]** (*agreed*) The installed application starts, warms up and configures itself with no external launcher script. Notes: a condition on the world, not a mechanism: realised by *[task:runtime-bootstrap]*, *[task:release-identity]*, *[task:warmup-split]*.
- **[goal:one-runtime]** (*agreed*) Containers, development, standalone installs and the legacy launcher share one runtime behaviour. Notes: realised by *[task:runtime-bootstrap]*, *[task:dev-workflow]*.
- **[goal:state-isolation]** (*agreed*) Installed code is separable from persistent state and data, so an operator can move, mount or discard one without touching the other. Notes: how far that reaches is *[decision:class-separation]* and *[decision:class-per-key]*, not this goal.
- **[goal:one-image]** (*agreed*) One container deployment covers Spark, EWC, DestinE and ordinary Linux hosts with NVIDIA GPUs. Notes: primary tested deployment, realised by *[task:docker-v3]*; replaces `deployment/v2` and `deployment/ewc`, see *[decision:per-release-image]*.
- **[goal:atomic-releases]** (*agreed*) A release is assembled and rehearsed before anything immutable is published. Notes: realised in two steps by *[task:cd-major]* (atomic coordinated release) and *[task:pretag-gate]* (candidate-wheelhouse rehearsal before tagging).
- **[goal:install-determinism]** (*agreed*) Installations are deterministic, with an explicit `fiab-core` locking and plugin compatibility contract. Notes: *[decision:core-pinning]* hard-pins `fiab-core` once plugins move to isolated per-plugin environments, while keeping the existing major-version constraint under the current single venv.
- **[goal:any-branch-install]** (*agreed*) Any branch can be installed and exercised end to end through the same artifacts users get. Notes: realised by *[task:wheelhouse]*.
- **[goal:stable-entry-points]** (*agreed*) Standalone install and upgrade never depend on an artifact that must update itself to keep working. Notes: forbids a self-modifying shell script and is the reason *[decision:versioned-code-dir]* is not optional.
- **[goal:options-open]** (*agreed*) Multi-user servers, hubs, side-by-side versions, database migration, plugin generations, XDG-shaped defaults and Kubernetes all stay reachable. Notes: kept open by *[goal:state-lifecycle]*, *[goal:multi-user]* and *[goal:xdg-defaults]* remaining addable.
- **[goal:state-lifecycle]** (*deferred*) Upgrade, rollback, side-by-side versions, retention of superseded code environments and schema compatibility checks. Notes: builds on *[task:storage-classes]* and stateless code switching; protected by *[goal:options-open]*, cross-referencing [backend-db_migrations.md](backend-db_migrations.md) and [plugins-candidate_venvs.md](plugins-candidate_venvs.md).
- **[goal:multi-user]** (*deferred*) Shared servers, hub and spawner profiles, prefix-safe subpath serving and Cascade gateway scoping. Notes: builds on *[task:storage-classes]* and stateless code switching; protected by *[goal:options-open]*.
- **[goal:xdg-defaults]** (*deferred*) Full XDG base-directory defaults for desktop or packaged installations. Notes: deferred by *[decision:workstation-defaults]*, kept reachable under *[goal:options-open]* because every class is its own subtree.
- **[decision:class-separation]** (*agreed*) Each storage class has its own directory, and code never sits inside another class's. Notes: consumed by *[task:storage-classes]*.
- **[decision:class-per-key]** (*agreed*) Seven classes, each a configuration key with an environment override. Notes: consumed by *[task:storage-classes]*.
- **[decision:app-owns-bootstrap]** (*agreed*) The application creates, configures, identifies and warms itself, and ships default `config.toml` as package data. Notes: consumed by *[task:runtime-bootstrap]*, *[task:config-layering]*, *[task:release-identity]*.
- **[decision:one-command]** (*agreed*) `fiab` is the only user-facing command in every mode. Notes: Docker and development invoke the Python entry point directly; its subcommands and who owns standalone upgrade are not decided yet, see *[decision:bootstrap-lifetime]*.
- **[decision:warm-up-split]** (*agreed*) Dependency-cache warm-up, plugin installation and state initialisation are separate operations. Notes: consumed by *[task:warmup-split]* and *[task:docker-v3]*; a code-independent cache warm-up populates lockfile dependencies before application code is copied into the image.
- **[decision:mutation-gate]** (*agreed*) Every operation that mutates code is capability-gated. Notes: consumed by *[task:code-mutation-gate]*.
- **[decision:code-in-image]** (*agreed*) Container code is baked into reproducible images, with lockfile dependencies warmed into a cache beneath the code layer for future per-plugin environments. Notes: operational deployments track commit-tagged and release-tagged images rather than hot-mounting code on a volume.
- **[decision:per-release-image]** (*agreed*; waits-on *[decision:code-in-image]*) One three-layer image definition, rebuilt per release and commit-tagged for operational runs, runnable as an arbitrary uid. Notes: primary tested deployment; replaces `deployment/v2` and `deployment/ewc`.
- **[decision:workstation-defaults]** (*agreed*) Unconfigured installs default to one self-contained root, with XDG base directories deferred as a future desktop or packaged option. Notes: defers *[goal:xdg-defaults]*, kept reachable under *[goal:options-open]* because every class is its own subtree.
- **[decision:versioned-code-dir]** (*agreed*) `v<version>/venv` plus a `current` link is the only code layout a standalone install writes. Notes: consumed by *[task:installer]*, *[task:fiab-upgrade]*.
- **[decision:core-pinning]** (*agreed*) Hard-pin `fiab-core` in the release lock once plugins move to isolated per-plugin environments; not required yet while backend and plugins share one venv. Notes: PR #991 (`1e71e405`) already pins `fiab-core` in `install/pylock.toml`; *[task:core-locking]* remains deferred for whatever constraint export isolated per-plugin environments need.
- **[decision:forge-free-serving]** (*agreed*) A released application resolves everything it installs without reaching a forge. Notes: answered by *[decision:release-hosting]*, implemented by *[task:catalog-hosting]* and *[task:installer]*.
- **[decision:lock-in-wheel]** (*pending*; waits-on *[decision:release-hosting]*) Which wheel carries `pylock.toml` and the release-install inputs. Notes: package data inside the main backend wheel, or a separate dependency-free installer wheel carrying the lockfile, interim catalogues and installer logic without creating application state; default `config.toml` stays in the backend wheel under *[decision:app-owns-bootstrap]*.
- **[decision:bootstrap-lifetime]** (*pending*) How the thin pre-interpreter bootstrap adapts across releases and which component owns standalone upgrades. Notes: one stable shell bootstrapper delegating to a per-release installer wheel or backend upgrade endpoint without modifying itself in place, or a fresh bootstrap copy stamped per release; `scripts/fiab.sh` keeps launching temporarily while Docker is primary, see *[decision:lock-in-wheel]* and *[decision:release-hosting]*.
- **[decision:release-hosting]** (*pending*) Where published release files and the thin bootstrap are served from, and what interim home the temporary catalogues use. Notes: a package index alone, project-owned object storage, or a partner-hosted mirror; `install/artifacts.json` and `install/plugins.json` are temporary stand-ins for a future central server.

## Governing decisions

The sections below argue each entry of the [ledger](#decision-ledger); they do not restate it. Twelve decisions are agreed; the three still pending (*[decision:lock-in-wheel]*, *[decision:bootstrap-lifetime]* and *[decision:release-hosting]*) all belong to standalone packaging and hosting at the tail of Track B.

### Every class gets its own directory, and code's placement follows the mode

*[decision:class-separation]*. The defect in the current layout is that `~/.fiab` holds unrelated things at the same level: `venv`, `user.db`, `job.db`, `config.toml`, `pylock.toml`, `release`, `firstrun`, `pid`, `uvdir`, `data_dir`. A persistent volume mounted at the root or at any one of those hides or replaces the others, so separating anything means one bind mount per file.

The invariant is therefore about separation, not about the root:

- Each storage class lives in its own directory, and nothing from any class sits at the top level of `FIAB_ROOT` alongside another class.
- `FIAB_ROOT` is the common parent that unconfigured classes derive from, not a class of its own. A deployment that wants one mountable directory sets it and gets everything under one subtree; a deployment that wants to place classes on different filesystems overrides them individually.
- The code environment is never inside another class's directory, because mounting that class would hide it. Where it does live depends on the mode: `/opt/fiab` in a container, whose persistent volume is mounted at `FIAB_ROOT`; `python/backend/.venv` in development; an overridable location on a standalone install. That location may be a subdirectory of `FIAB_ROOT`, and it is better if it is not: with code outside it, `rm -rf $FIAB_ROOT` is a safe reset, and with code inside it is an uninstall. `fiab.sh` currently deletes the root to reinstall, which is a behaviour worth changing on its own account, but the two lifecycles should not share a directory either way.

Two properties of a code environment are true in every mode and cannot be assumed from its location: it must sit on a local, executable filesystem, since a venv is symlinks and entry-point scripts and neither survives a `noexec` mount or a network filesystem; and it is not shared between application versions, since a venv built against one `fiab-core` fails `uv pip check` against another release's plugins. Startup reports where the code environment resolved to, which is where an operator finds out if they have pointed it at a home directory served over NFS.

### Storage classes

Everything the application persists, under *[decision:class-per-key]*, belongs to one of these classes, and each class has its own configurable location and its own mountable directory:

| Class | Contents | Properties |
|---|---|---|
| Code | application venv, future plugin environment generations | rebuildable, replaced rather than migrated, needs a local executable filesystem, per *[decision:class-separation]* not inside any other class |
| Config | `config.toml` for this instance, seeded from package-data defaults | small, declarative, written by the settings UI, may be read-only when an operator owns it |
| State | user-account and job databases, records of installed plugins | small, mutable, schema-bearing, needs reliable persistence |
| Artifacts | model weights and checkpoints | large, immutable, shareable read-only across users and versions |
| Jobs | job inputs and outputs | large, grows with use |
| Caches | package and `earthkit-data` caches, task environments, plugin environments | rebuildable, must be on a local executable filesystem |
| Scratch | task logs, per-run temporaries, the pid file | short-lived, local |

Plugins appear nowhere in the class table above, which is the awkward part. The set of plugins meant to be installed is Config, the record of which ones are installed is State, and the environments they run in are Code or Caches. The three are deliberately not the same class, because they diverge as soon as code becomes read-only, which is what makes them separately operable under *[decision:warm-up-split]*.

The layout that follows, with every class left at its default and the root set to `~/.fiab`. Today the same root holds the venv, both databases, `config.toml`, `pylock.toml`, the `release` and `firstrun` markers, `pid` and `uvdir` all at one level, which is the thing being fixed:

```
~/.fiab
  config/config.toml
  state/user.db
  state/job.db
  artifacts/
  jobs/
  caches/uv
  caches/earthkit-data
  caches/tasks
  scratch/logs
  scratch/pid
  code/v<version>/venv
  code/current -> v<version>
```

The `code` directory is where the default puts it on a standalone install; in a container it is `/opt/fiab` instead, per *[decision:class-separation]*. Every other entry is a path that exists today, moved; nothing here is a new kind of thing. `artifacts` and `jobs` keep their current internal structure, which this design does not change. Which files go where, and what happens to an existing root that still has the old flat shape, is the plan of *[task:storage-classes]*.

Requirements:

- Bulk classes keep URL syntax (`file://`, `ssh://`) so object stores can be added later without restructuring configuration. Code, caches and scratch stay filesystem paths.
- Artifacts and job data are configured separately, so a multi-user deployment can mount one shared read-only artifact store for all users and versions.
- An unconfigured run works from defaults for every class, with no configuration required.
- Class names are stable invariants of the design; base directories are not. Under *[decision:workstation-defaults]*, unconfigured installs default to one self-contained root (`~/.fiab` when `FIAB_ROOT` is unset), leaving full XDG base directories as a future desktop or packaged option under *[goal:options-open]*. Keeping each class a self-contained subtree means adopting XDG later is a change to where a class starts rather than a reshuffle of its contents, while setting `FIAB_ROOT` always pins every mountable class under one volume for containers, tests and server deployments.

### Runtime bootstrap belongs to the application

*[decision:app-owns-bootstrap]* is how *[goal:self-running]* is met. Directory creation, configuration layering, first-run detection, release identity and environment defaults move into the application, and the four external copies are deleted or reduced to invoking it.

Configuration precedence, lowest first: version defaults shipped as package data inside the backend wheel, optional site-level configuration, the instance's own configuration file in the Config class, environment variables. Releasing default `config.toml` inside the backend wheel replaces the practice of downloading a versioned config file from a release tag and never refreshing it, and keeps containers and development independent of any separate installer artifact.

Which class each location comes from is settled by *[decision:class-per-key]*: every class location is a configuration value with an environment override. This separates application-owned configuration from launcher-owned inputs: only application-owned settings belong to the configuration hierarchy. Two things are deliberately not configuration, because they are what you must know in order to read configuration at all: `FIAB_ROOT`, and the path of the site-level configuration file. Reading those from a file would mean already knowing where that file is, and more usefully, choosing which instance a process belongs to stays one variable that a container image, a service unit or a spawner profile can set without editing anything.

Where a class location comes from a default rather than from a value, the default derives from `FIAB_ROOT` when set and from the self-contained default root (`~/.fiab`) when unset, per *[decision:workstation-defaults]*. If XDG base directories are added later as a desktop or packaged mode, only that default-root branch changes; configured and exported locations win in every mode.

Release identity comes from the installed distribution's metadata rather than from a marker file or `pylock.toml.timestamp`. First-run detection comes from the state directory rather than an exported variable. Environment defaults that third-party libraries read at import time must be applied before the import graph that consumes them is entered; the design requires that ordering guarantee, and the plan for the change-set that introduces it specifies how it is enforced against tooling that reorders imports.

A directory whose location came from a default is created. A directory whose location an operator configured is validated, and the application refuses to start if it is missing or unwritable, so that a typo or an unmounted volume stays a clean startup failure instead of a silently empty tree. The rule keys off where the path came from, not off the path itself.

### One user-facing command

*[decision:one-command]* fixes the name, and with it *[goal:one-runtime]*: one command in every mode. `fiab` is exposed as a console script of the backend distribution, with subcommands covering start, service start and warm-up. Containers and development invoke the Python entry point directly rather than going through `scripts/fiab.sh`; which component owns standalone upgrade follows from *[decision:bootstrap-lifetime]*. The existing module entry points and `scripts/fiab.sh`'s launch capability stay valid temporarily while Docker is the primary tested deployment and standalone has no officially supported users. No other component currently installs a command of this name, and the Rust CLI crate is treated as reserving the name for the same contract rather than as a competing one.

### Cache warm-up, plugin installation and state initialisation are separate operations

*[decision:warm-up-split]*. Warm-up today installs default plugins and writes instance state in one pass, and depends on application code being present. Conflating those operations breaks containers in two places: state written into `FIAB_ROOT` at image build time is hidden by the volume mounted at runtime while an immutable image started against an empty root must not mutate its own environment, and copying application code before downloading large dependencies (such as Torch) means a one-byte code change invalidates the dependency layer. Moreover, warming the package cache matters more than pre-creating one fixed venv, because future per-plugin environments will draw from that cache without sharing one venv.

So three operations are kept separate: a code-independent ("lukewarm") warm-up populates the `uv` dependency cache from lockfile inputs before application code is copied; plugin installation is separately controllable -- at image build time, at runtime, or neither; and state initialisation runs on startup whenever the state directory is empty.

### Read-only code implies a gated mutation surface

*[decision:mutation-gate]*. Once code can be immutable, every operation that mutates it must be capability-gated, not only the in-place release endpoint. That includes plugin install, update, removal and the settings reload that reinstalls. The endpoint surface stays in place for the in-app upgrade UI, disabled or gated, so it can later delegate to the bootstrap from Track B for standalone deployments while remaining off in container and operator-managed deployments. Reported release status becomes read-only.

### Containers: one image definition, one image per release

*[decision:per-release-image]* serves *[goal:one-image]* and is the primary tested deployment. A single image definition replaces `deployment/v2` and `deployment/ewc`, with storage classes mounted per *[decision:class-separation]* and *[decision:class-per-key]*. Breaking changes against `deployment/v2` and `deployment/ewc` are accepted in order to establish a stable v3, and both are retired once v3 is in place.

*[decision:code-in-image]* settles baked, reproducible images over hot-mounted code for operational deployments. Every release (and operational commit) produces a tagged image whose digest identifies what runs, rollback selects the previous tag, startup needs no network index, and *[task:pretag-gate]* has a real artifact to build and smoke-test.

The image is ordered into three layers to preserve cache reuse across code edits: a static base carrying OS prerequisites, certificates, `curl` and `uv`; a middle layer running the code-independent lukewarm warm-up under *[decision:warm-up-split]* from lockfile inputs so the `uv` dependency cache is populated without copying application code (avoiding re-downloading large wheels when only code changes, and serving future per-plugin environments from the cache rather than tying everything to one fixed venv); and a top code layer installing the application and invoking it via the `fiab` Python entry point instead of `scripts/fiab.sh`. The image must be buildable from locally built wheels as well as from a published release so contributor, CI and operational images share one definition.

Container identity is met by making the image able to run as an arbitrary uid rather than by choosing one: nothing in the code environment is written at runtime, that environment is readable and executable by any uid, and every writable location comes from `FIAB_ROOT` or explicit configuration. That avoids settling a uid now, and lifts the constraint that currently ties the EWC deployment to uid and gid 999 and forces host directories to be created to match.

### The bootstrap owns nothing beyond the pre-interpreter step

*[decision:versioned-code-dir]*. Standalone installation is a plain static download, which is what *[decision:forge-free-serving]* requires: no forge APIs, so it can be hosted on a release page, a project-owned redirect, object storage or a local wheelhouse interchangeably. Whichever artifact performs it, that artifact owns the pre-interpreter bootstrap and nothing else -- obtain `uv` and an interpreter at a known absolute path when absent, resolve a version, install into a versioned environment under the code location, `FIAB_CODE_DIR`, atomically flip a `current` link, check whether `fiab` is on `PATH` and print setup instructions if not, then hand over. It carries no runtime semantics and never creates application state: config seeding, state initialisation, first-run detection, version identity and environment defaults belong to the application under *[decision:app-owns-bootstrap]*, which is what makes the residue small enough to state in one sentence.

Which wheel carries `pylock.toml` and the release-install inputs remains open under *[decision:lock-in-wheel]*. Default `config.toml` stays inside the backend wheel under *[decision:app-owns-bootstrap]*. For `pylock.toml` and the installer inputs, two options are on the table: shipping them as package data inside the main backend wheel, or publishing a separate dependency-free pure-Python installer wheel containing `pylock.toml`, interim catalogues and the installer entry point, invoked by a thin stable shell bootstrapper that only ensures `uv` is available. The main wheel keeps one distribution per release, but extracting a text lockfile forces selecting and downloading a platform-appropriate application wheel (which complicates binary wheels, private indices, already-warm caches and Docker's code-independent middle layer). A separate dependency-free installer wheel avoids platform-wheel selection for metadata, keeps the shell layer minimal without self-modification, and isolates temporary catalogues so they can disappear later; it adds a second wheel per release to publish.

Fixed regardless of how *[decision:bootstrap-lifetime]* and *[decision:lock-in-wheel]* are answered: the code layout under `FIAB_CODE_DIR` is `v<version>/venv` plus a `current` link; installation writes only into that tree and never touches application state or edits `PATH` automatically; the user-facing command is `fiab`; no bootstrap script rewrites itself in place (*[goal:stable-entry-points]*); and the permanent cross-version surface is that layout, the command name and the published addresses.

Versioned directories are not optional. Replacing one venv in place is not atomic and cannot be rolled back, which is what *[goal:stable-entry-points]* forbids, so an upgrade has to install beside the running version and move a link. The cost is that superseded versions accumulate, and nobody has yet said who deletes them, how many a host keeps, or what happens to state written by a newer version started under an older one. That policy is deferred with *[goal:state-lifecycle]*. It does not block the mechanism: an upgrade that only ever adds a version is correct, just untidy, so the deletion rules can be decided when *[task:fiab-upgrade]* is planned rather than now.

*[decision:bootstrap-lifetime]* and *[decision:lock-in-wheel]* decide how the standalone bootstrap adapts across releases and how many change-sets the distribution tail needs. Standalone installation is lower priority while Docker is the primary tested deployment and `scripts/fiab.sh` remains temporarily, so *[task:installer]*, *[task:fiab-upgrade]* and *[task:launcher-retire]* stay provisional until those choices are settled.

### `fiab-core` pinning follows plugin isolation

*[decision:core-pinning]* is settled with a split by plugin architecture: hard-pin `fiab-core` in the release lock once plugins move to isolated per-plugin processes and environments (venv-per-plugin), and keep the existing major-version constraint (`>=X,<X+1`) in the current single-venv layout where strict lock pinning is not yet necessary.

Relaxing a shared core version requirement is too difficult to support safely once isolated environments exist, and with per-plugin isolation backend-versus-plugin conflicts largely disappear so an exact pin becomes cheap to live with. PR #991 (`1e71e405`) already pins `fiab-core` in `install/pylock.toml` (exported with `--no-sources` from `python/backend/uv.lock`); *[task:core-locking]* remains deferred for whatever constraint export isolated per-plugin environments need.

### Published artifacts and what the application reads from them

*[decision:forge-free-serving]*. The set of addresses the runtime depends on is part of this design, because the runtime stops being able to read anything else once defaults move out of repository URLs. Today the application's default artifact-store address is built from a release-tag path inside the repository, `install/artifacts.json`, and the default plugin store address, `install/plugins.json`, points at the *default branch* rather than at a tag -- a released application therefore consults a moving catalogue. Default `config.toml` moves into the backend wheel under *[decision:app-owns-bootstrap]*, and `pylock.toml` sits under *[decision:lock-in-wheel]*. Both `install/artifacts.json` and `install/plugins.json` are temporary stand-ins for a future central server application (see [serverside-model_registry.md](serverside-model_registry.md)) that will manage model artifacts and plugins centrally. Any interim packaging under *[decision:release-hosting]* and *[task:catalog-hosting]* must therefore keep both catalogues easy to remove later without changing the broader design, rather than establishing permanent external addresses.

## Change-sets

Each item is one unit of work: independently shippable, one plan, one PR, and named as a `task` so that its plan cites it with a reference link instead of copying it. Unfinished tasks carry `pending` status (except *[task:core-locking]*, which is `deferred` until plugins move to isolated environments), and blocking is derived from declared `waits-on` edges rather than written as a status word: three tasks are `done`, four have no unsatisfied prerequisites and can start now, and fourteen wait on upstream tasks or `pending` decisions. A task moves from `pending` to `done` with `@evidence` (the commit or test that proves it) here, because a name is defined once in a corpus and a plan file only links back to this list. The `waits-on` relations are what makes shipping impossible, not what is merely earlier: an ordering preference stays prose in the notes. `provisional` marks the three items *[decision:bootstrap-lifetime]* and *[decision:lock-in-wheel]* may redraw.

### Track A: runtime and deployment

- **[task:storage-classes]** (*pending*; waits-on *[decision:class-separation]*) The class names and their default directories, a configuration key per class, artifacts split from job data, URL schemes retained. Notes: keystone, most of Track A hangs off it; also lands *[decision:class-per-key]*.
- **[task:release-identity]** (*pending*; waits-on *[decision:app-owns-bootstrap]*) The running version is read from the installed distribution's metadata, so `fiab --version` and the release endpoint need no marker file; existing markers and `pylock.toml.timestamp` become read-only legacy inputs. Notes: *[task:runtime-bootstrap]* is the same module, so one follows the other, though neither needs the other to be correct.
- **[task:runtime-bootstrap]** (*pending*; waits-on *[task:storage-classes]*, *[decision:app-owns-bootstrap]*) Application creates its own directories, detects first run from state, applies import-ordering environment defaults.
- **[task:config-layering]** (*pending*; waits-on *[task:storage-classes]*, *[decision:app-owns-bootstrap]*) Package-data defaults, site-level config, user config, environment, in that precedence; ends versioned config download.
- **[task:code-mutation-gate]** (*pending*; waits-on *[task:release-identity]*, *[decision:mutation-gate]*) One capability gate over every operation that mutates the code environment, off when code is read-only.
- **[task:console-entry]** (*pending*; waits-on *[task:runtime-bootstrap]*, *[decision:one-command]*) `fiab` console script with start, service and warm-up subcommands; module entry points still valid. Notes: keystone, most of the console surface hangs off it.
- **[task:warmup-split]** (*pending*; waits-on *[task:storage-classes]*, *[task:console-entry]*, *[decision:warm-up-split]*) Code-independent dependency-cache warm-up from lockfile inputs, plugin installation and state initialisation separately selectable, including cache warm-up before app code is present and plugin installation without touching state.
- **[task:dev-workflow]** (*pending*; part-of *[goal:one-runtime]*; waits-on *[task:runtime-bootstrap]*, *[task:console-entry]*) Development run uses the same bootstrap and Python entry point as every other mode; fabricated markers and copied configs deleted.
- **[task:docker-v3]** (*pending*; waits-on *[task:storage-classes]*, *[task:console-entry]*, *[task:code-mutation-gate]*, *[task:warmup-split]*, *[decision:per-release-image]*) Single three-layer image definition (static base, code-independent dependency-cache layer, top code layer) for Spark, EWC, DestinE and Linux plus GPU, rebuilt per release and commit-tagged for operational runs, runnable as any uid, invoked via Python entry point and buildable from local wheels. Notes: primary tested deployment; serves *[goal:one-image]*.
- **[task:legacy-layout]** (*pending*; waits-on *[task:storage-classes]*) Optional detection of the pre-split root layout during the transition; self-contained and deletable without affecting anything else. Notes: nothing depends on it, so it can be dropped.
- **[task:retire-v2-ewc]** (*pending*; waits-on *[task:docker-v3]*, *[task:cd-major]*) Removes `deployment/v2` and `deployment/ewc`, their documentation and workflow wiring, and `python/backend/install.sh`.

### Track B: CI, release and version management

Track B splits into two waves so immediate CD repair was not coupled to the wheelhouse or the standalone installer redesign. The first three change-sets (*[task:cicd-scripts]*, *[task:cd-repair]*, *[task:cd-major]*) landed together in PR #991 (`1e71e405`), consolidating CD onto `scripts/cicd/release.sh`, dropping `setuptools-scm` for committed `_version.py` files, pinning `fiab-core` in `install/pylock.toml`, and adding atomic `cd-major` releases while preserving `scripts/fiab.sh`. The remaining change-sets cover branch wheelhouses, pre-tag image gating, deferred core-constraint export, interim catalogue hosting and the standalone installer tail.

- **[task:cicd-scripts]** (*done* @1e71e405) Completes the standalone-package transition in `scripts/cicd/`: removes `UV_NO_PROJECT` and unnecessary uv project workarounds, reducing release scripting to minimal, testable tooling. Notes: landed in PR #991 as `scripts/cicd/release.sh` with `prepareBuildVenv.sh`, `prepareValVenv.sh` and `tearDownVenv.sh` removed.
- **[task:cd-repair]** (*done* @1e71e405; waits-on *[task:cicd-scripts]*) Repairs existing `cd-core`, `cd-plugins` and `cd-backend` workflows on the cleaned-up scripts (fixing post-workspace validation and test failures) while preserving current release behaviour and `scripts/fiab.sh`. Notes: landed in PR #991 alongside committed `_version.py` files; workflow tokens, permissions and fork guards hardened in PR #993 (`b3f00f02`).
- **[task:cd-major]** (*done* @1e71e405; part-of *[goal:atomic-releases]*; waits-on *[task:cd-repair]*) Adds the missing `cd-major` workflow publishing all components from one atomic commit without a broken-repository window, keeping current release artifacts and `scripts/fiab.sh` untouched. Notes: landed in PR #991, tested against a shared wheelhouse before upload; workflow permissions and fork guard hardened in PR #993 (`b3f00f02`).
- **[task:wheelhouse]** (*pending*; part-of *[goal:any-branch-install]*; waits-on *[task:cicd-scripts]*) Candidate wheels and `pylock.toml` built from any branch, one mechanism for pre-release tests, development installs and remote submits.
- **[task:pretag-gate]** (*pending*; part-of *[goal:atomic-releases]*; waits-on *[task:wheelhouse]*, *[task:docker-v3]*, *[task:cd-major]*) Wires a candidate-wheelhouse image build and smoke test ahead of tagging and publication, so releases are rehearsed before anything immutable is pushed.
- **[task:core-locking]** (*deferred*; waits-on *[task:wheelhouse]*, *[decision:core-pinning]*) Hard-pinning `fiab-core` in the release lock plus whatever constraint export isolated plugins need. Notes: PR #991 (`1e71e405`) already pins `fiab-core` in `install/pylock.toml`; remaining constraint export is deferred until plugins move to isolated per-plugin environments.
- **[task:catalog-hosting]** (*pending*; waits-on *[decision:release-hosting]*, *[decision:forge-free-serving]*) Disposable interim packaging and resolution for `install/artifacts.json` and `install/plugins.json`, replacing the default-branch plugin store address while keeping both easy to remove once a central server replaces them. Notes: doing it after *[task:config-layering]* and *[task:cicd-scripts]* is preferred, not required.
- **[task:tag-scheme]** (*pending*; waits-on *[task:cd-major]*) Whether component tag prefixes survive once `cd-major` is atomic.
- **[task:installer]** (*pending*; waits-on *[task:console-entry]*, *[task:storage-classes]*, *[decision:bootstrap-lifetime]*, *[decision:lock-in-wheel]*, *[decision:versioned-code-dir]*) The bootstrap of *[decision:versioned-code-dir]*: obtains `uv` and an interpreter at a known absolute path when absent, installs the release and its `pylock.toml` into the versioned code layout without touching application state, flips `current`, checks `PATH` and prints setup instructions rather than mutating it. Notes: provisional, lower priority while Docker is primary and `scripts/fiab.sh` stays temporarily.
- **[task:fiab-upgrade]** (*pending*; waits-on *[task:installer]*) Version resolution and reinstallation driven from the command line or the gated backend upgrade endpoint against the published addresses. Notes: provisional, see below.
- **[task:launcher-retire]** (*pending*; waits-on *[task:installer]*, *[task:cd-major]*) `scripts/fiab.sh` stops being the runtime entry point, by becoming a thin stable shell bootstrapper, a migration stub, or by removal with manual instructions. Notes: provisional, see below.

*[task:installer]*, *[task:fiab-upgrade]* and *[task:launcher-retire]* are placeholders rather than a decomposition, and *[decision:bootstrap-lifetime]* and *[decision:lock-in-wheel]* are why. If a thin stable shell bootstrapper delegates to a per-release dependency-free installer wheel (or the backend upgrade endpoint), *[task:installer]* and *[task:launcher-retire]* may collapse into one redesign change-set and *[task:fiab-upgrade]* may stay in the backend rather than a separate CLI step. They are listed at their current best guess so the dependency shape stays visible; in the graph below they are drawn as the chain's tail, which is where they sit in dependency order rather than in this list's. None of the three should get a plan before *[decision:bootstrap-lifetime]* and *[decision:lock-in-wheel]* are answered.

### Deferred, named here so they stay separate

*[goal:state-lifecycle]*, *[goal:multi-user]* and *[goal:xdg-defaults]* are recorded as `deferred` goals in the [decision ledger](#decision-ledger) rather than scheduled as change-sets here. All three build on *[task:storage-classes]* and on the fact that switching code is stateless, and all three are what *[goal:options-open]* is protecting; none may require changing anything in this document.

## Dependency graph

Solid edges are requirements. Dashed edges are ordering preferences.

```mermaid
graph LR
  subgraph A["Track A: runtime and deployment"]
    storage["storage-classes"]
    rid["release-identity"]
    boot["runtime-bootstrap"]
    cfg["config-layering"]
    gate["code-mutation-gate"]
    console["console-entry"]
    warmup["warmup-split"]
    dev["dev-workflow"]
    docker["docker-v3"]
    legacy["legacy-layout (optional)"]
    retire["retire-v2-ewc"]
  end

  subgraph B["Track B: CI, release and version management"]
    cicd["cicd-scripts"]
    cdrep["cd-repair"]
    cdmaj["cd-major"]
    wh["wheelhouse"]
    pre["pretag-gate"]
    lock["core-locking (deferred)"]
    cat["catalog-hosting"]
    tags["tag-scheme"]
    inst["installer"]
    upg["fiab-upgrade"]
    stub["launcher-retire"]
  end

  storage --> boot
  storage --> cfg
  storage --> warmup
  storage --> docker
  storage --> legacy
  storage --> inst
  boot --> console
  boot --> dev
  rid --> gate
  gate --> docker
  console --> warmup
  console --> dev
  console --> docker
  console --> inst
  warmup --> docker

  cicd --> cdrep
  cdrep --> cdmaj
  cicd --> wh
  wh --> lock
  wh --> pre
  docker --> pre
  cdmaj --> pre
  cicd -.-> cat
  cfg -.-> cat
  cdmaj --> tags
  cdmaj --> retire
  docker --> retire
  inst --> upg
  inst --> stub
  cdmaj --> stub
```

The graph says four useful things.

Track A is self-contained up to *[task:docker-v3]*, and immediate CD repair (*[task:cicd-scripts]* -> *[task:cd-repair]* -> *[task:cd-major]*) has already landed inside Track B: neither waited on *[task:wheelhouse]*, *[task:core-locking]* or the standalone installer tail. The two tracks join only at *[task:pretag-gate]*, *[task:retire-v2-ewc]* and *[task:installer]*.

*[task:storage-classes]* and *[task:console-entry]* are the keystone nodes: most of Track A plus *[task:installer]* across the tracks hang off them. Small, early and unglamorous; both are worth landing before anything interesting.

With immediate CD repair landed, *[task:wheelhouse]* and *[task:tag-scheme]* are unblocked on Track B. *[task:core-locking]* sits off the critical path as `deferred` until isolated per-plugin environments arrive, and *[task:legacy-layout]* has no dependents and can be dropped without changing anything.

The standalone distribution tail is provisional and lower priority while Docker is primary. *[task:installer]*, *[task:fiab-upgrade]* and *[task:launcher-retire]* are drawn as three nodes because that is the shape under a per-version bootstrap; *[decision:bootstrap-lifetime]* and *[decision:lock-in-wheel]* may reduce them to two. Everything upstream of them, in both tracks, is unaffected either way.

## Unsettled choices

These are the three `pending` entries of the [decision ledger](#decision-ledger), collected here so that no section below has to be reread once they are answered, and introduced in [What is not yet settled](#what-is-not-yet-settled). All three sit in the standalone packaging and catalogue-hosting tail of Track B; Track A and immediate CD repair do not wait on any of them.

1. *[decision:lock-in-wheel]*: main backend wheel or a separate dependency-free installer wheel for `pylock.toml` and the release-install inputs. Default `config.toml` already stays inside the backend wheel under *[decision:app-owns-bootstrap]*, so *[task:config-layering]* does not wait on this. Putting `pylock.toml` inside the main backend wheel keeps one distribution per release, but forces selecting and downloading a platform-specific application wheel merely to extract a text lockfile -- awkward with binary wheels, private indices, warm caches and Docker's code-independent middle layer. A separate pure-Python, dependency-free installer wheel carrying `pylock.toml`, interim catalogues and installer logic (without creating application state) avoids platform-wheel downloads for metadata, lets a tiny stable shell bootstrapper stay cross-release without self-modification, and makes interim catalogues easy to drop later, at the cost of publishing a second wheel per release.

2. *[decision:bootstrap-lifetime]*: a thin stable shell bootstrapper delegating to per-release Python installer code (via a separate installer wheel or the gated backend upgrade endpoint), or a fresh bootstrap copy stamped per release. Something must obtain `uv` and an interpreter before any Python can run, and that residue of `scripts/fiab.sh` survives either answer; everything else belongs to the application under *[decision:app-owns-bootstrap]*. Per-version copies carry no compatibility obligation but duplicate install logic across releases. One stable shell bootstrapper keeps the user workflow to a single entry point and receives fixes centrally, while delegating release-specific steps to the target release's Python code avoids a literal self-modifying shell script (*[goal:stable-entry-points]*). Containers are unaffected either way and `scripts/fiab.sh` retains its launch capability temporarily while Docker is primary, so this gates only *[task:installer]*, *[task:fiab-upgrade]* and *[task:launcher-retire]*.

3. *[decision:release-hosting]*: where published release files and the thin bootstrap are served from, and what interim home the temporary catalogues use. Default `config.toml` is settled as backend package data under *[decision:app-owns-bootstrap]*, and `install/artifacts.json` and `install/plugins.json` are temporary stand-ins for a future central server ([serverside-model_registry.md](serverside-model_registry.md)) rather than permanent partner-facing addresses. Packaging both catalogues as removable data inside whichever wheel *[decision:lock-in-wheel]* chooses keeps *[task:catalog-hosting]* minimal and leaves only the thin shell bootstrapper's static URL to host on a package-index companion page, project-owned object storage or a partner mirror.

## Settled during planning

Recorded so they are not lost, and deliberately not design choices.

- The name of the published bootstrap. The existing `python/backend/install.sh` is EWC-only and goes with *[task:retire-v2-ewc]*, so the collision disappears whatever this is called.
- Installer `PATH` and `uv` handling: do not modify the user's `PATH` automatically -- check whether `fiab` is already on `PATH` and print setup instructions if not. Install and invoke `uv` through a known absolute path rather than relying on an arbitrary executable on `PATH`, and strengthen the `uv` version check. Belongs to *[task:installer]*.
- Lukewarm cache warm-up mechanism: how to populate the `uv` dependency cache from lockfile inputs without including application code in that Docker layer, and moving from a pre-created venv to a direct cache-populating command once available so future per-plugin environments reuse the cache. Belongs to *[task:warmup-split]* and *[task:docker-v3]*.
- Where site-level configuration lives, the exact configuration keys and environment variables per storage class, and whether the current single data path survives as a fallback. Belongs to *[task:config-layering]* and *[task:storage-classes]*; the keys are public surface once released, so they want a second pair of eyes at review even though they are not architecture. Startup also reports the location each class resolved to, since the default branch above leaves the mode invisible in configuration.
- Image matrix: one multi-architecture image, or a parameterised definition publishing a CPU base and a CUDA variant. Belongs to *[task:docker-v3]*, and the plan should start from the known constraint rather than from optimism: prior Spark runs needed an explicit CUDA toolchain for `ptxas` and an extra package index, which a minimal Debian base provides neither.
- The `fiab` subcommand set and flags, confirmed against the entry points they replace. Belongs to *[task:console-entry]*.
- Whether host development runs from built wheels or keeps editable installs. This is a measurement rather than a preference: source edits already require a process restart, so building a wheel adds delay but not a new failure mode. *[task:dev-workflow]* should benchmark the build and decide on the number, with *[task:wheelhouse]* making the build cheap and cached.
