---
status: accepted
date: 2026-12-12
tags: [release]
scope: [.github/workflows/release.yml, release-please-config.json, .release-please-manifest.json]
relates-to: [6, 7]
supersedes: [6, 7]
---
# Release through a release PR

## Context and Problem Statement

Every push to `main` started a release run that waited for an approval in the `release` environment (ADR 0007). A forgotten approval held the `release` concurrency slot and silently blocked every later release (#119). The tag was pushed before steps that can fail, so an outside outage left a half release whose recovery needed re-runs that each job had to survive (#120–#123).

## Considered Options

- Keep tag-on-push with environment approval and patch each failure mode
- A release PR maintained by release-please; merging it releases

## Decision Outcome

Chosen: a release PR maintained by release-please (`release-type: simple`, draft releases, `force-tag-creation`). Every push to `main` opens or updates the release PR from Conventional Commits. Merging it is the maintainer's single approval and replaces PyPA's recommended environment approval: release-please creates the tag and a draft GitHub Release, then CI builds, attests, publishes to PyPI via trusted publishing, attaches the SBOM and provenance, and publishes the release last. A private GitHub App, installed on this repository only, provides one-hour tokens; the `v*` tag ruleset allows only that App to create tags. hatch-vcs still reads the version from the tag; `version.txt` and `CHANGELOG.md` are release-please's records.

### Consequences

- No release run ever waits; ordinary merges never block a release.
- A failed release is repaired with "Re-run failed jobs"; a full re-run does nothing.
- The release PR is never auto-merged; normal PRs keep auto-merge on green CI.
- `CHANGELOG.md` exists again, written by release-please.
- Two repository secrets hold the App's ID and private key.
