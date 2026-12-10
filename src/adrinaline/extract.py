"""Read ADRs written in other formats field by field (SPEC §4, "Foreign ADRs").

`extract` is pure. The read-only view (`repo.parse_all`) and `adr import` both build on it, so
what `adr` shows for a foreign file is what an import writes.
"""

import datetime as dt
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from ruamel.yaml.comments import CommentedMap

from adrinaline.frontmatter import FrontmatterError, FrontmatterMissing, flow, split
from adrinaline.model import FILENAME_RE, STORED_RELATIONS, Status, date_of, number_of, stem_of

SYNONYMS = {
    word: status
    for status, words in {
        Status.PROPOSED: ("proposed", "draft", "open"),
        Status.ACCEPTED: ("accepted", "approved", "adopted"),
        Status.REJECTED: ("rejected", "declined"),
        Status.DEPRECATED: ("deprecated", "retired", "obsolete"),
        Status.SUPERSEDED: ("superseded", "superceded", "replaced"),
    }.items()
    for word in words
}
"""First word of a status value -> native status. A constant, not configuration."""

KEYWORDS = {
    "superseded by": ("superseded-by", False),
    "superceded by": ("superseded-by", False),
    "replaced by": ("superseded-by", False),
    "supersedes": ("supersedes", False),
    "supercedes": ("supersedes", False),
    "replaces": ("supersedes", False),
    "amended by": ("amends", True),
    "amends": ("amends", False),
    "depends on": ("depends-on", False),
    "relates to": ("relates-to", False),
    "related to": ("relates-to", False),
    "related": ("relates-to", False),
    "see also": ("relates-to", False),
}
"""Relation phrase -> (relation, True when it is stored on the referenced ADR instead)."""

MAKERS = ("decision-makers", "deciders", "decision makers")
_HANDLED = {"status", "date", "tags", "related", *MAKERS, *STORED_RELATIONS}

_KEYWORD = re.compile(
    r"\b(" + "|".join(sorted(map(re.escape, KEYWORDS), key=len, reverse=True)) + r")\b", re.I
)
_LINK = re.compile(r"\[[^\]]{0,300}\]\(([^)\s]{1,300})\)")  # bounded: `.sub` scans every `[`
_PARTIAL = re.compile(r"\b(?:in parts?|partially|partly|partial)\b", re.I)
_ADR_N = re.compile(r"ADR[-_ ]?(\d+)\b", re.I)
_PADDED = re.compile(r"(?<!\w)0\d{3,}\b")  # the lookbehind keeps `.sub` from rescanning a digit run
_GAP = re.compile(r"(?:[\s,:&*_|]|\band\b|\([^()]*\))+", re.I)
# separators, then whole words up to a reference of any form `_refs` reads (`: rule 1 of ADR-3`);
# punctuation ends the words, so `none. See ADR-3` names no reference
_PROSE = re.compile(
    rf"(?:{_GAP.pattern})?(?:[A-Za-z0-9]+[ \t]+)*?"
    rf"(?=(?:{'|'.join(p.pattern for p in (_LINK, _ADR_N, _PADDED))}))",
    re.I,
)
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}")
_PAIR = re.compile(r"([A-Za-z](?:[\w -]*\w)?)\s*:\s*(.*)")
_FILLER = re.compile(r"(?:[\s,;:·|*_&—–-]|\band\b)+", re.I)
_BY = re.compile(r"^\s*by\b", re.I)  # anchored: unanchored, `.sub` rescans each space run
_QUOTE_ONLY = re.compile(r"\s*>[\s>]*")
_RULE_CELL = re.compile(r":?-+:?")
_DIGITS = re.compile(r"[0-9]{1,9}")
_MARKER = re.compile(r"^\s*(?:>\s?)*(?:[-*+]\s+)?")
_HEADING = re.compile(r"(#{1,6})\s+(.*)")  # linear: the closing `#`s are stripped in Python
_FENCE = re.compile(r"\s*(`{3,}|~{3,})(.*)")
_SEPARATOR = re.compile(r"(?<!\s)\s+[·|]\s+")  # the lookbehind keeps a space run from rescanning
_TITLE_PREFIX = re.compile(r"^(?:ADR[-_ ]?\d*|\d+)\s*[:.—–-]\s+", re.I)
_ID = re.compile(r"(?:ADR[-_ ]?)?(\d+)", re.I)
_H1_NUMBER = re.compile(r"^ADR[-_ ]?(\d+)", re.I)
_TABLE_KEY = re.compile(r"[A-Za-z][A-Za-z -]*:?")
_METADATA_START = re.compile(r"\s*(?:>|[-*+]\s|\|)")
_WORD = re.compile(r"[A-Za-z]+")


@dataclass
class Extraction:
    """What `extract` read from one file.

    `meta` is native frontmatter (other keys the file had are kept); `sources` names where
    `status` and `date` came from (`frontmatter`, `line N`, `filename` or `git`); `problems` are
    the required fields it could not resolve; `amended_by` lists ADRs that amend this one
    (stored on them).
    `converted` is the body an import writes and `removed` the file line numbers and text of the
    non-blank lines it drops.
    """

    number: int | None
    stem: str
    title: str
    meta: CommentedMap
    body: str
    sources: dict[str, str] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    converted: str = ""
    removed: list[tuple[int, str]] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    amended_by: list[int] = field(default_factory=list)


_STATUS_WORDS = frozenset(s.value for s in Status)
_NATIVE_STATUS = re.compile(rf"status:[ \t]*([\"']?)(?:{'|'.join(_STATUS_WORDS)})\1[ \t]*")


def native_shaped(name: str, text: str) -> bool:
    """A file `adr` would have written: `NNNN-slug.md` with frontmatter holding a native
    `status` and a `date`. Its parse errors stand; it is never read as a foreign file. Frontmatter
    that is not valid YAML or holds a bad date counts when its `---` block, read line by line, has
    a `status:` line that is only a native status word and a `date:` line."""
    if not FILENAME_RE.match(name):
        return False
    meta, raw, _, _ = _split(text)
    if raw:
        block = [line for _, line in raw]
        return any(_NATIVE_STATUS.fullmatch(line) for line in block) and any(
            line.startswith("date:") for line in block
        )
    status = meta.get("status")
    return isinstance(status, str) and status in _STATUS_WORDS and "date" in meta


def broken_frontmatter(text: str) -> bool:
    """A file that starts with `---` but whose frontmatter block does not parse. That is a native
    ADR with a mistake in it, never a foreign file: reading it leniently would take a status and
    relations out of a line the author got wrong, and apply them to the graph."""
    try:
        split(text)
    except FrontmatterMissing:
        return False
    except FrontmatterError:
        return True
    return False


def _split(text: str) -> tuple[CommentedMap, list[tuple[int, str]], str, int]:
    """(the frontmatter, empty unless it is valid YAML; the numbered lines of a frontmatter block
    that is not valid YAML; the body; the line number where the body starts)."""
    try:
        meta, body = split(text)
    except FrontmatterMissing:
        return CommentedMap(), [], text, 1
    except FrontmatterError:
        lines = text.splitlines(keepends=True)
        end = next((i for i, line in enumerate(lines[1:], 1) if line.rstrip("\r\n") == "---"), None)
        if end is None:
            return CommentedMap(), [], text, 1
        raw = [(i + 1, lines[i].rstrip("\r\n")) for i in range(1, end)]
        return CommentedMap(), raw, "".join(lines[end + 1 :]), end + 2
    return meta, [], body, len(text[: len(text) - len(body)].splitlines()) + 1


def _sections(
    body: str, start: int
) -> tuple[list[tuple[int, str]], list[tuple[int, str]], list[int]]:
    """The header lines (numbered from `start`) up to the first heading after the title that is
    not a `Status` heading, the non-blank lines of the first `Status` section anywhere, and the
    line numbers of that section, its heading included."""
    header: list[tuple[int, str]] = []
    status: list[tuple[int, str]] = []
    section: list[int] = []
    in_header, in_status, seen_status, seen_title = True, False, False, False
    fence = ""  # the run of backticks or tildes that opened the code block we are in
    for n, line in enumerate(body.splitlines(), start):
        if (edge := _FENCE.match(line)) and (
            # an opening fence (a backtick fence has no backtick in its info string), or the
            # closing one: the same character, at least as long, nothing after it
            (not fence and not (edge[1][0] == "`" and "`" in edge[2]))
            or (edge[1][0] == fence[:1] and len(edge[1]) >= len(fence) and not edge[2].strip())
        ):
            fence = "" if fence else edge[1]
            if in_status:
                section.append(n)
            continue
        if not fence and (heading := _HEADING.match(line)):
            is_status = (
                heading[2].strip().rstrip("#").strip().rstrip(":").strip().lower() == "status"
            )
            if (seen_title or len(heading[1]) > 1) and not is_status:
                in_header = False
            seen_title = seen_title or len(heading[1]) == 1
            in_status = is_status and not seen_status
            seen_status = seen_status or is_status
            if in_status:
                section.append(n)
            continue
        if in_status:
            section.append(n)
            if line.strip():
                status.append((n, line.strip()))
        elif in_header and not fence:
            header.append((n, line))
    return header, status, section


def _plain(line: str) -> str:
    """A header line without blockquote and list markers or bold markup."""
    return _MARKER.sub("", line, count=1).replace("**", "").replace("__", "").strip()


def _pairs(line: str, whole: bool = False) -> list[tuple[str, str]]:
    """`Key: value` pairs on one header line: a list item, plain line, blockquote, a run separated
    by `·` or `|`, or a table row (`| Key | value |`). Keys are lower-cased. With `whole`, none
    unless the line is nothing but pairs (a table row of exactly two cells)."""
    text = _plain(line)
    if text.startswith("|"):
        cells = [c.strip() for c in text.strip("|").split("|")]
        if len(cells) >= 2 and _TABLE_KEY.fullmatch(cells[0]) and not (whole and len(cells) > 2):
            return [(cells[0].rstrip(":").strip().lower(), cells[1])]
        return []
    matches = [_PAIR.fullmatch(part.strip()) for part in _SEPARATOR.split(text)]
    if whole and not all(matches):
        return []
    return [(m[1].strip().lower(), m[2].strip()) for m in matches if m]


def _raw_pairs(line: str) -> list[tuple[str, str]]:
    """The `key: value` pair of a frontmatter line that is not valid YAML, split at the first
    colon only, so the value stays whole (`title: A | B`, `status: superseded: [..](..)`)."""
    match = _PAIR.fullmatch(line)  # unstripped: an indented line belongs to a nested value
    return [(match[1].lower(), match[2].strip())] if match else []


def _numbers(value: str, names: Mapping[str, int]) -> set[int]:
    """The ADRs a relation value names: `3` and `[3, 4]` as numbers, else by the reference
    rules of `_refs`."""
    items = [item.strip() for item in value.strip().strip("[]").split(",") if item.strip()]
    if items and all(_DIGITS.fullmatch(item) for item in items):  # not `isdigit`: `²` passes it
        return {n for item in items if (n := int(item))}  # 0 is the template, not an ADR
    return set(_refs(value, 0, names))


def _table_rule(line: str) -> bool:
    """A Markdown table's rule row (`|---|:--:|`). Cell by cell, so the check stays linear."""
    return "|" in line and all(
        _RULE_CELL.fullmatch(cell.strip()) for cell in line.strip().strip("|").split("|")
    )


def _metadata(line: str) -> bool:
    """A header line shaped like metadata: a list item, blockquote or table row, or `Key: value`."""
    return bool(_METADATA_START.match(line) or _pairs(line))


def _groups(header: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """The metadata lines of the header, each joined with its continuation lines: the following
    lines that are non-blank and start with whitespace belong to the value above them, so a
    wrapped value is read as one. A non-indented line starts a new group."""
    groups: list[tuple[int, str]] = []
    i = 0
    while i < len(header):
        n, line = header[i]
        i += 1
        if not _metadata(line):
            continue
        joined = [line]
        while i < len(header) and header[i][1].strip() and header[i][1][:1].isspace():
            joined.append(header[i][1])
            i += 1
        groups.append((n, "\n".join(joined)))
    return groups


def _target(link: str, names: Mapping[str, int]) -> int | None:
    """The number of the ADR-directory file a link points at (a provisional one included)."""
    target = PurePosixPath(link.split("#")[0])
    if target.parent != PurePosixPath("."):
        return None
    return number_of(target.name) or names.get(target.name)


def _refs(text: str, pos: int, names: Mapping[str, int]) -> list[int]:
    """The run of ADR references starting at `pos`: links to files in the ADR directory, `ADR-N`,
    or zero-padded numbers, separated by commas, colons, `and`, `&`, pipes, whitespace or a
    parenthesised aside. Links elsewhere are skipped; any other token ends the run."""
    found: list[int] = []
    while True:
        if gap := _GAP.match(text, pos):
            pos = gap.end()
        if link := _LINK.match(text, pos):
            if n := _target(link[1], names):
                found.append(n)
            pos = link.end()
        elif tag := _ADR_N.match(text, pos):
            found.append(int(tag[1]))
            pos = tag.end()
        elif padded := _PADDED.match(text, pos):
            found.append(int(padded[0]))
            pos = padded.end()
        else:
            return found


def _partial(value: str) -> bool:
    """Whether a status value is neither superseded nor deprecated by its first word, so a
    `superseded by N` in it replaces part of the ADR (SPEC §4)."""
    return _status(value)[0] not in (Status.SUPERSEDED, Status.DEPRECATED)


def _scan(
    text: str,
    relations: dict[str, set[int]],
    amended_by: set[int],
    names: Mapping[str, int],
    partial: bool = False,
) -> None:
    """Read relation keywords and their references. With `partial` (a status value that is
    neither deprecated nor superseded), `superseded by N` means N replaces part of this ADR: N
    amends it. A qualifier (`in part`, `in parts`, `partially`, `partly`, `partial`) anywhere in
    the value says the same for a relation line, so a `supersedes` reads as `amends` and a
    `superseded by` as `amended by`; links are stripped first, so a link named partial is no
    qualifier, and link text holds no keyword. Words between a keyword and its first reference
    (`rule 1 of ADR-3`) are skipped; punctuation or the next keyword ends them."""
    unlinked = _LINK.sub(lambda link: " " * len(link[0]), text)  # same offsets, no link text
    qualified = bool(_PARTIAL.search(unlinked))
    matches = list(_KEYWORD.finditer(unlinked))
    stops = [m.start() for m in matches[1:]] + [len(text)]
    for match, stop in zip(matches, stops, strict=False):
        name, inverse = KEYWORDS[match[1].lower()]
        if qualified and name == "supersedes":
            name = "amends"
        inverse = inverse or ((partial or qualified) and name == "superseded-by")
        prose = _PROSE.match(text, match.end(), stop)
        start = prose.end() if prose else match.end()
        (amended_by if inverse else relations[name]).update(_refs(text, start, names))


def _leftover(text: str, names: Mapping[str, int]) -> tuple[str, set[int]]:
    """What `text` holds besides relation keywords, references, separators and emphasis, and the
    numbers its references name."""
    found: set[int] = set()

    def drop(match: re.Match[str]) -> str:
        n = _target(match[1], names) if match.re is _LINK else int(match[match.lastindex or 0])
        if n is None:
            return match[0]
        found.add(n)
        return " "

    for pattern in (_LINK, _ADR_N, _PADDED):
        text = pattern.sub(drop, text)
    return _FILLER.sub("", _KEYWORD.sub(" ", text)), found


def _consumed(key: str, value: str, x: Extraction, names: Mapping[str, int]) -> bool:
    """Whether a metadata pair holds nothing the frontmatter of `x` does not (SPEC §4, "Body").
    `key` is empty for a line of a `Status` section after its first."""
    meta = x.meta
    if key in MAKERS or key == "tags":
        return _names(value) == list(meta.get("tags" if key == "tags" else "decision-makers") or [])
    if key == "status":
        status, _, end = _status(value)
        if status is None or meta.get("status") != status.value:
            return False
        value = _BY.sub(" ", value[end:], count=1)
    elif key == "date":
        if _iso(value) != meta.get("date"):
            return False
    elif key and key not in KEYWORDS and key not in STORED_RELATIONS:
        return False
    day = meta.get("date")  # unresolved, it may be a raw string
    dated = isinstance(day, dt.date) and day.isoformat() in value
    if dated:
        value = value.replace(day.isoformat(), " ")
    rest, found = _leftover(value, names)
    related = {n for name in STORED_RELATIONS for n in meta.get(name) or ()} | set(x.amended_by)
    # a line of only separators (`---`) holds nothing the frontmatter has either
    return not rest and found <= related and (bool(key) or dated or bool(found))


def _convert(
    body: str,
    start: int,
    header: list[tuple[int, str]],
    section: list[int],
    x: Extraction,
    names: Mapping[str, int],
) -> tuple[str, list[tuple[int, str]]]:
    """The body an import writes (SPEC §4, "Body") and the non-blank lines it removes: metadata
    lines whose every value went into the frontmatter; a `Status` section left without content,
    heading included; a blockquote left with only `>` lines and a table left with only its header
    and rule; the blank lines after a removal when a blank line precedes it. The `# ` heading
    loses its number prefix. Nothing else changes."""
    lines = body.splitlines(keepends=True)
    drop: set[int] = set()
    for n, line in header:
        i = n - start
        following = lines[i + 1] if i + 1 < len(lines) else ""
        pairs = _pairs(line, whole=True)
        # a continuation is indented, or an item under a label with no value (`Deciders:`)
        continued = bool(following.strip()) and (
            following[:1].isspace()
            or (
                not all(v for _, v in pairs)
                and _METADATA_START.match(following) is not None
                and not _pairs(following)
            )
        )
        if pairs and not continued and all(_consumed(k, v, x, names) for k, v in pairs):
            drop.add(i)
    content = [n for n in section[1:] if lines[n - start].strip()]
    for k, n in enumerate(content):
        if _consumed("status" if k == 0 else "", _plain(lines[n - start]), x, names):
            drop.add(n - start)
    if section and all(n - start in drop for n in content):
        drop.update(n - start for n in section)
    block: list[int] = []
    for i in range(len(lines) + 1):
        if i < len(lines) and lines[i].strip():
            block.append(i)
            continue
        rest = [j for j in block if j not in drop]
        quote_only = all(_QUOTE_ONLY.fullmatch(lines[j]) for j in rest)
        table_head = (len(rest) == 1 and _table_rule(lines[rest[0]])) or (
            rest == block[:2]
            and len(rest) == 2
            and lines[rest[0]].lstrip().startswith("|")
            and _table_rule(lines[rest[1]])
        )
        if rest != block and (quote_only or table_head):
            drop.update(rest)
        block = []
    h1 = next((i for i, line in enumerate(lines) if line.startswith("# ")), None)
    if h1 is not None and x.title and lines[h1][2:].strip() != x.title:
        ending = lines[h1][len(lines[h1].rstrip("\r\n")) :]
        lines[h1] = f"# {x.title}{ending}"
    out: list[str] = []
    removed: list[tuple[int, str]] = []
    skip_blank = trailing = False
    for i, line in enumerate(lines):
        if i in drop:
            if line.strip():
                removed.append((i + start, line.rstrip("\r\n")))
            skip_blank = not out or not out[-1].strip()
            trailing = True
            continue
        if skip_blank and not line.strip():
            continue
        skip_blank = trailing = False
        out.append(line)
    if trailing:
        while out and not out[-1].strip():
            out.pop()
    return "".join(out), removed


def _status(value: str) -> tuple[Status | None, str, int]:
    """The native status of a status value, its first word and where that word ends."""
    match = _WORD.search(value)
    if not match:
        return None, "", 0
    return SYNONYMS.get(match[0].lower()), match[0], match.end()


def _iso(value: Any) -> dt.date | None:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    for match in _ISO.finditer(str(value)):
        try:
            return dt.date.fromisoformat(match[0])
        except ValueError:
            continue
    return None


def _names(value: Any) -> list[str]:
    """A YAML list, or a comma-separated string (`[a, b]` brackets allowed), as strings."""
    items = value if isinstance(value, list) else str(value).strip().strip("[]").split(",")
    return [str(item).strip().strip("\"'") for item in items if str(item).strip()]


def _first(pairs: list[tuple[int, str, str]], *keys: str) -> tuple[int, str] | None:
    """The line number and value of the first metadata line with one of `keys`."""
    return next(((n, v) for n, key, v in pairs if key in keys), None)


def _number(name: str, front: Mapping, pairs: list[tuple[int, str, str]], h1: str) -> int | None:
    if (n := number_of(name)) is not None:
        return n
    ids = [str(front.get(k, "")) for k in ("id", "adr")]
    ids += [value for _, key, value in pairs if key in ("id", "adr")]
    for value in ids:
        if match := _ID.fullmatch(value.strip()):
            return int(match[1]) or None
    match = _H1_NUMBER.match(h1)
    return int(match[1]) or None if match else None


def extract(
    path: Path,
    text: str,
    dates: Callable[[], Mapping[str, dt.date]] = dict,
    names: Mapping[str, int] | None = None,
) -> Extraction:
    """Read one foreign file (SPEC §4, "Foreign ADRs"). `dates` maps file names to the day git
    added them; it is called only when the file names no date. `names` maps the file names of
    date-named files to their numbers, provisional or their own, so links to them resolve."""
    names = names or {}
    front, raw, body, start = _split(text)
    h1 = next((line[2:].strip() for line in body.splitlines() if line.startswith("# ")), "")
    header, status_lines, section = _sections(body, start)
    raw_pairs = [(n, key, value) for n, line in raw for key, value in _raw_pairs(line)]
    pairs = raw_pairs + [(n, key, value) for n, line in header for key, value in _pairs(line)]
    meta = front
    problems: list[str] = []
    if raw:  # keep the other keys of a frontmatter block that is not valid YAML
        for i, (_, line) in enumerate(raw):
            for key, value in _raw_pairs(line):
                nested = not value and any(
                    following[1][:1].isspace() or following[1].startswith("- ")
                    for following in raw[i + 1 : i + 2]
                )
                if nested:
                    problems.append(
                        f"frontmatter is not valid YAML and `{key}` holds a nested value; "
                        "fix the YAML by hand"
                    )
                elif key not in _HANDLED:
                    meta[key] = value.strip("\"'")
    x = Extraction(
        number=_number(path.name, front, pairs, h1) or names.get(path.name),
        stem=stem_of(path.name),
        title=_TITLE_PREFIX.sub("", h1) or h1,
        meta=meta,
        body=body,
    )
    x.problems += problems
    if not x.title:
        x.problems.append("no `# ` title heading")
    relations: dict[str, set[int]] = {name: set() for name in STORED_RELATIONS}
    amended_by: set[int] = set()

    candidates: list[tuple[str, str]] = []
    if front.get("status") is not None:
        candidates.append((str(front["status"]), "frontmatter"))
    candidates += [(value, f"line {n}") for n, key, value in pairs if key == "status"]
    if status_lines:
        candidates.append((status_lines[0][1], f"line {status_lines[0][0]}"))
    status: Status | None = None
    if not candidates:
        x.problems.append(
            "no status (frontmatter `status`, a `Status:` line or a `Status` section)"
        )
    else:
        value, source = candidates[0]
        status, word, end = _status(value)
        if status is None:
            x.problems.append(f"status {word or value!r} ({source}) is not a known status")
        else:
            x.sources["status"] = source
            if status is Status.SUPERSEDED:
                relations["superseded-by"].update(_refs(value, end, names))
            for other, where in candidates[1:]:
                found = _status(other)[0]
                if found is not None and found is not status:
                    x.conflicts.append(
                        f"status: {status.value} ({source}) but {found.value} ({where})"
                    )
                    break

    dated: list[tuple[Any, str]] = []
    if "date" in front:
        dated.append((front["date"], "frontmatter"))
    dated += [(value, f"line {n}") for n, key, value in pairs if key == "date"]
    dated += candidates
    date = next(((d, s) for v, s in dated if (d := _iso(v)) is not None), None)
    if date is None and (day := date_of(path.name)) is not None:
        date = (day, "filename")
    if date is None and (day := dates().get(path.name)) is not None:
        date = (day, "git")
    if date is None:
        x.problems.append(
            "no date (frontmatter `date`, a `Date:` line, a date in the status, "
            "a date-named file, or the git commit that added the file)"
        )
    else:
        x.sources["date"] = date[1]

    front_makers = next((front[k] for k in MAKERS if front.get(k) is not None), None)
    line_makers = _first(pairs, *MAKERS)
    line_tags = _first(pairs, "tags")
    makers = front_makers or (line_makers[1] if line_makers else None)
    tags = front.get("tags") or (line_tags[1] if line_tags else None)

    checks = (  # frontmatter wins; a metadata line with another value is a conflict
        ("date", front.get("date"), _first(pairs, "date"), _iso),
        ("decision-makers", front_makers, line_makers, _names),
        ("tags", front.get("tags"), line_tags, _names),
    )
    for field_name, mine, line, norm in checks:
        if mine and line and norm(mine) != norm(line[1]) and norm(line[1]):
            shown = ", ".join(map(str, mine)) if isinstance(mine, list) else str(mine)
            x.conflicts.append(
                f"{field_name}: {shown} (frontmatter) but {line[1]} (line {line[0]})"
            )

    for key in (*STORED_RELATIONS, "related"):
        value = front.get(key)
        items = value if isinstance(value, list) else [] if value is None else [value]
        items += [v for _, k, v in raw_pairs if k == key]
        name = "relates-to" if key == "related" else key
        for item in items:
            if isinstance(item, int) and not isinstance(item, bool):
                relations[name].add(item)
            elif isinstance(item, str):
                relations[name].update(_numbers(item, names))
    status_at = {n: _partial(value) for n, key, value in pairs if key == "status"}
    status_at.update((n, _partial(value)) for n, value in status_lines[:1])
    for value, _ in candidates:
        _scan(value, relations, amended_by, names, _partial(value))
    for n, line in [*raw, *_groups(header), *status_lines]:
        if not line.lstrip().startswith("#"):
            _scan(_plain(line), relations, amended_by, names, status_at.get(n, False))

    for key in (*MAKERS, "related"):
        meta.pop(key, None)
    if status is not None:
        meta["status"] = status.value
    if date is not None:
        meta["date"] = date[0]
    if makers:
        meta["decision-makers"] = flow(_names(makers))
    if tags:
        meta["tags"] = flow(_names(tags))
    for name in STORED_RELATIONS:
        if relations[name]:
            meta[name] = flow(sorted(relations[name]))
        else:
            meta.pop(name, None)
    x.amended_by = sorted(amended_by)
    x.converted, x.removed = _convert(body, start, header, section, x, names)
    return x
