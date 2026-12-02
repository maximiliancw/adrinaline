---
status: accepted
date: 2026-12-02
scope: [src/adrinaline/extract.py]
relates-to: [3, 4]
---
# Read foreign ADR formats in place and import them on demand

## Context and Problem Statement

Repositories that adopt `adr` often hold ADRs already: adr-tools and Nygard files, MADR 2 status
bullets, MADR 3 and 4 frontmatter with other keys, or a team's own header. `adr` ignored or
rejected them, so adopting it meant rewriting every record by hand. No ADR tool converts between
formats, and real files mix dialects.

## Considered Options

* Read foreign files in place and import them on demand, with one field-by-field extractor for both
* One parser per dialect, chosen by detection
* Leave the conversion to the coding agent, guided by the skill

## Decision Outcome

Chosen option: "Read foreign files in place and import them on demand, with one field-by-field extractor for both", because read commands work at once without a write, the read view and `adr import` share the extractor so the preview equals the result, and field-by-field rules handle hybrid files that defeat per-dialect detection. Files the extractor cannot resolve are reported with their evidence and fixed by hand.

### Consequences

* Good, because a repository with existing ADRs works with `adr` without a rewrite.
* Good, because the import guarantees (preview equals result, all or nothing, idempotent) are testable.
* Bad, because the header rules and the status synonym table need maintenance as new dialects appear.
* Bad, because foreign ADRs stay read-only until they are imported.
