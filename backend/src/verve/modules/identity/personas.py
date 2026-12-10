"""The demo personas: who each role-picker card signs in as.

The seed creates these five people with these sign-in emails; persona sign-in looks the user up
by email, so the two always agree.
"""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from verve.modules.identity.schemas import Persona

PERSONA_EMAILS: Final[Mapping[Persona, str]] = MappingProxyType(
    {
        Persona.PRIYA: "priya.nair@example.com",
        Persona.ARJUN: "arjun.mehta@example.com",
        Persona.MEERA: "meera.iyer@example.com",
        Persona.ROHAN: "rohan.kulkarni@example.com",
        Persona.KABIR: "kabir.shah@example.com",
    }
)
