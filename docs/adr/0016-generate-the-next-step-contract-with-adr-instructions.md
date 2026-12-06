---
status: accepted
date: 2026-12-06
scope: [src/adrinaline/instructions.py, src/adrinaline/data/skills/**, tests/test_instructions.py, tests/test_agent_text_sync.py]
---
# Generate the next-step contract with adr instructions

## Context and Problem Statement

The bundled skill inlines the workflow: how to write an ADR, how to accept one, how to review one. Changing the workflow means reinstalling the skill in every repository, and project conventions cannot be injected at call time. `adr prime` briefs an agent at session start but does not answer "what do I do next". OpenSpec solves this by generating the instruction text from the CLI (`openspec instructions <artifact> --json`), so the workflow is versioned with the tool, not with the skill.

## Considered Options

* Keep the workflow in the skill (status quo)
* Generate it from the CLI: `adr instructions [ACTION] [REF]` (this ADR)
* Ship one skill per workflow step

## Decision Outcome

Chosen option: "Generate it from the CLI", because the CLI is already the agent interface (ADR 0005) and is upgraded together with the skill; a generated contract cannot drift from the code that implements it.

`adr instructions` returns `{action, command, template?, number?, in_force[], rules[], next_steps[]}`. The state machine: `init` without an ADR directory; `accept` for a proposed ADR in a dirty tree; `review` for an overdue or stale ADR governing a changed path; else `new`. Project rules come from the `rules` key of `.adrinaline.toml` or `[tool.adrinaline]`. The skill becomes a thin router: it says to run `adr prime`, then `adr instructions`, and keeps only the concepts the CLI cannot inject.

### Consequences

* Good, because the workflow changes with the tool, not with every installed skill.
* Good, because project conventions are injected at call time.
* Bad, because the skill and the CLI must be upgraded together; `stale-skill` and `adr check` already report a skill from another version.
* Bad, because `adr instructions` reads the working tree, so it is not a `--at` read command.
