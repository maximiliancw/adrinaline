from pathlib import Path

from adrinaline import importer, repo

D = Path("/x/docs/adr")
NATIVE18 = "---\nstatus: accepted\ndate: 2020-01-01\n---\n# Y\n\nSee [x](adr-010-x.md).\n"
FOREIGN10 = "# 10. X\n\n* Status: Superseded by ADR-0018\n* Date: 2020-01-01\n\n## Context\n"


def plan(*files):
    return importer.build(repo.parse_all([(D / n, t) for n, t in files]), None)


def test_plan_renames_completes_and_rewrites_links():  # criteria 42, 44
    p = plan(("0018-y.md", NATIVE18), ("adr-010-x.md", FOREIGN10))
    assert p.ok
    assert p.removes == [D / "adr-010-x.md"]
    assert "superseded-by: [18]" in p.writes[D / "0010-x.md"]
    assert "supersedes: [10]" in p.writes[D / "0018-y.md"]
    assert "(0010-x.md)" in p.writes[D / "0018-y.md"]
    assert p.completed == [{"path": D / "0018-y.md", "relation": "supersedes", "to": 10}]
    assert p.links == [{"path": D / "0018-y.md", "from": "adr-010-x.md", "to": "0010-x.md"}]
    [f] = p.files
    assert (f["from"], f["to"], f["number"]) == (D / "adr-010-x.md", D / "0010-x.md", 10)
    assert f["fields"]["status"] == {"value": "superseded", "source": "line 3"}
    assert f["title"] == {"from": "10. X", "to": "X"}
    assert [r["text"] for r in f["removed"]] == [
        "* Status: Superseded by ADR-0018",
        "* Date: 2020-01-01",
    ]


def test_amended_by_is_written_onto_the_amending_adr():
    native = "---\nstatus: accepted\ndate: 2020-01-01\n---\n# Y\n"
    foreign = "# 3. X\n\n* Status: accepted; amended by ADR-0008\n* Date: 2020-01-01\n"
    p = plan(("0008-y.md", native), ("0003-x.md", foreign))
    assert "amends: [3]" in p.writes[D / "0008-y.md"]


def test_broken_file_blocks():  # criterion 41
    p = plan(
        ("0002-p.md", "# P\n\n- Status: ⚠️ Partially\n- Date: 2020-01-01\n"),
        ("0003-x.md", "# 3. X\n\n* Status: accepted\n* Date: 2020-01-01\n"),
    )
    assert not p.ok and p.blockers[0].code == "no-frontmatter"


def test_two_files_converting_to_one_name_block():
    t = "# 3. X\n\n* Status: accepted\n* Date: 2020-01-01\n"
    p = plan(("adr-003-x.md", t), ("ADR_003_x.md", t))
    assert not p.ok and {b.code for b in p.blockers} >= {"duplicate-number"}


def test_date_named_files_get_their_provisional_numbers():  # criterion 50, import half
    p = plan(
        ("0001-a.md", "---\nstatus: accepted\ndate: 2020-01-01\n---\n# A\n"),
        ("20210301-c.md", "# C\n\n- Status: superseded by [b](20210101-b.md)\n"),
        ("20210101-b.md", "# B\n\n- Status: accepted\n"),
    )
    assert p.ok
    assert "superseded-by: [2]" in p.writes[D / "0003-c.md"]
    assert "supersedes: [3]" in p.writes[D / "0002-b.md"]


def test_links_are_rewritten_by_whole_name_only():
    t = "# {0}. X\n\n* Status: accepted\n* Date: 2020-01-01\n"
    native = "---\nstatus: accepted\ndate: 2020-01-01\n---\n# N\n\nSee [a](13-x.md).\n"
    p = plan(("3-x.md", t.format(3)), ("13-x.md", t.format(13)), ("0020-n.md", native))
    assert "[a](0013-x.md)" in p.writes[D / "0020-n.md"]
    assert [k for k in p.links if k["path"] == D / "0020-n.md"] == [
        {"path": D / "0020-n.md", "from": "13-x.md", "to": "0013-x.md"}
    ]


def test_a_native_file_with_nothing_to_add_is_not_rewritten():
    block_style = "---\nstatus: accepted\ndate: 2020-01-01\ntags:\n- a\n---\n# N\n"  # not ruamel's
    foreign = "# 3. X\n\n* Status: accepted\n* Date: 2020-01-01\n"
    for files in ([("0001-n.md", block_style)], [("0001-n.md", block_style), ("3-x.md", foreign)]):
        assert D / "0001-n.md" not in plan(*files).writes
