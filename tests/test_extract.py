import datetime as dt
import time
from pathlib import Path

import pytest

from adrinaline.extract import broken_frontmatter, extract, native_shaped
from adrinaline.model import STORED_RELATIONS

D = dt.date
GIT_DAY = D(2024, 1, 2)


def run(name: str, text: str, dates: dict | None = None):
    return extract(Path("d") / name, text, lambda: dates or {})


MADR2 = (
    "# Use a cache\n\n* Status: accepted\n* Deciders: Ada, Grace\n* Date: 2019-05-01\n\n"
    "## Context and Problem Statement\n\nText.\n"
)

# name, text, expected number, expected title, expected meta subset, expected amended_by
CASES = {
    "adr-tools": (
        "0002-use-a-queue.md",
        "# 2. Use a queue\n\nDate: 2016-02-12\n\n## Status\n\nAccepted\n\n"
        "Supercedes [1. Use files](0001-use-files.md)\n\n## Context\n\nText.\n",
        2,
        "Use a queue",
        {"status": "accepted", "date": D(2016, 2, 12), "supersedes": [1]},
        [],
    ),
    "adr-tools-superseded": (
        "0001-use-files.md",
        "# 1. Use files\n\nDate: 2015-01-01\n\n## Status\n\n"
        "Superceded by [2. Use a queue](0002-use-a-queue.md)\n",
        1,
        "Use files",
        {"status": "superseded", "superseded-by": [2]},
        [],
    ),
    "madr2": (
        "0003-use-a-cache.md",
        MADR2,
        3,
        "Use a cache",
        {"status": "accepted", "date": D(2019, 5, 1), "decision-makers": ["Ada", "Grace"]},
        [],
    ),
    "crlf": (
        "0003-use-a-cache.md",
        MADR2.replace("\n", "\r\n"),
        3,
        "Use a cache",
        {"status": "accepted", "date": D(2019, 5, 1), "decision-makers": ["Ada", "Grace"]},
        [],
    ),
    "madr3-capitalised": (
        "0004-use-x.md",
        "---\nstatus: Accepted\ndate: 2022-01-02\ndeciders: Ada\n---\n# Use X\n",
        4,
        "Use X",
        {"status": "accepted", "date": D(2022, 1, 2), "decision-makers": ["Ada"], "deciders": None},
        [],
    ),
    "madr4-without-date": (
        "0005-use-y.md",
        "---\nstatus: proposed\ndecision-makers: [Ada]\n---\n# Use Y\n",
        5,
        "Use Y",
        {"status": "proposed", "date": GIT_DAY, "decision-makers": ["Ada"]},
        [],
    ),
    "log4brains-template": (
        "0006-use-z.md",
        "# Use Z\n\n- Status: draft\n- Deciders: Ada\n- Date: 2021-03-04\n- Tags: queue, infra\n\n"
        "## Context\n",
        6,
        "Use Z",
        {"status": "proposed", "date": D(2021, 3, 4), "tags": ["queue", "infra"]},
        [],
    ),
    "status-section-with-date": (
        "adr-003-use-a-port.md",
        "# ADR-003: Use a port\n\n### Status\nAccepted · 2025-09-14\n\n### Context\nText.\n",
        3,
        "Use a port",
        {"status": "accepted", "date": D(2025, 9, 14)},
        [],
    ),
    "invalid-yaml-frontmatter": (
        "0050-even-spacing.md",
        '---\nid: ADR-0050\ntitle: "Even spacing"\nstatus: superseded: [ADR-0064](./0064-x.md)\n'
        "date: 2026-11-13\nsupersedes: [ADR-0048](./0048-y.md)\ntags: [core, worldgen]\n---\n\n"
        "# ADR-0050: Even spacing\n\n## Context\n",
        50,
        "Even spacing",
        {
            "status": "superseded",
            "date": D(2026, 11, 13),
            "superseded-by": [64],
            "supersedes": [48],
            "tags": ["core", "worldgen"],
            "id": "ADR-0050",
            "title": "Even spacing",
        },
        [],
    ),
    "compound-status": (
        "0004-use-a-gateway.md",
        "# 0004: Use a gateway\n\nStatus: accepted; context amended by 0008 (gateway change); "
        "amended by 0011 (masking)\nDeciders: the owner\n\n## Context\n",
        4,
        "Use a gateway",
        {"status": "accepted", "date": GIT_DAY, "decision-makers": ["the owner"]},
        [8, 11],
    ),
    "blockquote-header": (
        "0005-data-store.md",
        '---\nadr: 0005\ntitle: "Data store"\nstatus: Accepted\ndate: 2026-09-08\ndeciders: Ada\n'
        "supersedes: []\nsuperseded-by: []\ntags: [architecture]\n---\n\n"
        "# ADR-0005 — Data store\n\n> **Status:** Accepted · **Date:** 2026-09-08 · "
        "**Deciders:** Ada\n>\n> Supersedes: — · Superseded by: —\n\n## Context\n",
        5,
        "Data store",
        {
            "status": "accepted",
            "date": D(2026, 9, 8),
            "decision-makers": ["Ada"],
            "supersedes": None,
            "superseded-by": None,
        },
        [],
    ),
    "related-links-with-asides": (
        "0010-map-roles.md",
        "# ADR-0010 — Map roles\n\n- **Status:** Superseded by ADR-0018\n- **Date:** 2026-06-22\n"
        "- **Related:** [ADR-0008](./0008-a.md) (team model), [ADR-0009](./0009-b.md) (theming), "
        "[ROADMAP.md](../../ROADMAP.md)\n\n## Context\n",
        10,
        "Map roles",
        {"status": "superseded", "superseded-by": [18], "relates-to": [8, 9]},
        [],
    ),
    "related-amends-wrapped": (
        "0004-new.md",
        "# 4. New decision\n\n- Status: Accepted\n- Date: 2026-04-01\n- Related: amends\n"
        "  [ADR 0002](0002-adr-2.md) (its first half stays) and "
        "[ADR 0003](0003-adr-3.md) (item 1 restated)\n",
        4,
        "New decision",
        {"status": "accepted", "date": D(2026, 4, 1), "amends": [2, 3]},
        [],
    ),
    "related-supersedes-wrapped": (
        "0005-sup.md",
        "# 5. Supersedes decision\n\n- Status: Accepted\n- Date: 2026-04-01\n"
        "- Related: supersedes\n  [ADR 0001](0001-adr-1.md) (fully replaced)\n",
        5,
        "Supersedes decision",
        {"status": "accepted", "date": D(2026, 4, 1), "supersedes": [1]},
        [],
    ),
    "supersedes-after-prose": (
        "0002-queue-ordering.md",
        "# 2. Queue ordering\n\n- Status: Accepted\n- Date: 2026-02-01\n"
        "- Supersedes: rule 1 of [ADR 0001](0001-use-queue.md)\n",
        2,
        "Queue ordering",
        {"status": "accepted", "date": D(2026, 2, 1), "supersedes": [1]},
        [],
    ),
    "keyword-in-link-text": (
        "0002-queue-ordering.md",
        "# 2. Queue ordering\n\n- Status: Accepted\n- Date: 2026-02-01\n"
        "- Supersedes: rule 1 of [Related work](0001-use-queue.md)\n",
        2,
        "Queue ordering",
        {"status": "accepted", "date": D(2026, 2, 1), "supersedes": [1]},
        [],
    ),
    "punctuation-ends-the-prose": (
        "0002-queue-ordering.md",
        "# 2. Queue ordering\n\n- Status: Accepted\n- Date: 2026-02-01\n"
        "- Supersedes: none. This builds on ADR 0001\n- Related: Quadr 5 (ADR 3 pending)\n",
        2,
        "Queue ordering",
        {"status": "accepted", "date": D(2026, 2, 1)},
        [],
    ),
    "supersedes-in-part-is-an-amendment": (
        "0002-queue-ordering.md",
        "# 2. Queue ordering\n\n- Status: Accepted\n- Date: 2026-02-01\n"
        "- Supersedes: [ADR 0001](0001-use-queue.md) rule 1 in part (the ordering condition)\n",
        2,
        "Queue ordering",
        {"status": "accepted", "date": D(2026, 2, 1), "amends": [1]},
        [],
    ),
    "superseded-by-in-part-is-an-amendment": (
        "0010-registry.md",
        "# 10. Registry\n\n- Status: Accepted\n- Date: 2020-01-01\n"
        "- Superseded by: [ADR 0018](0018-new.md) in part\n",
        10,
        "Registry",
        {"status": "accepted", "date": D(2020, 1, 1)},
        [18],
    ),
    "partially-supersedes-prefix-is-an-amendment": (
        "0002-queue-ordering.md",
        "# 2. Queue ordering\n\n- Status: Accepted\n- Date: 2026-02-01\n"
        "- Partially supersedes [ADR 0001](0001-use-queue.md)\n",
        2,
        "Queue ordering",
        {"status": "accepted", "date": D(2026, 2, 1), "amends": [1]},
        [],
    ),
    "supersedes-with-an-aside-stays-full": (
        "0002-queue-ordering.md",
        "# 2. Queue ordering\n\n- Status: Accepted\n- Date: 2026-02-01\n"
        "- Supersedes: [ADR 0001](0001-use-queue.md) (because it was wrong)\n",
        2,
        "Queue ordering",
        {"status": "accepted", "date": D(2026, 2, 1), "supersedes": [1]},
        [],
    ),
    "supersedes-with-an-explanatory-clause-stays-full": (
        "0002-queue-ordering.md",
        "# 2. Queue ordering\n\n- Status: Accepted\n- Date: 2026-02-01\n"
        "- Supersedes: [ADR 0001](0001-use-queue.md), which was adopted in 2020\n",
        2,
        "Queue ordering",
        {"status": "accepted", "date": D(2026, 2, 1), "supersedes": [1]},
        [],
    ),
    "supersedes-link-named-partial-stays-full": (
        "0002-queue-ordering.md",
        "# 2. Queue ordering\n\n- Status: Accepted\n- Date: 2026-02-01\n"
        "- Supersedes: [Partial rollout](0003-partial-rollout.md)\n",
        2,
        "Queue ordering",
        {"status": "accepted", "date": D(2026, 2, 1), "supersedes": [3]},
        [],
    ),
    "amended-by-bullet": (
        "0042-prebuilt-store.md",
        "# 42. Prebuilt store\n\n- Status: Accepted\n- Date: 2026-06-22\n"
        "- **Amended by [ADR 0061](0061-full.md):** the manifest becomes\n  multi-catalog.\n\n"
        "## Context\n",
        42,
        "Prebuilt store",
        {"status": "accepted", "amends": None},
        [61],
    ),
    "table": (
        "0007-use-t.md",
        "# Use T\n\n| Field | Value |\n|---|---|\n| Status | Rejected |\n| Date | 2020-01-01 |\n\n"
        "## Context\n",
        7,
        "Use T",
        {"status": "rejected", "date": D(2020, 1, 1)},
        [],
    ),
}


@pytest.mark.parametrize("case", CASES)
def test_dialects(case):
    name, text, number, title, meta, amended_by = CASES[case]
    x = run(name, text, {name: GIT_DAY})
    assert x.problems == []
    assert (x.number, x.title, x.amended_by) == (number, title, amended_by)
    assert {key: x.meta.get(key) for key in meta} == meta


def test_partial_supersession_leaves_no_full_relation_key():
    x = run(
        "0002-queue-ordering.md",
        "# 2. Queue ordering\n\n- Status: Accepted\n- Date: 2026-02-01\n"
        "- Supersedes: [ADR 0001](0001-use-queue.md) rule 1 in part (the ordering condition)\n",
    )
    assert x.meta.get("amends") == [1] and "supersedes" not in x.meta
    x = run(
        "0010-registry.md",
        "# 10. Registry\n\n- Status: Accepted\n- Date: 2020-01-01\n"
        "- Superseded by: [ADR 0018](0018-new.md) in part\n",
    )
    assert x.amended_by == [18] and "superseded-by" not in x.meta


def test_supersession_asides_and_link_names_are_not_qualifiers():
    for case, number in [
        ("supersedes-with-an-aside-stays-full", 1),
        ("supersedes-with-an-explanatory-clause-stays-full", 1),
        ("supersedes-link-named-partial-stays-full", 3),
    ]:
        name, text, *_ = CASES[case]
        x = run(name, text)
        assert x.meta["supersedes"] == [number] and "amends" not in x.meta, case


def test_a_qualifier_word_inside_an_aside_or_clause_downgrades():
    """Accepted trade-off (issue #80): the qualifier is searched in the whole value outside links,
    so one inside an aside or a clause downgrades too. Stripping asides would miss `(in part)`,
    and a clause grammar over prose is not worth it; the dry run shows the downgrade."""
    for line in (
        "- Supersedes: [ADR 0001](0001-use-queue.md) (partially adopted)",
        "- Supersedes: [ADR 0001](0001-use-queue.md), which was partially adopted",
    ):
        x = run("0002-q.md", f"# Q\n\n- Status: Accepted\n- Date: 2026-02-01\n{line}\n")
        assert x.meta.get("amends") == [1] and "supersedes" not in x.meta, line


def test_sources_name_frontmatter_lines_and_git():
    x = run("0005-use-y.md", "---\nstatus: proposed\n---\n# Use Y\n", {"0005-use-y.md": GIT_DAY})
    assert x.sources == {"status": "frontmatter", "date": "git"}
    x = run("0003-use-a-cache.md", MADR2)
    assert x.sources == {"status": "line 3", "date": "line 5"}


def test_git_dates_are_read_only_when_needed():
    def boom():
        raise AssertionError("dates() called")

    assert extract(Path("d/0003-use-a-cache.md"), MADR2, boom).problems == []


def test_unknown_status_is_a_problem_naming_the_line():
    x = run("0008-p.md", "# Use P\n\n- Status: ⚠️ Partially implemented\n- Date: 2026-03-12\n")
    assert x.problems == ["status 'Partially' (line 3) is not a known status"]


def test_missing_fields_are_problems():
    x = run("0008-p.md", "nothing here\n")
    assert [p.split(" (")[0] for p in x.problems] == [
        "no `# ` title heading",
        "no status",
        "no date",
    ]


def test_frontmatter_wins_and_a_disagreeing_line_is_a_conflict():
    x = run(
        "0009-c.md", "---\nstatus: accepted\n---\n# Use C\n\n- Status: Draft\n- Date: 2020-01-01\n"
    )
    assert x.meta["status"] == "accepted" and x.meta["date"] == D(2020, 1, 1)
    assert x.conflicts == ["status: accepted (frontmatter) but proposed (line 6)"]


def test_keyword_without_reference():
    x = run(
        "0011-k.md",
        "# K\n\n- Status: accepted\n- Date: 2020-01-01\n"
        "- Related: see the RFC (link) and [spec](../SPEC.md)\n",
    )
    assert x.problems == [] and "relates-to" not in x.meta


def test_number_from_frontmatter_id_or_heading():
    assert run("use-x.md", "# ADR-7: Use X\n").number == 7
    assert run("use-x.md", "---\nid: ADR-0009\n---\n# Use X\n").number == 9
    assert run("notes.md", "# Notes\n").number is None


@pytest.mark.parametrize(
    ("heading", "title"),
    [
        ("42. A", "A"),
        ("0004: A", "A"),
        ("ADR-003: A", "A"),
        ("ADR-0010 — A", "A"),
        ("ADR 7 - A", "A"),
        ("ADR: A", "A"),
        ("3-tier caching", "3-tier caching"),
        ("ADRs everywhere", "ADRs everywhere"),
    ],
)
def test_title_prefixes(heading, title):
    assert run("0001-a.md", f"# {heading}\n").title == title


@pytest.mark.parametrize(
    ("name", "stem"),
    [
        ("adr-003-use-a-port.md", "use-a-port"),
        ("0042-prebuilt-store.md", "prebuilt-store"),
        ("2fa-login.md", "2fa-login"),
        ("20210101-use-x.md", "use-x"),
        ("2021-03-01-use-x.md", "use-x"),
        ("0042.md", ""),
        ("ADR_3.md", ""),
    ],
)
def test_stem_drops_only_the_number_or_date_prefix(name, stem):
    assert run(name, "# X\n").stem == stem


@pytest.mark.parametrize(
    ("name", "text", "shaped"),
    [
        ("0001-a.md", "---\nstatus: accepted\ndate: 2020-01-01\n---\n# A\n", True),
        ("0001-a.md", "---\nstatus: acceptd\ndate: 2020-01-01\n---\n# A\n", False),
        ("0001-a.md", "---\nstatus: Accepted\ndate: 2020-01-01\n---\n# A\n", False),
        ("0001-a.md", "---\nstatus: accepted\n---\n# A\n", False),
        ("0001-a.md", "---\nstatus: [accepted]\ndate: 2020-01-01\n---\n# A\n", False),
        ("adr-001-a.md", "---\nstatus: accepted\ndate: 2020-01-01\n---\n# A\n", False),
        ("0001-a.md", "# A\n", False),
        ("0001-a.md", "---\nstatus: accepted\ndate: 2020-01-01\ntags: [a\n---\n# A\n", True),
        ("0001-a.md", "---\nstatus: 'accepted'\ndate: 2020-13-01\n---\n# A\n", True),
        ("0001-a.md", "---\nstatus: accepted\ndate: 2020-01-01\ntags: [a\n# A\n", False),
        (
            "0001-a.md",
            "---\nstatus: superseded: [ADR-0064](./0064-x.md)\ndate: 2020-01-01\n---\n",
            False,
        ),
        ("0001-a.md", "---\nstatus: Accepted\ndate: 2020-01-01\ntags: [a\n---\n# A\n", False),
        ("0001-a.md", "---\nstatus: accepted\ntags: [a\n---\n# A\n", False),
        ("adr-001-a.md", "---\nstatus: accepted\ndate: 2020-01-01\ntags: [a\n---\n# A\n", False),
    ],
)
def test_native_shaped(name, text, shaped):
    assert native_shaped(name, text) is shaped


@pytest.mark.parametrize(
    ("text", "broken"),
    [
        ("# A\n\n* Status: accepted\n", False),  # no frontmatter: a foreign file
        ("---\nstatus: accepted\ndate: 2020-01-01\n---\n# A\n", False),
        ("---\nstatus: Accepted\ndate: 2022-01-02\n---\n# A\n", False),  # MADR 3, importable
        ("---\n---\n# A\n", False),
        ("---\nstatus: accepted\ntags: [a\n---\n# A\n", True),  # invalid YAML
        ("---\n- a\n- b\n---\n# A\n", True),  # not a mapping
        ("---\nstatus: accepted\ndate: 2020-01-01\n# A\n", True),  # unterminated
        ("---\nstatus: accepted\ndate: 2020-13-45\n---\n# A\n", True),  # bad date
    ],
)
def test_broken_frontmatter(text, broken):
    assert broken_frontmatter(text) is broken


def test_frontmatter_and_line_disagreeing_on_date_makers_or_tags_are_conflicts():
    text = (
        "---\ndate: 2020-01-01\ndeciders: Ada\ntags: [a, b]\nstatus: accepted\n---\n# Use C\n\n"
        "- Date: 2021-02-02\n- Deciders: Bob\n- Tags: a, c\n"
    )
    x = run("0009-c.md", text)
    assert x.conflicts == [
        "date: 2020-01-01 (frontmatter) but 2021-02-02 (line 9)",
        "decision-makers: Ada (frontmatter) but Bob (line 10)",
        "tags: a, b (frontmatter) but a, c (line 11)",
    ]
    assert x.meta["date"] == D(2020, 1, 1) and list(x.meta["decision-makers"]) == ["Ada"]


def test_relations_come_from_metadata_not_prose():
    prose = (
        "# T\n\n- Status: accepted\n- Date: 2020-01-01\n"
        "This decision replaces ADR-3 and 0004 in part.\n"
    )
    assert "supersedes" not in run("0012-p.md", prose).meta
    later = "# T\n\n- Status: accepted\n- Date: 2020-01-01\n\n# Context\n\n- Supersedes: ADR-9\n"
    assert "supersedes" not in run("0013-p.md", later).meta


def test_invalid_yaml_frontmatter_keeps_word_keys_and_flags_nested_values():
    text = (
        "---\nstatus: accepted: yes\nowner_team: core\njira-id2: X-1\nauthors:\n  - Ada\n"
        "date: 2020-01-01\n---\n# T\n"
    )
    x = run("0014-p.md", text)
    assert x.meta["owner_team"] == "core" and x.meta["jira-id2"] == "X-1"
    assert "authors" not in x.meta
    assert any("`authors`" in p and "nested" in p for p in x.problems)


def test_number_from_id_must_be_the_whole_value():
    assert run("use-x.md", "---\nid: 8f14e45f-ceea\n---\n# Use X\n").number is None
    assert run("use-x.md", "---\nadr: 5\n---\n# Use X\n").number == 5


@pytest.mark.parametrize(
    "line",
    [
        "# a" + " " * 20000 + "x",
        "- a" + " " * 20000 + "x",
        "- a:" + " " * 20000 + "x · " + "a " * 5000,
    ],
)
def test_extraction_is_linear_on_long_whitespace_runs(line):
    start = time.perf_counter()
    run("0001-a.md", f"# T\n\n{line}\n- Status: accepted\n- Date: 2020-01-01\n")
    run("0002-a.md", f"{line}\n\n- Status: accepted\n- Date: 2020-01-01\n")
    assert time.perf_counter() - start < 1.0


def test_invalid_yaml_frontmatter_values_stay_whole():
    text = (
        "---\nstatus: accepted: yes\ndate: 2020-01-01\ntitle: A | B · C\n"
        "supersedes: [3, 4]\nrelated: 5\n---\n# T\n"
    )
    x = run("0015-p.md", text)
    assert x.meta["status"] == "accepted"
    assert x.meta["title"] == "A | B · C"
    assert x.meta["supersedes"] == [3, 4] and x.meta["relates-to"] == [5]


def test_partial_supersession_in_an_accepted_status_is_an_amendment():
    x = run(
        "0010-p.md",
        "# P\n\n- Status: Accepted — its registry choice is superseded by ADR 0018\n"
        "- Date: 2020-01-01\n",
    )
    assert x.meta["status"] == "accepted" and "superseded-by" not in x.meta
    assert x.amended_by == [18]


def test_date_named_file_takes_its_date_and_resolves_links_through_names():
    text = "# C\n\n- Status: superseded by [b](20210101-b.md)\n"
    x = run("20210301-c.md", text)
    assert (x.number, x.stem, x.sources["date"], x.meta["date"]) == (
        None,
        "c",
        "filename",
        D(2021, 3, 1),
    )
    assert "superseded-by" not in x.meta
    names = {"20210101-b.md": 2, "20210301-c.md": 3}
    x = extract(Path("d/20210301-c.md"), text, dict, names)
    assert x.number == 3 and x.meta["superseded-by"] == [2]


@pytest.mark.parametrize(
    ("case", "converted"),
    [
        ("adr-tools", "# Use a queue\n\n## Context\n\nText.\n"),
        ("adr-tools-superseded", "# Use files\n"),
        ("madr2", "# Use a cache\n\n## Context and Problem Statement\n\nText.\n"),
        ("crlf", "# Use a cache\r\n\r\n## Context and Problem Statement\r\n\r\nText.\r\n"),
        ("log4brains-template", "# Use Z\n\n## Context\n"),
        ("status-section-with-date", "# Use a port\n\n### Context\nText.\n"),
        ("invalid-yaml-frontmatter", "\n# Even spacing\n\n## Context\n"),
        ("blockquote-header", "\n# Data store\n\n## Context\n"),
        ("table", "# Use T\n\n## Context\n"),
        (
            "compound-status",
            "# Use a gateway\n\nStatus: accepted; context amended by 0008 (gateway change); "
            "amended by 0011 (masking)\n\n## Context\n",
        ),
        (
            "related-links-with-asides",
            "# Map roles\n\n- **Related:** [ADR-0008](./0008-a.md) (team model), "
            "[ADR-0009](./0009-b.md) (theming), [ROADMAP.md](../../ROADMAP.md)\n\n## Context\n",
        ),
        (
            "amended-by-bullet",
            "# Prebuilt store\n\n- **Amended by [ADR 0061](0061-full.md):** the manifest becomes\n"
            "  multi-catalog.\n\n## Context\n",
        ),
    ],
)
def test_converted_body(case, converted):
    name, text, *_ = CASES[case]
    assert run(name, text, {name: GIT_DAY}).converted == converted


def test_removed_lines_carry_file_line_numbers():
    name, text, *_ = CASES["blockquote-header"]
    assert [n for n, _ in run(name, text).removed] == [14, 15, 16]


FIELDS = ("status", "date", "decision-makers", "tags", *STORED_RELATIONS)


@pytest.mark.parametrize("case", CASES)
def test_removed_lines_are_rebuilt_from_the_frontmatter(case):  # design criterion 43
    name, text, *_ = CASES[case]
    x = run(name, text, {name: GIT_DAY})
    again = run(name, "# T\n\n" + "\n".join(line for _, line in x.removed) + "\n")
    for key in FIELDS:
        if key in again.meta:
            assert again.meta[key] == x.meta[key], key
    assert set(again.amended_by) <= set(x.amended_by)


@pytest.mark.parametrize(
    ("text", "line"),
    [
        (  # a conflict: frontmatter wins, the line's value would be lost
            "---\nstatus: accepted\ndate: 2020-01-01\n---\n# T\n\n- Status: Draft\n",
            "- Status: Draft",
        ),
        (
            "# T\n\n| Key | Value | Note |\n|---|---|---|\n| Status | Accepted | why |\n"
            "| Date | 2020-01-01 | |\n",
            "| Status | Accepted | why |",
        ),
        ("# T\n\n- Status: Accepted\n- Date: 2020-01-01\n- Tags: a\n  b\n", "- Tags: a"),
        (
            "# T\n\n- Status: Accepted — its registry choice is superseded by ADR 0018\n"
            "- Date: 2020-01-01\n",
            "- Status: Accepted — its registry choice is superseded by ADR 0018",
        ),
    ],
)
def test_lines_holding_more_than_the_frontmatter_stay(text, line):
    x = run("0001-t.md", text, {"0001-t.md": GIT_DAY})
    assert line not in {removed for _, removed in x.removed}
    assert line in x.converted


def test_deprecated_superseded_by_is_a_full_replacement():
    x = run(
        "0010-p.md", "# P\n\n- Status: Deprecated, superseded by ADR 0018\n- Date: 2020-01-01\n"
    )
    assert x.meta["status"] == "deprecated" and x.meta["superseded-by"] == [18]
    assert x.amended_by == []


@pytest.mark.parametrize(
    ("value", "numbers"),
    [("²", None), ("9" * 5000, None), ("0", None), ("[3, 4,]", [3, 4]), ('"7"', None)],
)
def test_relation_values_that_are_not_plain_numbers_never_crash(value, numbers):
    text = f"---\nstatus: accepted: yes\ndate: 2020-01-01\nsupersedes: {value}\n---\n# T\n"
    assert run("0001-a.md", text).meta.get("supersedes") == numbers
    text = f'---\nstatus: accepted\ndate: 2020-01-01\nsupersedes: "{value}"\n---\n# T\n'
    run("0001-a.md", text)


def test_invalid_yaml_frontmatter_keeps_keys_with_spaces():
    x = run("0001-a.md", "---\ndecision makers: Ada, Grace\nstatus: accepted: yes\n---\n# T\n")
    assert x.meta["decision-makers"] == ["Ada", "Grace"]


def test_a_zero_number_in_the_name_is_still_dropped_from_the_stem():
    assert run("0000-use-x.md", "---\nid: 7\n---\n# T\n").stem == "use-x"


def test_a_superseded_status_line_is_a_full_supersession_whatever_wins():
    x = run(
        "0010-p.md",
        "---\nstatus: accepted\ndate: 2020-01-01\n---\n# P\n\n- Status: Superseded by ADR-0018\n",
    )
    assert x.meta["superseded-by"] == [18] and x.amended_by == []


def test_a_rule_row_outside_the_status_section_content_stays():
    text = "# T\n\n## Status\n\nAccepted\n\n---\n\n## Context\n"
    x = run("0001-a.md", text, {"0001-a.md": GIT_DAY})
    assert x.converted == "# T\n\n## Status\n\n---\n\n## Context\n"


def test_a_label_without_a_value_keeps_the_list_under_it():
    text = "# T\n\nStatus: accepted\nDate: 2020-01-01\nDeciders:\n- Ada\n- Grace\n\n## Context\n"
    assert run("0001-a.md", text).converted == "# T\n\nDeciders:\n- Ada\n- Grace\n\n## Context\n"


def test_a_table_with_key_value_rows_leaves_no_orphan_rule():
    text = "# T\n\n| Status | Accepted |\n|---|---|\n| Date | 2020-01-01 |\n\n## Context\n"
    assert run("0001-a.md", text).converted == "# T\n\n## Context\n"


@pytest.mark.parametrize("run_of", ["[", "[a](", "- ", " ", "0"])
def test_conversion_is_linear_on_long_runs(run_of):
    evil = run_of * 20000 + "x"
    start = time.perf_counter()
    run("0001-a.md", f"# T\n\n- Status: accepted {evil}\n- Date: 2020-01-01\n\n## Context\n")
    table = f"# T\n\n| Field | Value |\n| {evil}\n| Status | Accepted |\n| Date | 2020-01-01 |\n"
    run("0001-a.md", table)
    assert time.perf_counter() - start < 1.0


def test_header_code_fence_is_neither_read_nor_removed():
    text = (
        "# 3. T\n\n```\nStatus: rejected\n# Not a title\n```\n\n"
        "* Status: accepted\n* Date: 2020-01-01\n"
    )
    x = run("0003-t.md", text)
    assert x.meta["status"] == "accepted" and x.title == "T"
    assert "Status: rejected" in x.converted and "# Not a title" in x.converted
    assert not x.conflicts


@pytest.mark.parametrize(
    "fence",
    [
        "````markdown\n```\n## Status\n\nRejected\n```\n````\n",  # a longer fence holds one
        "```\n~~~\n## Status\n\nRejected\n~~~\n```\n",  # the other character does not close it
        "```sql SELECT 1```\n",  # a backtick in the info string: not a fence at all
    ],
)
def test_code_fences_follow_the_markdown_rules(fence):
    x = run("0003-t.md", f"# 3. T\n\n{fence}\n* Status: accepted\n* Date: 2020-01-01\n")
    assert x.meta["status"] == "accepted" and not x.problems and not x.conflicts
    assert x.removed == [
        (len(fence.splitlines()) + 4, "* Status: accepted"),
        (len(fence.splitlines()) + 5, "* Date: 2020-01-01"),
    ]
