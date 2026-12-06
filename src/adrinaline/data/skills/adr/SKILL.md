---
name: adr
description: Record, find and respect Architecture Decision Records (ADR, decision record, docs/adr) with the `adr` CLI. Use before changing architecture, adding a dependency, changing a public interface, data format or security control, and whenever a task touches files governed by an ADR.
compatibility: requires the adr CLI and git
license: MIT
metadata:
  version: "{version}"
---

# Architecture Decision Records with `adr`

ADRs are Markdown files in the repository (usually `docs/adr/NNNN-slug.md`) with YAML frontmatter. `adr` manages them. Every command accepts `--json`; prefer it when parsing. An installed copy of this skill goes stale after you upgrade adr: reinstall it with `adr skill --install DIR` (or `npx skills update`, or update the plugin, if you installed it that way). Details: `references/frontmatter.md`.

## At the start of a task

1. Run `adr prime` to see the decisions in force.
2. Run `adr instructions --json` and follow what comes back. It names the next action (`init`, `new`, `accept` or `review`), the exact command, the body template, the number that would be allocated, the ADRs in force for the files you are changing, and the project's rules. Do not guess the next step.
3. Before editing a file, run `adr for <path>` and follow the ADRs it lists. Use `adr show N` to read a whole decision.

If a command fails with `no-adr-dir` (exit 3), ask the user before running `adr init`; `adr init --agents` also adds the `adr prime` line to `AGENTS.md` and installs this skill.

## Statuses

`proposed`, `accepted`, `rejected`, `deprecated`, `superseded`. `adr new` makes `proposed`; `adr accept N` and `adr reject N` act on proposed; `adr deprecate N` acts on accepted; `adr new "…" --supersedes N` (or `adr supersede OLD --by NEW`) makes an accepted ADR `superseded`. `--supersedes` on a non-accepted ADR needs `--force`.

## When to write an ADR

Write one for decisions that are expensive to reverse: architecture, frameworks and dependencies, data formats and storage, public interfaces, security and compliance controls. Do not write one for routine implementation choices.

## Writing, accepting, reviewing

`adr instructions new`, `adr instructions accept N` and `adr instructions review N` return the exact command, the body template and the rules; follow them and do not improvise flags. New ADRs start as `proposed`, and only a human accepts them, so ask before `adr accept N`. Never rewrite the decision of an accepted ADR: replace it with `--supersedes N` or change part of it with `--amends N`. Record a review with `adr review N --until YYYY-MM-DD` only after the human confirms the decision still holds; never record a review you did not do.

## Citing decisions in commits

End the commit message with a trailer naming the ADRs the change follows: `ADR: N`, or `ADR: 3, 7` for several. A change to files an ADR governs that follows none of them gets `ADR-Exempt: reason` instead. `adr check --diff <base>` warns `uncited-change` for governed commits without either and lists exemptions as `exempt-change` notes; `adr trace N` lists the commits citing an ADR.

## Foreign ADRs

ADRs written in another format (adr-tools, MADR 2–4, a team's own header) are read in place: `adr list --json` shows them with `"format": "foreign"` and `adr check` warns `foreign-format`. They are read-only. Never convert them by hand; run `adr import` (a dry run), show the plan and ask the human before `adr import --write`. When `check` names a field it could not read, ask the human for the value and add that frontmatter key to the file. A date-named file (`20210101-use-x.md`) gets a provisional number, shown by every command but not stable until `adr import`: do not cite it in an `ADR:` trailer.

## Before finishing

Run `adr check` (`--fix` repairs mechanical findings). Fix every error it reports.

## If check fails

Exit codes: 1 `check` found problems, 2 usage error, 3 domain error (e.g. `not-found`, `invalid-transition`, `no-adr-dir`). Errors fail `check`; warnings fail it only with `--strict`; notes never do. With `--json`, `check` prints `{"ok": bool, "findings": [...]}` and other failures `{"error": {"code": "...", "message": "..."}}`.
