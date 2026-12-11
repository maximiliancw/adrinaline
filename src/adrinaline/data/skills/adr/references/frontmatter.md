# ADR reference

File: `NNNN-slug.md` in the ADR directory. YAML frontmatter, then a body whose first `# ` heading is the title (required). Number and slug live only in the filename.

Files in another format (adr-tools, MADR 2–4, a custom header) are read in place as foreign ADRs: read-only, `"format": "foreign"` in JSON, `foreign-format` from `adr check`. `adr import` converts them; never convert them by hand.

```yaml
---
status: proposed            # required
date: YYYY-MM-DD            # required, date of the last status change
decision-makers: [Jane Doe] # optional
consulted: []               # optional
informed: []                # optional
tags: [storage]             # optional
scope: ["src/db/**"]        # optional, globs relative to the repository root (`adr scope N`)
review-by: YYYY-MM-DD       # optional, when to revisit the decision
reviewed: YYYY-MM-DD        # optional, last review (`adr review N`)
revisit-if: "…"             # optional, the assumption that would invalidate it
supersedes: []              # relations, optional, lists of ADR numbers
superseded-by: []
amends: []
depends-on: []
relates-to: []
---
```

Relation values are integers (`[3, 7]`). Unknown keys are kept. Use hyphenated relation keys, not snake_case.

`adr review N [--until DATE]` sets `reviewed` to today and, with `--until`, `review-by`. The drift baseline is the later of `date` and `reviewed`; `adr drift` counts the commits that touched the ADR's `scope` since then.

`adr scope N [--add GLOB]... [--remove GLOB]... [--set GLOB...]` edits the `scope` of an existing ADR without touching its body: `--add` appends, `--remove` drops, `--set` replaces all globs (`--set` with no GLOB clears the key). Without one of them it prints the current scope. Use it instead of hand-editing the frontmatter, e.g. to backfill scopes after `adr import`.

## Status transitions

Statuses: `proposed`, `accepted`, `rejected`, `deprecated`, `superseded`.

| From | To | Command |
|---|---|---|
| (new) | proposed | `adr new` |
| (new) | accepted | `adr new --accepted` |
| proposed | accepted | `adr accept` |
| proposed | rejected | `adr reject` |
| accepted | deprecated | `adr deprecate` |
| accepted | superseded | `adr supersede OLD --by NEW` |

Anything else fails with `invalid-transition` (`--force` overrides, for repairs only). Each transition sets `date` to today.

## Relations

| Stored | Derived inverse |
|---|---|
| `supersedes` | `superseded-by` (also stored; `adr supersede` writes both sides) |
| `amends` | `amended-by` |
| `depends-on` | `dependency-of` |
| `relates-to` | `relates-to` (symmetric) |

`adr link SRC RELATION DST` adds `RELATION: [DST]` to SRC only (`adr unlink` removes it). RELATION is `amends`, `depends-on` or `relates-to`. `supersedes` may only target an `accepted` ADR. `supersedes` and `depends-on` must not form cycles (`cycle`); an ADR may not relate to itself (`self-relation`).

## JSON (`--json`)

stdout is exactly one JSON document.

- `adr list`: array of ADR objects.
- `adr show REF`: one ADR object plus `"body"`.
- `--fields number,status` on `show` and `list` keeps only the named keys, in the order given (a name the object does not carry is a usage error, exit 2); `show --no-body` drops `"body"` and the Markdown body from the text output.
- ADR object: `{"number": 7, "id": "0007", "slug": "...", "title": "...", "status": "...", "date": "YYYY-MM-DD", "path": "docs/adr/0007-....md", "format": "native", "provisional": false, "tags": [], "scope": [], "review-by": null, "reviewed": null, "revisit-if": null, "relations": {"supersedes": [3]}, "meta": {}}`. `relations` includes derived inverses; `meta` holds other keys.
- `adr check`: `{"ok": bool, "findings": [{"code": "...", "severity": "error|warning|note", "path": "...", "message": "..."}]}`; with `--fix` it adds `"fixed": [{"code": "...", "path": "...", "message": "..."}]`.
- Errors: `{"error": {"code": "not-found", "message": "...", "details": {}}}`.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | `check` found problems (any error; any warning with `--strict`; notes never), or `import` is blocked |
| 2 | Usage error |
| 3 | Domain error: `not-found`, `ambiguous`, `invalid-transition`, `cycle`, `self-relation`, `no-adr-dir`, `exists`, `no-git`, `bad-revision`, `bad-scope`, `bad-config`, `bad-template`, `bad-filename`, `bad-relation`, `bad-date`, `not-imported` (a command would write a foreign ADR), `io` |

## Check codes

Each finding in `adr check --json` carries `code`, `severity`, `path`, `message` and, when a repair exists, `fix` — a pasteable command or one actionable sentence. `fix` is advice; `adr check` never runs it.

| Code | Severity |
|---|---|
| `bad-filename` | warning |
| `no-frontmatter` | error |
| `missing-field` | error |
| `bad-field` | error |
| `bad-status` | error |
| `bad-date` | error |
| `no-title` | error |
| `duplicate-number` | error |
| `dangling-relation` | error |
| `asymmetric-relation` | error |
| `self-relation` | error |
| `cycle` | error |
| `status-mismatch` | error |
| `number-gap` | warning |
| `no-template` | warning |
| `bad-scope` | error |
| `unknown-relation-key` | warning |
| `scope-matches-nothing` | warning |
| `scoped-change` | warning (only with `--diff REF`) |
| `uncited-change` | warning (only with `--diff REF`) |
| `exempt-change` | note (only with `--diff REF`) |
| `review-overdue` | warning |
| `stale-decision` | warning (only with `drift-commits` set) |
| `stale-skill` | warning (installed skill from another `adr` release) |
| `foreign-format` | warning (an ADR in another format; read-only) |
| `conflict` | warning (a foreign ADR gives a field twice with different values) |

`adr check --fix` repairs `asymmetric-relation`, `status-mismatch`, `unknown-relation-key` and `no-template` (never in a foreign ADR); fix the rest by hand.
