---
title: Reusable image builds and registry cleanup
owner: verbanium
status: draft
last_reviewed: 2026-11-20
---

# Reusable image builds and registry cleanup

Implements the Build and Registry parts of wiki ADR 0009, at the owner's direction in
[issue 8](https://github.com/verbanium-lab/.github/issues/8). App repository migration is separate.
No release, signing or deployment operation is performed here. BuildKit provenance and SBOMs are
image attachments; they are not signatures or GitHub artifact attestations.

## Adoption gate and public boundary

Every `TODO(pin)` action reference must be replaced with a vendor-verified full commit SHA and an
exact version comment before adoption. Those references intentionally fail the pin validator.
Network access was unavailable during authoring. The dispatcher must also verify the selected
cleanup action version's inputs and retention semantics, and run actionlint, offline zizmor and
the full repository check. The first registry run must remain a dry run. Native runner availability,
GHCR access, index attachments and cleanup candidates require a real caller run before migration.

This repository is public. Caller examples contain only public organization repository references.
Keep runtime configuration and secrets in callers; never put them in build arguments, labels,
workflow inputs or this repository. `mode=max` provenance can disclose build arguments. Image builds
can opt into the job's `GITHUB_TOKEN` as the `npm_token` BuildKit secret; no caller-provided workflow
secret is accepted. Do not use `secrets: inherit` for image builds or previews.

## Image contract

Call `.github/workflows/image.yml` by a reviewed commit SHA. Inputs are `app-name`, `image-name`
(full `ghcr.io/verbanium-lab/...` name without a tag), `dockerfile`, `context`, `platforms`
(default `linux/amd64,linux/arm64`), `push-mode` (`main`, `preview`, `none`; default `none`),
optional `npm-registry-auth` (boolean, default `false`; see [Private npm packages](#private-npm-packages)),
and optional newline-separated `build-args` (default empty; see [Build arguments](#build-arguments)).
Optional `runs-on` (default `ubuntu-24.04`) and `runs-on-arm64` (default `ubuntu-24.04-arm`) choose
the runners; see [Runners](#runners).

One job per platform builds that platform: `linux/amd64` on `runs-on`, `linux/arm64` on
`runs-on-arm64`. Publishing jobs push by digest and upload only digest files, retained for one day.
A separate job downloads this run's artifacts, checks the expected architectures and digest syntax,
then creates one OCI index. Even a single-platform publication gets an index because BuildKit
attaches provenance and an SBOM. The merge preserves these attachments. With the defaults both
platforms build natively; arm64 on an x86_64 runner uses QEMU (see [Runners](#runners)).

Outputs are `image` (untagged name), `digest` (published index `sha256:...`) and `tags` (the fully
qualified published tag). `digest` and `tags` are empty in `none` mode. Deploy using
`image@digest`; a moving tag is not a deployment identity. Matrix callers must not use a reusable
workflow's last-finishing matrix output as a collection of all apps' digests; follow-up deployment
work must collect each app's result explicitly.

Main tags use `sha-<full 40-character github.sha>`. Preview tags use
`pr-<number>-<first 12 characters of github.sha>`. For `pull_request`, this is the tested merge
commit, also used by checkout and the revision label, rather than the PR head commit. The OCI
title, source URL and full revision are included for every platform. The BuildKit cache lives in
the registry as `<image>:buildcache-<arch>` (`mode=max`), so ephemeral runners do not rebuild from
scratch. Every build reads it; only main publications write it, with `ignore-error=true` so a cache
failure never fails a publication. Preview and fork code cannot populate the cache, and fork pull
requests do not log in, so they build without it. Retention never deletes `buildcache-*` tags;
superseded cache manifests become untagged and are removed by the cleanup's untagged pass.
Call each app at most once per caller run, and
keep app names unique, to avoid digest-artifact collisions.
Each image must have one owning caller repository. The reusable workflow serializes calls for
the same image, source SHA and mode so a rerun cannot replace the tag between index creation and
digest inspection. Reserve its `reusable-image-*` concurrency group prefix for this workflow.

The workflow itself grants no permissions. The caller grants `contents: read` and
`packages: write` on every job that calls it. GitHub validates a nested job's requested
permissions statically against the caller job's grant, so a caller job without `packages: write`
is rejected even when the job is skipped or calls `none` mode. Inside the reusable workflow, only
platform publication and index merge jobs get `packages: write`; `none` jobs get `contents: read`
and `packages: read`. Job permissions are static, so the read grant is present even when npm auth
is off; the token is passed to BuildKit only when `npm-registry-auth: true`.
The workflow rejects main publication outside a main push or a `workflow_dispatch` from main, and
preview publication outside a same-repository `pull_request`. It rejects privileged PR events, including `pull_request_target`.
`none` mode builds without publishing and runs with read-only permissions, but see
[Why callers have no fork job](#why-callers-have-no-fork-job): a caller job that calls this
workflow must still be granted `packages: write`. Same-repository previews use only
`GITHUB_TOKEN`; no App token or environment secret is available. Existing image packages
must grant the caller repository the required GHCR access.

## Runners

Every reusable workflow has an optional string input `runs-on`, the runner label for all of its
jobs. It defaults to `ubuntu-24.04`, so a caller that does not set it behaves as before.
`image.yml` also has `runs-on-arm64` (default `ubuntu-24.04-arm`) for its `linux/arm64` jobs, and
`browser.yml` has `runs-on-image` for its light tag job ([Browser suites](#browser-suites)).

Owner decision 2026-11-09: publishing, release and small service jobs (image builds, release
notices, the Release PR merge, risk-low merge, registry cleanup, the status table and tag moves)
may run on the self-hosted bench-01 runners, to stop paying for Actions minutes. This replaces the
rule "jobs with write tokens stay GitHub-hosted". It holds only under all of these conditions:

- Every job gets its own ephemeral VM (GARM with Incus on bench-01), deleted after the job.
- Jobs use only their job-scoped `GITHUB_TOKEN` (and, where a workflow already uses it, the
  verbanium-ci App token behind the `production` environment). Image jobs take no secret;
  `docker login` uses the job token, and `docker logout` runs in `always()`.
- No fork pull request code runs on self-hosted runners. `image.yml` ignores `runs-on` and
  `runs-on-arm64` for fork pull requests and builds them on `ubuntu-24.04` and `ubuntu-24.04-arm`.
  The bench runner group admits only selected private repositories.
- Main images publish only from a main push or a `workflow_dispatch` from main; previews only from
  same-repository pull requests. Only the publishing jobs get `packages: write`.
- Each GHCR package limits "Manage Actions access" to its owning repository.

Deploys stay GitHub-hosted: `deploy-coolify.yml` joins the tailnet, and the bench VMs have no
tailnet access and must not hold deploy secrets. It has the `runs-on` input for consistency only;
its callers do not set it.

The organization variable `CI_RUNS_ON` holds a JSON string such as `"vl-light"` (and
`CI_RUNS_ON_HEAVY` holds `"vl-heavy"`). Inputs take a plain label, so callers decode it. Use the
heavy pool for image builds:

```yaml
  image-main:
    uses: verbanium-lab/.github/.github/workflows/image.yml@REVIEWED_WORKFLOW_COMMIT
    with:
      runs-on: ${{ vars.CI_RUNS_ON_HEAVY && fromJSON(vars.CI_RUNS_ON_HEAVY) || 'ubuntu-24.04' }}
      runs-on-arm64: ${{ vars.CI_RUNS_ON_HEAVY && fromJSON(vars.CI_RUNS_ON_HEAVY) || 'ubuntu-24.04-arm' }}
      # other inputs unchanged

  notify:
    uses: verbanium-lab/.github/.github/workflows/release-notify.yml@REVIEWED_WORKFLOW_COMMIT
    with:
      runs-on: ${{ vars.CI_RUNS_ON && fromJSON(vars.CI_RUNS_ON) || 'ubuntu-24.04' }}
      tags: ${{ needs.release-please.outputs.tags }}
```

The variable must hold a single JSON string, not an array: a string input cannot take a label
list. `image.yml` rejects any label outside `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`.

Fallback: delete the organization (or repository) variables `CI_RUNS_ON` and `CI_RUNS_ON_HEAVY`,
or set them to `"ubuntu-24.04"`. Every caller returns to GitHub-hosted runners on its next run
without a code change. Prefer deleting `CI_RUNS_ON_HEAVY`: only then do arm64 jobs return to
`ubuntu-24.04-arm`. With `"ubuntu-24.04"`, arm64 jobs land on an x86_64 hosted runner without QEMU
and fail the emulation check below.

### arm64 on x86_64 runners

bench-01 is x86_64. On an x86_64 runner, `linux/arm64` builds run under QEMU user emulation, which
is several times slower than native for compile-heavy stages; watch the 30-minute job timeout. The
runner image registers QEMU for aarch64 through `binfmt_misc` (infra role `ci_runners`). The image
jobs never install it: on a non-arm64 runner an arm64 job first checks
`/proc/sys/fs/binfmt_misc/qemu-aarch64` and fails with an error when it is missing. A native arm64
runner (`ubuntu-24.04-arm` or a self-hosted arm64 label in `runs-on-arm64`) skips that check and
builds natively, as before. `docker/setup-qemu-action` is not used yet: its pin was not verified
offline (needs verification), and the runner image already provides QEMU.

## Build arguments

`build-args` carries public, non-secret values such as the wiki footer's build number, date and
commit SHA (ADR 0009). It is the only free-form input, so it is validated before any build job
runs. The `plan` job reads the input through `env`, never through an expression inside `run`, and
fails closed unless every line matches `^[A-Z][A-Z0-9_]{0,63}=[A-Za-z0-9._:/+-]{0,128}$`, there
are at most 10 lines, and no key repeats. Blank lines, spaces, quotes, `$`, backticks, `;`,
`=` inside a value, carriage returns and any non-ASCII character are rejected. One trailing
newline is allowed, so a YAML block scalar works. The build jobs receive only the validated
`plan` output; they never see the raw input.

Rules for callers:

- No secrets, tokens, passwords or private URLs. Values reach image metadata and `mode=max`
  provenance, and this repository is public. Use the opt-in BuildKit secret below for npm installs;
  keep runtime configuration in the caller's runtime environment.
- Keep `sha-<sha>` deterministic per commit. A build argument changes the image bytes, so a
  rerun of the same commit must produce the same values. Derive them only from the commit:
  number = `git rev-list --count <sha>`, date = the commit's committer date
  (`git show -s --format=%cI <sha>`), SHA = `github.sha`. Never use the current time, the run
  number or attempt, the actor or any other per-run value. A rerun with different values would
  publish different bytes under the same `sha-<sha>` tag.
- The Dockerfile must declare each argument with `ARG` and give it a safe default so a local
  `docker build` still works. Do not pass an argument that selects code, base images or registries.

## Private npm packages

The owner selected private GitHub Packages in `verbanium-lab/packages` on 2026-10-28, with scope
`@verbanium-lab` and registry `https://npm.pkg.github.com`. In each consumer, commit this `.npmrc`
beside its workspace `package.json`. Keep the environment placeholder literal:

```ini
@verbanium-lab:registry=https://npm.pkg.github.com
//npm.pkg.github.com/:_authToken=${NODE_AUTH_TOKEN}
```

### Image installs

Set `npm-registry-auth: true` on the calling image job. Both native build paths pass their own
job's `GITHUB_TOKEN` through the pinned build-push action's [`secrets` input](https://github.com/docker/build-push-action/blob/10e90e3645eae34f1e60eeb005ba3a3d33f178e8/action.yml#L84-L86),
using secret ID `npm_token`. With the default `false`, that input is empty and no npm secret is
passed. No token is added to build arguments, labels, outputs or persisted npm configuration.
The caller must permit package reads. This combined build/publish workflow already requires
`packages: write` on calling jobs, which includes read access; `packages: read` alone fails its
existing static permission check even for `push-mode: none` (see [Why callers have no fork job](#why-callers-have-no-fork-job)).

Copy the committed placeholder `.npmrc` into the dependency stage before installing. Keep the
caller's pinned Node/pnpm setup, manifests and workspace files. Use this install instruction:

```dockerfile
# syntax=docker/dockerfile:1
# In the dependency stage, after copying package manifests and pnpm-lock.yaml:
COPY .npmrc ./
RUN --mount=type=secret,id=npm_token,required=true \
    NODE_AUTH_TOKEN="$(cat /run/secrets/npm_token)" pnpm install --frozen-lockfile
```

This file mount sets `NODE_AUTH_TOKEN` for that command only; the mount is not committed to an
image layer. Never use `ARG`/`ENV` for the token, expand the placeholder into a file, copy the
secret mount, or enable shell tracing / print the token. Package install scripts run with this
credential, so enable auth only for trusted consumer code and dependencies. Keep the existing
same-repository preview boundary; do not widen it to fork PRs or privileged PR events.

Docker's [`env=` secret mount](https://docs.docker.com/reference/dockerfile/#run---mounttypesecret)
requires Dockerfile frontend 1.10.0 or later. The [pinned setup-buildx action](https://github.com/docker/setup-buildx-action/blob/8d2750c68a42422c14e847fe6c8ac0403b4cbd6f/action.yml)
does not pin the BuildKit image or Dockerfile frontend in this workflow. Use the file mount above
as the compatibility pattern. After verifying the consumer's frontend and builder support it,
the equivalent environment mount is:

```dockerfile
RUN --mount=type=secret,id=npm_token,env=NODE_AUTH_TOKEN,required=true pnpm install --frozen-lockfile
```

### CI installs outside Docker

In the consumer's existing CI job, add `packages: read` and set the token only on install steps.
Retain its pinned checkout, Node and pnpm setup before these steps:

```yaml
jobs:
  ci:
    runs-on: ubuntu-24.04
    permissions:
      contents: read
      packages: read
    steps:
      # Keep the existing pinned checkout and Node/pnpm setup here.
      - name: Install dependencies
        run: pnpm install --frozen-lockfile
        env:
          NODE_AUTH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

### Owner setup after first publish

For **each** published package, open its settings and use **Manage Actions access** →
**Add repository** to grant the consumer repositories **Read** access: wiki first, then
tower-apps and iblonda-apps as they adopt the packages. This grant is on each npm package, not
the shared workflow repository or the GHCR image. Workflow token permissions alone do not grant
cross-repository access. GitHub documents this [package access configuration](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility#ensuring-workflow-access-to-your-package)
and [npm authentication with GITHUB_TOKEN](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-npm-registry#authenticating-to-github-packages).
No PAT, inherited secret or organization credential is required.

Verify a clean CI install and an uncached native image install in the consumer after granting
access; offline repository checks cannot prove package authorization or absence of credential
leaks from consumer install scripts. Review logs, image history and provenance without printing
the token. To stop passing it, remove `npm-registry-auth` or set it to `false`.

## Wiki caller (fixed app)

These are jobs to add to the existing caller, after its `ci` job. Keep its existing checks. Pin
`REVIEWED_WORKFLOW_COMMIT` to the full commit that lands these workflows; placeholders below are
documentation, not runnable pins. Start the caller with `permissions: {}` and grant its `ci` job
`contents: read` explicitly. Retain its PR cancellation/main-per-commit concurrency policy.

```yaml
jobs:
  build-meta:
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    permissions:
      contents: read
    outputs:
      number: ${{ steps.meta.outputs.number }}
      date: ${{ steps.meta.outputs.date }}
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0
          persist-credentials: false
      - name: Derive build metadata from the commit
        id: meta
        env:
          SHA: ${{ github.sha }}
        run: |
          [[ "$SHA" =~ ^[0-9a-f]{40}$ ]]
          number="$(git rev-list --count "$SHA")"
          date="$(git show -s --format=%cI "$SHA")"
          [[ "$number" =~ ^[1-9][0-9]*$ ]]
          [[ "$date" =~ ^[0-9T:+-]+$ ]]
          printf 'number=%s\ndate=%s\n' "$number" "$date" >> "$GITHUB_OUTPUT"

  image-main:
    needs: [ci, build-meta]
    if: >-
      ${{ github.event_name == 'push' && github.ref == 'refs/heads/main' &&
          !startsWith(github.event.head_commit.message, 'chore: release') &&
          github.event.head_commit.author.username != 'verbanium-ci[bot]' }}
    permissions:
      contents: read
      packages: write
    uses: verbanium-lab/.github/.github/workflows/image.yml@REVIEWED_WORKFLOW_COMMIT
    with:
      app-name: wiki
      image-name: ghcr.io/verbanium-lab/wiki
      dockerfile: portal/Dockerfile
      context: .
      push-mode: main
      npm-registry-auth: true
      build-args: |
        WIKI_BUILD_NUMBER=${{ needs.build-meta.outputs.number }}
        WIKI_BUILD_DATE=${{ needs.build-meta.outputs.date }}
        WIKI_BUILD_SHA=${{ github.sha }}

  image-preview:
    needs: [ci, build-meta]
    if: >-
      ${{ github.event_name == 'pull_request' &&
          github.event.pull_request.head.repo.full_name == github.repository }}
    permissions:
      contents: read
      packages: write
    uses: verbanium-lab/.github/.github/workflows/image.yml@REVIEWED_WORKFLOW_COMMIT
    with:
      app-name: wiki
      image-name: ghcr.io/verbanium-lab/wiki
      dockerfile: portal/Dockerfile
      context: .
      push-mode: preview
      npm-registry-auth: true
      build-args: |
        WIKI_BUILD_NUMBER=${{ needs.build-meta.outputs.number }}
        WIKI_BUILD_DATE=${{ needs.build-meta.outputs.date }}
        WIKI_BUILD_SHA=${{ github.sha }}

```

The `build-meta` job holds only `contents: read`, so it adds no publication path; the shared
workflow validates its outputs again. In a preview, `github.sha` is the tested merge commit, so
the values describe that commit, matching the preview tag. Pin the checkout action like every
other action. Recipes have exactly two image jobs: a main push (`push-mode: main`) and a
same-repository pull request (`push-mode: preview`). Both grant `contents: read` and `packages: write`. Do not add a
third job for fork pull requests.

### Why callers have no fork job

An earlier recipe had a fork-only `image-fork` job calling `push-mode: none` with only
`contents: read`. The first real caller (tower-apps PR #17) failed with "The nested job 'push' is
requesting 'packages: write', but is only allowed 'packages: none'". The reusable workflow
declares `packages: write` on its publication jobs, and GitHub checks that against the caller
job's grant when it parses the workflow. The check is static: the `if:` condition and `push-mode`
are not evaluated, and a skipped job is still validated. A caller job cannot lower the nested
permissions, so every calling job needs `packages: write`.

The job is also unnecessary for this organization's private repositories. A fork of a private
organization repository cannot exist outside the organization, so pull requests in these
repositories come from same-repository branches and the same-repository condition on the preview
job covers them. Keep that condition; do not widen it to run previews for forks.

A public repository that accepts outside fork pull requests needs a different design. Granting
`packages: write` to a fork-facing job is not acceptable, and a caller-level `packages: write`
grant is required even for build-only calls to this workflow. Follow-up options, not implemented
here:

- a separate build-only workflow, with no jobs that call publishing workflows, run on
  `pull_request` with read-only permissions; or
- a build-only reusable workflow without publication jobs, so no nested job requests
  `packages: write`.

Do not use `pull_request_target` or `secrets: inherit` for either option.

The main `if:` skips a commit whose first line begins `chore: release`, or whose author username
is `verbanium-ci[bot]`. Keep the condition on the caller job so a release metadata commit starts
no image runners. This is an optimization, not an authorization check. If release-please uses
another title or GitHub reports a different author field, verify the event and update the recipe.
Wiki does not need Turbo or a release-please job. Its footer build arguments are supplied as in
the recipe above; the wiki Dockerfile must declare `WIKI_BUILD_NUMBER`, `WIKI_BUILD_DATE` and
`WIKI_BUILD_SHA`, and this workflow does not define that contract.

## Tower caller (affected app matrix)

Use a documented caller step rather than another reusable workflow: installing dependencies,
the package-to-image mapping and smoke services belong to the app repository. Tower's current
`origin/main` catalog pins Turbo 2.11.9 and its app is `@verbanium-lab/tower` at `apps/dashboard`.
The JSON schema below needs verification against that installed CLI before migration; unknown
schema or missing Git base fails instead of quietly skipping images.

After checkout with `fetch-depth: 0` and `persist-credentials: false`, the caller's existing pinned
Node/pnpm setup and `pnpm install --frozen-lockfile`, add the following to its `ci` job. It reads
only local Git data, and has no package-write permission. Main compares with `event.before`; a
PR compares its base SHA with the checked-out merge commit. All referenced commits must exist.

```yaml
- name: Select affected images
  id: affected
  env:
    TURBO_SCM_BASE: ${{ github.event_name == 'pull_request' && github.event.pull_request.base.sha || github.event.before }}
    TURBO_SCM_HEAD: ${{ github.sha }}
  run: |
    [[ "$TURBO_SCM_BASE" =~ ^[0-9a-f]{40}$ ]]
    [[ "$TURBO_SCM_HEAD" =~ ^[0-9a-f]{40}$ ]]
    git cat-file -e "$TURBO_SCM_BASE^{commit}"
    git cat-file -e "$TURBO_SCM_HEAD^{commit}"
    pnpm exec turbo ls --affected --output json > "$RUNNER_TEMP/affected.json"
    python3 - <<'PY'
    import json
    import os
    from pathlib import Path

    data = json.loads((Path(os.environ['RUNNER_TEMP']) / 'affected.json').read_text())
    items = data['packages']['items']
    if not isinstance(items, list) or any(not isinstance(p, dict) or not isinstance(p.get('name'), str) for p in items):
        raise SystemExit('Unsupported turbo ls output')
    affected = {p['name'] for p in items}
    # Explicit allowlist: never turn a package's arbitrary metadata into a publish destination.
    apps = [{'package': '@verbanium-lab/tower', 'app': 'tower',
             'image': 'ghcr.io/verbanium-lab/tower', 'dockerfile': 'Dockerfile', 'context': '.'}]
    selected = [{k: v for k, v in app.items() if k != 'package'} for app in apps if app['package'] in affected]
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        print('matrix=' + json.dumps({'include': selected}, separators=(',', ':')), file=output)
        print('has-apps=' + str(bool(selected)).lower(), file=output)
    PY
```

Expose `steps.affected.outputs.matrix` and `steps.affected.outputs.has-apps` as `ci` job outputs
named `image-matrix` and `has-images`. An initial push with a zero `before` SHA fails explicitly;
the caller must select all known apps for that bootstrap case. Keep Tower's existing
`bash scripts/image-smoke.sh` in `ci` before publishing. When migrating IBLONDA later, preserve
its disposable Postgres, migration, liveness, readiness and non-root checks in a prerequisite
job; the shared builder cannot replace those checks. Run smoke tests before publishing, without
production secrets or an inherited App token.

```yaml
  image-main:
    needs: ci
    if: >-
      ${{ needs.ci.outputs.has-images == 'true' && github.event_name == 'push' &&
          github.ref == 'refs/heads/main' &&
          !startsWith(github.event.head_commit.message, 'chore: release') &&
          github.event.head_commit.author.username != 'verbanium-ci[bot]' }}
    strategy:
      fail-fast: false
      matrix: ${{ fromJSON(needs.ci.outputs.image-matrix) }}
    permissions:
      contents: read
      packages: write
    uses: verbanium-lab/.github/.github/workflows/image.yml@REVIEWED_WORKFLOW_COMMIT
    with:
      app-name: ${{ matrix.app }}
      image-name: ${{ matrix.image }}
      dockerfile: ${{ matrix.dockerfile }}
      context: ${{ matrix.context }}
      push-mode: main
```

Add the wiki preview job (no fork job; see above) with the same `has-images` guard, matrix and
`with` mapping for monorepo PRs, granting `contents: read` and `packages: write`. Add apps to the explicit mapping as the repository gains apps; Turbo includes
dependents affected by shared packages. Validate changes to workspace-wide files in the first
caller run so they cannot unexpectedly produce an empty app matrix.

## Cleanup caller and retention

Call `.github/workflows/ghcr-cleanup.yml` once per package, from a daily main-branch schedule or
a main-branch manual run. The reusable workflow has no schedule itself: the default token in
this public defaults repository is not an organization-wide package administrator. An app
repository's `GITHUB_TOKEN` can manage only packages for which that repository has admin access.
Organization-wide scheduling here requires the `verbanium-ci` App from
[issue 9](https://github.com/verbanium-lab/.github/issues/9); this task does not create the App.

```yaml
name: Registry retention
on:
  schedule:
    - cron: '23 3 * * *'
  workflow_dispatch:
permissions: {}
jobs:
  cleanup:
    permissions:
      packages: write
    uses: verbanium-lab/.github/.github/workflows/ghcr-cleanup.yml@REVIEWED_WORKFLOW_COMMIT
    with:
      package-name: tower
      dry-run: true
    # Optional; omit this entire secrets mapping to use GITHUB_TOKEN.
    # secrets:
    #   app-token: ${{ secrets.GHCR_CLEANUP_TOKEN }}
```

`app-token` is an optional **workflow secret**, not a string input. Once issue 9 defines token
issuance, supply a short-lived installation token from a separate trusted main-only job; never
pass the App private key here. The `production` environment restricted to main owns any stored
credential used to mint it. A downstream caller job cannot attach an environment to a reusable
workflow call. No checkout or caller-provided command runs in the cleanup job.

Both cleanup passes default to dry-run and use `validate: true`. A paginated GitHub API read
protects the newest ten sha-tagged versions independently of release tags. Exclusion patterns
also protect every `v*` and `deployed-*` tag, including versions with both preview and protected
aliases. The preview pass selects `pr-*` older than 14 days; the SHA pass selects other `sha-*`
older than 30 days and asks the action to remove untagged, ghost and orphaned multi-arch children.
Its index traversal must preserve children and attestations referenced by retained indexes.
Unknown tagged versions are not selected. Keep cleanup serialized per package, and confirm
the pinned action's dry-run shows no retained index losing a referenced manifest or attestation.

Before enabling deletion, every digest running in any environment must have a `deployed-*`
protection tag, moved by [`deployed-tag.yml`](#protect-the-deployed-digest). Keep dry-run enabled
until this protection exists. The latest-ten rule alone cannot protect every running digest.

There is a deliberate limit: the action's age filter uses package-version age, **not the time a
PR closed**. An open preview older than 14 days can be selected. This implements issue 8's age
policy; ADR 0009's stronger “14 days after closure” rule needs PR lifecycle tracking in a follow-up.
Also verify how reusing a digest with several SHA aliases affects creation-age retention; the
policy protects at least ten recent sha-tagged versions and all their SHA aliases.

## Protect the deployed digest

Owner decision of 2026-10-28: registry retention for app images (tower, iblonda, landing) is
switched on only after the running digest of each environment carries a `deployed-<env>` tag.
`ghcr-cleanup.yml` already excludes `deployed-*`; `.github/workflows/deployed-tag.yml` moves the tag.

`deploy-coolify.yml` moves this tag automatically after verifying the live commit. For other deploy
paths and every rollback, run this manual workflow with the
digest that now runs. The latest-ten `sha-*` rule protects a digest only while it is recent. An
environment that stays on one digest for weeks would lose it to the 30-day `sha-*` cleanup, and the
next restart, scale-out or rollback would fail to pull. A moved tag releases the previous digest
to normal retention.

Caller: copy this into the app repository as `.github/workflows/deployed-tag.yml`. Pin
`REVIEWED_WORKFLOW_COMMIT` to a reviewed full commit SHA. The calling job grants `contents: read`
and `packages: write`, as the reusable job requests exactly these.

```yaml
name: Deployed tag
on:
  workflow_dispatch:
    inputs:
      image:
        description: Image without tag or digest, e.g. ghcr.io/verbanium-lab/iblonda-web
        required: true
        type: string
      digest:
        description: Deployed OCI index digest, sha256:<64 hex>
        required: true
        type: string
      env:
        description: Environment that runs this digest
        required: true
        type: choice
        options: [dev, rc, prod]
      release:
        description: Optional release tag when the digest matches a GitHub Release
        required: false
        type: string
permissions: {}
jobs:
  deployed-tag:
    permissions:
      contents: read
      packages: write
      deployments: write
    uses: verbanium-lab/.github/.github/workflows/deployed-tag.yml@REVIEWED_WORKFLOW_COMMIT
    with:
      image: ${{ inputs.image }}
      digest: ${{ inputs.digest }}
      env: ${{ inputs.env }}
      release: ${{ inputs.release }}
```

The `image` is a full `ghcr.io/verbanium-lab/...` name without a tag or digest; `digest` is the OCI
index digest that was deployed (the `digest` output of `image.yml`, or the digest in the Coolify
image reference); `env` is `dev`, `rc` or `prod`.

What the workflow does:

- Fails closed unless the image is under `ghcr.io/verbanium-lab/` in lowercase, the digest matches
  `sha256:` plus 64 lowercase hex characters and `env` is one of the three values. The inputs reach
  the validation script through `env`, never through an expression inside `run`. It also requires a
  `workflow_dispatch` on the default branch of a `verbanium-lab` repository, like the cleanup workflow's
  main-only boundary.
- Runs `docker buildx imagetools create --tag <image>:deployed-<env> <image>@<digest>`. This copies
  the manifest by digest: no layers are pulled and the OCI index, with its per-platform manifests,
  provenance and SBOM, is kept.
- Runs `docker buildx imagetools inspect <image>:deployed-<env>` and fails unless the top digest equals
  the input digest. The job summary shows the tag, the expected digest and the tag's digest.
- Creates a GitHub Deployment in the caller repository (`production`, `rc` or `dev`) with `ref` set to
  the release target commit when `release` is supplied and resolves, otherwise the default branch.
  Payload fields: `image`, `digest`, `release`. A success deployment status is recorded with no
  `environment_url` and with `auto_inactive=false`; see
  [Deployment records in a shared environment](#deployment-records-in-a-shared-environment).
- Uses only the job's `GITHUB_TOKEN` with `contents: read`, `packages: write` and `deployments: write`;
  it checks out only the shared retag script from this reusable workflow's own commit
  (`job.workflow_sha`), with credentials disabled, and accepts no secret. The package must grant the
  calling repository write access, as for `image.yml`. Automatic deploys use the same script.
- Serializes moves per image and environment; a newer waiting request replaces an older waiting one.

Not verified offline: that `imagetools create` from a single index source returns an identical
index digest. The check after the move fails the job if it does not. Confirm it in the first real
caller run, then record the evidence in the retention rollout.

## README status block

**Current mode (owner decision 2026-11-01, option C):** no status commits to `main`. Product READMEs
carry a **static** block (links to Deployments, Releases, the site, monitoring and the CI badge) that
never changes; live state comes from GitHub Deployments and Releases. The commit step below runs only
when a caller sets `commit-readme: true` (default `false`), kept for a later option A with a dedicated
App and a ruleset bypass.

Caller repositories that publish releases and move `deployed-*` tags can refresh a Markdown table in
`README.md` between `<!-- status:start -->` and `<!-- status:end -->`. The reusable
`.github/workflows/status.yml` workflow:

- Reads the latest GitHub Release by `published_at` per exact app slug. Accepted tags are
  `<slug>-YYYY.MM.DD-<sha7>` and `<slug>-vMAJOR.MINOR.PATCH`, with optional SemVer prerelease
  (`-rc.1`) and build metadata (`+build.1`). A longer slug such as `iblonda-web-admin` does not
  match `iblonda-web`.
- Resolves `deployed-prod` and `deployed-rc` digests from GHCR, and links each digest to the release
  whose body contains the matching ``Deploy by digest: `<image>@sha256:…` `` line. Otherwise it
  shows a short digest. The iblonda-apps release-please workflow does not add this line, its
  deployed-tag caller passes no release, and the shared deployed-tag workflow's optional `release`
  metadata accepts only legacy tags. SemVer deployments therefore keep the short digest unless
  their release body explicitly records the image and digest; no mapping is inferred from versions.
- Optionally merges a downloaded artifact's `coverage.json` (`slug` → `{unit, e2e}` URL objects) into
  the Coverage column.
- Inserts the native CI badge line when it is absent inside the block. When the block changed, it
  commits `README.md` through the GraphQL `createCommitOnBranch` mutation — signed by GitHub
  (Verified), author `github-actions[bot]`, always the same message
  `chore(status): update README status [skip ci]` with the trailer `Status-Update: automated`. If
  repository rules refuse it, the same commit goes to `bot/readme-status-<run>` with a pull request
  of the same title. The commit starts no workflow (`GITHUB_TOKEN`, `[skip ci]`); callers also add
  `paths-ignore: [README.md]` to the push trigger of their CI.

Grant `contents: write`, `packages: read` and `deployments: read` on the calling job. Add markers to
`README.md` before the first run.

Example for `iblonda-apps`:

```yaml
name: README status
on:
  release:
    types: [published]
  workflow_run:
    workflows: [Deployed tag]
    types: [completed]
  workflow_dispatch:
permissions: {}
jobs:
  status:
    if: >-
      github.event_name != 'workflow_run' ||
      github.event.workflow_run.conclusion == 'success'
    permissions:
      contents: write
      packages: read
      deployments: read
    uses: verbanium-lab/.github/.github/workflows/status.yml@REVIEWED_WORKFLOW_COMMIT
    with:
      apps: >-
        [{"slug":"iblonda-web","image":"ghcr.io/verbanium-lab/iblonda-web"},
         {"slug":"iblonda-admin","image":"ghcr.io/verbanium-lab/iblonda-admin"}]
```

When repository rulesets block bot pushes to the default branch, merge the automation PR or add a
ruleset bypass for `github-actions[bot]` on the status commit message.

## Deploy to Coolify

`deploy-coolify.yml` deploys the main image of one app to its Coolify application (ADR 0009
amendment 2026-10-28; .github#25). Its three jobs:

| Job | Permissions | What it does |
| --- | --- | --- |
| `plan` | none | Validates every input against the run: main push, `image-tags` is `<image>:sha-<this commit>`, `sha7` is this commit, the digest, the Coolify UUID, https URLs under `verbanium.dev` or `iblonda.tv` (product domains on the allowlist), the environment and the App client ID. Later jobs read only its outputs. |
| `record` | none (App token) | Creates the GitHub Deployment with the verbanium-ci App in the caller's environment (`deployment: false`) and hands its id to `deploy` as the `deployment-id` output. |
| `deploy` | `contents: read`, `id-token: write`, `packages: write`, plus a verbanium-ci App token with `deployments: write` | Fails first if a deploy secret is empty, then marks the record `in_progress`, joins the tailnet as an ephemeral `tag:ci` node (Tailscale workload identity), sets `sha256-<hex>` as the Coolify image tag, deploys, waits up to 10 minutes for Coolify, then up to 5 minutes for `verify-url` to report `sha7`. After live verification, moves `deployed-<env>` to the deployed digest, verifies the tag and marks the record `success` with `site-url` as `environment_url`. A failed, cancelled or timed-out job marks it `failure`. Deploy and retag share the app/environment lock (`cancel-in-progress: false`). |

Each deploy has exactly one GitHub Deployment, the `record` job's. Both jobs name the environment
with `deployment: false`: the environment still supplies its secrets and protection rules, but
Actions creates no Deployment of its own. Before this, the `deploy` job's environment created a
second record (`ref` `main`, no description) that got all the statuses, while the App record got
none. The environment URL is therefore on the success status, not on the job.

### Deployment records in a shared environment

Several apps deploy to one environment, e.g. iblonda admin and web both to `production`. GitHub's
default `auto_inactive=true` on a `success` status marks every other Deployment in the environment
`inactive`, so the newer app's deploy hid the other app's live record. Both `deploy-coolify.yml`
and `deployed-tag.yml` therefore post `success` with `auto_inactive=false`, then list the newest
100 Deployments of the environment and mark `inactive` only the older ones whose `payload.image`
equals this image and whose latest status is `success`. Records without a payload image (such as
the old Actions-made ones) and other images stay as they are. A failure to list or inactivate
prints a warning and never fails the job: the tag move and the new record are what count.

`TS_OAUTH_CLIENT_ID`, `TS_AUDIENCE` and `COOLIFY_DEPLOY_TOKEN` are environment secrets of
`production` (main-only branch policy); the verbanium-ci App key is an environment secret (Studio)
or an organization secret (wiki). The calling job must use `secrets: inherit`. Naming the
environment in the reusable job is not enough: without `inherit` GitHub resolves environment
secrets as empty there ([actions/runner#4453](https://github.com/actions/runner/issues/4453)); the
first wiki deploy failed this way (run 41306724863). The deploy job checks the three secrets first
and fails with this explanation. zizmor flags `secrets: inherit`; the caller line carries a
reviewed `zizmor: ignore[secrets-inherit]`.

| Input | Required | Meaning |
| --- | --- | --- |
| `app` | yes | App slug, used in the record, the summary and the concurrency group |
| `image`, `digest`, `image-tags` | yes | Outputs `image`, `digest` and `tags` of `image.yml` (`push-mode: main`) |
| `sha7` | yes | Short commit the live site must report |
| `build-number` | no | Build number for the record; empty when the app has none |
| `coolify-app-uuid` | yes | Coolify application UUID (a repository variable, e.g. `STUDIO_COOLIFY_APP_UUID`) |
| `site-url` | yes | `environment_url` of the record's success status |
| `verify-url` | yes | Fetched after the deploy until it reports `sha7` |
| `verify-json-field` | no | JSON field of `verify-url` holding `sha7` (e.g. `sha` for `/healthz`); empty: the page text must contain `sha7` |
| `environment` | no | `production` (default), `release-candidate` or `dev` |
| `env` | no | `prod` (default), `rc` or `dev`; must match `environment` as `production`/`prod`, `release-candidate`/`rc`, `dev`/`dev` |
| `client-id` | yes | `${{ vars.VERBANIUM_CI_CLIENT_ID }}` |

```yaml
  deploy:
    name: deploy (studio)
    needs: [checks, image-main]
    if: ${{ github.event_name == 'push' && github.ref == 'refs/heads/main' && needs.checks.outputs.studio == 'true' }}
    permissions:
      contents: read # Shared retag script at the reusable workflow commit
      id-token: write # Tailscale workload identity in the deploy job
      packages: write # Protect the digest after live verification
    uses: verbanium-lab/.github/.github/workflows/deploy-coolify.yml@REVIEWED_WORKFLOW_COMMIT
    with:
      app: studio
      env: prod # Optional for production; required as rc/dev for other environments
      image: ${{ needs.image-main.outputs.image }}
      digest: ${{ needs.image-main.outputs.digest }}
      image-tags: ${{ needs.image-main.outputs.tags }}
      sha7: ${{ needs.checks.outputs.sha7 }}
      coolify-app-uuid: ${{ vars.STUDIO_COOLIFY_APP_UUID }}
      site-url: https://studio.verbanium.dev
      verify-url: https://studio.verbanium.dev/healthz
      verify-json-field: sha
      client-id: ${{ vars.VERBANIUM_CI_CLIENT_ID }}
    secrets: inherit # zizmor: ignore[secrets-inherit] environment secrets need it
```

On adoption, update each caller's reviewed workflow SHA and add `contents: read` and
`packages: write` to its calling job. The latter is granted only to the reusable deploy job;
`plan` and `record` keep no token permissions. The package must allow the caller repository to
write, as for the image workflow. No additional secret or separate automatic tag job is needed.
The manual `deployed-tag.yml` boundary stays limited to dispatches on the default branch.

A failed deploy or live verification leaves the previous tag untouched. Checkout, GHCR login,
manifest retag and digest inspection run only after verification succeeds. The script is read from
this reusable workflow's own reviewed commit (`job.workflow_sha`), never from the caller's code.
The existing pinned actionlint needs the same narrow job-context exception as `status.yml`.
If tagging fails after the app is live, the deploy job fails: restore package access or registry
availability, then use the manual workflow with the verified running digest. Keep retention in
dry-run until the first real caller confirms the tag digest matches. To roll back this workflow
change, restore the caller's previous pin and permissions and resume manual tagging after deploys.

The wiki reports the build in the page footer, so it passes `verify-url: https://wiki.verbanium.dev/`
and no `verify-json-field`.

## Verification and recovery

Run the repository check from [CONTRIBUTING.md](../CONTRIBUTING.md). Rejection tests cover action
pinning, build-argument validation and its raw-input boundary, token permissions, PR publication boundaries, malformed digest artifacts, cache writes,
runner inputs, the fork runner fallback, registry login and logout, and cleanup retention. Offline tests cannot prove action input compatibility or registry effects.
In a disposable caller/package, first build `none`, publish both native platforms, inspect the
index's platform descriptors and attestation manifests, and exercise cleanup with protected,
expired and multi-tagged versions in dry-run. Compare candidates with the policy before enabling
deletion. Disable the caller schedule or restore `dry-run: true` to stop future deletion; deleted
image bytes require rebuilding or restoring from another registry and cannot be recovered from tags.

## Release PR merge

`.github/workflows/release-pr-merge.yml` merges the caller's open release-please Release PR
(owner decision 2026-11-01: the Release PR is a technical registration of a release; code is
reviewed in the feature PRs, so the Release PR must not wait for a manual approval).

Each caller has two callers of it, both pinned by the same reviewed commit. The first runs on the
push to `main` that creates or updates the Release PR (its `ci` check is usually still running then);
the second runs when the caller's `CI` workflow finishes on the Release PR branch and does the merge.

`release.yml`, after the release-please job:

```yaml
  release-pr-merge:
    needs: release-please
    permissions:
      checks: read
    uses: verbanium-lab/.github/.github/workflows/release-pr-merge.yml@REVIEWED_WORKFLOW_COMMIT
    secrets:
      VERBANIUM_CI_PRIVATE_KEY: ${{ secrets.VERBANIUM_CI_PRIVATE_KEY }}
    with:
      client-id: ${{ vars.VERBANIUM_CI_CLIENT_ID }}
```

`release-pr-merge.yml` (new file in the caller):

```yaml
name: Release PR merge

on:
  # Runs from the default branch (main) after CI completes on the Release PR branch; it executes no
  # code from that branch and re-checks the PR through the API before merging.
  workflow_run: # zizmor: ignore[dangerous-triggers]
    workflows: [CI]
    types: [completed]
    branches: [release-please--branches--main]

permissions: {}

jobs:
  release-pr-merge:
    if: ${{ github.event.workflow_run.conclusion == 'success' && github.event.workflow_run.head_repository.full_name == github.repository }}
    permissions:
      checks: read
    uses: verbanium-lab/.github/.github/workflows/release-pr-merge.yml@REVIEWED_WORKFLOW_COMMIT
    secrets:
      VERBANIUM_CI_PRIVATE_KEY: ${{ secrets.VERBANIUM_CI_PRIVATE_KEY }}
    with:
      client-id: ${{ vars.VERBANIUM_CI_CLIENT_ID }}
```

### Release modes

Input `release-mode` (string, optional) decides **when** the Release PR is merged. Owner decision
2026-11-27 (infra#412): a release is a batch by default and happens on request.

| Mode | The job merges the Release PR |
| --- | --- |
| `always` (input default) | whenever the checks below pass: today's behaviour. A caller that does not set the input, or that is pinned to a commit from before this input existed, keeps it |
| `on-request` | only when **any** pull request merged into `main` since the last Release PR has the line `- [x] <checkbox-label>` ticked in its description (default label: `Release and deploy to release-candidate after merge`) and its merge commit is contained in the Release PR head; otherwise the Release PR waits for the owner |
| `never` | never: the job writes one line to the run summary and does nothing (no App token is minted); the owner merges every Release PR |

Input `checkbox-label` (string, optional) is the text of that line without the `- [x] ` prefix. It
defaults to `Release and deploy to release-candidate after merge`, so existing callers keep working.
A repository without a release candidate sets it, e.g. `checkbox-label: Release and deploy to production after merge`,
and uses the same text in its pull request template. It must be one line of 1 to 200 characters without
edge spaces; it is read through `env` and matched with `re.escape`.

An unknown value fails the job before the App token is minted. The input is checked and read only in
the first step, through `env`.

A repository opts in to the owner's batch default by moving its pin to a commit that has the input
and adding it to **both** callers (`release.yml` and `release-pr-merge.yml`):

```yaml
    with:
      client-id: ${{ vars.VERBANIUM_CI_CLIENT_ID }}
      release-mode: on-request
```

The same change adds the line to the repository's pull request template, unticked, next to a
comment that says what ticking does (the constant is exactly this text, case and spelling included):

```markdown
- [ ] Release and deploy to release-candidate after merge
```

How `on-request` decides, after every check below has passed (so the description is not even read
for a Release PR that would be refused anyway):

1. It reads one page of the 50 most recently updated closed pull requests into `main` through the API
   and keeps the merged ones. The Release PR branch `release-please--branches--main` of this repository
   is never a candidate; its newest merged pull request marks the last release, and only pull requests
   merged after it can be in the open Release PR. A direct push to `main` is not a pull request and
   cannot ask for a release. No such pull request: the Release PR waits.
2. Of those, the ones whose description has the ticked line on a line of its own ask for the release:
   `- [x]` (or `* [x]`, `[X]`) followed by the exact text, nothing before or after it. Lines inside an
   HTML comment (also an unterminated one), inside a fenced code block (``` or ~~~), inside an
   indented code block, in a quote or in inline code do not count. This is what keeps the template's
   own hint comment, which may quote the line, from ticking it. **Any** such pull request is enough:
   a later merge without the box does not cancel the request, because a release ships everything on
   `main` (owner decision, infra#416).
3. The merge commit of a pull request that asked must be contained in the Release PR head
   (`compare/<merge commit>...<head>` is `ahead` or `identical`). Only the ticked ones are checked,
   newest first, and the search stops at the first contained one; the run summary names that pull
   request. A pull request merged after release-please last updated the Release PR is not in it
   yet; the next CI run on the updated PR decides.
4. The page is not paginated. When it is full (50 entries) and holds no merged Release PR, the last
   release is unknown and older pull requests could be missing: `on-request` fails closed, does not
   merge and leaves the Release PR for the owner; the run summary gives that reason.

The description is read through the API as JSON and matched by a regular expression in Python. It is
never executed, never put into a shell line or an expression, and never written to an output. A
description edited after the merge counts as edited: only people who can edit the pull request can
tick the box, which is the same group that could merge it into `main`.

Dry run of the decision against real pull requests (no merge, no token beyond a read-only login):
read the closed pull requests and the Release PR head with `gh api`, then call
`release_request(closed, repo, "release-please--branches--main", contained)` from the part of the
embedded script above the line `# --- end of the decision logic ---`; the unit tests in
`.github/tests/test_workflows.py` load it the same way.

It merges the PR (squash, through the REST merge endpoint with `sha=<checked head>`) only when all
hold:

- the run is a push to `main` or a `workflow_run` (which GitHub runs on `main`); the job runs in the
  caller's `production` environment;
- exactly one open PR from `release-please--branches--main` in the same repository into `main`,
  not a draft, authored by `verbanium-ci[bot]`;
- every changed file is release metadata — `.release-please-manifest.json`, `CHANGELOG.md`,
  `package.json`, `package-lock.json`, `version.txt` — and in the JSON/text files every changed line
  is a version (`"version": "…"`, a manifest `"<path>": "<semver>"` entry, or a bare semver);
- the required `ci` check run from GitHub Actions on exactly that head SHA is completed with
  `success` (read with the job token, `checks: read`; the App token is used only for the merge).
  While `ci` is still running it exits quietly; the `workflow_run` caller retries when CI ends;
- in `on-request` mode, the release was requested as described above.

GitHub auto-merge is not used: it does not apply the App's ruleset bypass, so a Release PR with
auto-merge on stays `BLOCKED` waiting for an approval (verbanium-templates#79). A direct merge by
the bypass actor is what the `main` ruleset allows.

Otherwise it writes a warning to the run summary and leaves the PR for the owner. GitHub still
refuses the merge unless the required checks of the `ci-required` org ruleset pass on that exact
head; that ruleset has no bypass actors. The `main` org ruleset lists the verbanium-ci App as a bypass actor
in `pull_request` mode (infra `github/repositories.json`), which lets the App merge a PR without
the owner's approval. It does not skip required checks, and it does not allow direct pushes.

Risk: whoever holds the verbanium-ci private key (an organization secret used only by main-branch
jobs in `production` environments) could merge any open PR whose checks pass, without approval.
Mitigations: the key never leaves GitHub Actions secrets, the jobs that read it run only on `main`
behind the environment branch rule, and this workflow checks the PR shape before merging.

Risk of `on-request`: a ticked box in **any** pull request merged since the last release releases
everything on `main` up to the Release PR head, including later pull requests that did not tick it.
That is the intent (a release is a batch), and the Release PR carries only release metadata. When the
page of closed pull requests is full and holds no Release PR, an already released pull request with
the box ticked could be taken for a fresh one, so `on-request` does not merge then; the owner merges
the Release PR by hand.


## Risk low auto-merge

`.github/workflows/risk-low-automerge.yml` merges the pull request identified by `pr-number` directly
(REST squash merge pinned to the evaluated head SHA) only when every guard passes. Unlabeled pull
requests and those with `risk:high` never qualify. No human approval is needed for a qualifying pull
request; a review that requests changes stops the gate (the owner's veto). The merge needs the
verbanium-ci App to be a bypass actor (pull requests only) of the ruleset's pull request rule: GitHub
auto-merge does not apply the bypass, which is why the gate does not use it (same reason as
`release-pr-merge`, .github#37). This workflow does not change branch protection or organization
rulesets.

### Pinning `gate-ref` and the reusable workflow

Callers pin **two** reviewed full commit SHAs from `verbanium-lab/.github`:

| Pin | What it selects |
| --- | --- |
| `REVIEWED_WORKFLOW_COMMIT` on the `uses:` line | The reviewed `risk-low-automerge.yml` workflow definition (caller workflow file on the default branch) |
| `GATE_SCRIPT_COMMIT` passed as input `gate-ref` | The exact commit whose `risk_low_automerge.py` is sparse-checked out and executed |

`gate-ref` is required, has no default, and must be a 40-character lowercase hex Git commit SHA. The
reusable workflow validates it in the plan step and checks out `verbanium-lab/.github` at that ref only
(do not use `github.workflow_sha`: that is the **caller's** workflow commit, so checkout would fail or
run PR-supplied script code on self-call).

Bump `gate-ref` in the caller repository when `risk_low_automerge.py` or its minimum protected-path set
changes on `.github` `main`, after owner review. Bump `REVIEWED_WORKFLOW_COMMIT` when `risk-low-automerge.yml`
or other reusable inputs change. Keep both pins equal only when a single reviewed commit ships both files.

### Caller triggers (no PR-head workflow definition)

Run the caller from the **default branch** workflow file only. Do not use `pull_request`: the workflow
and `protected-paths` input would come from the PR merge commit and a PR could weaken the gate.

Use **`workflow_run`** after caller `CI` succeeds (reads checks on the current head), and/or
**`pull_request_target`** for label and draft lifecycle events. The caller job must not check out or
execute code from the pull request head. Triggers on `pull_request_target`:

`labeled`, `unlabeled`, `synchronize`, `ready_for_review`, `converted_to_draft`, `edited`, `reopened`

Removing `risk:low` or converting to draft re-runs the gate, which then does not merge.

### Required checks and advisory AI review

Configure the caller ruleset so this gate job's check name (for example `Risk low auto-merge / gate`) is
**required** on pull requests that may be merged by the gate. The organization `ai-review` check is
**advisory-only** in branch rules on its own: it does not block merge unless the owner also lists it as
required. The gate still requires both `required-check` (default `ci`) and `ai-review-check` (default
`ai-review`) to be green on the pinned head before merging. A caller may set `ai-review-check: ""`
to disable the AI review requirement; then only `required-check` gates the merge and the job summary
says the requirement is disabled. Protected paths, author and label rules do not change.

### Trust model: what the gate does not prove

- **`risk:low` is the agent's own assessment.** The gate does not check who set the label. A repository
  that uses the gate must keep the human-owned controls: a ruleset that requires the gate check and, for
  anything the owner wants to review, an approving review from a human; bypass actors of the ruleset belong
  to humans only.
- **Check names can be forged by anything that runs PR code with `checks: write`.** CI jobs that execute
  PR code must not have `checks: write`; set `ai-review-app-id` to the real app that publishes the
  reviewer check (do not leave it on the GitHub Actions default once the reviewer is its own app).
- **The merge is pinned to the evaluated head.** The REST merge sends `sha=<head>`; if a push moved
  the head after evaluation, GitHub refuses and the next gate run decides again. Use the `concurrency`
  group in the caller example so runs for one pull request do not overlap.
- **No human approves a `risk:low` pull request.** The label is the agent's own assessment, so the
  remaining controls are the protected paths, the author check, green `ci` and `ai-review`, and the
  owner's veto (a review that requests changes). Review threads are not checked by the gate.

### App token permissions (merge)

The workflow mints a verbanium-ci installation token with `permission-contents: write` and
`permission-pull-requests: write`, then calls the REST merge endpoint.
**Verified on the first live caller run (engine-apps#32):** with `permission-contents: read` the
GraphQL auto-merge mutation fails with "Resource not accessible by integration"; merging needs
`contents: write`. The App already holds that permission
(`release-pr-merge` uses it). The job token for reading checks stays `checks: read`; the gate
executes no pull request code.

### Guards

- label `risk:low` present and label `risk:high` absent;
- not a draft; base branch matches `base-branch` (default `main`); head branch in the same repository;
- author is the configured `agent-bot-id` (numeric GitHub user id; empty denies all bots), or appears in
  `allowed-authors` as `login|Type` pairs matched on both fields;
- changed paths include current and previous filenames (renames and deletions); if the files API list
  reaches 3000 entries or the changed-file count is unknown, the gate refuses auto-merge;
- no changed path matches the **minimum** protected globs baked into `risk_low_automerge.py` (callers
  cannot remove these) union any extra globs in `protected-paths` (default empty);
- the latest GitHub Actions check run per name (by `started_at` and `id`) for `required-check`
  (default `ci`, `actions-app-id` default `15368`) and `ai-review-check` (default `ai-review`,
  `ai-review-actions-app-id` default `15368` for non-Actions reviewers; an empty `ai-review-check`
  skips this requirement) completed successfully on the pinned PR head.

Baked-in minimum protected paths (always enforced): `.github/**`, `**/CODEOWNERS`, `CODEOWNERS`,
`justfile`, `lefthook.yml`, `**/.sops.yaml`, `**/secrets/**`, `package.json`, `pnpm-lock.yaml`,
`pnpm-workspace.yaml`, `Dockerfile*`, `**/Dockerfile*`.

When guards pass and no review requests changes, the workflow squash-merges with the REST endpoint on
the PR head SHA decided at evaluation time. A new push needs a fresh gate run. When guards fail, it
only writes a notice and merges nothing; a refused merge fails the job.
PR file names and API error text are neutralized before `::notice::` / `::error::` and the job summary.

Pin the reusable workflow by reviewed commit. The job uses the caller `production` environment and
organization secret `VERBANIUM_CI_PRIVATE_KEY`; checks are read with the job token, auto-merge is
performed with the App token.

### Caller example

```yaml
name: Risk low auto-merge

concurrency:
  group: risk-low-automerge-${{ github.event.pull_request.number || github.event.workflow_run.pull_requests[0].number || github.run_id }}
  cancel-in-progress: false

on:
  pull_request_target: # zizmor: ignore[dangerous-triggers]
    types:
      - labeled
      - unlabeled
      - synchronize
      - ready_for_review
      - converted_to_draft
      - edited
      - reopened
  workflow_run: # zizmor: ignore[dangerous-triggers]
    workflows: [CI]
    types: [completed]

permissions: {}

jobs:
  risk-low-automerge:
    if: >-
      github.event_name == 'pull_request_target' ||
      (github.event_name == 'workflow_run' && github.event.workflow_run.conclusion == 'success' &&
       github.event.workflow_run.head_repository.full_name == github.repository)
    permissions:
      checks: read
      contents: read
    uses: verbanium-lab/.github/.github/workflows/risk-low-automerge.yml@REVIEWED_WORKFLOW_COMMIT
    secrets:
      VERBANIUM_CI_PRIVATE_KEY: ${{ secrets.VERBANIUM_CI_PRIVATE_KEY }}
    with:
      client-id: ${{ vars.VERBANIUM_CI_CLIENT_ID }}
      gate-ref: GATE_SCRIPT_COMMIT
      pr-number: >-
        ${{ github.event_name == 'pull_request_target' && github.event.pull_request.number ||
            github.event.workflow_run.pull_requests[0].number }}
      agent-bot-id: "341351550"
```

Do not add a checkout step in this caller job. Re-run on `workflow_run` after `CI` completes so
`required-check` and `ai-review-check` are green on the current head. Pin `agent-bot-id` to the
dispatch agent's numeric user id. Add repository-specific extra globs only through `protected-paths`
when needed (optional). Offline tests cover `risk_low_automerge` path matching, minimum protected
paths, renamed files, check-run selection and `decide`; they do not prove live auto-merge or ruleset
behavior on the caller repository.

### Dependency updates

Input `mode: dependencies` (default `risk-low`) switches the decision to Renovate pull requests
(verbanium-lab/infra#355). The risk:low rules do not apply in this mode; the merge, the pin to the
head SHA and the requested-changes veto are the same. Every rule must hold, otherwise nothing merges:

- **Author**: user id equals `dependency-bot-id` and type is `Bot` (Renovate app
  `verbanium-lab-renovate[bot]`, id `348239511`). An empty `dependency-bot-id` denies everything.
- **Labels**: `dependency-label` (default `deps:automerge`) is present and `risk:high` is absent.
  Renovate sets the label itself (see below); the gate does not decide which updates are routine.
- **Draft, base branch, head repository, file inventory**: as in risk:low (not a draft, base is
  `base-branch`, head in this repository, the changed-file count is known, matches the list and the
  list is not truncated; a `..` path refuses).
- **Files**: every changed file must be on the allow-list and have status `modified` (an added,
  removed or renamed file refuses):

  | File | Rule |
  | --- | --- |
  | `package.json`, `**/package.json`, `pnpm-lock.yaml`, `pnpm-workspace.yaml` | any change |
  | `.github/workflows/*.yml` | every added or removed line is a `uses:` line |
  | `Dockerfile*`, `**/Dockerfile*` | every added or removed line is a `FROM` line or a `COPY --from=` line |

  Any other file refuses. The line rules read the `patch` of the files API; a workflow or Dockerfile
  entry without a patch (too large, binary) refuses, as does a patch with control characters. The
  gate also requires the removed and added lines to pair up: for a `uses:` line only the version
  (`@ref` and the trailing comment) may differ, so a new step or another action refuses; for a
  `FROM` or `COPY --from=` line only the `@sha256:` digest may differ, so a tag change, a new stage or
  a changed copy path refuses. This is stricter than "every line is a `uses:` line", on purpose.
- **Check**: the latest `required-check` run (default `ci`) succeeded on the head SHA. The AI review
  check is not part of this mode.
- **Veto**: a review that requests changes stops the gate, as in risk:low.

The baked-in protected-path list (`MINIMUM_PROTECTED_PATTERNS`) is **not** applied in this mode, and
`protected-paths` and `allowed-authors` are ignored. The list names `package.json`, the lock files,
Dockerfiles and `.github/**`, exactly the files a dependency update changes, so applying both would
refuse every update. The allow-list replaces it and is narrower: a path outside it refuses. A
dependency update is third-party code entering the build; the controls are the author id, the
label rule in the Renovate config of the repository (the gate does not check who set the label),
the line checks, green `ci` and Renovate's `minimumReleaseAge`.

Caller (default branch only, same triggers and no checkout as in the risk:low example). Use a
separate workflow file and concurrency group so it does not overlap the risk:low caller:

```yaml
jobs:
  dependency-automerge:
    permissions:
      checks: read
      contents: read
    uses: verbanium-lab/.github/.github/workflows/risk-low-automerge.yml@REVIEWED_WORKFLOW_COMMIT
    secrets:
      VERBANIUM_CI_PRIVATE_KEY: ${{ secrets.VERBANIUM_CI_PRIVATE_KEY }}
    with:
      client-id: ${{ vars.VERBANIUM_CI_CLIENT_ID }}
      gate-ref: GATE_SCRIPT_COMMIT
      pr-number: >-
        ${{ github.event_name == 'pull_request_target' && github.event.pull_request.number ||
            github.event.workflow_run.pull_requests[0].number }}
      mode: dependencies
      dependency-bot-id: "348239511"
```

Renovate side (`renovate.json` of the caller repository):

- `minimumReleaseAge`: `3 days` for every update. This is the main defence against a compromised
  release, which is usually pulled within a day or two.
- A `packageRules` entry that adds the label `deps:automerge` only to: minor and patch updates of
  dev tooling (`@biomejs/biome`, `vitest`, `typescript`, `@types/*`, `lefthook`, `@playwright/test`),
  GitHub Actions updates (pinned by digest), Docker image digest updates (not tag changes) and lock
  file maintenance. Payload, Next, the Node runtime, major updates and anything that changes what
  runs in production get no label and stay with the owner.
- Keep the schedule window (before 12:00 on Monday, Asia/Tbilisi).

Bump `gate-ref` and `REVIEWED_WORKFLOW_COMMIT` in the caller as for risk:low. Offline tests cover the
decision (`DependencyModeTests` in `.github/tests/test_risk_low_automerge.py`); they do not prove a
live merge or the ruleset behaviour on the caller repository.

## Browser suites

`.github/workflows/browser.yml` runs a site's Playwright suites inside the container image that
matches the Playwright of `@verbanium-lab/browser-testing` (verbanium-lab/infra#337, part of the
browser CI epic verbanium-lab/infra#338). The runner image carries no browsers or system libraries,
so the job has no apt step and no `playwright install`: the image has the browsers of exactly the
installed Playwright version. Callers pin the workflow by reviewed commit, like the others.

Two jobs:

1. `image` (light, no container) installs only the selected package and runs
   `pnpm --filter <package-filter> exec browser-testing image`. Its output `tag` is
   `mcr.microsoft.com/playwright:v<version>-noble`. A job's `container.image` is read before the
   job's own steps run, so the tag has to come from an earlier job. The step accepts only a tag of
   that shape on `mcr.microsoft.com`, so a package (or a pull request that edits one) cannot make
   the next job run an arbitrary image.
2. `browser` runs in that image with `--init --ipc=host` (Playwright's advice for Chromium in a
   container). It installs the repository's dependencies, checks that the installed Playwright
   version equals the image's, runs `stub-command` and then `stack-command`, and uploads artifacts.

It works for `pull_request`, `push` and `merge_group`: it reads nothing from the event except the
fork check below.

### Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `package-filter` | required | pnpm filter of the package that depends on `@verbanium-lab/browser-testing` and runs the specs |
| `stub-command` | empty | Shell command of the suite against a stubbed backend. Empty: skipped |
| `stack-command` | empty | Shell command of the full-stack suite. Runs after `stub-command`, also when it failed. Empty: skipped |
| `postgres` | `false` | Start a disposable Postgres service |
| `postgres-image` | empty | Image pinned by digest; required when `postgres` is true |
| `postgres-user`, `postgres-password`, `postgres-db` | `postgres` | Disposable, synthetic values (not secrets) |
| `postgres-port` | `5432` | Port Postgres listens on inside its container |
| `node-version-file` | `.node-version` | Node.js version file for `actions/setup-node` |
| `job-name` | `browser` | Name of the `browser` job |
| `artifact-prefix` | `browser` | Artifact name prefix; use one per call |
| `results-path` | `test-results/` and `playwright-report/` | Paths uploaded when the job fails |
| `screenshots-path` | `test-results/screenshots/` | Paths uploaded on every run that is not cancelled |
| `runs-on` | `ubuntu-24.04` | Runner label of the `browser` job |
| `runs-on-image` | `ubuntu-24.04` | Runner label of the `image` job |
| `timeout-minutes` | `30` | Timeout of the `browser` job (the `image` job has 15) |

Secret `npm-token` is optional: it reads `@verbanium-lab/*` from GitHub Packages. Without it the
job's own `GITHUB_TOKEN` is used, which needs `packages: read` in the caller job and the package's
"Manage Actions access" to include the caller repository (the consumer standard in the wiki,
`content/system/shared-packages.md`). The token reaches only the two install steps, through pnpm's
`pnpm_config__auth`, never the suite commands. The commands run from the repository root through
`bash -eo pipefail -c`, so they can chain (`pnpm run build && pnpm run test:browser`) or call
`pnpm --filter`. Paths of `results-path` and `screenshots-path` are relative to the repository root
(`apps/web/test-results/` for an app in `apps/web`); avoid `**` patterns, which walk `node_modules`.
`defineBrowserConfig` writes to `test-results` and keeps traces on failure.

### Runners

Use the same variables as the other workflows (see [Runners](#runners)). The browser job goes to the
heavy pool, the tag job to the light one:

```yaml
      runs-on: ${{ vars.CI_RUNS_ON_HEAVY && fromJSON(vars.CI_RUNS_ON_HEAVY) || 'ubuntu-24.04' }}
      runs-on-image: ${{ vars.CI_RUNS_ON && fromJSON(vars.CI_RUNS_ON) || 'ubuntu-24.04' }}
```

Both jobs ignore these labels for a fork pull request and run on `ubuntu-24.04`: fork code never
reaches a self-hosted runner. Fallback during a bench incident: delete the variables, or set them to
`"ubuntu-24.04"`, then cancel and re-run queued runs (runbook `ci-runners`). The container image is
the same on hosted runners, which have Docker.

### Postgres and container networking

Inside a job container the runner puts the job container and its service containers on one Docker
network. The service is reached by its label, **`postgres`**, on the port Postgres listens on
(`postgres-port`); `localhost` and `127.0.0.1` are the job container itself, and published `ports:`
are not used. So the commands get the address in the job environment:

| Variable | Value with `postgres: true` |
| --- | --- |
| `DATABASE_HOST` | `postgres` |
| `DATABASE_PORT`, `DATABASE_USER`, `DATABASE_PASSWORD`, `DATABASE_NAME` | the `postgres-*` inputs |
| `DATABASE_URL` | `postgresql://<user>:<password>@postgres:<port>/<db>` |

All are empty when `postgres` is false. `postgres-port` also sets `PGPORT` of the service, so a site
whose scripts expect another port keeps it. A site whose scripts accept only `127.0.0.1` (the
IBLONDA database checks take `127.0.0.1:54329` today) must read `DATABASE_HOST` first: that is a
change in the caller's scripts, not in this workflow.

Why a service and not the host network: the runner refuses a custom `--network` for a job container,
and running Chromium on the host again needs the apt step this workflow removes. Postgres inside the
Playwright image would need apt as well. The service container costs one image pull and starts in
parallel with the job container.

An empty `image` starts no service; that is how `postgres: false` works. The first step of the job
fails when `postgres` is true and `postgres-image` is empty or has no `@sha256:<64 hex>` digest. This
relies on runner behaviour that needs a real run (see below).

zizmor reports `unpinned-images` for both `container.image` and the service image, because each is
a dynamic expression. Both lines carry a reviewed `# zizmor: ignore[unpinned-images]`. The Postgres
image is checked for a digest by the first step. The Playwright tag is allow-listed to
`mcr.microsoft.com/playwright:v<version>-noble` and compared with the installed Playwright version, but
it is a tag, not a digest. Follow-up: export a digest from `@verbanium-lab/browser-testing` (0.2.0)
and pin the container by digest, then drop the ignore.

### Caller example

```yaml
name: CI

on:
  pull_request:
  push:
    branches: [main]
  merge_group:

permissions: {}

jobs:
  browser-stub:
    name: browser stub
    permissions:
      contents: read
      packages: read
    uses: verbanium-lab/.github/.github/workflows/browser.yml@REVIEWED_WORKFLOW_COMMIT
    with:
      runs-on: ${{ vars.CI_RUNS_ON_HEAVY && fromJSON(vars.CI_RUNS_ON_HEAVY) || 'ubuntu-24.04' }}
      runs-on-image: ${{ vars.CI_RUNS_ON && fromJSON(vars.CI_RUNS_ON) || 'ubuntu-24.04' }}
      package-filter: '@verbanium-lab/example-web'
      job-name: browser
      artifact-prefix: browser-stub
      stub-command: pnpm --filter @verbanium-lab/example-web run build && pnpm --filter @verbanium-lab/example-web run test:browser
      results-path: apps/web/test-results/
      screenshots-path: apps/web/test-results/screenshots/

  browser-stack:
    name: browser stack
    needs: browser-stub
    permissions:
      contents: read
      packages: read
    uses: verbanium-lab/.github/.github/workflows/browser.yml@REVIEWED_WORKFLOW_COMMIT
    with:
      runs-on: ${{ vars.CI_RUNS_ON_HEAVY && fromJSON(vars.CI_RUNS_ON_HEAVY) || 'ubuntu-24.04' }}
      runs-on-image: ${{ vars.CI_RUNS_ON && fromJSON(vars.CI_RUNS_ON) || 'ubuntu-24.04' }}
      package-filter: '@verbanium-lab/example-web'
      job-name: browser
      artifact-prefix: browser-stack
      postgres: true
      postgres-image: postgres:REVIEWED_VERSION@sha256:REVIEWED_DIGEST
      postgres-user: example
      postgres-db: example
      stack-command: pnpm run e2e:process
      results-path: apps/web/test-results/
      screenshots-path: apps/web/test-results/screenshots/
```

The check name of a called job is `<caller job name> / <job-name>`, so it stays stable while the
caller keeps the job name and `job-name`. Put an aggregate gate (like the `ci` job) behind these
jobs and require only that. The suites are separate calls here because they need different
services; one call with both commands also works when they share a configuration. A job container
is a fresh checkout, so a suite that needs a build runs it in its command.

### Not verified offline

Checked offline: the workflow's shell steps (input checks, tag allowlist, version match) run against
a fake `pnpm`, and the validator pins the job shape (see [CONTRIBUTING.md](../CONTRIBUTING.md)).
These need a real run:

- **Container start on the bench runners:** Docker in the runner VM, `--init --ipc=host`, the
  workspace and `RUNNER_TOOL_CACHE` mounts, and `git`, `actions/checkout` and `actions/setup-node`
  inside the Playwright image (checkout falls back to an archive download when `git` is missing,
  and then `.git` is absent). `actions/setup-node` uses the runner's tool cache; a Node version
  that is not in it is downloaded, which is slow on bench-01's link.
- **Image pull through the registry cache** (verbanium-lab/infra#336): a Docker daemon mirror covers
  Docker Hub only, so the cache has to be set up for `mcr.microsoft.com` (or the image name needs a
  prefix). This workflow passes the tag as the package prints it. If infra#336 needs a prefix, add
  an optional input then.
- **An empty service `image` starts no service.** The workflow syntax reference does not say so. If
  a real run refuses it, split the job in two (with and without the service) or always start the
  service.
- **pnpm setup:** the corepack path against the `npm install --global` path (Node 25 and later do
  not ship corepack) on the repositories' Node version, and `pnpm install --filter` with
  `--frozen-lockfile` for the tag job.
- **Action pins:** `actions/setup-node` (v7.1.0, `949feb24…`) is copied from IBLONDA's `ci.yml` and
  was not re-verified against the vendor tag; `actions/checkout` and `actions/upload-artifact`
  reuse the pins of `image.yml`.
- **`PGPORT` in the Postgres image** and the output format of `playwright --version`
  (`Version <x.y.z>`, as IBLONDA's `awk '{print $2}'` reads it).
- The image tag is a mutable tag, not a digest: the package owns it and the workflow checks only
  its shape. Revisit if Playwright images are re-published under the same tag.
