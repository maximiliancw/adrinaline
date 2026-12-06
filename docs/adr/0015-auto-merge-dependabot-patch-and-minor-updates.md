---
status: accepted
date: 2026-12-06
scope: [.github/dependabot.yml, .github/workflows/dependabot-automerge.yml]
relates-to: [6, 7]
---
# Auto-merge Dependabot patch and minor updates

## Context and Problem Statement

Dependabot opens dependency pull requests, but the `main` ruleset requires an up-to-date branch
(`strict_required_status_checks_policy`). Dependabot's default `rebase-strategy: auto` rebases only
on conflict, so a pull request that is merely behind `main` never becomes mergeable. Four pull
requests sat green and unmergeable for up to six days. Rotting updates turn into big-bang upgrades,
and every stale pull request re-runs the full gate each time it is touched.

The obvious fix, a merge queue, removes the up-to-date requirement entirely, but it needs `ci.yml`
to also run on `merge_group` and a base-ref fallback for `cz check --rev-range` and
`adr check --diff`, both of which read `github.base_ref` (empty on `merge_group`). That is
disproportionate for a solo repository with a handful of pull requests a week.

## Considered Options

- Keep the manual rebase: comment `@dependabot rebase` on each stale pull request and merge by hand
- Merge queue, dropping the up-to-date requirement
- Auto-merge patch and minor updates, keep majors for a human, and rebase behind pull requests from
  a scheduled job

## Decision Outcome

Chosen: auto-merge patch and minor updates. `dependabot.yml` groups each ecosystem by update type,
so a major bump cannot hold a batch hostage and arrives as its own pull request; `cooldown` delays
a new version by a week, so a malicious release yanked within days never produces a pull request.
`dependabot-automerge.yml` enables GitHub auto-merge for `version-update:semver-patch` and
`version-update:semver-minor` only, gated on the pull request author.

There is no automatic rebase, and that is a deliberate retreat. A scheduled job calling
`gh pr update-branch --rebase` was built and removed: it strips Dependabot's commit signature, so
`dependabot/fetch-metadata` refuses to proceed and auto-merge can never be enabled, and the commit
it pushes is attributed to `github-actions[bot]`, so the resulting `pull_request` run concludes
`action_required` with no jobs. A pull request that falls behind is rebased by commenting
`@dependabot rebase` as the maintainer, which keeps the signature and triggers CI normally.

### Consequences

- A patch or minor update lands without the maintainer as long as `main` has not moved since the
  pull request opened. A major still costs one review.
- A pull request that falls behind `main` needs one `@dependabot rebase` comment. This is the
  residual manual step, and it is the price of the ruleset's up-to-date requirement without a
  merge queue. The merge queue would remove it; the REST API refuses to configure one with
  `rebase` as the merge method, so it would have to be set in the UI.
- The merge runs as `GITHUB_TOKEN` and fires no `push` event, so `release.yml` does not run for it.
  Harmless while Dependabot's commit prefix stays `build:` or `ci:`, which warrant no bump; a
  Dependabot pull request carrying a `fix:` commit would be released silently never.
- Auto-merge is a second way for code to reach `main` without a human. It is bounded by the same
  gate as any other pull request and by `cooldown`, but a compromised upstream release that
  survives a week and passes the gate does land unattended.
