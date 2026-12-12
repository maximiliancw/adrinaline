"""Command-line interface: argparse wiring and one cmd_<name> function per command."""

import argparse
import datetime as dt
import os
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import quote

from adrinaline import __version__, drift, fix, git, importer, instructions, prime, repo
from adrinaline.check import run_checks
from adrinaline.frontmatter import FrontmatterError, flow, render, split
from adrinaline.graph import (
    FORWARD,
    IMPACT,
    AdrGraph,
    all_nodes,
    graph_data,
    render_dot,
    render_mermaid,
    render_text,
)
from adrinaline.model import LINKABLE, Adr, AdrError, Finding, Status, bad_scope
from adrinaline.output import (
    ADR_FIELDS,
    EXIT_FINDINGS,
    EXIT_OK,
    RAW_FIELDS,
    Out,
    UnknownField,
    adr_dict,
    check_fields,
    error,
    finding_row,
    github_annotation,
    gitlab_report,
    project,
)

AGENT_HINT = "Agents: run `adr prime` first, then `adr instructions`. Every command accepts --json."
PRIME_LINE = "Run `adr prime` at the start of every session and follow the ADRs it lists."
SKILL_FILES = ("SKILL.md", "references/frontmatter.md")
# Skill dir -> files that show an agent reads it. Codex, Cursor and Copilot read .agents/skills.
AGENTS_SKILL = Path(".agents/skills/adr")
SKILL_MARKERS = {
    Path(".claude/skills/adr"): ("CLAUDE.md", ".claude"),
    AGENTS_SKILL: ("AGENTS.md", ".agents", ".cursor", ".github"),
}
# Everywhere `adr check` looks for a stale skill, including hand installs init never writes.
SKILL_DIRS = (*SKILL_MARKERS, Path(".cursor/skills/adr"), Path(".github/skills/adr"))
NEXT_STEPS = {
    'adr new "Title" --scope "src/**"': "record the first decision (proposed)",
    "adr prime": "brief your coding agent",
}


@dataclass
class Ctx:
    args: argparse.Namespace
    loc: repo.Location
    out: Out
    cwd: Path

    def load(self) -> repo.AdrSet:
        return repo.load(self.loc, getattr(self.args, "at", None))


def today() -> dt.date:
    return dt.date.today()


def _interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _prompt(label: str, default: str = "") -> str:
    try:
        return input(f"{label}: ").strip() or default
    except EOFError as exc:
        raise AdrError("io", "input closed") from exc


def _prompting(args: argparse.Namespace) -> bool:
    return not args.json and not args.quiet and _interactive()


def _confirm(label: str) -> bool:
    return not _prompt(f"{label} [Y/n]").lower().startswith("n")


def list_line(adr: Adr, out: Out) -> str:
    line = f"{adr.id}  {out.status(adr.status, 10)}  {adr.date}  {adr.title}"
    return f"{line}  (provisional)" if adr.provisional else line


def show_text(
    adr: Adr,
    relations: dict[str, list[int]],
    by_number: dict[int, Adr],
    out: Out,
    body: bool = True,
) -> str:
    lines = [
        f"{adr.id} {adr.title}" + (" (provisional number)" if adr.provisional else ""),
        f"status: {out.status(adr.status)}   date: {adr.date}",
    ]
    if adr.tags:
        lines.append("tags: " + ", ".join(adr.tags))
    if adr.scope:
        lines.append("scope: " + ", ".join(adr.scope))
    review = [
        f"{key}: {value}"
        for key, value in (
            ("review-by", adr.review_by),
            ("reviewed", adr.reviewed),
            ("revisit-if", adr.revisit_if),
        )
        if value
    ]
    if review:
        lines.append("   ".join(review))
    for name, numbers in relations.items():
        labels = [
            f"{n:04d} {by_number[n].title}" if n in by_number else f"{n:04d} (missing)"
            for n in numbers
        ]
        lines.append(f"{name}: " + "; ".join(labels))
    lines.append(f"path: {out.rel(adr.path)}")
    if body:
        lines += ["", adr.body.strip()]
    return "\n".join(lines)


def _instructions_file(base: Path) -> Path:
    agents, claude = base / "AGENTS.md", base / "CLAUDE.md"
    return claude if not agents.exists() and claude.exists() else agents


def _wired(target: Path) -> bool:
    return target.exists() and "adr prime" in target.read_text(encoding="utf-8")


def _wire_instructions(target: Path) -> Path | None:
    if _wired(target):
        return None
    text = target.read_text(encoding="utf-8") if target.exists() else ""
    if text and not text.endswith("\n"):
        text += "\n"
    repo.atomic_write(target, text + PRIME_LINE + "\n")
    return target


def _skill_dirs(base: Path) -> list[Path]:
    """Skill dirs of the agents this repo uses; .agents/skills when none is detected.

    A user-wide ~/.claude/CLAUDE.md counts as Claude Code, which never reads .agents/skills.
    """
    found = [d for d, markers in SKILL_MARKERS.items() if any((base / m).exists() for m in markers)]
    claude = next(iter(SKILL_MARKERS))
    if claude not in found and (Path.home() / ".claude/CLAUDE.md").exists():
        found.insert(0, claude)
    return found or [AGENTS_SKILL]


def _install_skill(target: Path) -> list[Path]:
    """Write the skill files; return the ones whose content changed."""
    written = []
    for name in SKILL_FILES:
        path, text = target / name, _skill_text(name)
        if path.exists() and path.read_text(encoding="utf-8") == text:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        repo.atomic_write(path, text)
        written.append(path)
    return written


def cmd_init(ctx: Ctx) -> None:
    """Create the ADR directory, the template and ADR 0001, and print what was written.

    Existing files are kept unless `--force`. With `--agents`, or a yes at the prompt (terminal
    only, not with `--json` or `-q`), also add the `adr prime` line to AGENTS.md or CLAUDE.md and
    install the skill for each agent detected.
    """
    loc, args, out = ctx.loc, ctx.args, ctx.out
    force = args.force
    loc.dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    first = next(loc.dir.glob("0001-*.md"), None)
    if force and first:  # a foreign 0001 is read-only; a broken one (no Adr) may be replaced
        repo.writable(*(a for a in repo.load(loc).adrs if a.path == first))
    if force or not loc.template.exists():
        loc.template.parent.mkdir(parents=True, exist_ok=True)
        repo.atomic_write(loc.template, repo.data_text("template.md"))
        written.append(loc.template)
    if force or (first is None and 1 not in repo.load(loc).numbers):
        target = first or loc.dir / "0001-record-architecture-decisions.md"
        meta, body = split(repo.data_text("0001.md"))
        meta["date"] = today()
        if name := git.user_name(ctx.cwd):
            meta["decision-makers"] = flow([name])
        repo.atomic_write(target, render(meta, body))
        written.append(target)
    paths = [out.rel(p) for p in written]
    lines = [f"wrote {p}" for p in paths] or ["already initialised"]
    data: dict = {"dir": out.rel(loc.dir), "written": paths}
    base = loc.root or ctx.cwd
    if args.agents or _prompting(args):
        if not args.agents:  # show what was written before asking about more
            print("\n".join(lines), flush=True)
            lines = []
        target = _instructions_file(base)
        instructions, skill = None, []
        if args.agents or _wired(target) or _confirm(f"Add an `adr prime` line to {target.name}?"):
            instructions = _wire_instructions(target)
        dirs = _skill_dirs(base)  # after wiring: a new AGENTS.md counts
        if args.agents or _confirm(f"Install the agent skill into {', '.join(map(str, dirs))}?"):
            skill = [p for d in dirs for p in _install_skill(base / d)]
        lines += [f"wrote {out.rel(p)}" for p in (instructions, *skill) if p]
        data["agents"] = {
            "instructions": out.rel(instructions) if instructions else None,
            "skill": [out.rel(p) for p in skill],
        }
    steps = dict(NEXT_STEPS)
    for d in _skill_dirs(base):
        if not (base / d / "SKILL.md").exists():
            install = f"adr skill --install {os.path.relpath(base / d, ctx.cwd)}"
            steps[install] = "give the agent the bundled skill"
    data["next"] = list(steps)
    lines += ["", "Next steps", *(f"  {cmd:<42} {why}" for cmd, why in steps.items())]
    out.result(data, "\n".join(lines))


def _edit(path: Path) -> None:
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
    try:
        argv = shlex.split(editor)
        if not argv:
            raise ValueError("empty editor command")
        subprocess.run([*argv, str(path)], check=False)
    except (OSError, ValueError) as exc:
        raise AdrError("io", f"cannot run editor {editor!r}: {exc}") from exc


def non_negative(value: str) -> int:
    n = int(value)
    if n < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return n


def positive_int(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return n


def field_names(value: str) -> list[str]:
    names = [name.strip() for name in value.split(",") if name.strip()]
    if not names:
        raise argparse.ArgumentTypeError("at least one field name")
    return names


def nonblank(value: str) -> str:
    if not value.strip():
        raise argparse.ArgumentTypeError("must not be blank")
    return value


def iso_date(value: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise AdrError("bad-date", f"{value!r} is not an ISO date (YYYY-MM-DD)") from exc


def _require_relative_scope(globs: list[str]) -> None:
    if (bad := bad_scope(globs)) is not None:
        raise AdrError("bad-scope", f"scope glob must be repository-relative: {bad}")


def cmd_new(ctx: Ctx) -> None:
    """Create an ADR: proposed, or accepted with `--accepted`. Without a title it prompts.

    Refs are resolved, supersede targets checked (accepted, unless `--force`), cycles and scope
    globs refused before the file is written; then `--supersedes`, `--amends`, `--depends-on` and
    `--relates-to` are applied. The body comes from `--body-file` (`-` is stdin), else the template.
    """
    args, loc = ctx.args, ctx.loc
    if not loc.dir.is_dir():
        raise repo.no_dir(loc)
    if args.title is None:  # main() only lets this through on a TTY
        while not (title := _prompt("Title")):
            pass
        args.title = title
        if not args.supersedes and (ref := _prompt("Supersedes (REF, empty for none)")):
            args.supersedes = [ref]
        if not args.scope and (globs := _prompt("Scope globs (space-separated, empty for none)")):
            args.scope = globs.split()
    wanted = {r: getattr(args, r.replace("-", "_")) for r in ("supersedes", *LINKABLE)}
    targets: dict[str, list[Adr]] = {}
    number, skipped = repo.next_number(loc)
    if any(wanted.values()):
        adrs = ctx.load().adrs
        targets = {
            r: list({a.number: a for a in (repo.resolve(adrs, ref) for ref in refs)}.values())
            for r, refs in wanted.items()
        }
        repo.writable(*targets["supersedes"])  # supersede writes the old ADR too
        repo.stable(*(d for r in LINKABLE for d in targets[r]))
        for old in targets["supersedes"]:
            if old.status is not Status.ACCEPTED and not args.force:
                raise AdrError(
                    "invalid-transition",
                    f"{old.id} is {old.status}; only accepted ADRs can be superseded",
                    current=old.status.value,
                    requested=Status.SUPERSEDED.value,
                )
        # Refuse a cycle before anything is written. ponytail: a concurrent `new` can make
        # create_file pick a later number; link/supersede re-check it, the file stays.
        graph = AdrGraph(adrs)
        for relation, dsts in targets.items():
            for dst in dsts:
                repo.check_acyclic(graph, relation, number, dst.number)
    _require_relative_scope(args.scope)
    review_by = iso_date(args.review_by) if args.review_by else None
    body = None
    if args.body_file == "-":
        body = sys.stdin.read()
    elif args.body_file:
        try:
            body = Path(args.body_file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise AdrError("io", f"cannot read {args.body_file}: {exc}") from exc
    status = Status.ACCEPTED if args.accepted else Status.PROPOSED
    text = repo.render_new(
        repo.template_text(loc), args.title, status, today(), body, args.tag, args.scope, review_by
    )
    path = repo.create_file(loc.dir, number, repo.slugify(args.title), text)
    for n, ref in sorted(skipped.items()):
        ctx.out.note(f"skipped {n:04d}, taken on {ref}")
    if targets:
        adrs = ctx.load().adrs
        by_path = {a.path: a for a in adrs}
        graph = AdrGraph(adrs)
        new = by_path[path]
        for old in targets["supersedes"]:
            repo.supersede(graph, by_path[old.path], new, force=args.force, today=today())
        for relation in LINKABLE:
            for dst in targets[relation]:
                repo.link(graph, new, relation, by_path[dst.path])
    if args.edit:
        _edit(path)
    adr = repo.parse_adr(path, path.read_text(encoding="utf-8"))
    skipped_json = {f"{n:04d}": ref for n, ref in sorted(skipped.items())}
    ctx.out.result(adr_dict(adr, ctx.out, skipped=skipped_json), ctx.out.rel(path))


def cmd_show(ctx: Ctx) -> None:
    adrs = ctx.load().adrs
    adr = repo.resolve(adrs, ctx.args.ref)
    if ctx.args.raw:
        raw = {"path": ctx.out.rel(adr.path), "text": adr.text}
        ctx.out.result(project(raw, ctx.args.fields, RAW_FIELDS), adr.text)
        return
    graph = AdrGraph(adrs)
    relations = graph.related(adr.number)
    extra = {}
    if relations.get("superseded-by"):
        extra["successor"] = graph.successor(adr.number)
    body = not ctx.args.no_body
    known = ADR_FIELDS | {"successor"} | ({"body"} if body else set())
    data = adr_dict(adr, ctx.out, relations=relations, body=body, **extra)
    ctx.out.result(
        project(data, ctx.args.fields, known),
        show_text(adr, relations, graph.nodes, ctx.out, body=body),
    )


def cmd_supersede(ctx: Ctx) -> None:
    adrs = ctx.load().adrs
    old, new = repo.resolve(adrs, ctx.args.old), repo.resolve(adrs, ctx.args.by)
    repo.supersede(AdrGraph(adrs), old, new, force=ctx.args.force, today=today())
    ctx.out.result(
        {"superseded": adr_dict(old, ctx.out), "by": adr_dict(new, ctx.out)},
        f"{old.id} {old.title}: superseded by {new.id} {new.title}",
    )


def cmd_link(ctx: Ctx) -> None:
    adrs = ctx.load().adrs
    src, dst = repo.resolve(adrs, ctx.args.src), repo.resolve(adrs, ctx.args.dst)
    changed = repo.link(AdrGraph(adrs), src, ctx.args.relation, dst)
    verb = "linked" if changed else "already linked"
    ctx.out.result(
        {"changed": [ctx.out.rel(src.path)] if changed else []},
        f"{verb}: {src.id} {ctx.args.relation} {dst.id}",
    )


def cmd_unlink(ctx: Ctx) -> None:
    adrs = ctx.load().adrs
    src, dst = repo.resolve(adrs, ctx.args.src), repo.resolve(adrs, ctx.args.dst)
    changed = repo.unlink(src, ctx.args.relation, dst, repo.provisional_numbers(adrs))
    text = "\n".join(f"updated {ctx.out.rel(a.path)}" for a in changed) or "no such link"
    ctx.out.result({"changed": [ctx.out.rel(a.path) for a in changed]}, text)


def cmd_log(ctx: Ctx) -> None:
    adr = repo.resolve(ctx.load().adrs, ctx.args.ref)
    rows = git.log(ctx.loc.root, adr.path, ctx.args.at)
    text = "\n".join(f"{r['date']}  {r['commit'][:8]}  {r['author']}  {r['subject']}" for r in rows)
    ctx.out.result(rows, text or "no commits yet")


def cmd_trace(ctx: Ctx) -> None:
    if ctx.loc.root is None:
        raise AdrError("no-git", "adr trace needs a git repository")
    adr = repo.resolve(ctx.load().adrs, ctx.args.ref)
    rows = [
        {"commit": c.sha, "date": c.date.isoformat(), "subject": c.subject, "adrs": list(c.adrs)}
        for c in git.commits_in(ctx.loc.root, ctx.args.at or "HEAD", files=False)
        if adr.number in c.adrs
    ]
    ctx.out.result(rows, "\n".join(f"{r['date']}  {r['commit'][:8]}  {r['subject']}" for r in rows))


def cmd_graph(ctx: Ctx) -> None:
    args = ctx.args
    graph = AdrGraph(ctx.load().adrs)
    relations = tuple(args.relation) if args.relation else (IMPACT if args.reverse else FORWARD)
    sub = None
    if args.ref is not None:
        start = repo.resolve(graph.adrs, args.ref).number
        sub = graph.reachable(start, relations, reverse=args.reverse, depth=args.depth)
        nodes, edges = sub.nodes, sub.edges
    else:
        edges = [e for e in graph.edges if e.relation in relations]
        nodes = all_nodes(graph)
    fmt = "json" if args.json else args.format
    if args.rank:
        ranks = graph.rank()
        nodes = sorted(nodes, key=lambda n: (-ranks.get(n, 0.0), n))
        if fmt == "json":
            # `--format json` without `--json`: result() prints JSON only in json_mode
            ctx.out.json_mode = True
            ctx.out.result(graph_data(graph, nodes, edges, ranks, ctx.out.rel), "")
        else:
            lines = [
                f"{ranks.get(n, 0.0):.3f}  {graph.label(n)} [{graph.status(n)}]" for n in nodes
            ]
            ctx.out.result(None, "\n".join(lines))
        return
    if fmt == "json":
        ctx.out.json_mode = True  # as above
        ctx.out.result(graph_data(graph, nodes, edges, rel=ctx.out.rel), "")
    elif fmt == "mermaid":
        ctx.out.result(None, render_mermaid(graph, nodes, edges))
    elif fmt == "dot":
        ctx.out.result(None, render_dot(graph, nodes, edges))
    else:
        ctx.out.result(None, render_text(graph, sub, edges))


def cmd_list(ctx: Ctx) -> None:
    args = ctx.args
    adrs = [
        adr
        for adr in ctx.load().adrs
        if (not args.status or adr.status in args.status)
        and (not args.tag or set(args.tag) & set(adr.tags))
    ]
    check_fields(args.fields, ADR_FIELDS)
    ctx.out.result(
        [project(adr_dict(a, ctx.out), args.fields, ADR_FIELDS) for a in adrs],
        "\n".join(list_line(a, ctx.out) for a in adrs),
    )


def cmd_index(ctx: Ctx) -> None:
    adrs = ctx.load().adrs
    rows = ["| ADR | Title | Status | Date |", "|---|---|---|---|"]
    rows += [
        f"| [{a.id}]({quote(a.path.name)}) | {a.title.replace('|', '\\|')} "
        f"| {a.status} | {a.date} |"
        for a in adrs
    ]
    ctx.out.result([adr_dict(a, ctx.out) for a in adrs], "\n".join(rows))


def cmd_review(ctx: Ctx) -> None:
    adr = repo.resolve(ctx.load().adrs, ctx.args.ref)
    repo.writable(adr)
    until = iso_date(ctx.args.until) if ctx.args.until else None
    repo.record_review(adr, today(), until)
    repo.save(adr)
    tail = f", review-by {adr.review_by}" if adr.review_by else ""
    ctx.out.result(adr_dict(adr, ctx.out), f"{adr.id} {adr.title}: reviewed {adr.reviewed}{tail}")


def cmd_scope(ctx: Ctx) -> None:
    """Print the `scope` globs of an ADR, or edit them with `--add`, `--remove` or `--set`.

    Only the frontmatter `scope:` key is rewritten, so the body and an accepted decision stay
    untouched. Globs are validated like `adr new --scope` (`bad-scope`); a foreign ADR is refused.
    """
    args = ctx.args
    adr = repo.resolve(ctx.load().adrs, args.ref)
    mutating = args.set is not None or bool(args.add or args.remove)
    if mutating:
        repo.writable(adr)
    globs = list(adr.scope)
    if args.set is not None:
        globs = args.set
    elif args.remove:
        globs = [g for g in globs if g not in set(args.remove)]
    elif args.add:
        globs = globs + args.add
    globs = list(dict.fromkeys(globs))
    _require_relative_scope(globs)
    if mutating and globs != list(adr.scope):
        repo.set_scope(adr, globs)
        repo.save(adr)
    text = f"{adr.id} {adr.title}: " + (", ".join(adr.scope) if adr.scope else "no scope")
    ctx.out.result(adr_dict(adr, ctx.out), text)


def _set_status(to: Status) -> Callable[[Ctx], None]:
    def cmd(ctx: Ctx) -> None:
        adr = repo.resolve(ctx.load().adrs, ctx.args.ref)
        repo.writable(adr)
        before = adr.status
        repo.transition(adr, to, force=ctx.args.force, today=today())
        repo.save(adr)
        ctx.out.result(adr_dict(adr, ctx.out), f"{adr.id} {adr.title}: {before} -> {to}")

    return cmd


SEVERITY_STYLE = {"error": "red", "warning": "yellow", "note": "dim"}


def cmd_check(ctx: Ctx) -> int:
    """Validate the ADRs and print the findings as text, JSON, GitHub annotations or a GitLab
    report. Returns 1 on any error, or on any warning with `--strict`; notes never fail.

    `--fix` repairs and reloads until nothing is left to repair. `--diff REV` adds the
    scoped-change and commit-trailer checks against `REV..HEAD`. Outside a git repository the
    checks that need git are skipped.
    """
    root = ctx.loc.root
    if ctx.args.diff and root is None:
        raise AdrError("no-git", "--diff needs a git repository")
    at = getattr(ctx.args, "at", None)
    s = ctx.load()
    fixed: list[fix.Fix] = []
    while ctx.args.fix and (batch := fix.apply(s, ctx.loc)):
        fixed += batch
        s = ctx.load()
    changed = range_commits = uncommitted = None
    if root and ctx.args.diff:
        changed = git.changed_files(root, ctx.args.diff)
        range_commits = git.commits_in(root, f"{ctx.args.diff}..HEAD")
        uncommitted = git.working_changes(root)
    findings = run_checks(
        s,
        template_exists=ctx.loc.template.is_file(),
        tracked=(git.files_at(root, at) if at else git.tracked_files(root)) if root else None,
        changed=changed,
        taken_elsewhere=set(git.numbers_on_refs(root, ctx.loc.dir)) if root and not at else None,
        today=today(),
        commits=_commits(ctx, AdrGraph(s.adrs).in_force()) if root else None,
        drift_commits=ctx.loc.drift_commits,
        range_commits=range_commits,
        uncommitted=uncommitted,
        skills=_installed_skills(root or ctx.cwd),
    )
    failed = any(f.severity == "error" for f in findings) or (
        ctx.args.strict and any(f.severity != "note" for f in findings)
    )
    rows = [
        finding_row(f)
        | {"path": ctx.out.rel(Path(f.path)) if Path(f.path).is_absolute() else f.path}
        for f in findings
    ]
    # CI reports are the payload, so -q does not silence them.
    if ctx.args.format == "github":
        sys.stdout.write("".join(github_annotation(r) + "\n" for r in rows))
    elif ctx.args.format == "gitlab":
        sys.stdout.write(gitlab_report(rows, ctx.out.rel(ctx.loc.dir)) + "\n")
    else:
        fixed_rows = [asdict(f) | {"path": ctx.out.rel(Path(f.path))} for f in fixed]
        lines = [f"fixed {r['code']} {r['path']}: {r['message']}" for r in fixed_rows]
        lines += [
            f"{ctx.out.paint(r['severity'], SEVERITY_STYLE[r['severity']])}: "
            f"{r['code']}: {r['message']}" + (f"\n  fix: {r['fix']}" if r.get("fix") else "")
            for r in rows
        ]
        text = "\n".join(lines) or ctx.out.paint("ok", "green")
        payload = {"ok": not failed, "findings": rows}
        ctx.out.result(payload | ({"fixed": fixed_rows} if ctx.args.fix else {}), text)
    return EXIT_FINDINGS if failed else EXIT_OK


def _installed_skills(base: Path) -> dict[str, str | None]:
    """Installed skill dir -> its metadata.version (None when unreadable)."""
    found: dict[str, str | None] = {}
    for d in SKILL_DIRS:
        path = base / d / "SKILL.md"
        if not path.is_file():
            continue
        try:
            version = split(path.read_text(encoding="utf-8"))[0].get("metadata", {}).get("version")
            found[d.as_posix()] = None if version is None else str(version)
        except FrontmatterError, AttributeError, OSError, UnicodeDecodeError:
            found[d.as_posix()] = None
    return found


def _repo_path(raw: str, cwd: Path, base: Path) -> str:
    try:
        return (cwd / raw).resolve().relative_to(base).as_posix()
    except ValueError:
        return Path(raw).as_posix()


def cmd_for(ctx: Ctx) -> None:
    graph = AdrGraph(ctx.load().adrs)
    base = ctx.loc.root or ctx.cwd
    data: dict[str, list[dict]] = {}
    lines: list[str] = []
    for raw in ctx.args.paths:
        path = _repo_path(raw, ctx.cwd, base)
        hits = graph.governing(path, include_proposed=ctx.args.all)
        data[path] = [adr_dict(a, ctx.out) for a in hits]
        lines.append(f"{path}:" if hits else f"{path}: no governing ADRs")
        lines += [f"  {a.id} {a.title} [{a.status}]" for a in hits]
    ctx.out.result(data, "\n".join(lines))


def _commits(ctx: Ctx, adrs: list[Adr]) -> list[git.Commit]:
    """Commits since the earliest drift baseline, or [] when stale-decision is off (SPEC §5)."""
    since = drift.earliest_baseline(adrs)
    if ctx.loc.root is None or ctx.loc.drift_commits == 0 or since is None:
        return []
    return git.commits_since(ctx.loc.root, since, getattr(ctx.args, "at", None))


def cmd_drift(ctx: Ctx) -> None:
    root = ctx.loc.root
    if root is None:
        raise AdrError("no-git", "adr drift needs a git repository")
    graph = AdrGraph(ctx.load().adrs)
    in_force = graph.in_force()
    if ctx.args.refs:
        wanted = {repo.resolve(graph.adrs, ref).number for ref in ctx.args.refs}
        in_force = [a for a in in_force if a.number in wanted]
    since = drift.earliest_baseline(in_force)
    commits = git.commits_since(root, since, ctx.args.at) if since else []
    drifts = drift.compute(in_force, commits)
    lines = []
    data = []
    for d in drifts:
        last = d.last  # local name so the type checker narrows Commit | None once
        line = (
            f"{ctx.out.paint(d.adr.id, 'bold')}  {d.adr.title}  "
            f"{len(d.commits)} commits / {len(d.files)} files "
            f"since {d.adr.baseline}"
        )
        if last:
            line += f"  last: {last.date} {last.subject}"
        lines.append(line)
        data.append(
            {
                "number": d.adr.number,
                "id": d.adr.id,
                "title": d.adr.title,
                "baseline": d.adr.baseline.isoformat(),
                "review-by": d.adr.review_by.isoformat() if d.adr.review_by else None,
                "revisit-if": d.adr.revisit_if,
                "commits": len(d.commits),
                "files": d.files,
                "last": {"commit": last.sha, "date": last.date.isoformat(), "subject": last.subject}
                if last
                else None,
            }
        )
    if unscoped := sum(1 for a in in_force if not a.scope):
        lines.append(f"{unscoped} in force without scope, not tracked")
    ctx.out.result(data, "\n".join(lines) or "nothing to track")


def _review(ctx: Ctx, graph: AdrGraph) -> list[Finding]:
    """The `review-overdue` and `stale-decision` findings for the ADRs in force."""
    in_force = graph.in_force()
    drifts = drift.compute(in_force, _commits(ctx, in_force))
    return drift.review_findings(in_force, drifts, today(), ctx.loc.drift_commits)


def cmd_prime(ctx: Ctx) -> None:
    graph = AdrGraph(ctx.load().adrs)
    root = ctx.loc.root
    at = getattr(ctx.args, "at", None)
    changed = git.working_changes(root) if root and at is None else []
    review = _review(ctx, graph)
    b = prime.briefing(graph, ctx.out.rel(ctx.loc.dir), changed, ctx.args.budget, review)

    def rows(adrs: list[Adr]) -> list[dict]:
        return [adr_dict(a, ctx.out, relations=graph.related(a.number)) for a in adrs]

    data = {
        "dir": ctx.out.rel(ctx.loc.dir),
        "counts": b.counts,
        "foreign": b.foreign,
        "in_force": rows(b.shown),
        "omitted": b.omitted,
        "needs_review": [finding_row(f) | {"path": ctx.out.rel(Path(f.path))} for f in b.review],
        "proposed": rows(b.proposed),
        "rules": prime.RULES_TEXT,
    }
    ctx.out.result(data, b.markdown)


def _lowest_proposed(graph: AdrGraph) -> Adr:
    proposed = [adr for adr in graph.adrs if adr.status is Status.PROPOSED and adr.native]
    if not proposed:
        raise AdrError("not-found", "no proposed ADR to accept")
    return min(proposed, key=lambda adr: adr.number)


def _review_target(graph: AdrGraph, review: list[Finding]) -> Adr:
    by_path = {str(adr.path): adr for adr in graph.in_force() if adr.native}
    for finding in review:
        if finding.path in by_path:
            return by_path[finding.path]
    raise AdrError("not-found", "no ADR needs review")


def cmd_instructions(ctx: Ctx) -> None:
    """Print the next step and how to take it: `init`, `new`, `accept` or `review`.

    Without ACTION the state decides (ADR 0016): no ADR directory means `init`; a proposed ADR
    in a dirty tree means `accept`; an overdue or stale ADR governing a changed path means
    `review`; otherwise `new`. REF names the ADR to `accept` or `review`.
    """
    loc, args = ctx.loc, ctx.args
    graph = AdrGraph(ctx.load().adrs) if loc.dir.is_dir() else None
    if graph is None and args.action in ("new", "accept", "review"):
        raise repo.no_dir(loc)
    changed = git.working_changes(loc.root) if loc.root else []
    review = _review(ctx, graph) if graph is not None else []
    action, target = args.action, None
    if args.ref:
        assert graph is not None
        target = repo.resolve(graph.adrs, args.ref)
        if action == "accept" and target.status is not Status.PROPOSED:
            raise AdrError(
                "invalid-transition",
                f"{target.id} is {target.status}; only proposed ADRs can be accepted",
                current=target.status.value,
                requested=Status.ACCEPTED.value,
            )
    if action is None:
        action, target = instructions.decide(graph, changed, review)
    elif action == "accept" and target is None:
        assert graph is not None
        target = _lowest_proposed(graph)
    elif action == "review" and target is None:
        assert graph is not None
        target = _review_target(graph, review)
    number = repo.next_number(loc)[0] if graph is not None else 1
    template = repo.template_text(loc) if graph is not None else ""
    rules = [*prime.RULES, *loc.rules]
    ins = instructions.plan(action, target, graph, changed, rules, template, number)
    data: dict = {
        "action": ins.action,
        "command": ins.command,
        "in_force": [
            adr_dict(adr, ctx.out, relations=graph.related(adr.number) if graph else {})
            for adr in ins.in_force
        ],
        "rules": ins.rules,
        "next_steps": ins.next_steps,
    }
    if ins.template is not None:
        data["template"] = ins.template
    if ins.number is not None:
        data["number"] = ins.number
    ctx.out.result(data, instructions.render(ins))


def cmd_renumber(ctx: Ctx) -> None:
    s = ctx.load()
    adr = repo.resolve(s.adrs, ctx.args.ref)
    old = ctx.out.rel(adr.path)
    new_path, changed = repo.renumber(s, adr, ctx.args.to)
    updated = [ctx.out.rel(a.path) for a in changed]
    lines = [f"renamed {old} -> {ctx.out.rel(new_path)}", *(f"updated {p}" for p in updated)]
    ctx.out.result({"from": old, "to": ctx.out.rel(new_path), "updated": updated}, "\n".join(lines))


def cmd_import(ctx: Ctx) -> int:
    """Plan the import of every foreign ADR; `--write` performs it when nothing blocks
    (design §4). Exit 1 when something blocks."""
    p = importer.build(ctx.load(), ctx.loc.root, today())
    written = bool(ctx.args.write and p.ok and (p.writes or p.removes))
    if written:
        importer.write(p)
    ctx.out.result(importer.as_json(p, ctx.out, written), importer.as_text(p, ctx.out, written))
    return 0 if p.ok else 1


def cmd_skill(ctx: Ctx) -> None:
    if ctx.args.install:
        target = ctx.cwd / ctx.args.install
        _install_skill(target)
        paths = [str(target / name) for name in SKILL_FILES]
        ctx.out.result({"installed": paths}, "\n".join(paths))
        return
    text = _skill_text("SKILL.md")
    ctx.out.result({"skill": text}, text)


def _skill_text(name: str) -> str:
    return repo.data_text(f"skills/adr/{name}").replace("{version}", __version__)


def build_parser() -> argparse.ArgumentParser:
    # Global flags work before and after the subcommand: the subparser copies use
    # SUPPRESS so they never overwrite a value given at the top level.
    common = argparse.ArgumentParser(add_help=False)
    parser = argparse.ArgumentParser(
        prog="adr", description="Git-native Architecture Decision Records.", epilog=AGENT_HINT
    )
    S = argparse.SUPPRESS
    for target, hidden in ((common, True), (parser, False)):
        target.add_argument(
            "--json",
            action="store_true",
            default=S if hidden else False,
            help="print JSON on stdout",
        )
        target.add_argument(
            "--dir",
            type=Path,
            default=S if hidden else None,
            help="ADR directory (overrides discovery)",
        )
        target.add_argument(
            "-q", "--quiet", action="store_true", default=S if hidden else False, help="no output"
        )
    parser.add_argument("--version", action="version", version=f"adr {__version__}")
    reads = argparse.ArgumentParser(add_help=False)
    for target, hidden in ((reads, True), (parser, False)):
        target.add_argument(
            "--at",
            metavar="REF",
            default=S if hidden else None,
            help="read ADRs as of a git revision (read commands only)",
        )
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add(
        name: str, func: Callable[[Ctx], int | None], help_: str, *, reads_: bool = False
    ) -> argparse.ArgumentParser:
        p = sub.add_parser(
            name, parents=[common, reads] if reads_ else [common], help=help_, description=help_
        )
        p.set_defaults(func=func, reads=reads_)
        return p

    p = add("init", cmd_init, "create the ADR directory, template and ADR 0001")
    p.add_argument("--force", action="store_true", help="overwrite the template and ADR 0001")
    p.add_argument(
        "--agents",
        action="store_true",
        help="add the `adr prime` line to AGENTS.md and install the skill, without asking",
    )

    p = add("new", cmd_new, "create a new ADR")
    p.add_argument("title", nargs="?", type=nonblank, help="prompted for on a terminal if omitted")
    p.add_argument("--accepted", action="store_true", help="create as accepted")
    p.add_argument("--tag", action="append", default=[])
    p.add_argument("--scope", action="append", default=[], help="repository-relative glob")
    p.add_argument("--review-by", metavar="DATE", help="when to revisit the decision (YYYY-MM-DD)")
    p.add_argument("--body-file", metavar="PATH", help="body below the title ('-' = stdin)")
    p.add_argument("--edit", action="store_true", help="open $VISUAL/$EDITOR afterwards")
    for relation in ("supersedes", *LINKABLE):
        p.add_argument(f"--{relation}", action="append", default=[], metavar="REF")
    p.add_argument("--force", action="store_true", help="supersede ADRs that are not accepted")

    p = add("show", cmd_show, "show one ADR", reads_=True)
    p.add_argument("ref")
    p.add_argument("--raw", action="store_true", help="print the file verbatim")
    p.add_argument("--no-body", action="store_true", help="omit the Markdown body")
    p.add_argument("--fields", type=field_names, metavar="NAMES", help="JSON fields to keep")

    p = add("list", cmd_list, "list ADRs", reads_=True)
    p.add_argument("--status", action="append", choices=[s.value for s in Status])
    p.add_argument("--tag", action="append")
    p.add_argument("--fields", type=field_names, metavar="NAMES", help="JSON fields to keep")

    add("index", cmd_index, "print a Markdown index table", reads_=True)

    for name, to in (
        ("accept", Status.ACCEPTED),
        ("reject", Status.REJECTED),
        ("deprecate", Status.DEPRECATED),
    ):
        p = add(name, _set_status(to), f"mark an ADR as {to}")
        p.add_argument("ref")
        p.add_argument("--force", action="store_true", help="allow any transition (repairs)")

    p = add("review", cmd_review, "record that an ADR was reviewed today")
    p.add_argument("ref")
    p.add_argument("--until", metavar="DATE", help="also set review-by to DATE (YYYY-MM-DD)")

    p = add("scope", cmd_scope, "print or edit the scope globs of an ADR")
    p.add_argument("ref")
    scope_edit = p.add_mutually_exclusive_group()
    # nonblank: an empty glob would be written as `scope: ['']`; `--set` alone is how to clear
    scope_edit.add_argument(
        "--add", action="append", default=[], type=nonblank, metavar="GLOB", help="add a glob"
    )
    scope_edit.add_argument(
        "--remove", action="append", default=[], type=nonblank, metavar="GLOB", help="remove a glob"
    )
    scope_edit.add_argument(
        "--set",
        nargs="*",
        type=nonblank,
        metavar="GLOB",
        help="replace all globs (no GLOB clears them)",
    )

    p = add("check", cmd_check, "validate all ADRs", reads_=True)
    p.add_argument("--strict", action="store_true", help="fail on warnings too")
    p.add_argument("--fix", action="store_true", help="repair mechanical findings, then check")
    p.add_argument("--diff", metavar="REF", help="also report changed files governed by ADRs")
    p.add_argument(
        "--format",
        choices=("text", "github", "gitlab"),
        default="text",
        help="text, GitHub Actions annotations or a GitLab Code Quality report",
    )

    p = add("supersede", cmd_supersede, "mark OLD as superseded by NEW")
    p.add_argument("old", metavar="OLD")
    p.add_argument("--by", required=True, metavar="NEW")
    p.add_argument("--force", action="store_true", help="supersede even if OLD is not accepted")

    for name, func, help_ in (
        ("link", cmd_link, "add a relation"),
        ("unlink", cmd_unlink, "remove a relation"),
    ):
        p = add(name, func, help_)
        p.add_argument("src", metavar="REF")
        p.add_argument("relation", choices=LINKABLE)
        p.add_argument("dst", metavar="REF")

    p = add("graph", cmd_graph, "render the ADR graph", reads_=True)
    p.add_argument("ref", nargs="?")
    p.add_argument("--relation", action="append", choices=FORWARD)
    p.add_argument("--depth", type=non_negative)
    p.add_argument("--reverse", action="store_true", help="follow inverse edges (impact)")
    p.add_argument("--format", choices=("text", "mermaid", "dot", "json"), default="text")
    p.add_argument("--rank", action="store_true", help="order ADRs by importance (PageRank)")

    p = add("renumber", cmd_renumber, "give an ADR a new number and update references")
    p.add_argument("ref")
    p.add_argument("--to", type=positive_int, required=True, metavar="N")

    p = add("import", cmd_import, "convert foreign ADRs to the native format", reads_=True)
    p.add_argument("--write", action="store_true", help="write the plan (default: dry run)")

    p = add("log", cmd_log, "show the git history of an ADR", reads_=True)
    p.add_argument("ref")

    p = add("trace", cmd_trace, "list the commits that cite an ADR", reads_=True)
    p.add_argument("ref")

    p = add("for", cmd_for, "list the ADRs in force that govern each path", reads_=True)
    p.add_argument("paths", nargs="+", metavar="PATH")
    p.add_argument("--all", action="store_true", help="include proposed ADRs")

    p = add("drift", cmd_drift, "show churn over each ADR's scope since its baseline", reads_=True)
    p.add_argument("refs", nargs="*", metavar="REF")

    p = add("prime", cmd_prime, "print the agent briefing", reads_=True)
    p.add_argument(
        "--budget", type=non_negative, metavar="N", help="limit decisions in force to about N words"
    )

    p = add("instructions", cmd_instructions, "print the next step and how to take it")
    p.add_argument("action", nargs="?", choices=("init", "new", "accept", "review"))
    p.add_argument("ref", nargs="?", metavar="REF", help="the ADR to accept or review")

    p = add("skill", cmd_skill, "print the bundled agent skill (SKILL.md)")
    p.add_argument(
        "--install", type=Path, metavar="DIR", help="write the skill and references into DIR"
    )
    parser.set_defaults(
        read_commands=[name for name, sp in sub.choices.items() if sp.get_default("reads")]
    )
    return parser


def main(
    argv: list[str] | None = None,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """Parse `argv`, run the command and return its exit code: 0, 1 (`check` findings or `import`
    blockers) or 3 (domain error, reported by `output.error`). `cwd` and `env` default to the
    process's, for tests.

    Flag combinations rejected with a usage error (exit 2): `--at` on a command that does not read
    ADRs; `graph --rank` with `--format mermaid` or `dot`; `check --json` with `--format` other
    than text; `check --fix` or `import --write` with `--at`; `new` without a title unless
    prompting is possible (a terminal, no `--json`, no `-q`).
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.at is not None and not args.reads:
        parser.error(f"--at is only valid for read commands ({', '.join(args.read_commands)})")
    if args.func is cmd_graph and args.rank and not args.json and args.format in ("mermaid", "dot"):
        parser.error("--rank supports only text and json output")
    if args.func is cmd_check and args.json and args.format != "text":
        parser.error("--format and --json are mutually exclusive")
    if args.func is cmd_check and args.fix and args.at is not None:
        parser.error("--fix cannot be combined with --at")
    if args.func is cmd_import and args.write and args.at is not None:
        parser.error("--write cannot be combined with --at")
    if args.func is cmd_new and args.title is None and not _prompting(args):
        parser.error("the following arguments are required: title")
    if args.func is cmd_instructions and args.ref and args.action not in ("accept", "review"):
        parser.error("REF needs `accept` or `review`")
    if getattr(args, "fields", None) is not None and not args.json:
        parser.error("--fields needs --json")
    if args.func is cmd_show and args.raw and args.no_body:
        parser.error("--raw and --no-body are mutually exclusive")
    cwd = (cwd or Path.cwd()).resolve()
    env = os.environ if env is None else env
    try:
        loc = repo.locate(cwd, env, args.dir)
        color = (
            not args.json
            and sys.stdout.isatty()
            and not env.get("NO_COLOR")
            and env.get("TERM") != "dumb"
        )
        out = Out(json_mode=args.json, quiet=args.quiet, base=loc.root or cwd, color=color)
        return args.func(Ctx(args, loc, out, cwd)) or EXIT_OK
    except UnknownField as exc:
        parser.error(f"unknown field: {exc}")
    except AdrError as exc:
        return error(exc, args.json)
    except OSError as exc:
        return error(AdrError("io", str(exc)), args.json)


def run() -> None:
    sys.exit(main())
