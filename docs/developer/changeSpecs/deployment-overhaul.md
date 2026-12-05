# Application runtime, deployment, and release pipeline: design

## Status

Proposal (step 1 of the [changeSpecs workflow](README.md)), open for feedback.

Merges and supersedes two earlier designs, which grew into each other and duplicated
their context:

- `deployment-runtimeAndDockerV3-design.md` -- became **Track A: runtime and deployment**.
- `ci-repoLayoutAndRelease-design.md` -- became **Track B: CI, release and version management**.

The document is organised as two tracks plus a deferred area. Track B is deliberately
separated so that work on the runtime and containers does not wait on the release
pipeline, and so the two can be reviewed by different people. They touch each other only
at a single seam: what gets published, at which address, and where code lives on disk.
That seam is specified in [Governing decisions](#governing-decisions) and is the only
thing both tracks must agree on.

Related specs, unchanged by this one: [backend-db_migrations.md](backend-db_migrations.md),
[plugins-candidate_venvs.md](plugins-candidate_venvs.md), [ci-fiab_core.md](ci-fiab_core.md)
(whose *Migration Scenario* stays valid; its *Release Scenario* is superseded here).

Work is expressed as **change-sets**: independently shippable units that each later get
one implementation plan and one PR. Change-sets have mnemonic names, not numbers, and the
name is the plan's identity. Ordering comes only from recorded dependencies, shown in the
[graph](#dependency-graph). No change-set is scheduled.

## Context

### Where the repository stands

The repository layout restructure is landed. Each Python package is a standalone project
with its own `pyproject.toml`, `uv.lock` and venv, under `python/backend`,
`python/fiab-core`, `python/fiab-plugin-ecmwf`, `python/fiab-plugin-demo`,
`python/fiab-plugin-test` and `python/fiab-mcp-server`, with in-tree `fiab-core` consumed
through `[tool.uv.sources]`. The workspace metapackage is gone. See
[ci-repoLayoutAndRelease-phase1-result.md](ci-repoLayoutAndRelease-phase1-result.md) and
[workspaceRemoval-review.md](workspaceRemoval-review.md).

What has not changed is everything above that layout: how the application is started,
where it keeps things, and how it is released.

Deployments live outside this repository too. The production EWC stack
([forecast-in-a-box-deployment](https://github.com/ecmwf/forecast-in-a-box-deployment)) runs
the v2 image with its whole `FIAB_ROOT` on a volume named after the release,
`fiab-install-${FIAB_TAG}`, so changing the tag starts from an empty root that the entrypoint
rebuilds, with databases and forecast output bind-mounted elsewhere to survive it. Its notes
give the reason a code environment cannot be shared across releases: a venv built against one
`fiab-core` fails `uv pip check` against another release's plugins.

### Four bootstraps

The runtime is started four ways, each reimplementing part of the bootstrap:

- **`scripts/fiab.sh`** creates `~/.fiab`, downloads `pylock.toml` and `config.toml` from a
  release tag, creates a venv *inside* `~/.fiab`, writes first-run and release markers, exports
  the `earthkit-data` cache defaults, and runs the backend by module path.
- **`just dev`** syncs a venv, points `FIAB_ROOT` at a local directory, fabricates a
  `pylock.toml.timestamp` and a release version, duplicates the first-run marker logic, copies
  an example config, and exports the same cache defaults.
- **`deployment/v2`** fetches `fiab.sh` from the default branch at image build time, runs
  the warmup through it, and uses it as the container entrypoint.
- **`deployment/ewc`** builds its own venv and reimplements the bootstrap again in a
  container entrypoint script.

Directory creation, config seeding, first-run detection, release identity and cache
defaults therefore exist in four places, and the backend has implicit couplings to what
`fiab.sh` exports, including the release-marker path, `pylock.toml.timestamp`, and a
hard-coded release-asset URL shape inside the default artifact-store configuration.

### Release pipeline

- CI and development treat the repository as one monorepo; the CD workflows
  (`cd-core`, `cd-plugins`, `cd-backend`, `cd-docker`) still pretend packages are
  isolated by setting `UV_NO_PROJECT=1`, which remains load-bearing in `scripts/cicd/`.
  CI and CD therefore exercise different dependency graphs.
- `fiab-core` is excluded from the published `pylock.toml`, so two installs of the same
  release can
  resolve different `fiab-core` versions.
- Between `cd-core` completing and `cd-backend` completing, the repository is broken by
  design.
- Release-only steps -- image build, warmup -- run for the first time after the tag is
  pushed and the artifacts are on PyPI, so failures are discovered once they are already
  immutable.
- There is no supported way to install or test an unreleased branch through the paths users
  take.
- `scripts/fiab.sh` depends on GitHub release pages and the releases API, which makes both
  pre-release testing and hosting anywhere else awkward.

### Release support policy

The public policy is to actively support the latest release; older branches are supported
only by explicit agreement with named stakeholders. Locking and reproducibility exist to
make environments recreatable and upgrades testable, not to carry independent security
patches across every historical release.

## Goals

- **G1** The installed application runs by itself. No external launcher script is required
  to start, warm up, or correctly configure it.
- **G2** One runtime behaviour shared by containers, development, standalone installs and
  the legacy launcher.
- **G3** Installed code is strictly separated from persistent state and data, with each
  storage class independently configurable and independently mountable.
- **G4** One container deployment covering Spark, EWC, DestinE and ordinary Linux hosts
  with NVIDIA GPUs, replacing `deployment/v2` and `deployment/ewc`.
- **G5** Releases are atomic and rehearsed before anything immutable is published.
- **G6** Installations are deterministic, with an explicit `fiab-core` locking and plugin
  compatibility contract.
- **G7** Any branch can be installed and exercised end-to-end through the same artifacts
  users get.
- **G8** Standalone install and upgrade have stable, forge-agnostic entry points and do not
  depend on an artifact that must update itself in order to keep working.
- **G9** Keep later directions open -- multi-user servers and hubs, side-by-side versions,
  database migration, plugin generations, XDG-shaped defaults, Kubernetes -- without
  committing to any of them here.

## Non-goals

- Choosing a version and state lifecycle policy: in-place upgrade versus per-version state,
  migration versus export/import, workstation version managers, rollback rules. Deferred to
  its own spec.
- Designing non-filesystem storage backends, or a Kubernetes operator.
- Task-level environment merging, plugin dependency constraint audits, checkpoint
  compatibility matrices.
- Prefix-safe serving under a subpath and Cascade gateway scoping, which multi-user
  deployments need but which are separate follow-ups.

## What this document deliberately does not specify

Mechanism belongs to the plan of the change-set that introduces it. Explicitly left out
here: file-by-file inventories of legacy environment variables and marker files, `pylock.toml`
export flags, Dockerfile stage contents, directory migration or detection code, release
commit sequencing, and timings or freeze windows. Each of those is a bullet in some plan,
not a decision in this design.

Two things are named here even though they look mechanical, because they cannot be undone
cheaply once shipped: the shape of `FIAB_ROOT`, and the address scheme under which release
artifacts are published.

## Governing decisions

### D1 Code is never under `FIAB_ROOT`

`FIAB_ROOT` is a *state* root. The application venv, and any future plugin environment
generation, lives outside it in every mode that can mount a volume: `/opt/fiab/current/venv` in
Docker, `python/backend/.venv` in development. This is the invariant that makes mounting a
persistent volume at `FIAB_ROOT` -- or at any storage-class subdirectory inside it --
safe. It is also why the current layout is wrong: `fiab.sh` puts its venv inside `~/.fiab`,
so a mounted volume shadows the installation.

On a standalone workstation the install directory is a separate, independently overridable
location (`FIAB_INSTALL_DIR`), and its default is also outside `FIAB_ROOT`. Allowing it to
nest inside `FIAB_ROOT` would make the invariant conditional and would couple code loss to
state loss for any operation that clears the root.

### D2 Storage classes

Everything the application persists belongs to one of these classes, and each class has its
own configurable location and its own mountable directory:

| Class | Contents | Properties |
|---|---|---|
| Code | application venv, future plugin generations | rebuildable, replaced not migrated, never under `FIAB_ROOT` |
| Config | user configuration | small, declarative, may be read-only |
| State | identity and job databases, observed plugin state | small, mutable, schema-bearing, needs reliable persistence |
| Artifacts | model weights and checkpoints | large, immutable, shareable read-only across users and versions |
| Jobs | job inputs and outputs | large, grows with use |
| Caches | package and `earthkit-data` caches, task environments, plugin environments | rebuildable, must be on a local executable filesystem |
| Scratch | task logs, per-run temporaries | short-lived, local |

The desired default plugin set is configuration; what is actually installed is state and
code. They are deliberately separate rows because they diverge as soon as code becomes
read-only.

Requirements:

- Bulk classes keep URL syntax (`file://`, `ssh://`) so object stores can be added later
  without restructuring configuration. Code, caches and scratch stay filesystem paths.
- Artifacts and job data are configured separately, so a multi-user deployment can mount
  one shared read-only artifact store for all users and versions.
- An unconfigured run works from defaults for every class, with no configuration required.
- The subdirectory shape matches XDG, so choosing XDG bases later is a change of base
  directories rather than a relocation of contents. The choice is deliberately kept open and is
  all-in or nothing, for the reasons in open question 2; a deployment that wants a single
  mountable root sets `FIAB_ROOT`, under which every class derives from it.

### D3 Runtime bootstrap belongs to the application

Directory creation, configuration layering, first-run detection, release identity and
environment defaults move into the application, and the four external copies are deleted or
reduced to invoking it.

Configuration precedence, lowest first: version defaults shipped as package data, optional
site-level configuration, user configuration under `FIAB_ROOT/config`, environment
variables. Releasing defaults inside the wheel replaces the practice of downloading a
versioned config file from a release tag and never refreshing it.

The root itself and the site-level configuration path resolve from the environment only, never
from configuration. Reading either from a file would mean already knowing where that file is,
and more usefully, choosing which instance a process belongs to stays one variable that a
container image, a service unit or a spawner profile can set without editing anything.

Where those two come from defaults rather than a variable, the default depends on the mode: a
set root makes every class a subdirectory of it, an unset root gives each class its own
standard base. The branch is about defaults only; the per-class overrides in the layers above
win in both modes.

Release identity comes from the installed distribution's metadata rather than from a marker
file or `pylock.toml.timestamp`. First-run detection comes from the state directory rather
than an
exported variable. Environment defaults that third-party libraries read at import time must
be applied before the import graph that consumes them is entered; the design requires that
ordering guarantee, and the plan for the change-set that introduces it specifies how it is
enforced against tooling that reorders imports.

Where the application creates directories, it creates those derived from an unset
`FIAB_ROOT`. A path that an operator configured explicitly is validated rather than
created, so that a typo or an unmounted volume stays a clean startup failure instead of a
silently empty tree.

### D4 One user-facing command

`fiab` is the name, exposed as a console script of the backend distribution, with subcommands
covering start, service start and warm-up. Which component owns upgrade is part of open
question 3. The existing module entry points stay valid so the legacy launcher keeps working.
No other component currently installs a command of this name, and the Rust CLI crate is treated
as reserving the name for the same contract rather than as a competing one.

### D5 Installing plugins and initialising state are different operations

Warm-up today installs default plugins and writes instance state in one pass. They belong to
different storage classes, and conflating them breaks containers: state written into
`FIAB_ROOT` at image build time is hidden by the volume mounted at runtime, while an
immutable image started against an empty mounted root must not try to mutate its own
environment.

So: state initialisation runs on startup whenever the state directory is empty, and plugin
installation is separately controllable -- at image build time, at runtime, or neither.

### D6 Read-only code implies a gated mutation surface

Once code can be immutable, every operation that mutates it must be capability-gated, not
only the in-place release endpoint. That includes plugin install, update, removal and the
settings reload that reinstalls. The endpoint surface stays in place for the in-app upgrade
UI, disabled or gated, so it can later delegate to the bootstrap from Track B for
standalone deployments while remaining off in container and operator-managed deployments.
Reported release status becomes read-only.

### D7 Containers: one image, built per release

A single image definition replaces `deployment/v2` and `deployment/ewc`, with code outside
`FIAB_ROOT` and storage classes mounted per D1 and D2. Breaking changes against those two are
accepted to establish a stable v3.

The image carries the application code and is built per release. Layer caching makes that
cheap: system dependencies, interpreter and resolved third-party wheels are stable layers, and
a release changes one small one. The build installs through the same bootstrap a workstation
runs (D8), and the bootstrap stays the only artifact containing install logic, so contributor,
CI and partner images come from one code path. It must be buildable from locally built wheels
as well as from a published release, so the image a contributor tests is the image a user gets.

Because the image carries the code, its digest identifies what runs, rollback is selecting the
previous tag, and the container starts without reaching an index. The alternative -- a static
substrate whose code environment lives on a mounted volume -- is retained as an option rather
than rejected. To keep it that way, the code inside the image uses D8's versioned layout
(`v<version>/venv` plus a `current` link) instead of a flat path, so moving code to a volume
later changes only where that layout is mounted, and nothing in the console script, the storage
classes or the bootstrap. What keeps the option alive is plugin persistence; see open question
1.

Container identity is met by making the image runnable as an arbitrary uid rather than by
choosing one: nothing under `FIAB_INSTALL_DIR` is written at runtime, and every writable
location comes from `FIAB_ROOT` or explicit configuration. That avoids settling a uid now, and
lifts the constraint that currently ties the EWC deployment to uid and gid 999 and forces host
directories to be created to match.

Container identity is met by making the image able to run as an arbitrary uid rather than by
choosing one: nothing under `FIAB_INSTALL_DIR` is written at runtime, the install tree is
readable and executable by any uid, and every writable location comes from `FIAB_ROOT` or
explicit configuration. That avoids settling a uid now, and lifts the constraint that currently
ties deployments to the image's uid and gid 999 and forces host directories to be created to
match.

### D8 Distribution is static HTTP, and the bootstrap owns nothing else

Standalone installation is a plain static download: no forge APIs, so it can be hosted on a
release page, a project-owned redirect, object storage or a local wheelhouse interchangeably.
Whichever artifact performs it, that artifact owns the pre-interpreter bootstrap and nothing
else -- obtain a package manager and interpreter when absent, resolve a version, install into a
versioned environment under `FIAB_INSTALL_DIR`, atomically flip a `current` link, optionally
link a command into a bin directory, then hand over. It carries no runtime semantics: config
seeding, first-run detection, version identity and environment defaults belong to the
application under D3, which is what makes the residue small enough to state in one sentence.

The lock travels inside the wheel. `pylock.toml` ships as package data, so an index, a mirror
or a local wheelhouse is the single source of truth for what a release consists of, and the
only address a fresh install needs is the one for the package itself. The alternative is
keeping it a release artifact beside the bootstrap, which preserves today's download of
`install/pylock.toml` from a tag path and with it the last version-specific address outside a
package index. Default `config.toml` follows the same reasoning under D3.

Fixed regardless of the question below: the code layout under `FIAB_INSTALL_DIR` is
`v<version>/venv` plus `current`; installation never touches `FIAB_ROOT`; the user-facing
command is `fiab`; and the permanent cross-version surface is those three items plus the
published addresses.

Open question 3 decides the bootstrap's lifetime -- a per-version copy stamped by the release
pipeline and discarded, or one long-lived script kept working centrally. That choice changes
how many change-sets this track needs, and it is why `installer`, `fiab-upgrade` and
`launcher-retire` are not yet plannable.

### D9 `fiab-core` locking policy is a prior decision

Track B cannot be finalised until this is chosen, and the choice changes what "deterministic
install" means:

- **Exact pin in the release lock.** Releases are reproducible down to the tested
  `fiab-core`; plugins requiring a newer core are rejected cleanly. A non-breaking core
  release only reaches users after a backend release refreshes the lock.
- **Major-version range outside the lock.** A non-breaking core release is consumable by
  existing backend releases without re-releasing them. Installs of the same backend version
  are then no longer reproducible, and an untested core minor can reach older backends.

The decision interacts with whether plugins continue sharing the backend environment or move
to isolated per-plugin environments; with isolation, backend-versus-plugin conflicts largely
disappear and an exact pin becomes cheap. It also constrains how a `pylock.toml` built against
a local wheelhouse is published so that it resolves from the index instead. The EWC deployment
already behaves as though the exact pin were chosen, discarding its whole code environment on
every release change.

### D10 Published artifacts and what the application reads from them

The set of addresses the runtime depends on is part of this design, because the runtime
stops being able to read anything else the moment defaults move into the wheel. Today the
application's default artifact-store address is built from a release-tag path inside the
repository, `install/artifacts.json`, and the default plugin store address,
`install/plugins.json`, points at the *default branch* rather than at a tag -- a released
application therefore consults a moving catalogue. `install/pylock.toml` and
`install/config.toml` are the same shape of dependency, and D8 and D3 settle both as package
data. These two catalogues need a home and a resolution rule: package data, or a stable
external address, or both. Which is answered by `catalog-hosting`; that they must be answered
together is a design constraint.

## Change-sets

Each row is one unit of work: independently shippable, one plan, one PR. Dependencies are
the ones that make shipping impossible, not preferences.

### Track A: runtime and deployment

| Change-set | Contract it establishes | Depends on |
|---|---|---|
| `storage-classes` | `FIAB_ROOT` subdirectory shape and a configuration key per class, artifacts split from job data, URL schemes retained, defaults derived when unconfigured | -- |
| `release-identity` | running version from installed distribution metadata; marker files and `pylock.toml.timestamp` become legacy inputs | -- |
| `runtime-bootstrap` | application creates its own directories, detects first run from state, applies import-ordering environment defaults | `storage-classes` |
| `config-layering` | package-data defaults, site-level config, user config, environment, in that precedence; ends versioned config download | `storage-classes` |
| `code-mutation-gate` | one capability gate over every operation that mutates the code environment, off when code is read-only | `release-identity` |
| `console-entry` | `fiab` console script with start, service and warm-up subcommands; module entry points still valid | `runtime-bootstrap` |
| `warmup-split` | plugin installation and state initialisation separately selectable, including plugin installation without touching state | `storage-classes`, `console-entry` |
| `dev-workflow` | development run uses the same bootstrap and the same command as every other mode; fabricated markers and copied configs deleted | `runtime-bootstrap`, `console-entry` |
| `docker-v3` | single image definition for Spark, EWC, DestinE and Linux plus GPU, one image per release with the code installed by the shared bootstrap into the versioned layout, outside `FIAB_ROOT`, buildable from local wheels; where plugins live is open question 1 | `storage-classes`, `console-entry`, `code-mutation-gate`, `warmup-split` (soft) |
| `legacy-layout` | optional detection of the pre-split root layout during the transition; self-contained and deletable without affecting anything else | `storage-classes` |
| `retire-v2-ewc` | removes `deployment/v2` and `deployment/ewc`, their documentation and workflow wiring, and `python/backend/install.sh` | `docker-v3`, `cd-workflows` |

`release-identity` and `runtime-bootstrap` land in the same module and should be sequenced
with each other even though neither needs the other to be correct.

### Track B: CI, release and version management

| Change-set | Contract it establishes | Depends on |
|---|---|---|
| `cicd-scripts` | completes the standalone-package transition: no `UV_NO_PROJECT`, release scripting reduced to testable tooling | -- |
| `catalog-hosting` | where the artifact and plugin catalogues live and how a released version resolves them, replacing the default-branch plugin store address | `config-layering` (soft), `cicd-scripts` (soft) |
| `wheelhouse` | candidate wheels and `pylock.toml` built from any branch, one mechanism for pre-release tests, development installs and remote submits | `cicd-scripts` |
| `core-locking` | the D9 decision implemented, plus whatever constraint export plugins need | `wheelhouse` |
| `cd-workflows` | `cd-major` publishing all components from one atomic commit, `cd-minor-{core,plugins,backend}` for single components; no broken-repository window | `wheelhouse`, `core-locking` |
| `pretag-gate` | the deployment image is built and smoke-tested from a candidate wheelhouse before any tag or publication | `wheelhouse`, `docker-v3` |
| `installer` | the bootstrap artifact of D8: obtains an interpreter and package manager when absent, installs the wheel and the `pylock.toml` it carries into the versioned code layout, flips `current`, needs only a package index | `console-entry`, `storage-classes`, `core-locking`, question 3 |
| `fiab-upgrade` | version resolution and reinstallation driven from the command line against the published addresses | `installer` |
| `launcher-retire` | `scripts/fiab.sh` stops being the runtime entry point, by becoming a migration stub, by surviving as a redesigned long-lived launcher, or by removal with manual instructions | `installer`, `cd-workflows` |
| `tag-scheme` | whether component tag prefixes survive once `cd-major` is atomic | `cd-workflows` |

The last three rows are placeholders rather than a decomposition, and open question 3 is
why. If the bootstrap turns out to be long-lived, `installer` and `launcher-retire` collapse
into one redesign change-set and `fiab-upgrade` may not move into Python at all. They are
listed at their current best guess so the dependency shape stays visible; none of the three
should get a plan before question 3 is answered.

### Deferred, named here so they stay separate

`state-lifecycle` (upgrade, rollback, side-by-side versions, how many superseded code
environments a host retains, schema compatibility checks, cross-referencing
[backend-db_migrations.md](backend-db_migrations.md) and
[plugins-candidate_venvs.md](plugins-candidate_venvs.md)) and `multi-user` (shared servers,
hub and spawner profiles, subpath serving, gateway scoping). Both build on `storage-classes`
and on the fact that switching code is stateless; neither may require changing anything in
this document.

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

Track A is self-contained up to `docker-v3`: everything on the runtime side can ship while
Track B is still arguing about locking. The two tracks join only at `installer`,
`pretag-gate` and `retire-v2-ewc`.

`storage-classes` and `console-entry` are the keystone nodes, with five and four dependents.
Small, early and unglamorous; both are worth landing before anything interesting.

The single longest chain, `cicd-scripts -> wheelhouse -> core-locking -> cd-workflows ->
launcher-retire`, is entirely inside Track B, so its duration does not gate the runtime
track. `legacy-layout` has no dependents and can be dropped without changing anything.

The tail of that chain is provisional. `installer`, `fiab-upgrade` and `launcher-retire` are
drawn as three nodes because that is the shape under a per-version bootstrap; question 3 may
reduce them to two. Everything upstream of them, in both tracks, is unaffected either way.

## Open questions

These are the ones whose answers change the design. Two further choices are already recorded
where they belong rather than here: D9 must be made before Track B can be planned, and D10 must
be answered by `catalog-hosting`.

1. Where the plugin environment lives, and whether that makes code on a volume the better
   default. Baked code loses a runtime plugin install with the container, so plugins are baked
   with runtime installation gated off, overlaid on a volume, or the whole code environment
   moves to a volume installed on first run, close to what EWC does today. That trades away the
   image digest as the identity of what runs, and leaves `pretag-gate` with nothing to build.
   Ties to [plugins-candidate_venvs.md](plugins-candidate_venvs.md), which needs reconciling so
   that application version changes stay owned by the deployment's code environment rather than
   by plugin generations. For discussion with the people who operate Spark, EWC and DestinE,
   before `docker-v3` gets a plan.

2. Workstation storage defaults: full XDG bases, or one self-contained root. Half measures are
   rejected, since a standard followed partially is worse for users and operators than one not
   followed at all, so the choice is all-in or nothing. What compliance buys is cache cleanup
   semantics and quota placement, because `~/.cache` is where tools and site policy expect
   disposable data; the rest is hygiene, and on macOS both options are equally foreign to the
   platform. Whichever wins, one root stays a first-class mode: with `FIAB_ROOT` set, every
   class derives from it, which is what gives containers and hubs a single mountable directory.
   Scratch follows `$TMPDIR` either way, as XDG does not define one. For discussion with the
   same people, since hubs and shared servers inherit it.

3. The shape of standalone distribution: whether the bootstrap is per-version or long-lived,
   and where it is hosted. Something must obtain a package manager and an
   interpreter before any Python can run, and that residue of `scripts/fiab.sh` survives either
   answer; everything else it does moves into the application under D3. Per-version copies
   carry no compatibility obligation but duplicate install logic into every release, so a fix
   to installation reaches only newer ones. One long-lived script is fixed centrally and
   turns the workstation migration into a change to one file, at the cost of a permanent
   forward-compatibility obligation in shell, and it must not update itself in place or G8 is
   lost. What is left to decide is where these artifacts are served from: one canonical host
   with mirrors using images and wheelhouses instead, or per-version copies on a neutral host.
   `pylock.toml` and the default `config.toml` are settled by D8 and D3 as package data, so
   the index carries them. Containers are unaffected either way, so this gates only the
   distribution end of Track B.

## Settled during planning

Recorded so they are not lost, and deliberately not design choices.

- The name of the published bootstrap. The existing `python/backend/install.sh` is EWC-only and
  goes with `retire-v2-ewc`, so the collision disappears whatever this is called.
- Where site-level configuration lives, the exact configuration keys and environment
  variables per storage class, and whether the current single data path survives as a
  fallback. Belongs to `config-layering` and `storage-classes`; the keys are public surface
  once released, so they
  want a second pair of eyes at review even though they are not architecture. Startup also
  reports the location each class resolved to, since the default branch above leaves the mode
  invisible in configuration.
- Image matrix: one multi-architecture image, or a parameterised definition publishing a CPU
  base and a CUDA variant. Belongs to `docker-v3`, and the plan should start from the known
  constraint rather than from optimism: prior Spark runs needed an explicit CUDA toolchain for
  `ptxas` and an extra package index, which a minimal Debian base provides neither.
- The `fiab` subcommand set and flags, confirmed against the entry points they replace.
  Belongs to `console-entry`.
- Whether host development runs from built wheels or keeps editable installs. This is a
  measurement rather than a preference: source edits already require a process restart, so
  building a wheel adds delay but not a new failure mode. `dev-workflow` should benchmark the
  build and decide on the number, with `wheelhouse` making the build cheap and cached.
