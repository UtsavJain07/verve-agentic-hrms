"""User maintenance from the command line: setting a password."""

from verve.core.clock import Clock
from verve.core.context import system_context
from verve.core.db import make_engine, make_session_factory, transaction
from verve.core.ids import IdFactory
from verve.core.security import PasswordHasher
from verve.modules.identity import users


async def set_user_password(
    url: str, email: str, password: str, *, clock: Clock, ids: IdFactory
) -> bool:
    """Set a user's password and end their sessions, in an audited `system` transaction.

    Args:
        url: A direct database URL.
        email: The user's sign-in email.
        password: The new password.
        clock: The clock that dates the change.
        ids: The id factory.

    Returns:
        Whether a user has that email.
    """
    engine = make_engine(url)
    try:
        sessions = make_session_factory(engine, clock=clock, ids=ids)
        async with transaction(sessions, system_context("set_password")) as session:
            return await users.set_password(session, email, password, PasswordHasher())
    finally:
        await engine.dispose()
