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


def error_code(result):
    return result.code, result.json()["error"]["code"]


def test_writes_to_foreign_adrs_are_refused(initialized):  # design criterion 38
    path = madr2(initialized, 2, "queue", status="proposed")
    before = path.read_bytes()
    one = initialized.adr_dir / "0001-record-architecture-decisions.md"
    one_before = one.read_bytes()
    for args in (
        ["accept", "2"],
        ["review", "2"],
        ["renumber", "2", "--to", "9"],
        ["link", "2", "depends-on", "1"],
        ["scope", "2", "--add", "src/**"],
        ["supersede", "2", "--by", "1"],
    ):
        assert error_code(initialized.adr(*args, "--json")) == (3, "not-imported"), args
    assert path.read_bytes() == before
    assert one.read_bytes() == one_before
    assert error_code(initialized.adr("new", "X", "--supersedes", "2", "--json")) == (
        3,
        "not-imported",
    )
    assert not list(initialized.adr_dir.glob("0003-*.md"))
    made = initialized.adr("new", "X", "--amends", "2", "--json")
    assert made.code == 0 and made.json()["relations"] == {"amends": [2]}
    assert initialized.adr("link", "1", "depends-on", "2").code == 0
    assert path.read_bytes() == before


def test_unlink_refuses_when_the_foreign_side_holds_the_edge(initialized):
    path = madr2(initialized, 2, "queue", extra="* Related: ADR-0001\n")
    before = path.read_bytes()
    result = initialized.adr("unlink", "1", "relates-to", "2", "--json")
    assert error_code(result) == (3, "not-imported")
    assert path.read_bytes() == before


def test_renumber_refuses_when_a_foreign_adr_refers_to_the_old_number(initialized):
    initialized.write_adr(2, "x")
    madr2(initialized, 3, "y", extra="* Related: ADR-0002\n")
    result = initialized.adr("renumber", "2", "--to", "5", "--json")
    assert error_code(result) == (3, "not-imported")
    assert (initialized.adr_dir / "0002-x.md").is_file()


def test_check_fix_leaves_foreign_files_alone(initialized):
    initialized.write_adr(3, "x", supersedes=[2])
    path = madr2(initialized, 2, "queue")
    before = path.read_bytes()
    result = initialized.adr("check", "--fix", "--json")
    assert path.read_bytes() == before
    found = {(f["code"], f["path"]) for f in result.json()["findings"]}
    assert ("status-mismatch", "docs/adr/0002-queue.md") in found


def test_init_force_keeps_a_foreign_0001(initialized):
    path = initialized.adr_dir / "0001-record-architecture-decisions.md"
    path.unlink()
    madr2(initialized, 1, "record-architecture-decisions")
    before = path.read_bytes()
    template = initialized.adr_dir / ".template.md"
    template_before = template.read_bytes()
    assert error_code(initialized.adr("init", "--force", "--json")) == (3, "not-imported")
    assert path.read_bytes() == before
    assert template.read_bytes() == template_before


def test_init_force_overwrites_an_undecodable_0001(initialized):
    path = initialized.adr_dir / "0001-record-architecture-decisions.md"
    path.write_bytes(b"\xff\xfe\x00")
    assert initialized.adr("init", "--force", "--json").code == 0
    assert path.read_text(encoding="utf-8").startswith("---")


def test_prime_names_foreign_adrs(initialized):  # design criterion 47
    plain = initialized.adr("prime")
    assert "foreign" not in plain.out.split("## Decisions in force")[0]
    assert initialized.adr("prime", "--json").json()["foreign"] == 0
    madr2(initialized, 2, "queue")
    text = initialized.adr("prime").out
    assert "Read-only, in a foreign format: 1." in text
    assert "adr import --write" in text
    assert initialized.adr("prime", "--json").json()["foreign"] == 1


def test_init_force_keeps_a_committed_dateless_foreign_0001(initialized):
    path = initialized.adr_dir / "0001-use-madr.md"
    (initialized.adr_dir / "0001-record-architecture-decisions.md").unlink()
    path.write_text("---\nstatus: accepted\n---\n# Use MADR\n", encoding="utf-8")
    initialized.commit_all()
    before = path.read_bytes()
    assert error_code(initialized.adr("init", "--force", "--json")) == (3, "not-imported")
    assert path.read_bytes() == before


def test_check_fix_does_not_half_write_a_completed_relation(initialized):
    initialized.write_adr(2, "old")  # native, accepted, no superseded-by on disk
    madr2(initialized, 3, "new", extra="* Supersedes: ADR-0002\n")
    path = initialized.adr_dir / "0002-old.md"
    before = path.read_bytes()
    result = initialized.adr("check", "--fix", "--json")
    assert path.read_bytes() == before
    assert ("status-mismatch", "docs/adr/0002-old.md") in {
        (f["code"], f["path"]) for f in result.json()["findings"]
    }


def test_native_with_a_yaml_typo_is_an_error_not_foreign(initialized):
    initialized.write(
        "docs/adr/0002-x.md", "---\nstatus: accepted\ndate: 2020-01-01\ntags: [a\n---\n# X\n"
    )
    result = initialized.adr("check", "--json")
    assert [(c, s) for c, s, p in codes(result) if p.endswith("0002-x.md")] == [
        ("no-frontmatter", "error")
    ]


def test_a_status_line_that_is_not_yaml_is_an_error_and_leaks_no_relation(initialized):
    """#116: `status: superseded: [ADR-0001](...)` is not a native status word, so the file was
    read as foreign, warned about, and its half-parsed relation was applied to ADR 0001."""
    initialized.write(
        "docs/adr/0002-x.md",
        "---\nstatus: superseded: [ADR-0001](./0001-record-architecture-decisions.md)\n"
        "date: 2020-01-01\n---\n# X\n\nBody.\n",
    )
    result = initialized.adr("check", "--json")
    assert result.code == 1
    assert [(c, s) for c, s, p in codes(result) if p.endswith("0002-x.md")] == [
        ("no-frontmatter", "error")
    ]
    assert initialized.adr("show", "1", "--json").json()["relations"] == {}


def test_broken_frontmatter_under_a_foreign_name_reports_the_yaml_not_the_name(initialized):
    """#116: `adr-0002-x.md` is also a bad name, but the YAML is what the author must fix first."""
    initialized.write(
        "docs/adr/adr-0002-x.md", "---\nstatus: superseded: [ADR-0001](./x.md)\n---\n# X\n"
    )
    result = initialized.adr("check", "--json")
    assert result.code == 1
    assert [(c, s) for c, s, p in codes(result) if p.endswith("adr-0002-x.md")] == [
        ("no-frontmatter", "error")
    ]


def test_a_foreign_file_with_valid_frontmatter_is_still_foreign(initialized):
    """#116 must not swallow MADR 3: only a `---` block that does not parse is refused."""
    initialized.write(
        "docs/adr/0002-x.md", "---\nstatus: Accepted\ndate: 2022-01-02\ndeciders: Ada\n---\n# X\n"
    )
    result = initialized.adr("check", "--json")
    assert result.code == 0
    assert codes(result) == [("foreign-format", "warning", "docs/adr/0002-x.md")]


def test_native_with_a_bad_date_stays_bad_date(initialized):
    initialized.write("docs/adr/0002-x.md", "---\nstatus: accepted\ndate: 2020-13-01\n---\n# X\n")
    initialized.commit_all()
    result = initialized.adr("check", "--json")
    assert [(c, s) for c, s, p in codes(result) if p.endswith("0002-x.md")] == [
        ("bad-date", "error")
    ]


def test_status_commands_name_the_write_guard_before_the_transition(initialized):
    madr2(initialized, 2, "queue")  # already accepted: the transition alone would say otherwise
    for args in (["accept", "2"], ["reject", "2"], ["deprecate", "2"], ["review", "2"]):
        assert error_code(initialized.adr(*args, "--json")) == (3, "not-imported"), args


def test_conflicting_non_string_values_do_not_crash(initialized):
    initialized.write(
        "docs/adr/adr-002-x.md",
        "---\nstatus: accepted\ndate: 2020-01-01\ntags: [1, 2]\n---\n# X\n\n- Tags: a, b\n",
    )
    result = initialized.adr("check", "--json")
    assert result.code == 0, result.err
    assert "conflict" in {c for c, _, _ in codes(result)}


def test_init_does_not_reuse_a_number_a_foreign_file_holds(initialized):
    (initialized.adr_dir / "0001-record-architecture-decisions.md").unlink()
    initialized.write(
        "docs/adr/adr-001-use-x.md", "# Use X\n\n* Status: accepted\n* Date: 2020-01-01\n"
    )
    assert initialized.adr("init").code == 0
    assert not list(initialized.adr_dir.glob("0001-*.md"))


def test_new_skips_a_number_a_foreign_file_carries_in_its_title(initialized):
    initialized.write(
        "docs/adr/use-postgres.md",
        "# ADR-2: Use Postgres\n\n* Status: accepted\n* Date: 2020-01-01\n",
    )
    assert initialized.adr("new", "Y").out.strip().endswith("0003-y.md")


def test_renumber_ignores_relations_completed_in_memory(initialized):
    madr2(
        initialized, 3, "old"
    )  # states nothing about 0004; completion adds superseded-by in memory
    initialized.write_adr(4, "new", supersedes=[3])
    result = initialized.adr("renumber", "4", "--to", "9", "--json")
    assert result.code == 0, result.out
    assert (initialized.adr_dir / "0009-new.md").is_file()


def test_index_encodes_foreign_file_names(initialized):
    initialized.write(
        "docs/adr/ADR 2 - Use X (draft).md",
        "# ADR-2: Use X\n\n* Status: accepted\n* Date: 2020-01-01\n",
    )
    assert "(ADR%202%20-%20Use%20X%20%28draft%29.md)" in initialized.adr("index").out


def test_init_does_not_reuse_a_number_a_foreign_title_holds(initialized):
    (initialized.adr_dir / "0001-record-architecture-decisions.md").unlink()
    initialized.write(
        "docs/adr/use-x.md", "# ADR-1: Use X\n\n* Status: accepted\n* Date: 2020-01-01\n"
    )
    assert initialized.adr("init").code == 0
    assert not list(initialized.adr_dir.glob("0001-*.md"))


def test_renumber_does_not_save_relations_completed_in_memory(initialized):
    initialized.write_adr(3, "old")
    initialized.write_adr(4, "new", supersedes=[3])
    initialized.write(  # completion adds 5 to 0004's supersedes, in memory only
        "docs/adr/use-z.md",
        "# ADR-5: Use Z\n\n* Status: superseded by ADR-0004\n* Date: 2020-01-01\n",
    )
    assert initialized.adr("renumber", "3", "--to", "9").code == 0
    assert "supersedes: [9]" in (initialized.adr_dir / "0004-new.md").read_text()


def test_shallow_clone_leaves_git_dates_unresolved(initialized, tmp_path):
    initialized.commit_all()
    initialized.write("docs/adr/0002-q.md", "# Q\n\n* Status: accepted\n")
    initialized.commit_all()
    clone = tmp_path / "clone"
    initialized.git("clone", "-q", "--depth", "1", f"file://{initialized.root}", str(clone))
    rows = initialized.adr("list", "--json", cwd=clone).json()
    assert [r["number"] for r in rows] == [1]  # 0002 is broken: no date


def test_partial_supersession_reads_as_an_amendment(initialized):
    initialized.write(
        "docs/adr/0010-registry.md",
        "# 10. Registry\n\n* Status: Accepted — its registry choice is superseded by ADR 0018\n"
        "* Date: 2020-01-01\n",
    )
    initialized.write_adr(18, "new-registry")
    found = {f["code"] for f in initialized.adr("check", "--json").json()["findings"]}
    assert "status-mismatch" not in found
    assert initialized.adr("show", "18", "--json").json()["relations"]["amends"] == [10]


def test_partial_supersession_line_imports_as_an_amendment(initialized):  # issue 80
    (initialized.adr_dir / "0001-record-architecture-decisions.md").unlink()
    initialized.write(
        "docs/adr/0001-use-queue.md",
        "# 1. Use a queue\n\n- Status: Accepted\n- Date: 2026-01-01\n",
    )
    initialized.write(
        "docs/adr/0002-queue-ordering.md",
        "# 2. Queue ordering\n\n- Status: Accepted\n- Date: 2026-02-01\n"
        "- Supersedes: [ADR 0001](0001-use-queue.md) rule 1 in part (the ordering condition)\n",
    )
    result = initialized.adr("import")
    assert result.code == 0, result.out
    assert "amends: [1]" in result.out


def test_date_named_files_get_provisional_numbers(initialized):  # design criterion 50, read half
    initialized.write(
        "docs/adr/20210301-c.md", "# C\n\n- Status: superseded by [b](20210101-b.md)\n"
    )
    initialized.write("docs/adr/20210101-b.md", "# B\n\n- Status: accepted\n")
    rows = initialized.adr("list", "--json").json()
    assert [(r["number"], r["title"], r["date"], r["status"]) for r in rows][1:] == [
        (2, "B", "2021-01-01", "accepted"),
        (3, "C", "2021-03-01", "superseded"),
    ]
    assert initialized.adr("show", "2", "--json").json()["relations"]["supersedes"] == [3]
    findings = initialized.adr("check", "--json").json()["findings"]
    assert [f["code"] for f in findings] == ["foreign-format", "foreign-format"]
    assert all("provisional" in f["message"] for f in findings)
    assert "provisional" in initialized.adr("prime").out


def test_date_named_file_with_an_id_keeps_it(initialized):
    initialized.write("docs/adr/20210101-b.md", "---\nid: 7\n---\n# B\n\n- Status: accepted\n")
    initialized.write("docs/adr/20210301-c.md", "# C\n\n- Status: accepted\n")
    rows = initialized.adr("list", "--json").json()
    assert [r["number"] for r in rows] == [1, 7, 8]
    messages = {
        f["path"]: f["message"]
        for f in initialized.adr("check", "--json").json()["findings"]
        if f["code"] == "foreign-format"
    }
    assert "provisional" not in messages["docs/adr/20210101-b.md"]
    assert "provisional" in messages["docs/adr/20210301-c.md"]


def test_new_shifts_provisional_numbers_instead_of_colliding(initialized):
    initialized.write("docs/adr/20210101-b.md", "# B\n\n- Status: accepted\n")
    assert initialized.adr("new", "Y").out.strip().endswith("0002-y.md")
    rows = initialized.adr("list", "--json").json()
    assert [(r["number"], r["title"]) for r in rows] == [
        (1, "Record architecture decisions"),
        (2, "Y"),
        (3, "B"),
    ]


def test_links_reach_a_date_named_file_that_has_its_own_number(initialized):
    initialized.write("docs/adr/20210101-b.md", "---\nid: 7\n---\n# B\n\n- Status: accepted\n")
    initialized.write(
        "docs/adr/20210301-c.md", "# C\n\n- Status: superseded by [b](20210101-b.md)\n"
    )
    c = initialized.adr("show", "8", "--json").json()
    assert c["relations"]["superseded-by"] == [7]


def log4brains(w, name: str, extra: str = ""):
    return w.write(
        f"docs/adr/{name}", f"# {name[9:-3]}\n\n- Status: accepted\n{extra}\n## Context\n"
    )


def test_provisional_numbers_are_marked(initialized):
    log4brains(initialized, "20210101-b.md")
    [row] = [r for r in initialized.adr("list", "--json").json() if r["number"] == 2]
    assert row["provisional"] is True
    assert "provisional" in initialized.adr("list").out
    assert "provisional" in initialized.adr("show", "2").out
    assert initialized.adr("show", "1", "--json").json()["provisional"] is False


def test_links_to_provisional_numbers_are_refused(initialized):
    log4brains(initialized, "20210101-b.md")
    before = initialized.path_of(1).read_text()
    result = initialized.adr("link", "1", "relates-to", "2", "--json")
    assert error_code(result) == (3, "not-imported")
    assert initialized.path_of(1).read_text() == before
    result = initialized.adr("new", "X", "--amends", "2", "--json")
    assert error_code(result) == (3, "not-imported")
    assert not list(initialized.adr_dir.glob("0003-*.md"))


def test_provisional_numbers_never_reach_disk(initialized):
    initialized.write_adr(2, "y")
    initialized.write("docs/adr/20210101-p.md", "# P\n\n- Status: superseded by [y](0002-y.md)\n")
    assert initialized.adr("supersede", "1", "--by", "2").code == 0
    assert "supersedes: [1]\n" in initialized.path_of(2).read_text()
    assert initialized.adr("show", "2", "--json").json()["relations"]["supersedes"] == [1, 3]
