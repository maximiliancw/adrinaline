"""`adr instructions`: the next-step contract (ADR 0016)."""

from adrinaline import instructions


def test_body_template_drops_frontmatter_and_title():
    template = "---\nstatus: proposed\n---\n# {title}\n\n## Context\n"
    assert instructions.body_template(template) == "## Context"


def test_body_template_without_a_title_keeps_the_body():
    assert instructions.body_template("---\nstatus: proposed\n---\n## Context\n") == "## Context"


def test_init_without_an_adr_directory(ws):  # AC35
    data = ws.adr("instructions", "--json").json()
    assert data["action"] == "init"
    assert data["command"] == "adr init --agents"
    assert data["in_force"] == [] and "template" not in data and "number" not in data


def test_new_when_the_tree_is_clean_and_nothing_is_proposed(initialized):  # AC37
    initialized.commit_all()
    data = initialized.adr("instructions", "--json").json()
    assert data["action"] == "new"
    assert data["number"] == 2
    assert data["command"].startswith("adr new ")
    assert data["template"].startswith("## Context and Problem Statement")
    assert set(data) == {
        "action",
        "command",
        "template",
        "number",
        "in_force",
        "rules",
        "next_steps",
    }


def test_accept_for_a_proposal_in_a_dirty_tree(initialized):  # AC36
    initialized.commit_all()
    initialized.adr("new", "Use MySQL")
    data = initialized.adr("instructions", "--json").json()
    assert data["action"] == "accept"
    assert data["number"] == 2
    assert data["command"] == "adr accept 2"
    assert "template" not in data


def test_a_committed_proposal_does_not_block_a_new_adr(initialized):
    initialized.commit_all()
    initialized.adr("new", "Use MySQL")
    initialized.commit_all()
    assert initialized.adr("instructions", "--json").json()["action"] == "new"


def test_review_for_an_overdue_adr_governing_a_changed_path(initialized):
    initialized.commit_all()
    initialized.adr("new", "Old", "--accepted", "--scope", "src/**", "--review-by", "2020-01-01")
    initialized.commit_all()
    initialized.write("src/a.py", "x")
    data = initialized.adr("instructions", "--json").json()
    assert data["action"] == "review"
    assert data["number"] == 2
    assert data["command"] == "adr review 2"
    assert [a["number"] for a in data["in_force"]] == [2]


def test_explicit_actions(initialized):
    initialized.commit_all()
    initialized.adr("new", "Use MySQL")
    assert initialized.adr("instructions", "accept", "2", "--json").json()["action"] == "accept"
    assert initialized.adr("instructions", "new", "--json").json()["action"] == "new"
    assert initialized.adr("instructions", "init", "--json").json()["action"] == "init"


def test_accept_needs_a_proposed_adr(initialized):
    result = initialized.adr("instructions", "accept", "1", "--json")
    assert result.code == 3 and result.json()["error"]["code"] == "invalid-transition"
    assert initialized.adr("instructions", "accept", "--json").code == 3


def test_review_needs_a_finding(initialized):
    result = initialized.adr("instructions", "review", "--json")
    assert result.code == 3 and result.json()["error"]["code"] == "not-found"


def test_new_needs_an_adr_directory(ws):
    result = ws.adr("instructions", "new", "--json")
    assert result.code == 3 and result.json()["error"]["code"] == "no-adr-dir"


def test_ref_needs_accept_or_review(initialized):
    assert initialized.adr("instructions", "new", "2").code == 2


def test_instructions_is_not_a_read_command(initialized):
    assert initialized.adr("--at", "HEAD", "instructions").code == 2


def test_a_foreign_proposal_is_not_accepted(initialized):
    initialized.commit_all()
    initialized.write(
        "docs/adr/0002-cache.md",
        "# 2. Cache\n\n* Status: Draft\n* Date: 2020-01-02\n\n## Context\n\nText.\n",
    )
    assert initialized.adr("instructions", "--json").json()["action"] == "new"
    assert initialized.adr("instructions", "accept", "--json").code == 3


def test_project_rules_come_from_config(initialized):
    initialized.write(".adrinaline.toml", 'rules = ["Use German titles.", "Cite tickets."]\n')
    data = initialized.adr("instructions", "--json").json()
    assert data["rules"][-2:] == ["Use German titles.", "Cite tickets."]


def test_bad_rules_config(initialized):
    initialized.write(".adrinaline.toml", 'rules = "nope"\n')
    result = initialized.adr("instructions", "--json")
    assert result.code == 3 and result.json()["error"]["code"] == "bad-config"


def test_human_output_names_the_action_and_command(initialized):
    initialized.commit_all()
    out = initialized.adr("instructions").out
    assert out.startswith("# Next step: new")
    assert 'adr new "Title"' in out and "## Template" in out and "## Rules" in out
