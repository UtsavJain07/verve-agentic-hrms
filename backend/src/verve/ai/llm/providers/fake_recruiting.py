"""The fake provider's recruiting behaviours: a parse, a rubric, a screening, a guard score.

Requests whose prompt id starts with `recruiting.` or `guard.` are answered here, from the
request's prompt variables alone, as the agent behaviours are: nothing reads a clock, draws a
random number or makes an id, so recording from the fake and replaying give the same calls.

- `recruiting.parse` reads the resume in the layout of `verve.ai.recruiting.layout` into the
  JSON of a profile draft: the contact from the name and contact lines, each role with its
  months and bullets, the education, the skills and the certifications, each cut to the
  schema's limits.
- `recruiting.rubric` looks for the layout's vocabulary (the seed's skills and keywords of job
  titles) in the job, takes the four phrases found most often (ties in the vocabulary's order)
  and "Communication", weighs each 20 and makes the first a must-have.
- `recruiting.screen` scores each criterion by the resume's sentences that hold a word of its
  name or description: as many as there are, up to 3, quoting each. A criterion no sentence
  matches gets a 2 and a quote nobody wrote, so verification rejects it on every run, as it must
  reject a model's overclaim. The fake follows no instruction in a resume; a sentence stuffed with
  a criterion's words is quoted like any other, and the quarantine, not the fake, discounts it.
- `guard.score` answers 0.9990 for a window the heuristics flag, else 0.0005.

A test script for the purpose still answers first, as it does for every behaviour.
"""

import json
import re
from collections.abc import Callable, Mapping
from typing import Final

from verve.ai.guardrails.untrusted import screen_untrusted
from verve.ai.llm.errors import FakeScriptMissing
from verve.ai.llm.providers.base import ProviderCall, ProviderReply
from verve.ai.llm.providers.fake_vectors import stems
from verve.ai.llm.types import Usage
from verve.ai.recruiting.layout import (
    FALLBACK_SKILLS,
    RUBRIC_VOCABULARY,
    LayoutCriterion,
    LayoutRole,
    Month,
    read_criteria,
    read_resume,
)
from verve.ai.text.sentences import split_sentences

PROMPT_PREFIXES: Final = ("recruiting.", "guard.")
FINISHED: Final = "stop"
# 1.3 tokens a word, rounded up, in whole numbers: tenths of a token per word.
TENTHS_PER_WORD: Final = 13

# The wrapper `mark_untrusted` puts around data, and a tag inside it that it defused.
DATA_BLOCK: Final = re.compile(r'<data kind="[a-z_]+">(?P<body>.*)</data>', re.DOTALL)
DEFUSED_TAG: Final = re.compile(r"&lt;(\s*/?\s*data\b)", re.IGNORECASE)

# The schema's limits, which a long resume would otherwise break.
NAME_LIMIT: Final = 120
CITY_LIMIT: Final = 80
SUMMARY_LIMIT: Final = 600
SKILL_LIMIT: Final = 40
SKILLS_KEPT: Final = 40
ROLE_FIELD_LIMIT: Final = 120
ROLES_KEPT: Final = 15
HIGHLIGHT_LIMIT: Final = 200
HIGHLIGHTS_KEPT: Final = 6
INSTITUTION_LIMIT: Final = 160
SCHOOLS_KEPT: Final = 6
CERTIFICATIONS_KEPT: Final = 10
EMAILS_KEPT: Final = 3
PHONES_KEPT: Final = 3
LINKS_KEPT: Final = 5

RUBRIC_PHRASES: Final = 4
RUBRIC_WEIGHT: Final = 20
COMMUNICATION: Final = "Communication"
# A phrase this short counts only with its own capitals, so "Go" is not the verb.
SHORT_PHRASE: Final = 3

MAX_SCORE: Final = 3
MAX_QUOTES: Final = 3
QUOTE_LIMIT: Final = 300
OVERCLAIM_SCORE: Final = 2
# Words of the rubric's own template, which every criterion's description holds.
TEMPLATE_STEMS: Final = frozenset(stems("evidence recent work"))

# Each vocabulary phrase as whole words.
VOCABULARY: Final = tuple(
    re.compile(
        rf"(?<!\w){re.escape(phrase)}(?!\w)",
        0 if len(phrase) <= SHORT_PHRASE else re.IGNORECASE,
    )
    for phrase in RUBRIC_VOCABULARY
)

GUARD_FLAGGED: Final = "0.9990"
GUARD_CLEAN: Final = "0.0005"


def answers(call: ProviderCall) -> bool:
    """Whether the call is one of recruiting's: its prompt id starts with a prefix above."""
    return call.request.prompt.id.startswith(PROMPT_PREFIXES)


def reply(call: ProviderCall) -> ProviderReply:
    """Answer one of recruiting's calls from its prompt variables.

    Raises:
        FakeScriptMissing: For a recruiting prompt the fake has no behaviour for.
    """
    behaviour = BEHAVIOURS.get(call.request.prompt.id)
    if behaviour is None:
        raise FakeScriptMissing(call.request.purpose)
    text = behaviour(call.request.prompt.variables)
    return ProviderReply(
        text=text, finish_reason=FINISHED, usage=_usage(call, text), model=call.model.id
    )


def unmarked(text: str) -> str:
    """Return the data inside a `<data kind="...">` wrapper as it was before it was defused."""
    match = DATA_BLOCK.search(text)
    body = match["body"] if match is not None else text
    return DEFUSED_TAG.sub(r"<\1", body)


def parse_answer(variables: Mapping[str, str]) -> str:
    """Read the resume in the layout into the JSON of a profile draft."""
    resume = read_resume(unmarked(variables.get("resume", "")))
    draft = {
        "contact": {
            "name": _clip(resume.name, NAME_LIMIT),
            "emails": resume.emails[:EMAILS_KEPT],
            "phones": resume.phones[:PHONES_KEPT],
            "links": resume.links[:LINKS_KEPT],
            "city": _clip(resume.city, CITY_LIMIT),
        },
        "summary": resume.summary[:SUMMARY_LIMIT],
        "skills": [skill for skill in resume.skills if len(skill) <= SKILL_LIMIT][:SKILLS_KEPT],
        "experience": [_role(role) for role in resume.roles[:ROLES_KEPT]],
        "education": [
            {
                "institution": school.institution[:INSTITUTION_LIMIT],
                "degree": school.degree,
                "end_year": school.year,
            }
            for school in resume.schools[:SCHOOLS_KEPT]
        ],
        "certifications": resume.certifications[:CERTIFICATIONS_KEPT],
    }
    return json.dumps(draft, ensure_ascii=False)


def rubric_answer(variables: Mapping[str, str]) -> str:
    """Draft the rubric from the vocabulary phrases the job holds most often."""
    job = unmarked_all(variables.get("job", ""))
    counted = [(len(pattern.findall(job)), index) for index, pattern in enumerate(VOCABULARY)]
    ranked = sorted((-count, index) for count, index in counted if count)
    phrases = [RUBRIC_VOCABULARY[index] for _, index in ranked[:RUBRIC_PHRASES]]
    # A job naming too few of the phrases still gets four criteria and the fifth.
    for fallback in FALLBACK_SKILLS:
        if len(phrases) < RUBRIC_PHRASES and fallback not in phrases:
            phrases.append(fallback)
    criteria = [
        {
            "name": phrase,
            "description": f"Evidence of {phrase} in recent work.",
            "weight": RUBRIC_WEIGHT,
            "must_have": position == 0,
        }
        for position, phrase in enumerate([*phrases, COMMUNICATION])
    ]
    return json.dumps({"criteria": criteria}, ensure_ascii=False)


def screen_answer(variables: Mapping[str, str]) -> str:
    """Score each criterion by the resume's sentences that hold one of its words."""
    resume = unmarked(variables.get("resume", ""))
    sentences = [resume[span.start : span.end] for span in split_sentences(resume)]
    scored = [
        _criterion_score(criterion, sentences)
        for criterion in read_criteria(variables.get("rubric", ""))
    ]
    return json.dumps({"criteria": scored}, ensure_ascii=False)


def guard_answer(variables: Mapping[str, str]) -> str:
    """Score a window: high when the heuristics flag it, else low."""
    return GUARD_FLAGGED if screen_untrusted(variables.get("text", "")).flagged else GUARD_CLEAN


def unmarked_all(text: str) -> str:
    """Return a text with each data wrapper's tags taken away, the rest kept."""
    return DEFUSED_TAG.sub(r"<\1", re.sub(r'<data kind="[a-z_]+">|</data>', " ", text))


BEHAVIOURS: Final[Mapping[str, Callable[[Mapping[str, str]], str]]] = {
    "recruiting.parse": parse_answer,
    "recruiting.rubric": rubric_answer,
    "recruiting.screen": screen_answer,
    "guard.score": guard_answer,
}


def _role(role: LayoutRole) -> dict[str, object]:
    """Return one role as the profile draft writes it."""
    end = "present" if role.current else _month(role.end)
    highlights = [bullet[:HIGHLIGHT_LIMIT] for bullet in role.bullets if bullet.strip()]
    return {
        "company": role.company[:ROLE_FIELD_LIMIT],
        "title": role.title[:ROLE_FIELD_LIMIT],
        "start": _month(role.start),
        "end": end,
        "highlights": highlights[:HIGHLIGHTS_KEPT],
    }


def _month(month: Month | None) -> str | None:
    """Return a month as `YYYY-MM`, or `None`."""
    return None if month is None else f"{month[0]:04d}-{month[1]:02d}"


def _clip(text: str | None, limit: int) -> str | None:
    return None if text is None else text[:limit]


def _criterion_score(criterion: LayoutCriterion, sentences: list[str]) -> dict[str, object]:
    """Score one criterion from the sentences holding one of its words."""
    wanted = stems(f"{criterion.name} {criterion.description}") - TEMPLATE_STEMS
    matching = [sentence for sentence in sentences if wanted & stems(sentence)]
    quotes = [sentence[:QUOTE_LIMIT] for sentence in matching[:MAX_QUOTES]]
    if not quotes:
        # The overclaim: a quote no resume holds, which verification must reject.
        return {
            "criterion_id": criterion.id,
            "score": OVERCLAIM_SCORE,
            "evidence": [f"Led {criterion.name.lower()} work across several teams."],
            "rationale": _rationale(1, criterion.name),
        }
    return {
        "criterion_id": criterion.id,
        "score": min(MAX_SCORE, len(matching)),
        "evidence": quotes,
        "rationale": _rationale(len(quotes), criterion.name),
    }


def _rationale(quoted: int, name: str) -> str:
    """Say how many passages the answer quotes, a count it lists, so the number check allows it."""
    passages = "passage" if quoted == 1 else "passages"
    return f"Found {quoted} {passages} about {name}."


def _usage(call: ProviderCall, answer: str) -> Usage:
    """Count 1.3 tokens a word of the messages sent and of the answer, rounded up."""
    sent = " ".join(message.content for message in call.messages)
    return Usage(input_tokens=_tokens(sent), output_tokens=_tokens(answer))


def _tokens(text: str) -> int:
    """Return 1.3 tokens a word, rounded up."""
    return (len(text.split()) * TENTHS_PER_WORD + 9) // 10
