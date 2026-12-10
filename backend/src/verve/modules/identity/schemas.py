"""Request and response bodies of the sign-in, session and admin user endpoints.

The web client is generated from these schemas, so their class names are part of the API.
"""

import uuid
from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import BaseModel, StringConstraints, model_validator

from verve.core.permissions import Permission
from verve.core.schemas import Instant
from verve.core.security import Role
from verve.modules.org.schemas import EmployeeCard

# Long passphrases beat complex short ones; the cap keeps hashing cost bounded.
MIN_PASSWORD_LENGTH: Final = 15
MAX_PASSWORD_LENGTH: Final = 128
MAX_TOKEN_LENGTH: Final = 256

NewPassword = Annotated[
    str, StringConstraints(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)
]
# Sign-in accepts any string up to the cap: a wrong password is a 401, never a 422 hint.
TypedPassword = Annotated[str, StringConstraints(min_length=1, max_length=MAX_PASSWORD_LENGTH)]
RefreshTokenText = Annotated[str, StringConstraints(min_length=1, max_length=MAX_TOKEN_LENGTH)]


class Persona(StrEnum):
    """A demo persona the role picker signs in as."""

    PRIYA = "priya"
    ARJUN = "arjun"
    MEERA = "meera"
    ROHAN = "rohan"
    KABIR = "kabir"


class LoginRequest(BaseModel):
    """Email and password.

    Attributes:
        email: The sign-in email; case does not matter.
        password: The password.
    """

    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=254)]
    password: TypedPassword


class PersonaLoginRequest(BaseModel):
    """Sign in as a demo persona, without a password (dev, test and demo only).

    Attributes:
        persona: Who to sign in as.
    """

    persona: Persona


class PersonaCard(BaseModel):
    """A demo persona, as the role picker shows it.

    Attributes:
        persona: The persona's key.
        name: Their name.
        title: Their job title.
        role: Their role.
        department: Their department's name.
        tile_color: Their avatar tile colour.
    """

    persona: Persona
    name: str
    title: str
    role: Role
    department: str
    tile_color: str


class RefreshRequest(BaseModel):
    """A refresh token, to rotate it or to end its session.

    Attributes:
        refresh_token: The refresh token from the last `TokenPair`.
    """

    refresh_token: RefreshTokenText


class Me(BaseModel):
    """The signed-in user.

    Attributes:
        user_id: The user's id.
        email: The sign-in email.
        role: The role.
        employee: The user's own card, if they are an employee.
        permissions: What the role may do; the web app shows only what is allowed.
    """

    user_id: uuid.UUID
    email: str
    role: Role
    employee: EmployeeCard | None
    permissions: list[Permission]


class TokenPair(BaseModel):
    """A new session's tokens.

    Attributes:
        access_token: Send it as `Authorization: Bearer <token>`; valid for 15 minutes.
        access_expires_at: When the access token expires.
        refresh_token: Exchange it at `/auth/refresh` for new tokens; it rotates on every use.
        refresh_expires_at: When the refresh token expires.
        user: The signed-in user.
    """

    access_token: str
    access_expires_at: Instant
    refresh_token: str
    refresh_expires_at: Instant
    user: Me


class PasswordChange(BaseModel):
    """A new password.

    Attributes:
        current_password: The current password; required when the user has one.
        new_password: The new password, 15 to 128 characters.
    """

    current_password: TypedPassword | None = None
    new_password: NewPassword


class AdminUser(BaseModel):
    """A user, as the admin user list shows it.

    Attributes:
        id: The user's id.
        email: The sign-in email.
        role: The role.
        is_active: Whether the user may sign in.
        employee: The user's employee card, if any.
        last_login_at: When the user last signed in.
        version: The user's version, to send back in `If-Match`.
    """

    id: uuid.UUID
    email: str
    role: Role
    is_active: bool
    employee: EmployeeCard | None
    last_login_at: Instant | None
    version: int


class AdminUserUpdate(BaseModel):
    """A change of role or of whether a user may sign in.

    Attributes:
        role: The new role.
        is_active: `false` deactivates the user and ends all their sessions.
    """

    role: Role | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def _refuse_null(self) -> Self:
        for field in sorted(self.model_fields_set):
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null; leave it out to keep the current value")
        return self
