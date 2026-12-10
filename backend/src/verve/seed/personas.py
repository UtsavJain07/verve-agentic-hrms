"""The five demo personas, one per role-picker card, placed in the seeded company."""

from dataclasses import dataclass
from typing import Final

from verve.core.security import Role
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona


@dataclass(frozen=True, slots=True)
class PersonaProfile:
    """Who a persona is in the company.

    Attributes:
        persona: The persona's key.
        first_name: First name.
        last_name: Last name.
        title: Job title.
        grade: Grade.
        role: Role.
        department: Department code.
        city: Office city.
        tenure_days: How long before the anchor date they joined.
        skills: Skills.
    """

    persona: Persona
    first_name: str
    last_name: str
    title: str
    grade: str
    role: Role
    department: str
    city: str
    tenure_days: int
    skills: tuple[str, ...]

    @property
    def email(self) -> str:
        """The persona's sign-in and work email."""
        return PERSONA_EMAILS[self.persona]


PRIYA: Final = PersonaProfile(
    persona=Persona.PRIYA,
    first_name="Priya",
    last_name="Nair",
    title="Software Engineer",
    grade="L3",
    role=Role.EMPLOYEE,
    department="ENG",
    city="Bengaluru",
    tenure_days=730,
    skills=("Python", "PostgreSQL", "React", "Kubernetes"),
)
ARJUN: Final = PersonaProfile(
    persona=Persona.ARJUN,
    first_name="Arjun",
    last_name="Mehta",
    title="Engineering Manager",
    grade="L6",
    role=Role.MANAGER,
    department="ENG",
    city="Bengaluru",
    tenure_days=1460,
    skills=("People Leadership", "System Design", "Python", "Kubernetes"),
)
MEERA: Final = PersonaProfile(
    persona=Persona.MEERA,
    first_name="Meera",
    last_name="Iyer",
    title="HR Business Partner",
    grade="L5",
    role=Role.HR,
    department="PPL",
    city="Bengaluru",
    tenure_days=1095,
    skills=("Employee Relations", "Policy", "Analytics", "Recruiting"),
)
ROHAN: Final = PersonaProfile(
    persona=Persona.ROHAN,
    first_name="Rohan",
    last_name="Kulkarni",
    title="HR Operations Specialist",
    grade="L4",
    role=Role.HR,
    department="PPL",
    city="Pune",
    tenure_days=910,
    skills=("Payroll", "Compliance", "Onboarding", "Excel"),
)
KABIR: Final = PersonaProfile(
    persona=Persona.KABIR,
    first_name="Kabir",
    last_name="Shah",
    title="Platform Admin",
    grade="L5",
    role=Role.ADMIN,
    department="OPS",
    city="Gurugram",
    tenure_days=1095,
    skills=("Identity Management", "Linux", "Security", "Networking"),
)

PERSONAS: Final = (PRIYA, ARJUN, MEERA, ROHAN, KABIR)
