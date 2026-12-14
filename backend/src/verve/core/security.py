"""Credentials: password hashing, access tokens, refresh tokens and the signed client IP.

- Passwords are hashed with Argon2id, after Unicode NFKC normalisation, so a password typed on
  another keyboard or system in a different but equivalent form still matches. Checking a
  password for an unknown user still does the same work (against a dummy hash), so response
  times do not reveal which emails exist.
- Access tokens are short-lived JWTs signed with HS256. They are checked without a database
  round trip, against the application clock with 30 seconds of leeway for clock skew.
- Refresh tokens are opaque random strings; only their SHA-256 hash is stored. A rotated token's
  successor is derived from it with a keyed HMAC, so a retry within the grace window gets the
  same successor back without the plaintext ever being stored.
- The web app's server tells the API the browser's IP address in `X-Verve-Client-IP`, signed with
  a shared secret; the API trusts the address only when the signature verifies and was made
  within a minute of the check. The web app signs with its own clock, the real one, so the age is
  checked in real time (`client_ip_clock`) even when business time is frozen at an anchor date.
"""

import base64
import hashlib
import hmac
import ipaddress
import secrets
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from functools import cached_property
from typing import Any, Final

import jwt
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

from verve.core.clock import Clock, SystemClock
from verve.core.config import ACCESS_TOKEN_TTL, AppProfile
from verve.core.errors import Unauthorized
from verve.core.ids import IdFactory

# Argon2id cost: about 55 ms per hash on a 2021 laptop and 46 MiB of memory, OWASP's lower bound.
ARGON2_TIME_COST: Final = 4
ARGON2_MEMORY_COST_KIB: Final = 47_104
ARGON2_PARALLELISM: Final = 2

JWT_ALGORITHM: Final = "HS256"
JWT_ISSUER: Final = "verve"
JWT_AUDIENCE: Final = "verve-api"
JWT_LEEWAY: Final = timedelta(seconds=30)
REQUIRED_CLAIMS: Final = ("sub", "role", "jti", "iat", "exp", "iss", "aud")

REFRESH_TOKEN_BYTES: Final = 32
_SUCCESSOR_CONTEXT: Final = b"verve refresh-token successor\x00"

CLIENT_IP_HEADER: Final = "X-Verve-Client-IP"
CLIENT_IP_SIGNATURE_HEADER: Final = "X-Verve-Client-IP-Signature"
CLIENT_IP_MAX_AGE: Final = timedelta(seconds=60)

ACCESS_REJECTED: Final = "The access token is invalid or has expired."
BEARER_CHALLENGE: Final = {"WWW-Authenticate": 'Bearer error="invalid_token"'}


class Role(StrEnum):
    """What a user may do; each role maps to a set of permissions."""

    EMPLOYEE = "employee"
    MANAGER = "manager"
    HR = "hr"
    ADMIN = "admin"


@dataclass(frozen=True, slots=True)
class Principal:
    """The signed-in user a request acts for.

    Attributes:
        user_id: The user's id.
        employee_id: The employee record linked to the user, if any.
        role: The user's role.
        session_id: The refresh-token family the access token was issued with, so a password
            change can keep this session and end the others.
    """

    user_id: uuid.UUID
    employee_id: uuid.UUID | None
    role: Role
    session_id: uuid.UUID | None = None


class PasswordHasher:
    """Hashes and checks passwords with Argon2id.

    Args:
        time_cost: Argon2 iterations.
        memory_cost_kib: Argon2 memory, in KiB.
        parallelism: Argon2 lanes.
    """

    def __init__(
        self,
        *,
        time_cost: int = ARGON2_TIME_COST,
        memory_cost_kib: int = ARGON2_MEMORY_COST_KIB,
        parallelism: int = ARGON2_PARALLELISM,
    ) -> None:
        self._hash = PasswordHash(
            (
                Argon2Hasher(
                    time_cost=time_cost, memory_cost=memory_cost_kib, parallelism=parallelism
                ),
            )
        )

    @cached_property
    def _dummy_hash(self) -> str:
        # Unknown users are checked against this, so they cost as much as real ones.
        return self._hash.hash(secrets.token_urlsafe(16))

    def hash_password(self, password: str) -> str:
        """Return the Argon2id hash of `password` (NFKC-normalised), with a fresh salt."""
        return self._hash.hash(_normalized(password))

    def verify_password(self, password: str, password_hash: str | None) -> tuple[bool, str | None]:
        """Check `password` against a stored hash.

        Args:
            password: The password the user typed.
            password_hash: The stored hash, or `None` when the user is unknown or has no
                password. The check then runs against a dummy hash and fails.

        Returns:
            Whether the password matches, and a new hash to store when the stored one was made
            with older parameters (else `None`).
        """
        password = _normalized(password)
        if password_hash is None:
            self._hash.verify(password, self._dummy_hash)
            return False, None
        return self._hash.verify_and_update(password, password_hash)


def encode_access_token(
    principal: Principal,
    *,
    clock: Clock,
    ids: IdFactory,
    secret: str,
    ttl: timedelta = ACCESS_TOKEN_TTL,
) -> tuple[str, datetime]:
    """Issue an access token for `principal`.

    Args:
        principal: Who the token speaks for.
        clock: Source of the issue time.
        ids: Source of the token id (`jti`).
        secret: The signing key.
        ttl: How long the token is valid.

    Returns:
        The token and the instant it expires (whole seconds, as in the `exp` claim).
    """
    issued_at = int(clock.now().timestamp())
    expires_at = issued_at + int(ttl.total_seconds())
    claims: dict[str, Any] = {
        "sub": str(principal.user_id),
        "role": principal.role.value,
        "emp": None if principal.employee_id is None else str(principal.employee_id),
        "sid": None if principal.session_id is None else str(principal.session_id),
        "jti": str(ids.new()),
        "iat": issued_at,
        "exp": expires_at,
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
    }
    token = jwt.encode(claims, secret, algorithm=JWT_ALGORITHM)
    return token, datetime.fromtimestamp(expires_at, UTC)


def decode_access_token(token: str, *, clock: Clock, secret: str) -> Principal:
    """Check an access token and return the principal it speaks for.

    Args:
        token: The bearer token.
        clock: The application clock; expiry is checked against it with 30 seconds of leeway.
        secret: The signing key.

    Returns:
        The principal.

    Raises:
        Unauthorized: If the token is malformed, wrongly signed, expired or issued in the future.
    """
    try:
        # PyJWT reads the system clock, so the time claims are checked below against ours.
        claims = jwt.decode(
            token,
            secret,
            algorithms=[JWT_ALGORITHM],
            audience=JWT_AUDIENCE,
            issuer=JWT_ISSUER,
            options={
                "require": list(REQUIRED_CLAIMS),
                "verify_exp": False,
                "verify_iat": False,
                "verify_nbf": False,
            },
        )
        _check_time_claims(claims, clock.now())
        return Principal(
            user_id=uuid.UUID(claims["sub"]),
            employee_id=_optional_uuid(claims.get("emp")),
            role=Role(claims["role"]),
            session_id=_optional_uuid(claims.get("sid")),
        )
    except (jwt.InvalidTokenError, ValueError, TypeError, KeyError) as exc:
        raise Unauthorized(ACCESS_REJECTED, headers=BEARER_CHALLENGE) from exc


def new_refresh_token() -> str:
    """Return a new random refresh token (256 bits, URL-safe)."""
    return secrets.token_urlsafe(REFRESH_TOKEN_BYTES)


def hash_refresh_token(token: str) -> bytes:
    """Return the SHA-256 digest stored in place of a refresh token."""
    return hashlib.sha256(token.encode()).digest()


def successor_refresh_token(token: str, *, secret: str) -> str:
    """Return the token that replaces `token` when it is rotated.

    The successor is a keyed HMAC of the rotated token, so the same token always rotates to the
    same successor, and only someone holding both the token and the key can compute it.

    Args:
        token: The refresh token being rotated.
        secret: The server's key.

    Returns:
        The successor token, in the same URL-safe form as a new token.
    """
    digest = hmac.new(secret.encode(), _SUCCESSOR_CONTEXT + token.encode(), "sha256").digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def sign_client_ip(ip: str, *, secret: str, at: datetime) -> str:
    """Return the `X-Verve-Client-IP-Signature` value for `ip`, as the web app's server signs it.

    The value is `t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<ip>|<t>")>`.

    Args:
        ip: The client's IP address.
        secret: The secret shared by the web app's server and the API.
        at: When the signature is made.

    Returns:
        The header value.
    """
    timestamp = int(at.timestamp())
    return f"t={timestamp},v1={_client_ip_mac(ip, timestamp, secret)}"


def client_ip_clock(profile: AppProfile, clock: Clock) -> Clock:
    """Return the clock a signed client IP's age is checked against.

    The web app's server signs with its own clock, the real one, so the age is a transport check
    in real time, like the rate limits (`core.ratelimit.limiter_clock`): measured on a clock frozen
    at an anchor date, every signature would be weeks off and refused. The test profile keeps the
    app's clock, so tests sign with that clock and stay deterministic.

    Args:
        profile: The settings profile of the process.
        clock: The application clock.

    Returns:
        The system clock, or `clock` in the test profile.
    """
    return clock if profile is AppProfile.TEST else SystemClock()


def verify_client_ip(ip: str, signature: str, *, secret: str, clock: Clock) -> bool:
    """Check the signature of a forwarded client IP address.

    Args:
        ip: The value of `X-Verve-Client-IP`.
        signature: The value of `X-Verve-Client-IP-Signature`.
        secret: The secret shared by the web app's server and the API.
        clock: The clock the signature's age is checked against, as `client_ip_clock` chooses
            it; signatures older or newer than 60 seconds are refused.

    Returns:
        Whether `ip` is a valid address, signed with `secret` within the last minute.
    """
    try:
        ipaddress.ip_address(ip)
        fields = dict(part.strip().split("=", 1) for part in signature.split(","))
        timestamp = int(fields["t"])
        mac = fields["v1"]
    except (ValueError, KeyError):
        return False
    # Whole seconds, in integers: a huge `t` must fail the check, not overflow a float.
    age = abs(int(clock.now().timestamp()) - timestamp)
    if age > CLIENT_IP_MAX_AGE.total_seconds():
        return False
    return hmac.compare_digest(mac, _client_ip_mac(ip, timestamp, secret))


def _normalized(password: str) -> str:
    # "é" can be one code point or "e" plus an accent; NFKC makes both the same password.
    return unicodedata.normalize("NFKC", password)


def _client_ip_mac(ip: str, timestamp: int, secret: str) -> str:
    return hmac.new(secret.encode(), f"{ip}|{timestamp}".encode(), "sha256").hexdigest()


def _check_time_claims(claims: dict[str, Any], now: datetime) -> None:
    current = now.timestamp()
    leeway = JWT_LEEWAY.total_seconds()
    expires_at, issued_at = claims["exp"], claims["iat"]
    if not isinstance(expires_at, int | float) or not isinstance(issued_at, int | float):
        raise TypeError("exp and iat must be numbers")
    if expires_at <= current - leeway:
        raise ValueError("the token has expired")
    if issued_at > current + leeway:
        raise ValueError("the token was issued in the future")


def _optional_uuid(value: object) -> uuid.UUID | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("expected a UUID string")
    return uuid.UUID(value)
