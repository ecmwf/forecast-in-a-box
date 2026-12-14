# Application runtime, deployment, and release pipeline: design

## Status

Proposal (step 1 of the [changeSpecs workflow](README.md)), open for feedback.

Merges and supersedes two earlier designs, which grew into each other and duplicated their context:

- `deployment-runtimeAndDockerV3-design.md` -- became **Track A: runtime and deployment**.
- `ci-repoLayoutAndRelease-design.md` -- became **Track B: CI, release and version management**.

The document is organised as two tracks plus a deferred area. Track B is deliberately separated so that work on the runtime and containers does not wait on the release pipeline, and so the two can be reviewed by different people. They touch each other only at a single seam: what gets published, at which address, and where code lives on disk. That seam is specified in [Governing decisions](#governing-decisions) and is the only thing both tracks must agree on.

### What is not yet settled

Nine goals and fourteen further entries live in the [decision ledger](#decision-ledger). Five of those entries are still `open`, and answering any of them differently would change this design; four of the five change sections below rather than only its end. Each is recorded once, with its options, in the ledger, and argued at the point it bites as well as in [Unsettled choices](#unsettled-choices) at the end; nothing else here depends on who answers them.

Three of the five cannot be settled inside this repository. `[decision:code-in-image]` needs the people who operate Spark, EWC and DestinE, and it gates the answer to `[decision:per-release-image]`. Four entries are recorded as `proposed` rather than `agreed` for the same reason: `[decision:class-separation]`, `[decision:per-release-image]`, `[decision:versioned-code-dir]` and `[decision:lock-in-wheel]` are all choices this design argues for and intends to hold, but each changes something observable from outside this repository, so naming them is not agreeing them. `[decision:release-hosting]` depends on infrastructure this repository does not control. `[decision:bootstrap-lifetime]` is the team's, with the consequence that one address may have to outlive every release. `[decision:workstation-defaults]` is also the team's, but hubs and shared servers inherit it. `[decision:core-pinning]` is ours alone, and no Track B change-set can be planned until it is taken.

Related specs, unchanged by this one: [backend-db_migrations.md](backend-db_migrations.md), [plugins-candidate_venvs.md](plugins-candidate_venvs.md), [ci-fiab_core.md](ci-fiab_core.md) (whose *Migration Scenario* stays valid; its *Release Scenario* is superseded here).

Work is expressed as **change-sets**: independently shippable units that each later get one implementation plan and one PR. Change-sets have mnemonic names, not numbers, and each is entered in the ledger as a `task`, which is what its plan cites instead of copying. Ordering comes only from recorded dependencies, shown in the [graph](#dependency-graph). No change-set is scheduled.

## Context

### Where the repository stands

The repository layout restructure is landed. Each Python package is a standalone project with its own `pyproject.toml`, `uv.lock` and venv, under `python/backend`, `python/fiab-core`, `python/fiab-plugin-ecmwf`, `python/fiab-plugin-demo`, `python/fiab-plugin-test` and `python/fiab-mcp-server`, with in-tree `fiab-core` consumed through `[tool.uv.sources]`. The workspace metapackage is gone. See [ci-repoLayoutAndRelease-phase1-result.md](ci-repoLayoutAndRelease-phase1-result.md) and [workspaceRemoval-review.md](workspaceRemoval-review.md).

What has not changed is everything above that layout: how the application is started, where it keeps things, and how it is released.

Deployments live outside this repository too. The production EWC stack ([forecast-in-a-box-deployment](https://github.com/ecmwf/forecast-in-a-box-deployment)) runs the v2 image with its whole `FIAB_ROOT` on a volume named after the release, `fiab-install-${FIAB_TAG}`, so changing the tag starts from an empty root that the entrypoint rebuilds, with databases and forecast output bind-mounted elsewhere to survive it. Its notes give the reason a code environment cannot be shared across releases: a venv built against one `fiab-core` fails `uv pip check` against another release's plugins.

### Four bootstraps

The runtime is started four ways, each reimplementing part of the bootstrap:

- **`scripts/fiab.sh`** creates `~/.fiab`, downloads `pylock.toml` and `config.toml` from a release tag, creates a venv *inside* `~/.fiab`, writes first-run and release markers, exports the `earthkit-data` cache defaults, and runs the backend by module path.
- **`just dev`** syncs a venv, points `FIAB_ROOT` at a local directory, fabricates a `pylock.toml.timestamp` and a release version, duplicates the first-run marker logic, copies an example config, and exports the same cache defaults.
- **`deployment/v2`** fetches `fiab.sh` from the default branch at image build time, runs the warmup through it, and uses it as the container entrypoint.
- **`deployment/ewc`** builds its own venv and reimplements the bootstrap again in a container entrypoint script.

Directory creation, config seeding, first-run detection, release identity and cache defaults therefore exist in four places, and the backend has implicit couplings to what `fiab.sh` exports, including the release-marker path, `pylock.toml.timestamp`, and a hard-coded release-asset URL shape inside the default artifact-store configuration.

### Release pipeline

- CI and development treat the repository as one monorepo; the CD workflows (`cd-core`, `cd-plugins`, `cd-backend`, `cd-docker`) still pretend packages are isolated by setting `UV_NO_PROJECT=1`, which remains load-bearing in `scripts/cicd/`. CI and CD therefore exercise different dependency graphs.
- `fiab-core` is excluded from the published `pylock.toml`, so two installs of the same release can resolve different `fiab-core` versions.
- Between `cd-core` completing and `cd-backend` completing, the repository is broken by design.
- Release-only steps -- image build, warmup -- run for the first time after the tag is pushed and the artifacts are on PyPI, so failures are discovered once they are already immutable.
- There is no supported way to install or test an unreleased branch through the paths users take.
- `scripts/fiab.sh` depends on GitHub release pages and the releases API, which makes both pre-release testing and hosting anywhere else awkward.

### Release support policy

The public policy is to actively support the latest release; older branches are supported only by explicit agreement with named stakeholders. Locking and reproducibility exist to make environments recreatable and upgrades testable, not to carry independent security patches across every historical release.

## What this document deliberately does not specify

Mechanism belongs to the plan of each change-set that introduces it. Explicitly left out here: file-by-file inventories of legacy environment variables and marker files, `pylock.toml` export flags, Dockerfile stage contents, directory migration or detection code, release commit sequencing, and timings or freeze windows. Each of those is a bullet in some plan, not a decision in this design.

Three things are named here even though they look mechanical, because they cannot be undone cheaply once shipped: the names and directory shape of the storage classes, the meaning of `FIAB_ROOT` as their common parent, and the address scheme under which release artifacts are published.

Directions this change deliberately excludes, kept as prose because nothing cites them: choosing a version and state lifecycle policy, which is in-place upgrade versus per-version state, migration versus export/import, workstation version managers and rollback rules, deferred to its own spec; designing non-filesystem storage backends or a Kubernetes operator; task-level environment merging, plugin dependency constraint audits and checkpoint compatibility matrices; and prefix-safe serving under a subpath with Cascade gateway scoping, which multi-user deployments need but which is a separate follow-up.

## Decision ledger

Everything this document commits to, named rather than numbered, in one list: the goals it is judged by, the decisions it takes and the limit it imposes. Naming is not agreement. A `proposed` entry is a choice the design intends to hold and argues below, but something outside this repository has to accept it first, and its `Notes:` trailer says whose agreement is missing; an `open` entry has no answer yet, and its options are in the same trailer, where amending them survives the day it is answered. The slot holds what an entry rests on, not what it says: `under` the item it belongs to, `after` what must close before it can start, `assumes` what holds only while another item does. [Non-goals](#what-this-document-deliberately-does-not-specify) are deliberately not named: nothing cites them.

- `[goal:self-running]` (**agreed**) The installed application starts, warms up and configures itself with no external launcher script. Notes: a condition on the world, not a mechanism: realised by `[task:runtime-bootstrap]`, `[task:release-identity]`, `[task:warmup-split]`.
- `[goal:one-runtime]` (**agreed**) Containers, development, standalone installs and the legacy launcher share one runtime behaviour. Notes: realised by `[task:runtime-bootstrap]`, `[task:dev-workflow]`.
- `[goal:state-isolation]` (**agreed**) Installed code is separable from persistent state and data, so an operator can move, mount or discard one without touching the other. Notes: how far that reaches is `[decision:class-separation]` and `[decision:class-per-key]`, not this goal.
- `[goal:one-image]` (**agreed**) One container deployment covers Spark, EWC, DestinE and ordinary Linux hosts with NVIDIA GPUs. Notes: realised by `[task:docker-v3]`; replaces `deployment/v2` and `deployment/ewc`, see `[decision:per-release-image]`.
- `[goal:atomic-releases]` (**agreed**) A release is assembled and rehearsed before anything immutable is published. Notes: realised by `[task:cd-workflows]`, `[task:pretag-gate]`.
- `[goal:install-determinism]` (**agreed**) Installations are deterministic, with an explicit `fiab-core` locking and plugin compatibility contract. Notes: `[decision:core-pinning]` decides what determinism means here.
- `[goal:any-branch-install]` (**agreed**) Any branch can be installed and exercised end to end through the same artifacts users get. Notes: realised by `[task:wheelhouse]`.
- `[goal:stable-entry-points]` (**agreed**) Standalone install and upgrade never depend on an artifact that must update itself to keep working. Notes: the reason `[decision:versioned-code-dir]` is not optional.
- `[goal:options-open]` (**agreed**) Multi-user servers, hubs, side-by-side versions, database migration, plugin generations, XDG-shaped defaults and Kubernetes all stay reachable. Notes: kept open by `state-lifecycle` and `multi-user` remaining addable.
- `[decision:class-separation]` (**proposed**) Each storage class has its own directory, and code never sits inside another class's. Notes: needs every deployment owner, since partners' documentation, backup jobs and bind mounts name the old paths.
- `[decision:class-per-key]` (**agreed**) Seven classes, each a configuration key with an environment override. Notes: consumed by `[task:storage-classes]`.
- `[decision:app-owns-bootstrap]` (**agreed**) The application creates, configures, identifies and warms itself. Notes: consumed by `[task:runtime-bootstrap]`, `[task:config-layering]`, `[task:release-identity]`.
- `[decision:one-command]` (**agreed**) `fiab` is the only user-facing command in every mode. Notes: its subcommands and who owns upgrade are not decided yet, see `[decision:bootstrap-lifetime]`.
- `[decision:warm-up-split]` (**agreed**) Plugin installation and state initialisation are different operations. Notes: consumed by `[task:warmup-split]`.
- `[decision:mutation-gate]` (**agreed**) Every operation that mutates code is capability-gated. Notes: consumed by `[task:code-mutation-gate]`.
- `[decision:per-release-image]` (**proposed**; assumes `[decision:code-in-image]`) One image definition, rebuilt per release, runnable as an arbitrary uid. Notes: needs the Spark, EWC and DestinE operators.
- `[decision:versioned-code-dir]` (**proposed**) `v<version>/venv` plus a `current` link is the only code layout a standalone install writes. Notes: needs every deployment owner; consumed by `[task:installer]`, `[task:fiab-upgrade]`.
- `[decision:lock-in-wheel]` (**proposed**; assumes `[decision:release-hosting]`) `pylock.toml` and the default `config.toml` ship as package data inside the wheel. Notes: needs the owners of whatever hosts the index; consumed by `[task:installer]`, `[task:config-layering]`.
- `[limit:forge-free-serving]` (**agreed**) A released application resolves everything it installs without reaching a forge. Notes: answered by `[decision:release-hosting]`, implemented by `[task:catalog-hosting]` and `[task:cd-workflows]`.
- `[decision:code-in-image]` (**open**) Where container code and the plugin environment live. Notes: baked into the image, or installed onto a mounted volume at first run; for the people who operate Spark, EWC and DestinE.
- `[decision:workstation-defaults]` (**open**) What an unconfigured workstation derives each class from. Notes: XDG bases, or one self-contained root; for the team, and hubs and shared servers inherit it.
- `[decision:bootstrap-lifetime]` (**open**) How long the published bootstrap is promised to work. Notes: one long-lived script, or a fresh copy stamped per release; for the team plus whoever agrees to keep its address alive, see `[decision:release-hosting]`.
- `[decision:release-hosting]` (**open**) Where published files are served from and which address the bootstrap carries. Notes: a package index alone, project-owned object storage, or a partner-hosted mirror; for the team plus the owners of the hosting.
- `[decision:core-pinning]` (**open**) How tightly a backend release binds `fiab-core`. Notes: exact pin in the lock, or a major-version range outside it; ours to take, and every Track B plan waits on it.

## Governing decisions

The sections below argue each entry of the [ledger](#decision-ledger); they do not restate it. The four `proposed` entries are the ones that change something observable from outside this repository and still need agreement: `[decision:class-separation]` relocates paths that partners' documentation, backup jobs and bind mounts already name; `[decision:versioned-code-dir]` reshapes the directory a running instance lives in; `[decision:per-release-image]` declares breaking changes against `deployment/v2` and `deployment/ewc` acceptable; and `[decision:lock-in-wheel]` only holds if `[decision:release-hosting]` lands on an index. Everything argued below that is not one of those is internal: it changes how we build and start things, not what anyone else has to refer to.

### Every class gets its own directory, and code's placement follows the mode

`[decision:class-separation]`. The defect in the current layout is that `~/.fiab` holds unrelated things at the same level: `venv`, `user.db`, `job.db`, `config.toml`, `pylock.toml`, `release`, `firstrun`, `pid`, `uvdir`, `data_dir`. A persistent volume mounted at the root or at any one of those hides or replaces the others, so separating anything means one bind mount per file.

The invariant is therefore about separation, not about the root:

- Each storage class lives in its own directory, and nothing from any class sits at the top level of `FIAB_ROOT` alongside another class.
- `FIAB_ROOT` is the common parent that unconfigured classes derive from, not a class of its own. A deployment that wants one mountable directory sets it and gets everything under one subtree; a deployment that wants to place classes on different filesystems overrides them individually.
- The code environment is never inside another class's directory, because mounting that class would hide it. Where it does live depends on the mode: `/opt/fiab` in a container, whose persistent volume is mounted at `FIAB_ROOT`; `python/backend/.venv` in development; an overridable location on a standalone install. That location may be a subdirectory of `FIAB_ROOT`, and it is better if it is not: with code outside it, `rm -rf $FIAB_ROOT` is a safe reset, and with code inside it is an uninstall. `fiab.sh` currently deletes the root to reinstall, which is a behaviour worth changing on its own account, but the two lifecycles should not share a directory either way.

Two properties of a code environment are true in every mode and cannot be assumed from its location: it must sit on a local, executable filesystem, since a venv is symlinks and entry-point scripts and neither survives a `noexec` mount or a network filesystem; and it is not shared between application versions, since a venv built against one `fiab-core` fails `uv pip check` against another release's plugins. Startup reports where the code environment resolved to, which is where an operator finds out if they have pointed it at a home directory served over NFS.

### Storage classes

Everything the application persists, under `[decision:class-per-key]`, belongs to one of these classes, and each class has its own configurable location and its own mountable directory:

| Class | Contents | Properties |
|---|---|---|
| Code | application venv, future plugin environment generations | rebuildable, replaced rather than migrated, needs a local executable filesystem, per `[decision:class-separation]` not inside any other class |
| Config | `config.toml` for this instance, seeded from package-data defaults | small, declarative, written by the settings UI, may be read-only when an operator owns it |
| State | user-account and job databases, records of installed plugins | small, mutable, schema-bearing, needs reliable persistence |
| Artifacts | model weights and checkpoints | large, immutable, shareable read-only across users and versions |
| Jobs | job inputs and outputs | large, grows with use |
| Caches | package and `earthkit-data` caches, task environments, plugin environments | rebuildable, must be on a local executable filesystem |
| Scratch | task logs, per-run temporaries, the pid file | short-lived, local |

Plugins appear nowhere in the class table above, which is the awkward part. The set of plugins meant to be installed is Config, the record of which ones are installed is State, and the environments they run in are Code or Caches. The three are deliberately not the same class, because they diverge as soon as code becomes read-only, which is what makes them separately operable under `[decision:warm-up-split]`.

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

The `code` directory is where the default puts it on a standalone install; in a container it is `/opt/fiab` instead, per `[decision:class-separation]`. Every other entry is a path that exists today, moved; nothing here is a new kind of thing. `artifacts` and `jobs` keep their current internal structure, which this design does not change. Which files go where, and what happens to an existing root that still has the old flat shape, is the plan of `[task:storage-classes]`.

Requirements:

- Bulk classes keep URL syntax (`file://`, `ssh://`) so object stores can be added later without restructuring configuration. Code, caches and scratch stay filesystem paths.
- Artifacts and job data are configured separately, so a multi-user deployment can mount one shared read-only artifact store for all users and versions.
- An unconfigured run works from defaults for every class, with no configuration required.
- Class names are stable invariants of the design; base directories are not. Keeping each class a self-contained subtree means that switching bases later, XDG or otherwise, is a change to where a class starts rather than a reshuffle of its contents. Whether unconfigured defaults should use XDG bases is `[decision:workstation-defaults]`, and it is all-in or nothing for the reasons given there. A deployment that wants one mountable directory sets `FIAB_ROOT`, which pins every mountable class under it whatever the defaults are.

### Runtime bootstrap belongs to the application

`[decision:app-owns-bootstrap]` is how `[goal:self-running]` is met. Directory creation, configuration layering, first-run detection, release identity and environment defaults move into the application, and the four external copies are deleted or reduced to invoking it.

Configuration precedence, lowest first: version defaults shipped as package data, optional site-level configuration, the instance's own configuration file in the Config class, environment variables. Releasing defaults inside the wheel replaces the practice of downloading a versioned config file from a release tag and never refreshing it.

Which class each location comes from is settled by `[decision:class-per-key]`: every class location is a configuration value with an environment override. Two things are deliberately not configuration, because they are what you must know in order to read configuration at all: `FIAB_ROOT`, and the path of the site-level configuration file. Reading those from a file would mean already knowing where that file is, and more usefully, choosing which instance a process belongs to stays one variable that a container image, a service unit or a spawner profile can set without editing anything.

Where a class location comes from a default rather than from a value, the default depends on the mode: a set `FIAB_ROOT` makes every class a subdirectory of it, an unset root gives each class its own standard base. The branch is about defaults only; configured and exported locations win in both modes.

Release identity comes from the installed distribution's metadata rather than from a marker file or `pylock.toml.timestamp`. First-run detection comes from the state directory rather than an exported variable. Environment defaults that third-party libraries read at import time must be applied before the import graph that consumes them is entered; the design requires that ordering guarantee, and the plan for the change-set that introduces it specifies how it is enforced against tooling that reorders imports.

A directory whose location came from a default is created. A directory whose location an operator configured is validated, and the application refuses to start if it is missing or unwritable, so that a typo or an unmounted volume stays a clean startup failure instead of a silently empty tree. The rule keys off where the path came from, not off the path itself.

### One user-facing command

`[decision:one-command]` fixes the name, and with it `[goal:one-runtime]`: one command in every mode. `fiab` is exposed as a console script of the backend distribution, with subcommands covering start, service start and warm-up. Which component owns upgrade follows from `[decision:bootstrap-lifetime]`. The existing module entry points stay valid so the legacy launcher keeps working. No other component currently installs a command of this name, and the Rust CLI crate is treated as reserving the name for the same contract rather than as a competing one.

### Installing plugins and initialising state are different operations

`[decision:warm-up-split]`. Warm-up today installs default plugins and writes instance state in one pass. They belong to different storage classes, and conflating them breaks containers: state written into `FIAB_ROOT` at image build time is hidden by the volume mounted at runtime, while an immutable image started against an empty mounted root must not try to mutate its own environment.

So: state initialisation runs on startup whenever the state directory is empty, and plugin installation is separately controllable -- at image build time, at runtime, or neither.

### Read-only code implies a gated mutation surface

`[decision:mutation-gate]`. Once code can be immutable, every operation that mutates it must be capability-gated, not only the in-place release endpoint. That includes plugin install, update, removal and the settings reload that reinstalls. The endpoint surface stays in place for the in-app upgrade UI, disabled or gated, so it can later delegate to the bootstrap from Track B for standalone deployments while remaining off in container and operator-managed deployments. Reported release status becomes read-only.

### Containers: one image definition, one image per release

`[decision:per-release-image]` serves `[goal:one-image]`. A single image definition replaces `deployment/v2` and `deployment/ewc`, with storage classes mounted per `[decision:class-separation]` and `[decision:class-per-key]`. Breaking changes against those two are accepted here in order to establish a stable v3; accepting them is not ours to do alone, and needs the agreement of the people who run the v2 and EWC deployments before `[task:docker-v3]` is planned.

The image is rebuilt per release whatever `[decision:code-in-image]` resolves to, because the interpreter and the resolved third-party wheels inside it are release-specific and only a per-release build can exercise them. Layer caching makes that cheap: system dependencies, interpreter and resolved wheels are stable layers, and a release changes one small one.

What is open is where the application code lives: baked into the image, which is what the rest of this section assumes, or installed onto a mounted volume on first run. If it is baked, the image is built through the same bootstrap a workstation runs, under `[decision:versioned-code-dir]`, and the bootstrap stays the only artifact containing install logic, so contributor, CI and partner images come from one code path; it must be buildable from locally built wheels as well as from a published release, so the image a contributor tests is the image a user gets. If it is on a volume, the deployment chooses the version, runtime plugin installs survive the recreation of a container, and the image carries no code at all.

Baked code buys an image digest that identifies what runs, rollback by selecting the previous tag, and a start that needs no index. Code on a volume buys persistent plugin installs and version switching as deployment configuration, at the cost of the digest, of a network dependency on first run, and of a pre-release image gate that has nothing left to build. The versioned layout of `[decision:versioned-code-dir]` is what keeps the mounted answer a difference in where a subtree is mounted rather than a second design: the console script, the storage classes and the bootstrap are the same either way, and only `[decision:class-separation]`'s condition that code not sit inside a mounted class binds. What actually decides it is plugin persistence.

Container identity is met by making the image able to run as an arbitrary uid rather than by choosing one: nothing in the code environment is written at runtime, that environment is readable and executable by any uid, and every writable location comes from `FIAB_ROOT` or explicit configuration. That avoids settling a uid now, and lifts the constraint that currently ties the EWC deployment to uid and gid 999 and forces host directories to be created to match.

### The bootstrap owns nothing beyond the pre-interpreter step

`[decision:versioned-code-dir]`. Standalone installation is a plain static download, which is what `[limit:forge-free-serving]` requires: no forge APIs, so it can be hosted on a release page, a project-owned redirect, object storage or a local wheelhouse interchangeably. Whichever artifact performs it, that artifact owns the pre-interpreter bootstrap and nothing else -- obtain a package manager and interpreter when absent, resolve a version, install into a versioned environment under the code location, `FIAB_CODE_DIR`, atomically flip a `current` link, optionally link a command into a bin directory, then hand over. It carries no runtime semantics: config seeding, first-run detection, version identity and environment defaults belong to the application under `[decision:app-owns-bootstrap]`, which is what makes the residue small enough to state in one sentence.

The lock travels inside the wheel, per `[decision:lock-in-wheel]`. `pylock.toml` ships as package data, so an index, a mirror or a local wheelhouse is the single source of truth for what a release consists of, and the only address a fresh install needs is the one for the package itself. The alternative is keeping it a release artifact beside the bootstrap, which preserves today's download of `install/pylock.toml` from a tag path and with it the last version-specific address outside a package index. Default `config.toml` follows the same reasoning under `[decision:app-owns-bootstrap]`.

Fixed regardless of how `[decision:bootstrap-lifetime]` is answered: the code layout under `FIAB_CODE_DIR` is `v<version>/venv` plus a `current` link; installation writes only into that tree and into the bin directory it links a command from, which is the only location it consults that the application also reads through configuration; the user-facing command is `fiab`; and the permanent cross-version surface is those three items plus the published addresses.

Versioned directories are not optional. Replacing one venv in place is not atomic and cannot be rolled back, which is what `[goal:stable-entry-points]` forbids, so an upgrade has to install beside the running version and move a link. The cost is that superseded versions accumulate, and nobody has yet said who deletes them, how many a host keeps, or what happens to state written by a newer version started under an older one. That policy is deferred with `state-lifecycle`. It does not block the mechanism: an upgrade that only ever adds a version is correct, just untidy, so the deletion rules can be decided when `[task:fiab-upgrade]` is planned rather than now.

`[decision:bootstrap-lifetime]` decides how long the bootstrap is promised to work, and it changes how many change-sets this track needs. It is why `[task:installer]`, `[task:fiab-upgrade]` and `[task:launcher-retire]` are not yet plannable.

### `fiab-core` locking policy is a prior decision

`[decision:core-pinning]` must be taken first: it decides what `[goal:install-determinism]` means. Track B cannot be finalised until this is chosen, and the choice changes what "deterministic install" means:

- **Exact pin in the release lock.** Releases are reproducible down to the tested `fiab-core`; plugins requiring a newer core are rejected cleanly. A non-breaking core release only reaches users after a backend release refreshes the lock.
- **Major-version range outside the lock.** A non-breaking core release is consumable by existing backend releases without re-releasing them. Installs of the same backend version are then no longer reproducible, and an untested core minor can reach older backends.

The decision interacts with whether plugins continue sharing the backend environment or move to isolated per-plugin environments; with isolation, backend-versus-plugin conflicts largely disappear and an exact pin becomes cheap. It also constrains how a `pylock.toml` built against a local wheelhouse is published so that it resolves from the index instead. The EWC deployment already behaves as though the exact pin were chosen, discarding its whole code environment on every release change.

### Published artifacts and what the application reads from them

`[limit:forge-free-serving]`. The set of addresses the runtime depends on is part of this design, because the runtime stops being able to read anything else the moment defaults move into the wheel. Today the application's default artifact-store address is built from a release-tag path inside the repository, `install/artifacts.json`, and the default plugin store address, `install/plugins.json`, points at the *default branch* rather than at a tag -- a released application therefore consults a moving catalogue. `install/pylock.toml` and `install/config.toml` are the same shape of dependency, and `[decision:lock-in-wheel]` and `[decision:app-owns-bootstrap]` settle both as package data. These two catalogues need a home and a resolution rule: package data, or a stable external address, or both. Which is `[decision:release-hosting]`, to be answered by nobody inside this repository alone. That the two catalogues must be answered together is what `[limit:forge-free-serving]` adds.

## Change-sets

Each item is one unit of work: independently shippable, one plan, one PR, and named as a `task` so that its plan cites it with a reference link instead of copying it. Here `blocked` and `ready` are the difference between waiting and starting: three items declare no `after` relation and are `ready`, the other eighteen name what holds them and are `blocked`. A `blocked` task has its design settled and lacks the ground work, which is a different thing from an `open` decision, which has no answer. A task moves to `ready`, then `doing`, then `done` here, and `done` cites the commit or test that proves it, because a name is defined once in a corpus and a plan file only links back to this list. The `after` relations are what makes shipping impossible, not what is merely earlier: an ordering preference stays prose in the notes. `provisional` marks the three items `[decision:bootstrap-lifetime]` may redraw. The deferred work at the end of the section keeps a literal name, because nothing here schedules it.

### Track A: runtime and deployment

- `[task:storage-classes]` (**ready**; under `[decision:class-separation]`) The class names and their default directories, a configuration key per class, artifacts split from job data, URL schemes retained. Notes: keystone, most of Track A hangs off it; also lands `[decision:class-per-key]`.
- `[task:release-identity]` (**ready**; under `[decision:app-owns-bootstrap]`) The running version is read from the installed distribution's metadata, so `fiab --version` and the release endpoint need no marker file; existing markers and `pylock.toml.timestamp` become read-only legacy inputs. Notes: `[task:runtime-bootstrap]` is the same module, so one follows the other, though neither needs the other to be correct.
- `[task:runtime-bootstrap]` (**blocked**; after `[task:storage-classes]`; under `[decision:app-owns-bootstrap]`) Application creates its own directories, detects first run from state, applies import-ordering environment defaults.
- `[task:config-layering]` (**blocked**; after `[task:storage-classes]`; under `[decision:lock-in-wheel]`) Package-data defaults, site-level config, user config, environment, in that precedence; ends versioned config download.
- `[task:code-mutation-gate]` (**blocked**; after `[task:release-identity]`; under `[decision:mutation-gate]`) One capability gate over every operation that mutates the code environment, off when code is read-only.
- `[task:console-entry]` (**blocked**; after `[task:runtime-bootstrap]`; under `[decision:one-command]`) `fiab` console script with start, service and warm-up subcommands; module entry points still valid. Notes: keystone, most of the console surface hangs off it.
- `[task:warmup-split]` (**blocked**; after `[task:storage-classes]`, `[task:console-entry]`; under `[decision:warm-up-split]`) Plugin installation and state initialisation separately selectable, including plugin installation without touching state.
- `[task:dev-workflow]` (**blocked**; after `[task:runtime-bootstrap]`, `[task:console-entry]`; under `[goal:one-runtime]`) Development run uses the same bootstrap and the same command as every other mode; fabricated markers and copied configs deleted.
- `[task:docker-v3]` (**blocked**; after `[task:storage-classes]`, `[task:console-entry]`, `[task:code-mutation-gate]`, `[decision:code-in-image]`; under `[decision:per-release-image]`) Single image definition for Spark, EWC, DestinE and Linux plus GPU, rebuilt per release, runnable as any uid, buildable from local wheels. Notes: serves `[goal:one-image]`; doing `[task:warmup-split]` first is preferred, not required.
- `[task:legacy-layout]` (**blocked**; after `[task:storage-classes]`) Optional detection of the pre-split root layout during the transition; self-contained and deletable without affecting anything else. Notes: nothing depends on it, so it can be dropped.
- `[task:retire-v2-ewc]` (**blocked**; after `[task:docker-v3]`, `[task:cd-workflows]`) Removes `deployment/v2` and `deployment/ewc`, their documentation and workflow wiring, and `python/backend/install.sh`.

### Track B: CI, release and version management

- `[task:cicd-scripts]` (**ready**) Completes the standalone-package transition: no `UV_NO_PROJECT`, release scripting reduced to testable tooling. Notes: head of the longest chain.
- `[task:catalog-hosting]` (**blocked**; after `[decision:release-hosting]`; under `[limit:forge-free-serving]`) Where the artifact and plugin catalogues live and how a released version resolves them, replacing the default-branch plugin store address. Notes: doing it after `[task:config-layering]` and `[task:cicd-scripts]` is preferred, not required.
- `[task:wheelhouse]` (**blocked**; after `[task:cicd-scripts]`; under `[goal:any-branch-install]`) Candidate wheels and `pylock.toml` built from any branch, one mechanism for pre-release tests, development installs and remote submits.
- `[task:core-locking]` (**blocked**; after `[task:wheelhouse]`, `[decision:core-pinning]`) The `[decision:core-pinning]` decision implemented, plus whatever constraint export plugins need.
- `[task:cd-workflows]` (**blocked**; after `[task:wheelhouse]`, `[task:core-locking]`; under `[goal:atomic-releases]`) `cd-major` publishing all components from one atomic commit, `cd-minor-{core,plugins,backend}` for single components; no broken-repository window.
- `[task:pretag-gate]` (**blocked**; after `[task:wheelhouse]`, `[task:docker-v3]`; under `[goal:atomic-releases]`) The deployment image is built and smoke-tested from a candidate wheelhouse before any tag or publication.
- `[task:installer]` (**blocked**; after `[task:console-entry]`, `[task:storage-classes]`, `[task:core-locking]`, `[decision:bootstrap-lifetime]`; under `[decision:versioned-code-dir]`) The bootstrap artifact of `[decision:versioned-code-dir]`: obtains an interpreter and package manager when absent, installs the wheel and the `pylock.toml` it carries into the versioned code layout, flips `current`, needs only a package index. Notes: provisional, see below.
- `[task:fiab-upgrade]` (**blocked**; after `[task:installer]`) Version resolution and reinstallation driven from the command line against the published addresses. Notes: provisional, see below.
- `[task:launcher-retire]` (**blocked**; after `[task:installer]`, `[task:cd-workflows]`) `scripts/fiab.sh` stops being the runtime entry point, by becoming a migration stub, by surviving as a redesigned long-lived launcher, or by removal with manual instructions. Notes: provisional, see below.
- `[task:tag-scheme]` (**blocked**; after `[task:cd-workflows]`) Whether component tag prefixes survive once `cd-major` is atomic.

`[task:installer]`, `[task:fiab-upgrade]` and `[task:launcher-retire]` are placeholders rather than a decomposition, and `[decision:bootstrap-lifetime]` is why. If the bootstrap turns out to be long-lived, `[task:installer]` and `[task:launcher-retire]` collapse into one redesign change-set and `[task:fiab-upgrade]` may not move into Python at all. They are listed at their current best guess so the dependency shape stays visible; in the graph below they are drawn as the chain's tail, which is where they sit in dependency order rather than in this list's. None of the three should get a plan before `[decision:bootstrap-lifetime]` is answered.

### Deferred, named here so they stay separate

`state-lifecycle` (upgrade, rollback, side-by-side versions, how many superseded code environments a host retains, schema compatibility checks, cross-referencing [backend-db_migrations.md](backend-db_migrations.md) and [plugins-candidate_venvs.md](plugins-candidate_venvs.md)) and `multi-user` (shared servers, hub and spawner profiles, subpath serving, gateway scoping). Both build on `[task:storage-classes]` and on the fact that switching code is stateless, and both are what `[goal:options-open]` is protecting; neither may require changing anything in this document.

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
    cat["catalog-hosting"]
    wh["wheelhouse"]
    lock["core-locking"]
    cdw["cd-workflows"]
    pre["pretag-gate"]
    inst["installer"]
    upg["fiab-upgrade"]
    stub["launcher-retire"]
    tags["tag-scheme"]
  end

  storage --> boot
  storage --> cfg
  storage --> warmup
  storage --> dev
  storage --> docker
  storage --> legacy
  boot --> console
  boot --> dev
  rid --> gate
  gate --> docker
  console --> warmup
  console --> dev
  console --> docker
  warmup -.-> docker

  cicd --> wh
  wh --> lock
  wh --> cdw
  lock --> cdw
  cicd -.-> cat
  cfg -.-> cat
  wh --> pre
  docker --> pre
  console --> inst
  lock --> inst
  inst --> upg
  upg --> stub
  cdw --> stub
  cdw --> tags
  cdw --> retire
  docker --> retire
```

The graph says four useful things.

Track A is self-contained up to `[task:docker-v3]`: everything on the runtime side can ship while Track B is still arguing about locking. The two tracks join only at `[task:installer]`, `[task:pretag-gate]` and `[task:retire-v2-ewc]`.

`[task:storage-classes]` and `[task:console-entry]` are the keystone nodes, with six and four direct dependents each; `[task:storage-classes]` is also named by `[task:installer]` across the tracks. Small, early and unglamorous; both are worth landing before anything interesting.

The single longest chain, `[task:cicd-scripts]` -> `[task:wheelhouse]` -> `[task:core-locking]` -> `[task:cd-workflows]` -> `[task:launcher-retire]`, is entirely inside Track B, so its duration does not gate the runtime track. `[task:legacy-layout]` has no dependents and can be dropped without changing anything.

The tail of that chain is provisional. `[task:installer]`, `[task:fiab-upgrade]` and `[task:launcher-retire]` are drawn as three nodes because that is the shape under a per-version bootstrap; `[decision:bootstrap-lifetime]` may reduce them to two. Everything upstream of them, in both tracks, is unaffected either way.

## Unsettled choices

These are the `open` entries of the [decision ledger](#decision-ledger), collected here so that no section below has to be reread once they are answered, and introduced in [What is not yet settled](#what-is-not-yet-settled). The ledger holds the options and who must agree; this argues what each answer trades away.

1. `[decision:code-in-image]`. Where the plugin environment lives, and whether that makes code on a volume the better default. Baked code loses a runtime plugin install with the container, so plugins are baked with runtime installation gated off, overlaid on a volume, or the whole code environment moves to a volume installed on first run, close to what EWC does today. That trades away the image digest as the identity of what runs, and leaves `[task:pretag-gate]` with nothing to build. Ties to [plugins-candidate_venvs.md](plugins-candidate_venvs.md), which needs reconciling so that application version changes stay owned by the deployment's code environment rather than by plugin generations. For discussion with the people who operate Spark, EWC and DestinE, before `[task:docker-v3]` gets a plan.

2. `[decision:workstation-defaults]`: full XDG bases, or one self-contained root. Half measures are rejected, since a standard followed partially is worse for users and operators than one not followed at all, so the choice is all-in or nothing. What compliance buys is cache cleanup semantics and quota placement, because `~/.cache` is where tools and site policy expect disposable data; the rest is hygiene, and on macOS both options are equally foreign to the platform. Whichever wins, one root stays a first-class mode: with `FIAB_ROOT` set, every mountable class follows it, which is what gives containers and hubs a single directory to mount. Scratch follows `$TMPDIR` either way, as XDG does not define one. For discussion with the same people, since hubs and shared servers inherit it.

3. `[decision:bootstrap-lifetime]`: per-version copy or one long-lived script. Something must obtain a package manager and an interpreter before any Python can run, and that residue of `scripts/fiab.sh` survives either answer; everything else it does moves into the application under `[decision:app-owns-bootstrap]`. Per-version copies carry no compatibility obligation but duplicate install logic into every release, so a fix to installation reaches only newer ones. One long-lived script is fixed centrally and turns the workstation migration into a change to one file, at the cost of a permanent forward-compatibility obligation in shell, and it must not update itself in place or `[goal:stable-entry-points]` is lost. Where any of it is served from belongs to `[decision:release-hosting]`, not here. Containers are unaffected either way, so this gates only the distribution end of Track B, and it decides whether that end is three change-sets or two.

4. `[decision:release-hosting]`: where released files are served from, and what address scheme they carry. `pylock.toml` and the default `config.toml` are settled by `[decision:lock-in-wheel]` and `[decision:app-owns-bootstrap]` as package data, so an index carries them, and no address outside the index is needed for them. `install/artifacts.json` and `install/plugins.json` are not settled: a released application reads the first from a tag path inside this repository and the second from its default branch, and `[limit:forge-free-serving]` requires that it be able to resolve both without reaching a forge. The candidates each have owners outside this repository. A package index alone, which means the catalogues become package data and ship inside the wheel. Project-owned object storage, which needs a bucket somebody maintains and something in front of it. A partner-hosted mirror, which means the address is someone else's to keep alive. This has the widest blast radius of anything in the document and the least control over the outcome: it fixes what partners write into their own documentation and runbooks. For discussion with the team and with whoever owns hosting, before `[task:catalog-hosting]` or `[task:installer]` gets a plan.

5. `[decision:core-pinning]`. Recorded as a decision to be taken rather than a question, because the design is complete either way, but it gates every Track B plan. Its two answers and their consequences are argued where the decision is stated above; what is worth adding here is that it is not independent of `[decision:code-in-image]`. If plugins move to isolated environments, backend-versus-plugin version conflicts largely disappear and an exact pin becomes cheap to live with; if plugins keep sharing the backend environment, an exact pin is what makes a shared environment consistent, and a range lets an untested core reach an installed backend. Answering one narrows the other, so they want the same meeting.
## Settled during planning

Recorded so they are not lost, and deliberately not design choices.

- The name of the published bootstrap. The existing `python/backend/install.sh` is EWC-only and goes with `[task:retire-v2-ewc]`, so the collision disappears whatever this is called.
- Where site-level configuration lives, the exact configuration keys and environment variables per storage class, and whether the current single data path survives as a fallback. Belongs to `[task:config-layering]` and `[task:storage-classes]`; the keys are public surface once released, so they want a second pair of eyes at review even though they are not architecture. Startup also reports the location each class resolved to, since the default branch above leaves the mode invisible in configuration.
- Image matrix: one multi-architecture image, or a parameterised definition publishing a CPU base and a CUDA variant. Belongs to `[task:docker-v3]`, and the plan should start from the known constraint rather than from optimism: prior Spark runs needed an explicit CUDA toolchain for `ptxas` and an extra package index, which a minimal Debian base provides neither.
- The `fiab` subcommand set and flags, confirmed against the entry points they replace. Belongs to `[task:console-entry]`.
- Whether host development runs from built wheels or keeps editable installs. This is a measurement rather than a preference: source edits already require a process restart, so building a wheel adds delay but not a new failure mode. `[task:dev-workflow]` should benchmark the build and decide on the number, with `[task:wheelhouse]` making the build cheap and cached.
