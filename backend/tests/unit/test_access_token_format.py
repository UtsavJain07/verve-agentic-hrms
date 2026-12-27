"""Personal access tokens: their text and hash, the scopes a role may give and the request body."""

import re
import secrets
import tomllib
from pathlib import Path
from typing import Any, Final

import pytest
from pydantic import ValidationError

from verve.ai.tools.base import Scope
from verve.core.security import Role, hash_refresh_token
from verve.modules.identity.access_tokens import (
    DISPLAY_CHARS,
    EXPIRY_DAYS,
    TOKEN_BYTES,
    TOKEN_PATTERN,
    TOKEN_PREFIX,
    available_scopes,
)
from verve.modules.identity.token_schemas import AccessTokenCreate

REPOSITORY: Final = Path(__file__).resolve().parents[3]
GITLEAKS_RULE: Final = "verve-personal-access-token"
# The format every created token has (gate 2).
CREATED: Final = re.compile(r"^vrv_pat_[A-Za-z0-9_-]{43}$")


def new_token() -> str:
    """Draw a token as `create_token` does; never written down anywhere."""
    return TOKEN_PREFIX + secrets.token_urlsafe(TOKEN_BYTES)


def gitleaks_pattern() -> re.Pattern[str]:
    rules = tomllib.loads((REPOSITORY / ".gitleaks.toml").read_text())["rules"]
    (rule,) = [rule for rule in rules if rule["id"] == GITLEAKS_RULE]
    return re.compile(rule["regex"])


def test_a_token_is_the_prefix_and_43_url_safe_characters() -> None:
    for _ in range(200):
        token = new_token()
        assert CREATED.fullmatch(token)
        assert TOKEN_PATTERN.fullmatch(token)


def test_the_secret_scanners_rule_finds_every_token() -> None:
    rule = gitleaks_pattern()

    assert all(rule.search(f"export VERVE_TOKEN={new_token()}") for _ in range(50))


def test_the_display_prefix_is_16_characters() -> None:
    token = new_token()

    assert len(token[: len(TOKEN_PREFIX) + DISPLAY_CHARS]) == 16
    assert DISPLAY_CHARS == 8


def test_only_the_sha256_of_a_token_is_kept() -> None:
    token = new_token()

    digest = hash_refresh_token(token)

    assert len(digest) == 32
    assert token.encode() not in digest
    assert digest == hash_refresh_token(token)


@pytest.mark.parametrize(
    "text",
    [
        "",
        TOKEN_PREFIX,
        TOKEN_PREFIX + "a" * 42,
        TOKEN_PREFIX + "a" * 44,
        TOKEN_PREFIX + "a" * 42 + "!",
        "vrv_pak_" + "a" * 43,
        " " + TOKEN_PREFIX + "a" * 43,
    ],
)
def test_anything_else_is_not_a_token(text: str) -> None:
    assert TOKEN_PATTERN.fullmatch(text) is None


def test_every_role_but_employees_may_give_every_scope() -> None:
    everything = frozenset(Scope)

    assert available_scopes(Role.MANAGER) == everything
    assert available_scopes(Role.HR) == everything
    assert available_scopes(Role.ADMIN) == everything


def test_employees_cannot_give_analytics_questions_to_a_token() -> None:
    assert available_scopes(Role.EMPLOYEE) == frozenset(Scope) - {Scope.ANALYTICS_READ}


def body(**changes: Any) -> dict[str, Any]:
    return {"name": "VS Code", "scopes": ["hr.read"], "expires_in_days": 30} | changes


def test_a_token_lasts_7_30_or_90_days_30_by_default() -> None:
    assert EXPIRY_DAYS == (7, 30, 90)
    default = AccessTokenCreate.model_validate({"name": "Editor", "scopes": ["hr.read"]})
    assert default.expires_in_days == 30
    for days in EXPIRY_DAYS:
        assert AccessTokenCreate.model_validate(body(expires_in_days=days)).expires_in_days == days


@pytest.mark.parametrize("days", [0, 1, 31, 60, 91, 365])
def test_any_other_lifetime_is_refused(days: int) -> None:
    with pytest.raises(ValidationError):
        AccessTokenCreate.model_validate(body(expires_in_days=days))


def test_a_name_is_trimmed_and_1_to_60_characters() -> None:
    assert AccessTokenCreate.model_validate(body(name="  Cursor  ")).name == "Cursor"
    assert AccessTokenCreate.model_validate(body(name="x" * 60)).name == "x" * 60
    for name in ["", "   ", "x" * 61]:
        with pytest.raises(ValidationError):
            AccessTokenCreate.model_validate(body(name=name))


@pytest.mark.parametrize(
    "scopes", [[], ["hr.admin"], ["hr.read"] * 7, ["HR.READ"]], ids=["none", "unknown", "7", "case"]
)
def test_one_to_six_known_scopes(scopes: list[str]) -> None:
    with pytest.raises(ValidationError):
        AccessTokenCreate.model_validate(body(scopes=scopes))


def test_a_body_holds_nothing_else() -> None:
    with pytest.raises(ValidationError):
        AccessTokenCreate.model_validate(body(token="anything"))
