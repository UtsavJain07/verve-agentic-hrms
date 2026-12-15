"""Suggested prompts, by role and page: a fixed table, at most four at a time.

A prompt offered on a page (such as `/app/leave`) is offered on the pages below it too
(`/app/leave/requests`); the page's own prompts come first, then the role's general ones.
"""

from dataclasses import dataclass
from typing import Final

from verve.ai.copilot.schemas import MAX_SUGGESTIONS, Suggestion, Suggestions
from verve.core.security import Role


@dataclass(frozen=True, slots=True)
class SuggestionRule:
    """A prompt and where it is offered.

    Attributes:
        roles: The roles it is offered to.
        page: The page path it is offered on; `None` for every page.
        suggestion: The prompt.
    """

    roles: frozenset[Role]
    page: str | None
    suggestion: Suggestion


EVERYONE: Final = frozenset(Role)
LEADS: Final = frozenset({Role.MANAGER, Role.HR, Role.ADMIN})
PEOPLE_TEAM: Final = frozenset({Role.HR, Role.ADMIN})
EMPLOYEES: Final = frozenset({Role.EMPLOYEE})
MANAGERS: Final = frozenset({Role.MANAGER})


def _rule(roles: frozenset[Role], page: str | None, label: str, message: str) -> SuggestionRule:
    return SuggestionRule(roles, page, Suggestion(label=label, message=message))


SUGGESTIONS: Final[tuple[SuggestionRule, ...]] = (
    # Pages
    _rule(EVERYONE, "/app/leave", "My leave balance", "How much leave do I have left this year?"),
    _rule(
        EVERYONE,
        "/app/leave",
        "Take two days off",
        "Apply for casual leave next Thursday and Friday.",
    ),
    _rule(EVERYONE, "/app/leave", "Next holiday", "When is the next public holiday?"),
    _rule(LEADS, "/app/leave", "Who is away", "Who in my team is on leave next week?"),
    _rule(EVERYONE, "/app/attendance", "My month", "Show my attendance for this month."),
    _rule(
        EVERYONE,
        "/app/attendance",
        "Fix a missed check-out",
        "Regularise yesterday: I forgot to check out at 6 pm.",
    ),
    _rule(EVERYONE, "/app/payslips", "Explain my payslip", "Explain my latest payslip."),
    _rule(
        EVERYONE,
        "/app/payslips",
        "Why my pay changed",
        "Why is my net pay different from the month before?",
    ),
    _rule(EVERYONE, "/app/approvals", "What waits for me", "What is waiting for my approval?"),
    _rule(EVERYONE, "/app/people", "Who is out today", "Who is out of office today?"),
    _rule(LEADS, "/app/people", "My team", "List the people in my team."),
    _rule(LEADS, "/app/recruiting", "Open roles", "Which requisitions are open right now?"),
    _rule(LEADS, "/app/recruiting", "My interviews", "Which interviews do I have this week?"),
    _rule(EVERYONE, "/app/performance", "My goals", "What are my goals this cycle?"),
    # Every page
    _rule(EMPLOYEES, None, "My leave balance", "How much leave do I have left this year?"),
    _rule(EMPLOYEES, None, "Next holiday", "When is the next public holiday?"),
    _rule(
        EMPLOYEES,
        None,
        "Carry-forward policy",
        "What does the leave policy say about carrying leave forward?",
    ),
    _rule(EMPLOYEES, None, "Explain my payslip", "Explain my latest payslip."),
    _rule(LEADS, None, "What waits for me", "What is waiting for my approval?"),
    _rule(MANAGERS, None, "Who is away", "Who in my team is on leave next week?"),
    _rule(PEOPLE_TEAM, None, "Who is out today", "Who is out of office today?"),
    _rule(PEOPLE_TEAM, None, "Open roles", "Which requisitions are open right now?"),
    _rule(LEADS, None, "My leave balance", "How much leave do I have left this year?"),
    _rule(
        LEADS,
        None,
        "Sick leave policy",
        "What does the leave policy say about sick leave?",
    ),
)


def suggestions_for(role: Role, page: str | None) -> Suggestions:
    """Return the prompts for a role on a page, the page's own first, at most four, each once."""
    matching = [rule for rule in SUGGESTIONS if role in rule.roles and _offered_on(rule, page)]
    matching.sort(key=lambda rule: rule.page is None)
    prompts: list[Suggestion] = []
    for rule in matching:
        if all(prompt.message != rule.suggestion.message for prompt in prompts):
            prompts.append(rule.suggestion)
    return Suggestions(prompts=prompts[:MAX_SUGGESTIONS])


def _offered_on(rule: SuggestionRule, page: str | None) -> bool:
    if rule.page is None:
        return True
    return page is not None and (page == rule.page or page.startswith(f"{rule.page}/"))
