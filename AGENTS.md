# AGENTS.md — Shared Addons Repo Guide

## What Odoo Shared Addons does

Odoo Shared Addons holds reusable Odoo features used across tenant workspaces, including sign-in, record links, and shared runtime support.
Tenant-specific business behavior stays in tenant repositories; workspace assembly belongs to Odoo Devkit.
Evidence: [README.md](README.md#addon-inventory).

## Direction and Execution

Read the Director's [overall DIRECTION.md](https://github.com/cbusillo/direction/blob/HEAD/DIRECTION.md)
first. This repository has no separate `DIRECTION.md`; the overall direction
owns priorities, stop boundaries, and how pull requests land.

Use the maintained [executing loop](https://github.com/cbusillo/codex-skills/blob/main/skills/references/executing-loop.md)
for issue claims, isolated worktrees, implementation, and closeout, and
[reviews by another model](https://github.com/cbusillo/codex-skills/blob/main/skills/references/model-review.md)
to decide when a review is needed and how to weigh its findings.

`AGENTS.md` is the only agent-instruction filename. Addon guides inherit this
file and add only addon-specific guidance.

## Scope

- Reusable shared addons only.
- Shared test support and shared infrastructure addons that still belong in the
  addon layer.

## Do Here

- Keep dependencies tenant-agnostic.
- Keep addon-level docs and tests close to the addon they describe.
- Write Python and Odoo JavaScript in the shared
  [Python and Odoo style](https://github.com/cbusillo/codex-skills/blob/HEAD/skills/references/python-odoo-style.md).

## Shared Code Is Built Here

The Director's decision on [#419](https://github.com/cbusillo/odoo-shared-addons/issues/419):

- Code a second product would want (CM, OPW, TK, launchplane-next) is built
  here, behind an extension point. Each product plugs in its own specifics, the
  way products register code types with `direct_scanner`.
- Prove it on a product before it lands: that product's draft PR pins this
  repository's branch commit, so the product's preview runs it on real data.
  Then land it here, and the product takes it through its normal pin update.
- Keep `main` ready for every product to take, because products pin it whole. A
  change that still needs a hands-on test stays in its pull request until it
  passes. A test of a device nobody uses yet holds only that device.
- Every Client whose release picks up a change reads its Client test notes word
  for word. Write steps any Client can follow on their own Testing site, with
  made-up examples and nothing from one Client: no name, person, preview or
  data. Otherwise write "Nothing for the Client to test: <reason>".
- Never copy shared code into a product, not even as a temporary prototype.
- A product seat that needs shared work files the issue here. If the
  shared-layers seat hasn't picked it up within 30 minutes, the product seat
  may launch the shared builder itself. The shared-layers seat still reviews
  before it lands here, and the product's preview-by-pin never waits on that
  review.

## Docs Routing

- This repo does not own a local `@docs` tree. Do not point addon guidance at
  `@docs/...` paths unless the owning workspace explicitly provides that alias.
- Keep reusable addon guidance in the addon guide itself, or name the owning
  repo/workspace when the authoritative docs live outside this repo.

## Tests

- Use [`.github/github.json`](.github/github.json) for validation gates and the
  [shared addon-CI guide](https://github.com/cbusillo/odoo-devkit/blob/main/docs/tooling/addon-ci.md)
  for the CI runner contract. For `qualityGate.test.local`, `ADDON_TEST_ROOT`
  must contain selected owned addon directories.
  Keep `addonOdoo` for validation by the pinned action; the action runs the
  runner with its workflow inputs.
- Auth/ACL/settings changes select the changed addon's full modules and all
  affected callers. Shared transaction/test-support changes select the full
  covering modules in every affected consumer addon.
- Follow the shared [Tests rules](https://github.com/cbusillo/codex-skills/blob/main/instructions/global.md#tests).
- Odoo runs only the `test_*` modules that `tests/__init__.py` exposes. Wire a
  new test module through `expose_subdirectory_tests` or an explicit import, and
  confirm that the run log counts it.

## Do Not Do Here

- Do not add tenant-specific wrappers, menus, or rollout notes.
- Do not treat this repo as the owner of runtime env/config authority.
- Do not reintroduce shared DX/runtime/bootstrap docs that belong in
  `odoo-devkit`.

## Related Repos

- Keep non-secret workflow facts and validation routing in
  [`.github/github.json`](.github/github.json).
- `odoo-devkit` owns workspace assembly and local runtime tooling.
- `launchplane` owns canonical runtime env truth, release tuples, and
  promotion/deploy orchestration.
- Tenant repos own tenant-specific addons and docs.
