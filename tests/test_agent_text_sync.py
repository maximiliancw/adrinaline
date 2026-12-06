from adrinaline.prime import RULES
from adrinaline.repo import data_text


def test_skill_points_at_the_generated_contract():
    skill = data_text("skills/adr/SKILL.md")
    for phrase in (
        "adr prime",
        "adr instructions",
        "adr for <path>",
        "adr check",
        "ADR: N",
        "ADR-Exempt:",
        "adr import --write",
    ):
        assert phrase in skill, phrase


def test_prime_rules_carry_the_workflow():
    for phrase in (
        "--body-file -",
        "--supersedes N",
        "--amends N",
        "adr accept N",
        "adr review N",
        "adr check",
    ):
        assert any(phrase in rule for rule in RULES), phrase
