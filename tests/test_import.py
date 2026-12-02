"""`adr import` (design §4)."""

import pytest
from test_foreign import madr2

from adrinaline import importer, repo


def snapshot(w):
    return {p.name: p.read_bytes() for p in w.adr_dir.iterdir()}


def listing(w):
    return [
        {k: v for k, v in r.items() if k not in ("format", "path", "provisional")}
        for r in w.adr("list", "--json").json()
    ]


def test_dry_run_writes_nothing_and_write_matches_preview(initialized):  # 39, 40
    madr2(initialized, 2, "queue")
    madr2(initialized, 3, "cache", name="adr-003-cache.md")
    initialized.commit_all()
    before, files = listing(initialized), snapshot(initialized)
    dry = initialized.adr("import", "--json")
    assert dry.code == 0 and dry.json()["ok"] and not dry.json()["written"]
    assert initialized.git("status", "--porcelain") == "" and snapshot(initialized) == files
    done = initialized.adr("import", "--write", "--json")
    assert done.code == 0 and done.json()["written"]
    assert listing(initialized) == before
    assert initialized.adr("check", "--strict").code == 0
    again = snapshot(initialized)
    assert initialized.adr("import", "--write").code == 0 and snapshot(initialized) == again


def test_blocker_leaves_every_file_alone(initialized):  # 41
    madr2(initialized, 2, "queue")
    initialized.write("docs/adr/0003-p.md", "# P\n\n- Status: ⚠️ Partially\n- Date: 2020-01-01\n")
    files = snapshot(initialized)
    assert initialized.adr("import", "--write").code == 1
    assert snapshot(initialized) == files


def test_existing_rename_target_with_other_content_blocks(initialized):
    madr2(initialized, 3, "x", name="adr-003-x.md")
    initialized.write("docs/adr/0003-x.md", "something else\n")
    files = snapshot(initialized)
    result = initialized.adr("import", "--write", "--json")
    assert result.code == 1
    assert "exists" in {b["code"] for b in result.json()["blockers"]}
    assert snapshot(initialized) == files


def test_rename_rewrites_adr_links_and_lists_external_ones(initialized):  # 42
    madr2(initialized, 3, "x", name="adr-003-x.md")
    initialized.write_adr(4, "y", body="See [x](adr-003-x.md).\n")
    initialized.write("README.md", "[x](docs/adr/adr-003-x.md)\n")
    initialized.commit_all()
    data = initialized.adr("import", "--write", "--json").json()
    assert "(0003-x.md)" in initialized.path_of(4).read_text()
    assert not (initialized.adr_dir / "adr-003-x.md").exists()
    assert data["external_links"] == [{"path": "README.md", "line": 1, "target": "adr-003-x.md"}]
    assert "adr-003-x.md" in (initialized.root / "README.md").read_text()


def test_supersession_is_completed_on_disk(initialized):  # 44
    madr2(initialized, 10, "x", status="Superseded by ADR-0018")
    initialized.write_adr(18, "y")
    initialized.commit_all()  # madr2 gives ADR 10 the invalid date 2020-01-00; git supplies one
    assert initialized.adr("import", "--write").code == 0
    assert "supersedes: [10]" in initialized.path_of(18).read_text()
    text = initialized.path_of(10).read_text()
    assert "superseded-by: [18]" in text and "status: superseded" in text


def test_date_named_files_are_written_with_their_numbers(initialized):  # 50
    initialized.write(
        "docs/adr/20210301-c.md",
        "# C\n\n- Status: superseded by [b](20210101-b.md)\n- Date: 2021-03-01\n",
    )
    initialized.write("docs/adr/20210101-b.md", "# B\n\n- Status: accepted\n- Date: 2021-01-01\n")
    assert initialized.adr("import", "--write").code == 0
    assert "superseded-by: [2]" in initialized.path_of(3).read_text()
    assert "supersedes: [3]" in initialized.path_of(2).read_text()
    assert initialized.path_of(2).name == "0002-b.md"


def test_rerun_after_a_crash_between_write_and_unlink_converges(initialized):  # focus 1
    madr2(initialized, 3, "x", name="adr-003-x.md")
    preview = initialized.adr("import", "--json").json()
    # simulate the crash: the new file exists, the old one was not removed yet
    p = importer.build(repo.load(repo.locate(initialized.root, {})), None)
    for path, text in p.writes.items():
        path.write_text(text, encoding="utf-8")
    assert initialized.adr("import", "--write").code == 0
    assert sorted(x.name for x in initialized.adr_dir.glob("0003-*")) == ["0003-x.md"]
    assert not (initialized.adr_dir / "adr-003-x.md").exists()
    assert preview["ok"]


def test_crash_before_any_unlink_leaves_every_target_written(initialized, monkeypatch):
    madr2(initialized, 3, "x", name="adr-003-x.md")
    madr2(initialized, 4, "y", extra="\nSee [x](adr-003-x.md).\n", name="adr-004-y.md")
    p = importer.build(repo.load(repo.locate(initialized.root, {})), None)

    def crash(*_a, **_k):
        raise OSError("crash")

    with monkeypatch.context() as m:
        m.setattr(type(initialized.adr_dir), "unlink", crash)
        with pytest.raises(OSError, match="crash"):
            importer.write(p)
    assert "(0003-x.md)" in (initialized.adr_dir / "0004-y.md").read_text(encoding="utf-8")
    assert initialized.adr("import", "--write").code == 0
    assert sorted(x.name for x in initialized.adr_dir.glob("*-[xy].md")) == [
        "0003-x.md",
        "0004-y.md",
    ]
    assert "(0003-x.md)" in (initialized.adr_dir / "0004-y.md").read_text(encoding="utf-8")


def test_already_native_name_is_not_unlinked(initialized):  # focus 2
    madr2(initialized, 2, "queue")
    assert initialized.adr("import", "--write").code == 0
    assert (initialized.adr_dir / "0002-queue.md").read_text().startswith("---\n")


def test_write_with_at_is_a_usage_error(initialized):  # focus 5
    assert initialized.adr("import", "--write", "--at", "HEAD").code == 2


def test_native_files_stay_byte_identical_when_there_is_nothing_to_import(initialized):
    path = initialized.write(
        "docs/adr/0002-n.md", "---\nstatus: accepted\ndate: 2020-01-01\ntags:\n- a\n---\n# N\n"
    )
    before = path.read_bytes()
    assert initialized.adr("import", "--write").out.strip() == "nothing to import"
    assert path.read_bytes() == before


def test_links_in_a_readme_beside_the_adrs_are_listed(initialized):
    madr2(initialized, 3, "x", name="adr-003-x.md")
    initialized.write("docs/adr/README.md", "- [x](adr-003-x.md)\n")
    initialized.commit_all()
    data = initialized.adr("import", "--json").json()
    assert data["external_links"] == [
        {"path": "docs/adr/README.md", "line": 1, "target": "adr-003-x.md"}
    ]


def test_case_only_rename_keeps_the_file(initialized):
    probe = initialized.write("docs/adr/Probe.md", "")
    case_blind = (initialized.adr_dir / "probe.md").exists()
    probe.unlink()
    if not case_blind:
        pytest.skip("case-sensitive file system")
    madr2(initialized, 3, "Foo")  # 0003-Foo.md: its slug is not lower case
    assert initialized.adr("import", "--write").code == 0
    assert [p.name for p in initialized.adr_dir.glob("0003-*")] == ["0003-foo.md"]
    assert initialized.path_of(3).read_text().startswith("---\n")


def test_import_supersedes_an_accepted_native(initialized):
    madr2(initialized, 2, "y", status="Accepted\n* Supersedes: ADR-0001")
    initialized.commit_all()
    data = initialized.adr("import", "--write", "--json").json()
    text = initialized.path_of(1).read_text()
    assert "status: superseded" in text and "superseded-by: [2]" in text
    assert {"relation": "status", "to": "superseded"} in [
        {k: v for k, v in c.items() if k != "path"} for c in data["completed"]
    ]
    assert initialized.adr("check", "--strict").code == 0
