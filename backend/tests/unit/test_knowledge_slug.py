"""The key a policy gets from its title when the upload names none."""

import pytest

from verve.modules.knowledge.documents import DEFAULT_DOC_KEY, slug
from verve.modules.knowledge.limits import DOC_KEY_MAX_LENGTH


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Leave policy", "leave-policy"),
        ("  IT & information security!  ", "it-information-security"),
        (
            "Prevention of sexual harassment (POSH) policy",
            "prevention-of-sexual-harassment-posh-policy",
        ),
        ("Holiday calendar 2027", "holiday-calendar-2027"),
        ("Caf" + chr(0xE9) + " rules", "caf-rules"),
    ],
)
def test_a_key_is_the_title_in_lower_case_words_joined_by_hyphens(
    title: str, expected: str
) -> None:
    assert slug(title) == expected


@pytest.mark.parametrize("title", ["A", "!!", "QA", chr(0x0928) * 5])
def test_a_title_with_too_few_letters_for_a_key_gives_the_default(title: str) -> None:
    assert slug(title) == DEFAULT_DOC_KEY


def test_a_long_title_is_cut_to_the_key_length_without_a_trailing_hyphen() -> None:
    title = "Policy on " + "remote and hybrid work " * 6

    key = slug(title)

    assert len(key) <= DOC_KEY_MAX_LENGTH
    assert key.startswith("policy-on-remote-and-hybrid-work-")
    assert not key.endswith("-")
