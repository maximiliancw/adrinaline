"""`adr import`: convert every foreign ADR to the native format (SPEC §4, "Importing")."""

import datetime as dt
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from adrinaline import git, repo
from adrinaline.check import run_checks
from adrinaline.frontmatter import render
from adrinaline.model import STORED_RELATIONS, Finding, Status
from adrinaline.output import Out, finding_row


@dataclass
class Plan:
    files: list[dict]
    completed: list[dict]
    links: list[dict]
    external_links: list[dict]
    blockers: list[Finding]
    writes: dict[Path, str]
    removes: list[Path]

    @property
    def ok(self) -> bool:
        return not self.blockers


def _value(v: Any) -> Any:
    return v.isoformat() if isinstance(v, dt.date) else v


def _h1(body: str) -> str | None:
    return next((line[2:].strip() for line in body.splitlines() if line.startswith("# ")), None)


def _same_file(a: Path, b: Path) -> bool:
    """Whether two names reach one file (a case-only rename on a case-insensitive file system)."""
    return a.exists() and b.exists() and a.samefile(b)


def _holds(path: Path, text: str) -> bool:
    try:
        return path.read_text(encoding="utf-8") == text
    except UnicodeDecodeError:
        return False


def build(s: repo.AdrSet, root: Path | None, today: dt.date | None = None) -> Plan:
    """The import plan for the whole set: final texts, what changes and what blocks."""
    foreign = [a for a in s.adrs if not a.native]
    target = {a.path: a.path.with_name(f"{a.number:04d}-{a.slug}.md") for a in foreign}
    renamed = {old.name: new.name for old, new in target.items() if old != new}
    old_name = repo.file_names(renamed)
    p = Plan([], [], [], [], [f for f in s.problems if f.severity == "error"], {}, [])
    later: dict[Path, str] = {}
    for adr in s.adrs:  # sorted by number: natives land in `writes` first, foreign in `later`
        x = s.extractions.get(adr.path)
        path = target.get(adr.path, adr.path)
        touched = False
        for name in STORED_RELATIONS:
            stored = set(adr.meta.get(name, ()))
            if set(adr.relations[name]) != stored:
                repo.set_relation(adr, name, adr.relations[name])
                touched = True
                if adr.native:
                    p.completed += [
                        {"path": path, "relation": name, "to": n}
                        for n in sorted(set(adr.relations[name]) - stored)
                    ]
        superseded = adr.status is Status.SUPERSEDED
        if adr.native and touched and adr.relations["superseded-by"] and not superseded:
            repo.set_status(adr, Status.SUPERSEDED, today or dt.date.today())  # as `supersede`
            p.completed.append({"path": path, "relation": "status", "to": "superseded"})
        body = x.converted if x else adr.body
        body, found = repo.rewrite_links(body, renamed, old_name)
        p.links += [{"path": path, "from": o, "to": renamed[o]} for o in found]
        text = render(adr.meta, body)
        if x is None:
            if touched or found:  # a native file is rewritten only for what the import adds
                p.writes[path] = text
            continue
        if (
            path != adr.path
            and path.exists()
            and not _same_file(path, adr.path)
            and not _holds(path, text)
        ):
            p.blockers.append(Finding("exists", "error", str(path), f"{path.name} already exists"))
        if path in later:
            p.blockers.append(
                Finding("duplicate-number", "error", str(path), f"two ADRs convert to {path.name}")
            )
        later[path] = text
        if path != adr.path:
            p.removes.append(adr.path)
        p.files.append(
            {
                "from": adr.path,
                "to": path,
                "number": adr.number,
                "fields": {
                    k: {"value": _value(v), "source": x.sources.get(k)} for k, v in adr.meta.items()
                },
                "removed": [{"line": n, "text": t} for n, t in x.removed],
                "title": {"from": a, "to": b} if (a := _h1(x.body)) != (b := _h1(body)) else None,
            }
        )
    p.writes |= later
    # the set as it will be on disk (D3: a target that already holds its text counts as written)
    after = {a.path: a.text for a in s.adrs if a.native} | p.writes
    for old in p.removes:
        after.pop(old, None)
    converted = repo.parse_all(after.items())
    p.blockers += [f for f in run_checks(converted, template_exists=True) if f.severity == "error"]
    if root and old_name:
        # ADR files are rewritten or converted; a README or index beside them is not
        adr_files = {str(a.path) for a in s.adrs}
        p.external_links = [
            {"path": path, "line": line, "target": m[0]}
            for path, line, text in git.grep(root, list(renamed))
            if str(root / path) not in adr_files and (m := old_name.search(text))
        ]
    return p


def write(p: Plan) -> None:
    """Write `p` (D3): natives first, then converted files in number order, then remove every
    old name. Every write is atomic, so a rerun after a crash converges."""
    for path, text in p.writes.items():
        repo.atomic_write(path, text)
    new = {f["from"]: f["to"] for f in p.files}
    for old in p.removes:
        if _same_file(old, new[old]):  # one file, two names: rename it, never unlink it
            old.rename(new[old])
        else:
            old.unlink(missing_ok=True)


def _rel(out: Out, path: str) -> str:
    return out.rel(Path(path)) if Path(path).is_absolute() else path


def as_json(p: Plan, out: Out, written: bool) -> dict:
    rel = out.rel
    return {
        "ok": p.ok,
        "written": written,
        "files": [f | {"from": rel(f["from"]), "to": rel(f["to"])} for f in p.files],
        "completed": [c | {"path": rel(c["path"])} for c in p.completed],
        "links": [link | {"path": rel(link["path"])} for link in p.links],
        "external_links": p.external_links,
        "blockers": [finding_row(b) | {"path": _rel(out, b.path)} for b in p.blockers],
    }


def as_text(p: Plan, out: Out, written: bool) -> str:
    lines: list[str] = []
    for f in p.files:
        lines.append(f"{out.rel(f['from'])} -> {out.rel(f['to'])}")
        for name, v in f["fields"].items():
            src = v["source"]
            note = f" ({src}{', inferred' if src == 'git' else ''})" if src else ""
            lines.append(f"  {name}: {v['value']}{note}")
        if f["title"]:
            lines.append(f"  title: {f['title']['from']!r} -> {f['title']['to']!r}")
        lines += [f"  removed line {r['line']}: {r['text']}" for r in f["removed"]]
    lines += [f"completed: {out.rel(c['path'])} {c['relation']} {c['to']}" for c in p.completed]
    lines += [f"link: {out.rel(k['path'])} {k['from']} -> {k['to']}" for k in p.links]
    lines += [f"not rewritten: {e['path']}:{e['line']} {e['target']}" for e in p.external_links]
    lines += [
        f"blocker: {_rel(out, b.path)}{': ' if b.path else ''}{b.code}: {b.message}"
        for b in p.blockers
    ]
    if not p.ok:
        lines.append(f"{len(p.blockers)} blockers")
    elif written:
        lines.append(f"imported {len(p.files)} ADRs")
    else:
        lines.append("run `adr import --write`" if p.files else "nothing to import")
    return "\n".join(lines)
