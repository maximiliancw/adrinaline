"""Foreign ADRs: read in place, read-only for every writing command (SPEC §4, "Foreign ADRs")."""


def madr2(w, n: int, slug: str, status: str = "accepted", extra: str = "", name: str = ""):
    """A MADR 2 style file: `# N. Title` and `* Status:` / `* Date:` bullets, no frontmatter."""
    return w.write(
        f"docs/adr/{name or f'{n:04d}-{slug}.md'}",
        f"# {n}. {slug.capitalize()}\n\n* Status: {status}\n* Date: 2020-01-0{n % 10}\n"
        f"{extra}\n## Context\n\nText.\n",
    )


def test_new_skips_numbers_of_foreign_file_names(initialized):
    initialized.write("docs/adr/adr-003-x.md", "anything\n")
    result = initialized.adr("new", "Y")
    assert result.code == 0, result.err
    assert result.out.strip().endswith("0004-y.md")


def codes(result):
    return [(f["code"], f["severity"], f["path"]) for f in result.json()["findings"]]


def test_foreign_set_is_listed_and_warned(initialized):  # design criterion 35
    madr2(initialized, 2, "queue")
    madr2(initialized, 3, "cache", status="Draft")
    rows = initialized.adr("list", "--json").json()
    assert [(r["number"], r["status"], r["date"], r["title"], r["format"]) for r in rows] == [
        (1, "accepted", rows[0]["date"], "Record architecture decisions", "native"),
        (2, "accepted", "2020-01-02", "Queue", "foreign"),
        (3, "proposed", "2020-01-03", "Cache", "foreign"),
    ]
    result = initialized.adr("check", "--json")
    assert result.code == 0
    assert codes(result) == [
        ("foreign-format", "warning", "docs/adr/0002-queue.md"),
        ("foreign-format", "warning", "docs/adr/0003-cache.md"),
    ]
    assert initialized.adr("check", "--strict").code == 1


def test_broken_foreign_file_keeps_the_native_code(initialized):  # design criterion 37
    initialized.write(
        "docs/adr/0002-p.md", "# Use P\n\n- Status: ⚠️ Partially implemented\n- Date: 2026-03-12\n"
    )
    result = initialized.adr("check", "--json")
    assert result.code == 1
    [finding] = result.json()["findings"]
    assert (finding["code"], finding["severity"]) == ("no-frontmatter", "error")
    assert "'Partially' (line 3)" in finding["message"]
    assert "by hand" in finding["message"]
    assert [r["number"] for r in initialized.adr("list", "--json").json()] == [1]


def test_at_reads_a_foreign_set_with_git_dates(initialized):  # design criterion 49
    initialized.write("docs/adr/0002-q.md", "# Q\n\n* Status: accepted\n")
    initialized.commit_all()
    day = initialized.git("log", "-1", "--format=%as").strip()
    (initialized.adr_dir / "0002-q.md").unlink()
    rows = initialized.adr("list", "--at", "HEAD", "--json").json()
    assert [(r["number"], r["date"], r["format"]) for r in rows][1:] == [(2, day, "foreign")]
    assert [r["number"] for r in initialized.adr("list", "--json").json()] == [1]


def test_committed_dateless_native_named_file_is_foreign(initialized):
    initialized.write("docs/adr/0002-x.md", "---\nstatus: accepted\n---\n# X\n")
    initialized.commit_all()
    day = initialized.git("log", "-1", "--format=%as").strip()
    result = initialized.adr("check", "--json")
    assert codes(result) == [("foreign-format", "warning", "docs/adr/0002-x.md")]
    assert initialized.adr("show", "2", "--json").json()["date"] == day


def test_index_template_and_0000_are_not_adrs(initialized):
    text = "# T\n\n* Status: accepted\n* Date: 2020-01-01\n"
    for name in ("index.md", "template.md", "0000-template.md"):
        initialized.write(f"docs/adr/{name}", text)
    assert codes(initialized.adr("check", "--json")) == [
        ("bad-filename", "warning", "docs/adr/0000-template.md")
    ]


def test_native_and_foreign_share_a_number(initialized):
    initialized.write_adr(3, "x")
    madr2(initialized, 3, "y", name="adr-003-y.md")
    found = {(c, p) for c, _, p in codes(initialized.adr("check", "--json"))}
    assert {
        ("duplicate-number", "docs/adr/0003-x.md"),
        ("duplicate-number", "docs/adr/adr-003-y.md"),
    } <= found
    shown = initialized.adr("show", "3", "--json")
    assert shown.code == 3 and shown.json()["error"]["code"] == "ambiguous"
    assert initialized.adr("new", "Z").out.strip().endswith("0004-z.md")


def test_relations_stated_on_one_side_are_completed(initialized):
    initialized.write_adr(2, "old")  # native, accepted, no superseded-by on disk
    madr2(initialized, 3, "new", extra="* Supersedes: ADR-0002\n")
    before = (initialized.adr_dir / "0002-old.md").read_bytes()
    found = {(c, p) for c, _, p in codes(initialized.adr("check", "--json"))}
    # without completion: asymmetric-relation on 0003; with it, 0002 holds superseded-by [3] in
    # memory and, still `accepted`, reports status-mismatch
    assert ("asymmetric-relation", "docs/adr/0003-new.md") not in found
    assert ("status-mismatch", "docs/adr/0002-old.md") in found
    assert (initialized.adr_dir / "0002-old.md").read_bytes() == before


def test_broken_foreign_named_file_gets_the_code_of_what_is_broken(initialized):
    initialized.write("docs/adr/adr-002-x.md", "anything\n")
    [finding] = initialized.adr("check", "--json").json()["findings"]
    assert (finding["code"], finding["severity"]) == ("no-frontmatter", "error")
    assert "NNNN-slug.md" not in finding["message"]
    assert "adr-002-x.md" in finding["message"]


def test_foreign_named_file_missing_a_date_is_missing_field(initialized):
    initialized.write("docs/adr/adr-002-x.md", "---\nstatus: accepted\n---\n# X\n")
    [finding] = initialized.adr("check", "--json").json()["findings"]
    assert (finding["code"], finding["severity"]) == ("missing-field", "error")
    assert "NNNN-slug.md" not in finding["message"]
