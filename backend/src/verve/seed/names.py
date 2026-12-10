"""Seeded, fictional Indian names and contact details.

Faker's `en_IN` provider, seeded, gives the same sequence for the same seed. Emails use
`example.com` (reserved for examples), and phone numbers start with +91 55, which no Indian
mobile number does, so no generated number can reach a real person.
"""

import re
import unicodedata
from typing import Final

from faker import Faker

EMAIL_DOMAIN: Final = "example.com"
_NOT_LETTERS: Final = re.compile(r"[^a-z]+")


class NameSource:
    """Generates fictional names, addresses and phone numbers from a seed.

    Args:
        seed: The generator's seed.
    """

    def __init__(self, seed: int) -> None:
        self._fake = Faker("en_IN")
        self._fake.seed_instance(seed)

    def person(self) -> tuple[str, str]:
        """Return a first and last name."""
        return self._fake.first_name(), self._fake.last_name()

    def full_name(self) -> str:
        """Return a full name, such as an emergency contact's."""
        first, last = self.person()
        return f"{first} {last}"

    def street(self) -> str:
        """Return a street address line, such as `14/17, Sodhi Chowk`."""
        # Some formats put the house number on a line of its own; an address line is one line.
        return ", ".join(str(self._fake.street_address()).splitlines())

    def postcode(self) -> str:
        """Return a six-digit PIN code."""
        return str(self._fake.postcode())

    def phone(self) -> str:
        """Return a phone number that no real Indian mobile number has."""
        return f"+91 55{self._fake.numerify('###')} {self._fake.numerify('#####')}"

    def digits(self, count: int) -> str:
        """Return `count` random digits."""
        return str(self._fake.numerify("#" * count))

    def letter(self) -> str:
        """Return a random capital letter."""
        return str(self._fake.random_uppercase_letter())


def email_local_part(first_name: str, last_name: str) -> str:
    """Return `first.last` in lower-case ASCII letters, for an email address.

    Accents are dropped (`Zoë` gives `zoe`) and anything else that is not a letter is left out;
    a name with no Latin letters at all gives `person`.
    """
    parts = (_ascii_letters(name) for name in (first_name, last_name))
    return ".".join(part for part in parts if part) or "person"


def _ascii_letters(name: str) -> str:
    # NFKD splits "ë" into "e" and a combining mark, which the ASCII encoding then drops.
    folded = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return _NOT_LETTERS.sub("", folded.lower())
