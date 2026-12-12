"""Locate the ADR directory, load ADRs, resolve references and write files."""

import datetime as dt
import difflib
import functools
import os
import re
import shutil
import tempfile
import time
import tomllib
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path

from adrinaline import extract, git
from adrinaline.frontmatter import FrontmatterError, flow, render, split
from adrinaline.graph import ACYCLIC, AdrGraph, Edge
from adrinaline.model import (
    LINKABLE,
    STORED_RELATIONS,
    TRANSITIONS,
    Adr,
    AdrError,
    Finding,
    Status,
    date_of,
    number_of,
    parse_adr,
)


@dataclass(frozen=True)
class Location:
    """Where ADRs live: `dir`, git toplevel `root` (None outside git), `template`, the
    `drift-commits` threshold from config (0 turns `stale-decision` off), and the project's
    `rules` for `adr instructions`."""

    dir: Path
    root: Path | None
    template: Path
    drift_commits: int = 0
    rules: tuple[str, ...] = ()


@dataclass
class AdrSet:
    """Parsed ADRs sorted by (number, slug), the findings for files that did not parse natively
    (errors, `bad-filename`, and the `foreign-format`/`conflict` warnings of foreign ADRs), and
    every number seen in a file name or extracted (including files that failed to parse)."""

    adrs: list[Adr]
    problems: list[Finding]
    numbers: set[int]
    extractions: dict[Path, extract.Extraction] = field(default_factory=dict)


def _ancestors(start: Path, top: Path | None) -> Iterator[Path]:
    for directory in (start, *start.parents):
        yield directory
        if directory == top:
            return


def _toml(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, OSError) as exc:
        raise AdrError("bad-config", f"{path}: {exc}", path=str(path)) from exc


def _config_table(directory: Path) -> dict | None:
    dedicated = directory / ".adrinaline.toml"
    if dedicated.is_file():
        return _toml(dedicated)
    pyproject = directory / "pyproject.toml"
    if pyproject.is_file():
        table = _toml(pyproject).get("tool", {}).get("adrinaline")
        if table is not None and not isinstance(table, dict):
            raise AdrError("bad-config", f"{pyproject}: [tool.adrinaline] must be a table")
        return table
    return None


def locate(cwd: Path, env: Mapping[str, str], explicit: Path | None = None) -> Location:
    """Find the ADR directory. First hit wins: `explicit` (--dir), `ADR_DIR`, config `dir`,
    `.adr-dir`, then `<git root or cwd>/docs/adr`.

    Config is the nearest `.adrinaline.toml` or `pyproject.toml` with `[tool.adrinaline]`, searched
    from `cwd` up to the git root; its paths are relative to the file. `--dir` and `ADR_DIR` are
    relative to `cwd`. Raises `bad-config` for an unreadable or mistyped config.
    """
    root = git.toplevel(cwd)
    table: dict = {}
    base = cwd
    for directory in _ancestors(cwd, root):
        found = _config_table(directory)
        if found is not None:
            table, base = found, directory
            break
    adr_dir_file = next(
        (d / ".adr-dir" for d in _ancestors(cwd, root) if (d / ".adr-dir").is_file()), None
    )
    for key in ("dir", "template"):
        if key in table and not isinstance(table[key], str):
            raise AdrError("bad-config", f"config key {key!r} must be a string")
    drift_commits = table.get("drift-commits", 0)
    if isinstance(drift_commits, bool) or not isinstance(drift_commits, int) or drift_commits < 0:
        raise AdrError("bad-config", "config key 'drift-commits' must be a non-negative integer")
    rules = table.get("rules", [])
    if not isinstance(rules, list) or not all(isinstance(rule, str) for rule in rules):
        raise AdrError("bad-config", "config key 'rules' must be a list of strings")
    if explicit is not None:
        directory = cwd / explicit
    elif env.get("ADR_DIR"):
        directory = cwd / env["ADR_DIR"]
    elif "dir" in table:
        directory = base / table["dir"]
    elif adr_dir_file is not None:
        directory = adr_dir_file.parent / adr_dir_file.read_text(encoding="utf-8").strip()
    else:
        directory = (root or cwd) / "docs" / "adr"
    directory = directory.resolve()
    template = (base / table["template"]) if "template" in table else directory / ".template.md"
    return Location(directory, root, template.resolve(), drift_commits, tuple(rules))


def no_dir(loc: Location) -> AdrError:
    return AdrError(
        "no-adr-dir", f"no ADR directory at {loc.dir}; run `adr init`", dir=str(loc.dir)
    )


SKIPPED = {"readme.md", "index.md", "template.md"}


def _foreign(path: Path, text: str, x: extract.Extraction) -> Adr:
    """The read-only `Adr` for an extracted file: parsed from the native file an import would
    write, converted body included, so it passes the same validation, then pointed back at the
    file as it is."""
    slug = _slug(x.stem) or slugify(x.title)
    adr = parse_adr(Path(f"{x.number:04d}-{slug}.md"), render(x.meta, x.converted))
    adr.path, adr.text, adr.body, adr.native = path, text, x.body, False
    return adr


def _complete(adrs: list[Adr], amended: list[tuple[Adr, list[int]]]) -> None:
    """Add the relation sides foreign ADRs state only once (SPEC §4): the inverse of every
    `supersedes`/`superseded-by` edge with a foreign side (native pairs are left to `check`),
    `amends` on the ADRs that "amended by" names, and one copy of a `relates-to` both foreign
    sides declare (kept on the lower number). In memory only: `meta` is untouched, so saving a
    native ADR does not write them."""
    by_number: dict[int, Adr] = {}
    for adr in adrs:
        by_number.setdefault(adr.number, adr)

    def add(target: Adr | None, name: str, number: int) -> None:
        if target is not None and number not in target.relations[name]:
            target.relations[name] = sorted([*target.relations[name], number])

    foreign = [adr for adr in adrs if not adr.native]
    for adr in adrs:
        for name, inverse in (("supersedes", "superseded-by"), ("superseded-by", "supersedes")):
            for n in adr.relations[name]:
                other = by_number.get(n)
                if other and not (adr.native and other.native):
                    add(other, inverse, adr.number)
    for adr, numbers in amended:
        for n in numbers:
            add(by_number.get(n), "amends", adr.number)
    for adr in foreign:
        for n in list(adr.relations["relates-to"]):
            other = by_number.get(n)
            if (
                other
                and not other.native
                and n < adr.number
                and adr.number in other.relations["relates-to"]
            ):
                adr.relations["relates-to"].remove(n)


def _provisional(taken: set[int], names: Iterable[str]) -> dict[str, int]:
    """Numbers for date-named files without one (SPEC §4): ordered by (date, name), counting on
    from the highest number in the set. They shift when a lower one is added."""
    dated = sorted((day, name) for name in names if (day := date_of(name)))
    return {name: n for n, (_, name) in enumerate(dated, max(taken, default=0) + 1)}


def parse_all(
    items: Iterable[tuple[Path, str]], dates: Callable[[], Mapping[str, dt.date]] = dict
) -> AdrSet:
    """Parse `(path, text)` pairs (SPEC §4).

    Dotfiles and `SKIPPED` names are left out. A file `parse_adr` rejects is read as a foreign ADR
    by `extract` unless it is native-shaped, its frontmatter block does not parse, or it is not
    `.md`: resolved, it joins the set with a `foreign-format` warning (plus any `conflict`);
    without a number it is a `bad-filename` warning; otherwise it is an error with the native
    code and what extraction missed. `dates` is handed to `extract.extract`. Date-named files
    without a number are numbered after every other file (`_provisional`), and every foreign
    file is then read again so links to them resolve.
    """
    adrs: list[Adr] = []
    problems: list[Finding] = []
    numbers: set[int] = set()
    amended: list[tuple[Adr, list[int]]] = []
    extractions: dict[Path, extract.Extraction] = {}
    pending: list[tuple[Path, str, AdrError, extract.Extraction | None]] = []
    for path, text in items:
        name = path.name
        if name.startswith(".") or name.lower() in SKIPPED:
            continue
        try:
            adrs.append(parse_adr(path, text))
            numbers.add(adrs[-1].number)
            continue
        except AdrError as exc:
            native = exc
        readable = (  # a broken frontmatter block is never read: it must not take a number
            name.endswith(".md")
            and not extract.native_shaped(name, text)
            and not extract.broken_frontmatter(text)
        )
        pending.append(
            (path, text, native, extract.extract(path, text, dates) if readable else None)
        )
    taken = numbers | {
        n for path, _, _, x in pending if (n := x.number if x else number_of(path.name))
    }
    provisional = _provisional(
        taken, [path.name for path, _, _, x in pending if x and x.number is None]
    )
    # links reach a date-named file by its name, whether its number is provisional or its own
    linked = provisional | {
        path.name: x.number for path, _, _, x in pending if x and x.number and date_of(path.name)
    }
    for path, text, native, x in pending:
        name = path.name
        if x is not None and linked:
            # ponytail: foreign files are extracted twice when date-named files exist; cheap, pure
            x = extract.extract(path, text, dates, linked)
        number = x.number if x is not None else number_of(name)
        if number is None:
            problems.append(
                Finding("bad-filename", "warning", str(path), f"{name}: not NNNN-slug.md, ignored")
            )
            continue
        if name not in provisional:  # provisional numbers shift; `adr new` must not count them
            numbers.add(number)
        base = native
        if native.code == "bad-filename":  # a foreign name: report what is wrong with the content
            try:
                parse_adr(Path(f"{number:04d}-x.md"), text)
            except AdrError as exc:
                base = AdrError(exc.code, exc.message.replace(f"{number:04d}-x.md", name))
        if x is None:  # native-shaped or broken frontmatter: the native error stands
            problems.append(Finding(base.code, "error", str(path), base.message))
            continue
        missing = x.problems
        if not missing:
            try:
                adr = _foreign(path, text, x)
            except AdrError as exc:
                missing = [exc.message]
            else:
                adr.provisional = name in provisional
        if missing:
            message = f"{base.message}; {'; '.join(missing)}; add the missing frontmatter by hand"
            problems.append(Finding(base.code, "error", str(path), message))
            continue
        adrs.append(adr)
        extractions[path] = x
        amended.append((adr, x.amended_by))
        problems.append(
            Finding(
                "foreign-format",
                "warning",
                str(path),
                f"{adr.id} is in a foreign format and read-only; `adr import` converts it"
                + (" and fixes its provisional number" if adr.provisional else ""),
                "adr import",
            )
        )
        problems += [
            Finding("conflict", "warning", str(path), f"{adr.id} {c}") for c in x.conflicts
        ]
    _complete(adrs, amended)
    adrs.sort(key=lambda adr: (adr.number, adr.slug))
    return AdrSet(adrs, problems, numbers, extractions)


def _read(path: Path) -> str:
    if path.name.startswith(".") or path.suffix != ".md" or path.name.lower() in SKIPPED:
        return ""  # skipped or warned about by parse_all; never read
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return ""  # parses as no-frontmatter


def load(loc: Location, at: str | None = None) -> AdrSet:
    """Read and parse the ADR directory, or its state at git revision `at`. Git add dates for
    foreign files without a date are read once, and only if one needs them.

    Raises `no-adr-dir` when the directory is missing.
    """
    root = loc.root
    dates = functools.cache(lambda: git.added_dates(root, loc.dir, at) if root else {})
    if at is not None:
        return parse_all(git.read_dir_at(root, at, loc.dir), dates)
    if not loc.dir.is_dir():
        raise no_dir(loc)
    paths = sorted(p for p in loc.dir.iterdir() if p.is_file())
    return parse_all(((p, _read(p)) for p in paths), dates)


def resolve(adrs: list[Adr], ref: str) -> Adr:
    """Find the one ADR a reference names. All digits match the number; anything else is
    slugified (`Use PostgreSQL` is `use-postgresql`) and matches an exact slug, else a slug that
    contains it.

    Raises `not-found` (with close matches as candidates) or `ambiguous`.
    """
    ref = ref.strip()
    if not ref:
        raise AdrError("not-found", "empty ADR reference", ref=ref)
    if ref.isascii() and ref.isdigit():
        hits = [adr for adr in adrs if adr.number == int(ref)]
    else:
        needle = _slug(ref)  # "Use PostgreSQL" == use-postgresql
        hits = [adr for adr in adrs if adr.slug == needle] or [
            adr for adr in adrs if needle and needle in adr.slug
        ]
    if not hits:
        by_slug = {a.slug: a.path.name for a in reversed(adrs)}  # first file per slug wins
        names = [by_slug[s] for s in difflib.get_close_matches(_slug(ref), by_slug, n=3)]
        hint = f"; did you mean {', '.join(n.removesuffix('.md') for n in names)}?" if names else ""
        raise AdrError("not-found", f"no ADR matches {ref!r}{hint}", ref=ref, candidates=names)
    if len(hits) > 1:
        names = [adr.path.name for adr in hits]
        raise AdrError(
            "ambiguous", f"{ref!r} matches {', '.join(names)}", ref=ref, candidates=names
        )
    return hits[0]


def atomic_write(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        if path.exists():
            shutil.copymode(path, tmp)
        else:
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(tmp, 0o666 & ~umask)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def writable(*adrs: Adr) -> None:
    """Raise `not-imported` for the first foreign ADR: only `adr import` writes foreign files."""
    for adr in adrs:
        if not adr.native:
            raise AdrError(
                "not-imported",
                f"{adr.id} ({adr.path.name}) is in a foreign format and read-only; "
                "`adr import` converts it",
                path=str(adr.path),
                number=adr.number,
            )


def stable(*adrs: Adr) -> None:
    """Raise `not-imported` for the first ADR with a provisional number: it shifts until
    `adr import`, so no file may store it."""
    for adr in adrs:
        if adr.provisional:
            raise AdrError(
                "not-imported",
                f"{adr.id} ({adr.path.name}) has a provisional number; `adr import` fixes it",
                path=str(adr.path),
                number=adr.number,
            )


def save(adr: Adr) -> None:
    writable(adr)
    adr.text = render(adr.meta, adr.body)
    atomic_write(adr.path, adr.text)


def provisional_numbers(adrs: Iterable[Adr]) -> set[int]:
    return {a.number for a in adrs if a.provisional}


def set_relation(adr: Adr, name: str, numbers: Iterable[int], skip: Iterable[int] = ()) -> None:
    """Set a relation in memory; the stored list leaves out `skip`, the provisional numbers of
    the set, because they shift until `adr import` (SPEC §4)."""
    values = sorted(set(numbers))
    adr.relations[name] = values
    if stored := [n for n in values if n not in set(skip)]:
        adr.meta[name] = flow(stored)
    else:
        adr.meta.pop(name, None)


def set_scope(adr: Adr, globs: list[str]) -> None:
    """Set the `scope` globs in memory, dropping the key when the list is empty; the caller
    saves."""
    adr.scope = list(globs)
    if adr.scope:
        adr.meta["scope"] = flow(adr.scope)
    else:
        adr.meta.pop("scope", None)


def set_status(adr: Adr, status: Status, today: dt.date) -> None:
    """Set the status and reset `date` to `today`, in memory only; the caller saves."""
    adr.status = status
    adr.date = today
    adr.meta["status"] = status.value
    adr.meta["date"] = today


def record_review(adr: Adr, today: dt.date, until: dt.date | None) -> None:
    adr.reviewed = today
    adr.meta["reviewed"] = today
    if until is not None:
        adr.review_by = until
        adr.meta["review-by"] = until


def transition(adr: Adr, to: Status, *, force: bool = False, today: dt.date) -> None:
    """`set_status` (so `date` is reset) if `TRANSITIONS` allows it or `force`, else raise
    `invalid-transition`. Does not save."""
    if not force and (adr.status, to) not in TRANSITIONS:
        raise AdrError(
            "invalid-transition",
            f"{adr.id}: cannot change status from {adr.status} to {to} (use --force to repair)",
            current=adr.status.value,
            requested=to.value,
        )
    set_status(adr, to, today)


def _slug(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")


def slugify(title: str) -> str:
    return _slug(title) or "untitled"


def data_text(name: str) -> str:
    return (files("adrinaline") / "data" / name).read_text(encoding="utf-8")


def template_text(loc: Location) -> str:
    if loc.template.is_file():
        return loc.template.read_text(encoding="utf-8")
    return data_text("template.md")


def render_new(
    template: str,
    title: str,
    status: Status,
    today: dt.date,
    body: str | None,
    tags: list[str],
    scope: list[str],
    review_by: dt.date | None = None,
) -> str:
    try:
        meta, template_body = split(template.replace("{title}", title))
    except FrontmatterError as exc:
        raise AdrError("bad-template", f"template: {exc}") from exc
    meta["status"] = status.value
    meta["date"] = today
    if tags:
        old = meta.get("tags") or []
        old = [old] if isinstance(old, str) else old
        if not isinstance(old, list) or not all(isinstance(t, str) for t in old):
            raise AdrError("bad-template", "template: tags must be a list of strings")
        meta["tags"] = flow(sorted({*old, *tags}))
    if scope:
        meta["scope"] = flow(list(dict.fromkeys(scope)))
    if review_by is not None:
        meta["review-by"] = review_by
    if body is not None:
        template_body = f"# {title}\n\n{body.strip()}\n"
    text = render(meta, template_body)
    try:  # validate before anything is written
        parse_adr(Path("0000-new.md"), text)
    except AdrError as exc:
        reason = exc.message.removeprefix("0000-new.md: ")
        raise AdrError("bad-template", f"template: {reason}") from exc
    return text


def numbers_in(directory: Path) -> set[int]:
    return {n for p in directory.iterdir() if (n := number_of(p.name)) is not None}


def next_number(loc: Location) -> tuple[int, dict[int, str]]:
    """The next free number and the numbers it skipped.

    One more than the highest number in the directory or on any other branch or remote-tracking
    ref; `skipped` maps numbers above the local maximum that another ref already holds to that
    ref. Any numbered `.md` file (model.number_of) holds its number, and so does a foreign or
    broken file that carries one in an `id` key or its title.
    """
    top = max(numbers_in(loc.dir) | load(loc).numbers, default=0)
    remote = git.numbers_on_refs(loc.root, loc.dir) if loc.root else {}
    skipped = {n: ref for n, ref in remote.items() if n > top}
    return max([top, *skipped]) + 1, skipped


_STALE_RESERVATION = 3600  # seconds; a crashed/killed `new` leaves a .NNNN.tmp behind forever


def _taken(directory: Path, number: int) -> bool:
    return number in numbers_in(directory)


def create_file(directory: Path, number: int, slug: str, text: str) -> Path:
    while True:
        if _taken(directory, number):
            number += 1
            continue
        path = directory / f"{number:04d}-{slug}.md"
        tmp = directory / f".{number:04d}.tmp"
        try:
            # Reserve the number with O_EXCL first
            tmp.touch(exist_ok=False)
        except FileExistsError:
            try:
                age = time.time() - tmp.stat().st_mtime
            except FileNotFoundError:
                continue  # race: the reservation is already gone, retry this number
            if age > _STALE_RESERVATION:
                tmp.unlink(missing_ok=True)  # abandoned by a crashed/killed process: reclaim it
                continue
            # Race: another live process took this number
            number += 1
            continue
        try:
            # Now write atomically to the final path
            atomic_write(path, text)
            return path
        finally:
            tmp.unlink(missing_ok=True)


def check_acyclic(graph: AdrGraph, relation: str, src: int, dst: int) -> None:
    if relation in ACYCLIC and (cycle := graph.cycle(relation, Edge(src, dst, relation))):
        path = " -> ".join(f"{n:04d}" for n in cycle)
        raise AdrError("cycle", f"this would create a {relation} cycle: {path}", cycle=cycle)


def supersede(graph: AdrGraph, old: Adr, new: Adr, *, force: bool, today: dt.date) -> None:
    """Make `new` supersede `old`: update both relation lists, set `old` to superseded (its
    `date` is reset) and write both files.

    Raises `self-relation`, `invalid-transition` (`old` is not accepted, unless `force`), `cycle`
    or `not-imported` (either ADR is in a foreign format).
    """
    writable(old, new)
    if old.number == new.number:
        raise AdrError("self-relation", f"{old.id} cannot supersede itself")
    if old.status is not Status.ACCEPTED and not force:
        raise AdrError(
            "invalid-transition",
            f"{old.id} is {old.status}; only accepted ADRs can be superseded "
            "(use --force to repair)",
            current=old.status.value,
            requested=Status.SUPERSEDED.value,
        )
    check_acyclic(graph, "supersedes", new.number, old.number)
    skip = provisional_numbers(graph.adrs)
    set_relation(new, "supersedes", [*new.relations["supersedes"], old.number], skip)
    set_relation(old, "superseded-by", [*old.relations["superseded-by"], new.number], skip)
    set_status(old, Status.SUPERSEDED, today)
    save(new)
    save(old)


def link(graph: AdrGraph, src: Adr, relation: str, dst: Adr) -> bool:
    if relation not in LINKABLE:
        raise AdrError("bad-relation", f"cannot link with {relation!r}; use one of {LINKABLE}")
    writable(src)
    stable(dst)
    if src.number == dst.number:
        raise AdrError("self-relation", f"{src.id} cannot {relation} itself")
    check_acyclic(graph, relation, src.number, dst.number)
    if dst.number in src.relations[relation]:
        return False
    if relation == "relates-to" and src.number in dst.relations["relates-to"]:
        return False
    set_relation(
        src, relation, [*src.relations[relation], dst.number], provisional_numbers(graph.adrs)
    )
    save(src)
    return True


def unlink(src: Adr, relation: str, dst: Adr, skip: Iterable[int] = ()) -> list[Adr]:
    pairs = [(src, dst), (dst, src)] if relation == "relates-to" else [(src, dst)]
    holders = [(h, t) for h, t in pairs if t.number in h.relations[relation]]
    writable(*(h for h, _ in holders))
    for holder, target in holders:
        set_relation(
            holder, relation, [n for n in holder.relations[relation] if n != target.number], skip
        )
        save(holder)
    return [h for h, _ in holders]


def file_names(names: Iterable[str]) -> re.Pattern[str] | None:
    """A pattern matching any of `names` as a whole file name: longest first, not preceded by a
    file name character (`3-x.md` does not match inside `13-x.md`). None for no names."""
    alternatives = "|".join(map(re.escape, sorted(names, key=len, reverse=True)))
    return re.compile(rf"(?<![\w.-])(?:{alternatives})") if alternatives else None


def rewrite_links(
    body: str, renamed: Mapping[str, str], pattern: re.Pattern[str] | None = None
) -> tuple[str, list[str]]:
    """`body` with every whole old file name in `renamed` replaced by its new name, and the old
    names found, in `renamed` order. `pattern` is `file_names(renamed)`, when the caller has it."""
    pattern = pattern or file_names(renamed)
    if pattern is None:
        return body, []
    found = set(pattern.findall(body))
    return pattern.sub(lambda m: renamed[m[0]], body), [o for o in renamed if o in found]


def renumber(s: AdrSet, adr: Adr, to: int) -> tuple[Path, list[Adr]]:
    """Rename `adr` to number `to`; return the new path and the other ADRs rewritten.

    Relations in other ADRs that point at the old number are rewritten, and `NNNN-slug.md` links
    in every body are updated. If the old number is shared by several ADRs, the numeric relations
    are left alone (they cannot tell which file is meant) and only the filename links change.
    Raises `exists` if `to` is taken, or `not-imported` if `adr` or an ADR that refers to it is
    in a foreign format.
    """
    if to in s.numbers:
        raise AdrError("exists", f"{to:04d} is already taken", number=to)
    old_name = adr.path.name
    new_path = adr.path.with_name(f"{to:04d}-{adr.slug}.md")
    unique = sum(1 for a in s.adrs if a.number == adr.number) == 1
    writable(adr)
    for other in s.adrs:
        if not other.native and (
            any(adr.number in other.meta.get(name, ()) for name in STORED_RELATIONS)
            or rewrite_links(other.text, {old_name: ""})[1]
        ):  # what the file declares: completed relations are in memory only
            raise AdrError(
                "not-imported",
                f"{other.id} ({other.path.name}) refers to {adr.id} and is in a foreign format, "
                "so it cannot be rewritten; `adr import` converts it",
                path=str(other.path),
                number=other.number,
            )
    changed: list[Adr] = []
    for other in s.adrs:
        if not other.native:
            continue  # refused above if it refers to `adr`; completed relations are not on disk
        touched = False
        if unique and other is not adr:
            for name in STORED_RELATIONS:
                stored = list(other.meta.get(name, ()))  # not `relations`: completed ones are
                if adr.number in stored:  # in memory only and must not reach the disk
                    set_relation(other, name, [to if n == adr.number else n for n in stored])
                    touched = True
        body, found = rewrite_links(other.body, {old_name: new_path.name})
        if found:
            other.body = body
            touched = True
        if touched and other is not adr:
            save(other)
            changed.append(other)
    atomic_write(new_path, render(adr.meta, adr.body))
    adr.path.unlink()
    return new_path, changed
