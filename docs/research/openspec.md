# OpenSpec: what to learn, what to keep, how to connect

Research note, 2026-12-06. Compared `adrinaline` v1.1.0 against
[Fission-AI/OpenSpec](https://github.com/Fission-AI/OpenSpec) v2.3.0
(~58k lines of TypeScript, MIT). Both were read at source level and exercised
in throwaway repositories.

The conclusion up front: **these are not competitors.** OpenSpec answers *what
should the system do*; adrinaline answers *why is it this way*. The useful
work is (a) copying OpenSpec's developer-experience machinery, which is more
mature, and (b) building one narrow bridge between the two artifact models.

---

## 1. What each tool is

| | adrinaline | OpenSpec |
|---|---|---|
| Question answered | Why is the system like this? | What must the system do? |
| Unit of record | ADR, immutable, superseded | Requirement, mutable, merged |
| Lifecycle | `proposed → accepted → superseded` | `change → archive → merged into spec` |
| Source of truth | `docs/adr/*.md` | `openspec/specs/**/spec.md` |
| Work in flight | a proposed ADR | `openspec/changes/<name>/` |
| Merge semantics | none (supersede, never edit) | delta specs merged at archive |
| Code binding | `scope` globs, `adr for`, `ADR:` trailers | none |
| Staleness | `review-by`, `adr drift` (churn) | none |
| Runtime | Python 3.14, one binary, no global state | Node 22, global config dir, store registry, telemetry |
| Agent surface | one skill + `adr prime` | router skill + 12 workflow skills + `openspec instructions` |

The asymmetry that matters: OpenSpec has **no decision record** — `design.md`
carries a `## Decisions` section that is archived with the change and never
seen again. adrinaline has **no requirement model** — an ADR states a decision,
not a testable behaviour contract. Neither gap is a defect; they are the two
halves of spec-driven development.

---

## 2. Where OpenSpec is ahead

Ranked by value to adrinaline per unit of work.

### 2.1 `fix` in every diagnostic

OpenSpec's diagnostic envelope is
`{severity, code, message, target?, fix?}`, where `fix` is a pasteable command
or one actionable sentence (`docs/agent-contract.md` §2). adrinaline's findings
carry `code`, `severity`, `path`, `message` — the remediation lives inside the
prose of `message`.

```
# adrinaline today
error: bad-status: 0003-broken.md: status: Input should be 'proposed', …;
add the missing frontmatter by hand

# with a fix field
{"code": "bad-status", "severity": "error", "path": "docs/adr/0003-broken.md",
 "message": "status 'bogus' is not a known status",
 "fix": "adr check --fix docs/adr/0003-broken.md"}
```

One field, additive, no schema break. An agent can act on `fix` without parsing
English.

### 2.2 `openspec instructions <artifact>` — generated, not installed

The single best idea in the codebase. The skill does not contain the workflow;
it says *run `openspec instructions proposal --json` and follow what comes
back*. The response carries the template, the instruction text, the output
path, the dependency states (`done`/`path`), what this artifact `unlocks`, the
project's `context` block and per-artifact `rules` from `openspec/config.yaml`
(`src/commands/workflow/instructions.ts`, `docs/agent-contract.md` §4.5).

Consequences: the workflow can change without reinstalling skills; project
conventions are injected at call time; the agent never guesses the next step.

adrinaline's `adr prime` is a *session-start briefing* — good, but static, and
it does not answer "what do I do next". There is no equivalent of
`adr instructions`.

### 2.3 Declarative artifact schema

`schemas/spec-driven/schema.yaml` declares the workflow as data: artifacts with
`id`, `generates`, `template`, `instruction`, `requires`, plus an `apply` phase
with `requires`/`tracks`/`instruction`. `openspec schema fork` copies it for
customisation; `openspec schema validate` checks it against Zod
(`src/core/artifact-graph/types.ts`).

adrinaline hardcodes its workflow in Python. **This is not automatically a
gap** — see §4.1 — but the *pattern* (workflow as data, validated) is worth
knowing.

### 2.4 Tool adapters as data, ~90 tools

`src/core/command-generation/adapters/` holds one ~36-line file per coding
tool, each declaring where skills go and how they are invoked. A registry
(`registry.ts`) collects them: 34 adapter files covering ~90 tool ids —
Claude Code, Cursor, Copilot, Gemini, Codex, Windsurf/Devin, Zed, Warp, Amp,
Kiro, Cline, Continue, OpenCode, **Pi**, and the rest.

adrinaline hardcodes four directories (`.claude/skills`, `.agents/skills`,
`.cursor/skills`, `.github/skills`) in `cli.py`. The adapter pattern is the same
amount of code for ten times the coverage, and it is a table, not logic.

### 2.5 `openspec config` — inspect the effective configuration

`config path | list | get | set | unset | reset | edit | profile`. adrinaline
resolves its ADR directory from `--dir`, `ADR_DIR`, `.adrinaline.toml`,
`pyproject.toml`, `.adr-dir`, and `.claude/CLAUDE.md` — six sources with a
precedence order — and offers no way to ask *which one won*. That is the most
common "why is it looking there" support question a tool like this generates.

### 2.6 `openspec doctor` — environment health, separate from content validation

`doctor` answers "are the roots this work relates to available on this
machine?" — root healthy, store metadata valid, git repo, drift vs upstream,
references resolvable. Read-only, exit 0 on findings, exit 1 only on resolution
failure.

adrinaline has `adr check` (content) and nothing for environment: wrong
directory, stale skill, no git, unreadable config. `stale-skill` is the only
environmental finding and it lives in `check`.

### 2.7 `openspec update` — refresh installed skills in place

`openspec update` re-renders the installed skills after a CLI upgrade.
adrinaline detects a stale skill (`stale-skill` finding) and tells the user to
re-run `adr skill --install DIR`. Detection without repair.

### 2.8 Context-budget flags

`openspec show <spec> --json --no-scenarios` returns a capability's purpose and
requirement texts without the scenarios; `--deltas-only` filters a change.
Explicitly designed so an agent does not pull whole files into context.

adrinaline has `--raw` (more) and nothing for less. `adr list --json` returns
every field of every ADR.

### 2.9 Progressive disclosure via profiles

`core` profile installs 6 skills, the expanded profile 12; `openspec config
profile` switches, `openspec update` applies. A new user meets the small
surface; power users opt in.

adrinaline ships one skill that does everything inline. It is already the
"core profile", but it is long, and it grows with every feature.

### 2.10 Documentation set

OpenSpec publishes `concepts.md`, `glossary.md`, `faq.md`, `troubleshooting.md`,
`workflows.md`, `supported-tools.md`, `agent-contract.md`, `migration-guide.md`
alongside the CLI reference. adrinaline publishes `index`, `cli`, `reference`,
`SPEC`, `adr`. The missing four — concepts, glossary, FAQ, troubleshooting —
are what make a tool adoptable by someone who did not write it.

### 2.11 Shell completions

`openspec completion generate|install|uninstall` for bash/zsh/fish/PowerShell,
plus a hidden `__complete` resolver. adrinaline has none.

### 2.12 Onboarding skill

`openspec onboard` walks a first-time user through one change end to end. An
ADR tool's value is invisible until you have written one; `adr init` prints
three next steps and stops.

### 2.13 Things OpenSpec does that adrinaline should *not* copy

- **Animated welcome screen** (`src/ui/welcome-screen.ts`, ASCII animation with
  reduced-motion detection). Ceremony for a 200 ms operation.
- **Telemetry.** Command names + version, CI-disabled, `DO_NOT_TRACK`. Honest,
  but a privacy-first tool is a differentiator worth keeping.
- **A global config directory and a store registry.** adrinaline's "no global
  state, the repo is the state" is a feature.
- **A schema system for the record format.** See §4.1.

---

## 3. Where adrinaline is ahead

Worth stating so the learning does not become imitation.

1. **Decision lifecycle.** `proposed/accepted/rejected/deprecated/superseded`,
   `--supersedes`, `--amends`, `adr supersede`, review dates, `revisit-if`.
   OpenSpec has no decision record at all.
2. **Scope → code binding.** `scope` globs, `adr for <path>`,
   `adr check --diff`. OpenSpec cannot say which files a spec governs.
3. **Commit traceability.** `ADR:` / `ADR-Exempt:` trailers, `adr trace`,
   `uncited-change`. OpenSpec has nothing comparable.
4. **Decision health.** `adr drift` measures churn over an ADR's scope;
   `review-by` and `stale-decision` surface rot. OpenSpec has no staleness
   notion — a spec is true until someone edits it.
5. **Read at any revision.** `--at REF` on every read command. OpenSpec reads
   the working tree only.
6. **Foreign-format interop.** adr-tools, MADR 2–4 and Nygard sets are read in
   place, read-only, and converted on demand (`extract.py`, `importer.py`).
   OpenSpec has no import path and no foreign-format concept.
7. **Typed graph.** `supersedes`/`amends`/`depends-on`/`relates-to` with
   derived inverses, cycle detection, PageRank, Mermaid/DOT/JSON export.
   OpenSpec has no relation model between specs.
8. **Small, boring surface.** 15 Python modules, one fixed format (MADR), no
   plugins. OpenSpec's own skill text warns *"Scenarios MUST use exactly 4
   hashtags. Using 3 hashtags or bullets will fail silently"* — that warning is
   the cost of a flexible format.
9. **No global state.** No `~/.config`, no registry, no daemon, no network.

---

## 4. Integration options

Ordered by cost. Each is independently shippable.

### 4.1 Do not make the ADR format configurable

OpenSpec's schema system lets a project redefine what an artifact is. Tempting
to copy. Resist: adrinaline's value proposition is that an ADR is a *boring,
interoperable MADR file* that other tools and humans already understand.
Configurable formats would forfeit the foreign-format story (§3.6) and the
graph. Record this as a non-goal in the SPEC rather than leaving it ambiguous.

### 4.2 `adr import --format openspec` — design.md decisions become ADRs

**Cheapest real integration, and it fits the existing architecture exactly.**
OpenSpec's `design.md` has a `## Decisions` section ("Key design decisions with
rationale and alternatives considered") and a `## Risks / Trade-offs` section.
That is an ADR body. `extract.py` already reads foreign formats field by field;
OpenSpec's design document is just another foreign format.

```
adr import --format openspec openspec/changes/add-dark-mode/design.md
```

Dry run prints the plan; `--write` creates `docs/adr/NNNN-<change-name>.md`
with `status: proposed` and the decisions as the body. No OpenSpec change
required, no new dependency, no coupling to their beta APIs.

### 4.3 `adr prime` as OpenSpec project context

`openspec/config.yaml` has a `context:` block injected into every artifact
instruction. `adr prime` produces exactly that kind of text.

```
adr prime --format openspec   # or: document pasting `adr prime` under `context: |`
```

Zero code in OpenSpec. Either a `--format` flag on `prime` or a documented
one-liner. The agent then sees the decisions in force while writing a proposal,
which is precisely when they matter.

### 4.4 ADR citation inside OpenSpec changes

Convention, not code: an OpenSpec change whose delta touches governed files
cites the governing ADR in `proposal.md` or `design.md`. `adr check --diff`
already flags commits that cite none. Extending it to read
`openspec/changes/*/design.md` for `ADR:` trailers is a small, contained
addition — and it closes the loop between "what" and "why" at the one moment
both exist.

### 4.5 An `openspec` schema that produces an ADR artifact

The deep option. OpenSpec schemas are declarative, so a `decision-driven`
schema could declare `proposal → adr → tasks`, with the `adr` artifact's
`instruction` telling the agent to run `adr new --body-file - --json`. adrinaline
becomes the ADR provider inside OpenSpec's workflow rather than a parallel tool.

Cost: coupling to a schema API that is still moving (OpenSpec 2.x, `schema fork`
is recent). Value: high, if OpenSpec's direction issues (#2339 "Connect project
knowledge, specs and implementation", #2335 "Separate change intent from
execution") land as described — both explicitly want to stop owning every
artifact. **Do this only after 4.2 proves the extraction works.**

### 4.6 Read ADRs from an OpenSpec store

OpenSpec's Stores (beta) put `openspec/` in its own repository, registered on
the machine. adrinaline already accepts `--dir` and `ADR_DIR`, so pointing it at
a store checkout works today. Document it; do not build a registry.

### 4.7 Position, don't integrate

The honest baseline: add OpenSpec to the README's "How it compares" table as
*complementary — specs, not decisions*, and link this note. Zero code, and it
prevents the tool being read as a worse OpenSpec.

---

## 5. Idea backlog

Each row is a GitHub issue. `S`/`M`/`L` is a rough size, not a commitment.

| Issue | Idea | Source | Size |
|---|---|---|---|
| [#87](https://github.com/maximiliancw/adrinaline/issues/87) | `fix` field on every finding | §2.1 | S |
| [#88](https://github.com/maximiliancw/adrinaline/issues/88) | `adr config` — effective config and provenance | §2.5 | S |
| [#89](https://github.com/maximiliancw/adrinaline/issues/89) | `adr doctor` — environment health | §2.6 | S |
| [#90](https://github.com/maximiliancw/adrinaline/issues/90) | `adr update` — refresh installed skills in place | §2.7 | S |
| [#91](https://github.com/maximiliancw/adrinaline/issues/91) | Tool adapter table (incl. Pi) | §2.4 | S |
| [#92](https://github.com/maximiliancw/adrinaline/issues/92) | Context-budget flags on `show`/`list` | §2.8 | S |
| [#93](https://github.com/maximiliancw/adrinaline/issues/93) | Shell completions | §2.11 | S |
| [#94](https://github.com/maximiliancw/adrinaline/issues/94) | Docs: concepts, glossary, FAQ, troubleshooting | §2.10 | S |
| [#95](https://github.com/maximiliancw/adrinaline/issues/95) | Publish an agent contract document | §2.1, §2.2 | S |
| [#96](https://github.com/maximiliancw/adrinaline/issues/96) | `adr instructions` — generated next-step contract | §2.2 | M |
| [#97](https://github.com/maximiliancw/adrinaline/issues/97) | Router skill + focused sub-skills | §2.9 | M |
| [#98](https://github.com/maximiliancw/adrinaline/issues/98) | `adr onboard` — guided first ADR | §2.12 | M |
| [#99](https://github.com/maximiliancw/adrinaline/issues/99) | `adr import --format openspec` | §4.2 | M |
| [#100](https://github.com/maximiliancw/adrinaline/issues/100) | `adr prime --format openspec` | §4.3 | S |
| [#101](https://github.com/maximiliancw/adrinaline/issues/101) | ADR citation inside OpenSpec changes | §4.4 | S |
| [#102](https://github.com/maximiliancw/adrinaline/issues/102) | `decision-driven` OpenSpec schema | §4.5 | L |
| [#103](https://github.com/maximiliancw/adrinaline/issues/103) | Validate MADR body sections in `adr check` | §2.2 contrast | S |
| [#104](https://github.com/maximiliancw/adrinaline/issues/104) | Record "no configurable ADR format" as a non-goal | §4.1 | S |

Suggested order: #87 and #96 first (they change how everything else is
documented), then #94/#95, then the integration trio #99 → #100 → #101, and
#102 last.

---

## 6. Sources

- OpenSpec source at v2.3.0: `src/cli/index.ts` (command tree),
  `src/core/artifact-graph/` (schema-driven workflow),
  `src/commands/workflow/instructions.ts` (the agent contract),
  `src/core/specs-apply.ts` + `src/core/parsers/requirement-blocks.ts` (delta
  merge), `src/core/command-generation/adapters/` (tool adapters),
  `src/core/validation/constants.ts` (validation messages),
  `schemas/spec-driven/schema.yaml`, `docs/agent-contract.md`,
  `docs/concepts.md`, `skills/openspec/SKILL.md`.
- OpenSpec direction issues: #2339, #2335, #2348, #2341.
- adrinaline: `docs/SPEC.md`, `src/adrinaline/check.py`, `cli.py`, `prime.py`,
  `extract.py`, `importer.py`, ADRs 0001–0015.
- Empirical: `openspec init --tools none|claude`, `openspec new change`,
  `openspec status`, `openspec validate`, `openspec instructions proposal`;
  `adr init`, `adr prime`, `adr check`, `adr for`, `adr drift` in throwaway
  git repositories.
