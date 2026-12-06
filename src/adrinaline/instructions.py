"""The next-step contract for `adr instructions`: what to do next, and how (ADR 0016)."""

from dataclasses import dataclass
from pathlib import PurePosixPath

from adrinaline.frontmatter import FrontmatterError, split
from adrinaline.graph import AdrGraph
from adrinaline.model import Adr, Finding, Status

INIT_COMMAND = "adr init --agents"
NEW_COMMAND = 'adr new "Title" --scope GLOB --body-file -'


@dataclass
class Instructions:
    """The next action, the command that performs it and the context an agent needs."""

    action: str
    command: str
    number: int | None
    template: str | None
    in_force: list[Adr]
    rules: list[str]
    next_steps: list[str]


def governs(adr: Adr, changed: list[str]) -> bool:
    """Whether `adr`'s scope matches any of the `changed` paths."""
    return any(PurePosixPath(p).full_match(g) for p in changed for g in adr.scope)


def governing(graph: AdrGraph, changed: list[str]) -> list[Adr]:
    """The ADRs in force that govern a changed path; every ADR in force when nothing changed."""
    in_force = graph.in_force()
    return [adr for adr in in_force if governs(adr, changed)] if changed else in_force


def decide(
    graph: AdrGraph | None, changed: list[str], review: list[Finding]
) -> tuple[str, Adr | None]:
    """The next action and its ADR, from the state.

    `init` without an ADR directory; `accept` for a proposal while the tree is dirty; `review`
    for an overdue or stale ADR governing a changed path; `new` otherwise.
    """
    if graph is None:
        return "init", None
    proposed = [adr for adr in graph.adrs if adr.status is Status.PROPOSED and adr.native]
    if proposed and changed:
        return "accept", min(proposed, key=lambda adr: adr.number)
    by_path = {str(adr.path): adr for adr in graph.in_force() if adr.native}
    hit = next(
        (
            by_path[f.path]
            for f in review
            if f.path in by_path and governs(by_path[f.path], changed)
        ),
        None,
    )
    return ("review", hit) if hit is not None else ("new", None)


def body_template(template: str) -> str:
    """The body `adr new --body-file -` expects: the template below its title heading."""
    try:
        _, body = split(template.replace("{title}", "Title"))
    except FrontmatterError:
        return template.strip()
    heading, _, rest = body.partition("\n")
    return (rest if heading.startswith("# ") else body).strip()


def plan(
    action: str,
    target: Adr | None,
    graph: AdrGraph | None,
    changed: list[str],
    rules: list[str],
    template: str,
    number: int,
) -> Instructions:
    """Build the contract for `action` (`init`, `new`, `accept` or `review`).

    `target` is the ADR to accept or review; `number` is the number `new` would allocate and
    `template` the body it would render.
    """
    if action == "init":
        return Instructions(
            "init", INIT_COMMAND, None, None, [], rules, [INIT_COMMAND, NEW_COMMAND, "adr prime"]
        )
    in_force = governing(graph, changed) if graph is not None else []
    if action == "accept" and target is not None:
        return Instructions(
            "accept",
            f"adr accept {target.number}",
            target.number,
            None,
            in_force,
            rules,
            [f"adr accept {target.number}", "adr check"],
        )
    if action == "review" and target is not None:
        return Instructions(
            "review",
            f"adr review {target.number}",
            target.number,
            None,
            in_force,
            rules,
            [f"adr review {target.number} --until DATE", "adr check"],
        )
    return Instructions(
        "new",
        NEW_COMMAND,
        number,
        body_template(template),
        in_force,
        rules,
        [NEW_COMMAND, "adr check", "adr prime"],
    )


def render(ins: Instructions) -> str:
    """The human (Markdown) form of the contract."""
    why = {
        "init": "No ADR directory yet; create one.",
        "new": "No proposal is waiting and no review is due; record the next decision.",
        "accept": f"ADR {ins.number:04d} is proposed and the tree is dirty; get it accepted."
        if ins.number is not None
        else "A proposed ADR is waiting; get it accepted.",
        "review": f"ADR {ins.number:04d} is due for review."
        if ins.number is not None
        else "An ADR is due for review.",
    }[ins.action]
    lines = [f"# Next step: {ins.action}", "", why, "", "```", ins.command, "```"]
    if ins.action == "new" and ins.number is not None:
        lines += ["", f"Number {ins.number:04d} would be allocated."]
    if ins.template:
        lines += ["", "## Template", "", "```markdown", ins.template, "```"]
    if ins.in_force:
        lines += ["", "## In force for the changed paths", ""]
        lines += [f"- {adr.id} {adr.title}" for adr in ins.in_force]
    lines += ["", "## Rules", "", *(f"- {rule}" for rule in ins.rules)]
    lines += ["", "## Next steps", "", *(f"- `{step}`" for step in ins.next_steps)]
    return "\n".join(lines)
