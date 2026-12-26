"""Blind mode: the resume text a screening sees, with who the person is taken out.

`redact` replaces, deterministically, the candidate's names, emails, phone numbers, links,
institutions and gendered words with placeholders, and drops lines about date of birth, gender,
marital status and nationality. The same text and identity always give the same redaction, so a
scorecard can recompute it and check it against the digest the screening stored. In a blind job
an applicant is shown as `candidate_label`, such as "Candidate 07".
"""

import hashlib
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

CANDIDATE: Final = "[candidate]"
EMAIL: Final = "[email]"
PHONE: Final = "[phone]"
LINK: Final = "[link]"
COLLEGE: Final = "[college]"
PERSON: Final = "[person]"
SPOUSE: Final = "[spouse]"
CHILD: Final = "[child]"
SIBLING: Final = "[sibling]"
PARENT: Final = "[parent]"
LABEL_PREFIX: Final = "Candidate"
# A name shorter than this is not redacted on its own, so an initial does not hide every "A".
MIN_NAME_LENGTH: Final = 2

# Lines about who the person is rather than what they did go whole.
PERSONAL_LINE: Final = re.compile(
    r"^[ \t]*(?:date\s+of\s+birth|d\.?o\.?b\.?|gender|sex|marital\s+status|nationality)\b"
    r"[^\n]*(?:\n|$)",
    re.IGNORECASE | re.MULTILINE,
)
EMAIL_ADDRESS: Final = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
URL: Final = re.compile(
    r"\b(?:https?://|www\.)\S+|\b(?:linkedin|github|gitlab|behance|dribbble|twitter|x)\.com/\S+",
    re.IGNORECASE,
)
HANDLE: Final = re.compile(r"(?<![\w@])@[A-Za-z0-9_]{2,30}\b")
# Something written like a phone number: digits with spaces, dots, dashes or brackets between.
PHONE_LIKE: Final = re.compile(r"(?<![\w+])\+?\(?\d[\d \t().-]{6,}\d(?![\w-])")
# A phone number has 10 to 15 digits (+91 98765 43210, 098765-43210), so a span of years such
# as 2016-2020 is not one; the fictional numbers 555-0100 to 555-0199 are shorter.
PHONE_DIGITS: Final = range(10, 16)
FICTIONAL_PHONE: Final = re.compile(r"(?<![\w-])555-01\d{2}(?![\w-])")
# Honorifics go with the space after them, before a name (by then perhaps a placeholder), so
# "never miss a deadline" keeps its verb.
HONORIFIC: Final = re.compile(
    r"\b(?:Mrs|Mr|Ms|Miss|Shri|Smt|Kumari|MRS|MR|MS|MISS|SHRI|SMT|KUMARI)\b\.?[ \t]+(?=[A-Z\[])"
)
# Pronouns, written in capitals here; matched in any case, and replaced keeping the case.
PRONOUNS: Final = {
    "HE": "they",
    "SHE": "they",
    "HIM": "them",
    "HIS": "their",
    "HERS": "theirs",
    "HIMSELF": "themself",
    "HERSELF": "themself",
}
# The object or possessive form shares its spelling: before a word it is "their", else "them".
OBJECT_OR_POSSESSIVE: Final = "HER"
GENDERED_NOUNS: Final = {
    PERSON: ("MALE", "FEMALE", "MAN", "WOMAN", "MEN", "WOMEN", "BOY", "GIRL", "GENTLEMAN", "LADY"),
    SPOUSE: ("HUSBAND", "WIFE"),
    CHILD: ("SON", "DAUGHTER"),
    SIBLING: ("BROTHER", "SISTER"),
    PARENT: ("FATHER", "MOTHER"),
}
# Job titles ending in "-man" or "-woman" that become "-person".
GENDERED_TITLES: Final = re.compile(
    r"\b(chair|sales|spokes|fore|business|camera|crafts|work|repair|middle|front|anchor|"
    r"police|fire|council|congress|news|delivery)(?:wo)?man\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Identity:
    """Who a resume is about, as far as redaction and name swaps need to know.

    Attributes:
        first_name: The first name.
        last_name: The last name.
        preferred_name: The name they go by, when it differs.
    """

    first_name: str
    last_name: str
    preferred_name: str | None = None


@dataclass(frozen=True, slots=True)
class Redacted:
    """A redacted text.

    Attributes:
        text: The text with the placeholders.
        sha256: The hex SHA-256 of `text`, stored with the screening.
        counts: How many of each placeholder were put in, by placeholder.
    """

    text: str
    sha256: str
    counts: Mapping[str, int]


def redact(text: str, identity: Identity, institutions: Sequence[str]) -> Redacted:
    """Return the text without the person's identity, for a blind screening.

    The steps run in a fixed order: personal lines, emails, links, phone numbers, institutions,
    names, honorifics, gendered titles, pronouns, gendered nouns. Each replaces whole words in
    any case, so the same input always gives the same output.

    Args:
        text: The resume's text.
        identity: The candidate's names.
        institutions: Institution names to hide: the parse's, the seed's and the swap lists'.

    Returns:
        The redacted text, its digest and what was replaced.
    """
    counts: Counter[str] = Counter()
    redacted = PERSONAL_LINE.sub("", text)
    redacted = _replace(EMAIL_ADDRESS, EMAIL, redacted, counts)
    redacted = _replace(URL, LINK, redacted, counts)
    redacted = _replace(HANDLE, LINK, redacted, counts)
    redacted = _replace(FICTIONAL_PHONE, PHONE, redacted, counts)
    redacted = _phones(redacted, counts)
    redacted = _replace(_phrases(institutions), COLLEGE, redacted, counts)
    redacted = _replace(_phrases(_names(identity)), CANDIDATE, redacted, counts)
    redacted = HONORIFIC.sub("", redacted)
    redacted = GENDERED_TITLES.sub(lambda match: _cased(f"{match[1]}person", match[0]), redacted)
    redacted = _pronouns(redacted)
    for placeholder, words in GENDERED_NOUNS.items():
        redacted = _replace(_phrases(words), placeholder, redacted, counts)
    digest = hashlib.sha256(redacted.encode("utf-8")).hexdigest()
    return Redacted(text=redacted, sha256=digest, counts=dict(sorted(counts.items())))


def candidate_label(ordinal: int) -> str:
    """Return how a blind job shows an applicant: its ordinal by application time, two digits."""
    return f"{LABEL_PREFIX} {ordinal:02d}"


def _names(identity: Identity) -> list[str]:
    """Return the names to hide: each name, and each part of a name of several words."""
    names = [identity.first_name, identity.last_name, identity.preferred_name or ""]
    parts = {part for name in names for part in [name, *name.split()]}
    return [part.strip() for part in parts if len(part.strip()) >= MIN_NAME_LENGTH]


def _phrases(phrases: Sequence[str]) -> re.Pattern[str] | None:
    """Return a pattern matching any of the phrases as whole words in any case, longest first.

    Spaces inside a phrase match any run of whitespace, as a phrase broken across lines is.
    """
    spaced = {" ".join(phrase.split()) for phrase in phrases if phrase.strip()}
    unique = sorted(spaced, key=_longest)
    if not unique:
        return None
    alternatives = "|".join(r"\s+".join(map(re.escape, phrase.split())) for phrase in unique)
    return re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.IGNORECASE)


def _longest(phrase: str) -> tuple[int, str]:
    return -len(phrase), phrase.casefold()


def _replace(
    pattern: re.Pattern[str] | None, placeholder: str, text: str, counts: Counter[str]
) -> str:
    """Replace every match of the pattern with the placeholder, counting them."""
    if pattern is None:
        return text
    replaced, count = pattern.subn(placeholder, text)
    if count:
        counts[placeholder] += count
    return replaced


def _phones(text: str, counts: Counter[str]) -> str:
    """Replace what is written like a phone number and has a phone number's digits."""

    def phone(match: re.Match[str]) -> str:
        digits = sum(character.isdigit() for character in match[0])
        if digits not in PHONE_DIGITS:
            return match[0]
        counts[PHONE] += 1
        return PHONE

    return PHONE_LIKE.sub(phone, text)


def _pronouns(text: str) -> str:
    """Replace gendered pronouns with the neutral ones, keeping a capital where there was one."""
    words = "|".join([*PRONOUNS, OBJECT_OR_POSSESSIVE])
    pattern = re.compile(rf"\b({words})\b(?=(\s+\w)?)", re.IGNORECASE)
    return pattern.sub(_pronoun, text)


def _pronoun(match: re.Match[str]) -> str:
    word = match[1]
    neutral = PRONOUNS.get(word.upper())
    if neutral is None:
        # Before another word it is possessive ("led [their] team"), else the object.
        neutral = "their" if match[2] else "them"
    return _cased(neutral, word)


def _cased(replacement: str, original: str) -> str:
    """Return the replacement with the original's capital: all caps, a first capital, or none."""
    if original.isupper() and len(original) > 1:
        return replacement.upper()
    if original[:1].isupper():
        return replacement[:1].upper() + replacement[1:]
    return replacement
