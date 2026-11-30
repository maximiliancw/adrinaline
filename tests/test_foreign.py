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
