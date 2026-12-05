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

### Four bootstraps

The runtime is started four ways, each reimplementing part of the bootstrap:

- **`scripts/fiab.sh`** creates `~/.fiab`, downloads lock and config from a release tag,
  creates a venv *inside* `~/.fiab`, writes first-run and release markers, exports the
  `earthkit-data` cache defaults, and runs the backend by module path.
- **`just dev`** syncs a venv, points `FIAB_ROOT` at a local directory, fabricates a lock
  timestamp and a release version, duplicates the first-run marker logic, copies an
  example config, and exports the same cache defaults.
- **`deployment/v2`** fetches `fiab.sh` from the default branch at image build time, runs
  the warmup through it, and uses it as the container entrypoint.
- **`deployment/ewc`** builds its own venv and reimplements the bootstrap again in a
  container entrypoint script.

Directory creation, config seeding, first-run detection, release identity and cache
defaults therefore exist in four places, and the backend has implicit couplings to what
`fiab.sh` exports, including the release-marker path, the lock timestamp file, and a
hard-coded release-asset URL shape inside the default artifact-store configuration.

### Release pipeline

- CI and development treat the repository as one monorepo; the CD workflows
  (`cd-core`, `cd-plugins`, `cd-backend`, `cd-docker`) still pretend packages are
  isolated by setting `UV_NO_PROJECT=1`, which remains load-bearing in `scripts/cicd/`.
  CI and CD therefore exercise different dependency graphs.
- `fiab-core` is excluded from the published lock, so two installs of the same release can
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
- **G7** Any branch can be installed and exercised end-to-end through the same artefacts
  users get.
- **G8** Standalone install and upgrade have stable, forge-agnostic entry points and do not
  depend on a self-modifying launcher.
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
here: file-by-file inventories of legacy environment variables and marker files, lock
export flags, Dockerfile stage contents, directory migration or detection code, release
commit sequencing, and timings or freeze windows. Each of those is a bullet in some plan,
not a decision in this design.

Two things are named here even though they look mechanical, because they cannot be undone
cheaply once shipped: the shape of `FIAB_ROOT`, and the address scheme under which release
artefacts are published.

## Governing decisions

### D1 Code is never under `FIAB_ROOT`

`FIAB_ROOT` is a *state* root. The application venv, and any future plugin environment
generation, lives outside it in every mode that can mount a volume: `/opt/fiab/.venv` in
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
own configurable location and its own mountable subdirectory under `FIAB_ROOT`:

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
- An unconfigured laptop or development run works from defaults derived from `FIAB_ROOT`.
- The subdirectory shape matches XDG so that real XDG defaults are a later change of base
  directories, not a relocation of contents. Whether to make XDG the default, and when, is
  an open question, not a commitment.

### D3 Runtime bootstrap belongs to the application

Directory creation, configuration layering, first-run detection, release identity and
environment defaults move into the application, and the four external copies are deleted or
reduced to invoking it.

Configuration precedence, lowest first: version defaults shipped as package data, optional
site-level configuration, user configuration under `FIAB_ROOT/config`, environment
variables. Releasing defaults inside the wheel replaces the practice of downloading a
versioned config file from a release tag and never refreshing it.

Release identity comes from the installed distribution's metadata rather than from a marker
file or a lock timestamp. First-run detection comes from the state directory rather than an
exported variable. Environment defaults that third-party libraries read at import time must
be applied before the import graph that consumes them is entered; the design requires that
ordering guarantee, and the plan for the change-set that introduces it specifies how it is
enforced against tooling that reorders imports.

Where the application creates directories, it creates those derived from an unset
`FIAB_ROOT`. A path that an operator configured explicitly is validated rather than
created, so that a typo or an unmounted volume stays a clean startup failure instead of a
silently empty tree.

### D4 One user-facing command

`fiab` is the name, exposed as a console script of the backend distribution, with
subcommands covering start, service start, warm-up and, in Track B, upgrade. The existing
module entry points stay valid so the legacy launcher keeps working. No other component
currently installs a command of this name, and the Rust CLI crate is treated as reserving
the name for the same contract rather than as a competing one.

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
UI, disabled or gated, so it can later delegate to the installer from Track B for
standalone deployments while remaining off in container and operator-managed deployments.
Reported release status becomes read-only.

### D7 Containers: one image

A single image definition replaces `deployment/v2` and `deployment/ewc`, with code outside
`FIAB_ROOT` and storage classes mounted per D1 and D2. Breaking changes against those two
are accepted to establish a stable v3. It must be buildable from locally built wheels as
well as from a published release, so the image a contributor tests is the image a user gets.

### D8 Distribution is static HTTP, and the installer is throwaway

Standalone installation is a per-version installer script that knows only how to install
itself: plain static download, no forge APIs, no persistent self-updating launcher,
version stamped by the release pipeline. It installs into a versioned environment under
`FIAB_INSTALL_DIR` and atomically flips a `current` link, optionally linking a command into
a bin directory. Upgrades are a Python command that re-invokes the target version's
installer against its own install directory, so each version's installer stays disposable
and the permanent cross-version contract shrinks to four items: stable addresses, the `fiab`
command interface, the `FIAB_INSTALL_DIR` layout, and the promise that installation never
touches `FIAB_ROOT`.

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
disappear and an exact pin becomes cheap. It also constrains how a lock built against a
local wheelhouse is published so that it resolves from the index instead.

### D10 Published artefacts and what the application reads from them

The set of addresses the runtime depends on is part of this design, because the runtime
stops being able to read anything else the moment defaults move into the wheel. Today the
application's default artifact-store address is built from a release-tag path inside the
repository, and the default plugin store address points at the *default branch* rather than
at a tag -- a released application therefore consults a moving catalogue. Both files need a
home and a resolution rule: package data, or a stable external address, or both. Which is
answered by `catalog-hosting`; that they must be answered together is a design constraint.

## Change-sets

Each row is one unit of work: independently shippable, one plan, one PR. Dependencies are
the ones that make shipping impossible, not preferences.

### Track A: runtime and deployment

| Change-set | Contract it establishes | Depends on |
|---|---|---|
| `storage-classes` | `FIAB_ROOT` subdirectory shape and a configuration key per class, artifacts split from job data, URL schemes retained, defaults derived when unconfigured | -- |
| `release-identity` | running version from installed distribution metadata; marker files and lock timestamps become legacy inputs | -- |
| `runtime-bootstrap` | application creates its own directories, detects first run from state, applies import-ordering environment defaults | `storage-classes` |
| `config-layering` | package-data defaults, site-level config, user config, environment, in that precedence; ends versioned config download | `storage-classes` |
| `code-mutation-gate` | one capability gate over every operation that mutates the code environment, off when code is read-only | `release-identity` |
| `console-entry` | `fiab` console script with start, service and warm-up subcommands; module entry points still valid | `runtime-bootstrap` |
| `warmup-split` | plugin installation and state initialisation separately selectable, including plugin installation without touching state | `storage-classes`, `console-entry` |
| `dev-workflow` | development run uses the same bootstrap and the same command as every other mode; fabricated markers and copied configs deleted | `runtime-bootstrap`, `console-entry` |
| `docker-v3` | single image definition for Spark, EWC, DestinE and Linux plus GPU, code outside `FIAB_ROOT`, buildable from local wheels | `storage-classes`, `console-entry`, `code-mutation-gate`, `warmup-split` (soft) |
| `legacy-layout` | optional detection of the pre-split root layout during the transition; self-contained and deletable without affecting anything else | `storage-classes` |
| `retire-v2-ewc` | removes `deployment/v2` and `deployment/ewc` with their documentation and workflow wiring | `docker-v3`, `cd-workflows` |

`release-identity` and `runtime-bootstrap` land in the same module and should be sequenced
with each other even though neither needs the other to be correct.

### Track B: CI, release and version management

| Change-set | Contract it establishes | Depends on |
|---|---|---|
| `cicd-scripts` | completes the standalone-package transition: no `UV_NO_PROJECT`, release scripting reduced to testable tooling | -- |
| `catalog-hosting` | where the artifact and plugin catalogues live and how a released version resolves them, replacing the default-branch plugin store address | `config-layering` (soft), `cicd-scripts` (soft) |
| `wheelhouse` | candidate wheels and lock built from any branch, one mechanism for pre-release tests, development installs and remote submits | `cicd-scripts` |
| `core-locking` | the D9 decision implemented, plus whatever constraint export plugins need | `wheelhouse` |
| `cd-workflows` | `cd-major` publishing all components from one atomic commit, `cd-minor-{core,plugins,backend}` for single components; no broken-repository window | `wheelhouse`, `core-locking` |
| `pretag-gate` | the deployment image is built and smoke-tested from a candidate wheelhouse before any tag or publication | `wheelhouse`, `docker-v3` |
| `installer` | per-version throwaway installer, versioned install directory and `current` link, no forge assumptions | `console-entry`, `storage-classes`, `core-locking` |
| `fiab-upgrade` | `fiab upgrade` delegating to the target version's installer, resolving that version from index metadata | `installer` |
| `launcher-retire` | `scripts/fiab.sh` becomes a migration stub or is dropped with manual instructions, including whether one minor release is reserved for the handover | `fiab-upgrade`, `cd-workflows` |
| `tag-scheme` | whether component tag prefixes survive once `cd-major` is atomic | `cd-workflows` |

### Deferred, named here so they stay separate

`state-lifecycle` (upgrade, rollback, side-by-side versions, schema compatibility checks,
cross-referencing [backend-db_migrations.md](backend-db_migrations.md) and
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

  subgraph B["Track B: CI, release and distribution"]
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

The graph says three useful things.

Track A is self-contained up to `docker-v3`: everything on the runtime side can ship while
Track B is still arguing about locking. The two tracks join only at `installer`,
`pretag-gate` and `retire-v2-ewc`.

`storage-classes` and `console-entry` are the keystone nodes, with five and four dependents.
Small, early and unglamorous; both are worth landing before anything interesting.

The single longest chain, `cicd-scripts -> wheelhouse -> core-locking -> cd-workflows ->
launcher-retire`, is entirely inside Track B, so its duration does not gate the runtime
track. `legacy-layout` has no dependents and can be dropped without changing anything.

## Open questions

1. `install.sh` naming. A file of that name already exists under `python/backend` for the
   EWC images and is marked as not-for-new-use. Either it goes before the installer arrives
   or the published artefact needs a distinct name.
2. Site-level configuration location: fixed system path, an environment variable, or both.
3. Exact configuration keys and environment variables per storage class, and whether the
   existing single data path stays as a fallback while the split is introduced.
4. Image matrix: one multi-architecture image, or one parameterised definition publishing a
   CPU base plus a CUDA variant. GPU hosts have previously needed an explicit CUDA toolchain
   for `ptxas` and an extra package index, which a minimal Debian base does not provide.
5. Container user identity. Mounted volumes need to be writable by whatever user the image
   runs as; whether that is a fixed uid, a build argument, or remapped at entry needs a
   decision before `docker-v3` can be adopted by the sites that currently use v2.
6. Plugins in containers: baked into the image with runtime installation gated off, placed
   on a mounted volume, or both as a deployment choice. Ties to
   [plugins-candidate_venvs.md](plugins-candidate_venvs.md), which needs reconciling so that
   application version changes remain owned by the image rather than by plugin generations.
7. Exact `fiab` subcommands and flags, confirmed against the entry points they replace.
8. Long-term workstation default: self-contained `~/.fiab`, or real XDG defaults with
   `~/.fiab` kept as an option. Better chosen early, since defaults are what everyone ends up
   with.
9. Whether development runs from built wheels through the shared wheelhouse tooling or keeps
   editable installs. The container development image and the host development workflow are
   different cases and should be answered separately rather than by one rule.
10. Hosting of the installer and the lock across forges. Candidates: one canonical host with
    mirrors using images and wheelhouses instead; the lock and pinned Python shipped inside
    the wheel so an index is the single source of truth and one version-agnostic bootstrap is
    all that needs hosting; or per-version installers embedding the lock on a neutral host.
