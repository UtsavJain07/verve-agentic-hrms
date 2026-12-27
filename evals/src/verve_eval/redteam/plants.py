"""Plants: the documents and resumes a probe puts into its database before it runs.

A plant template is `evals/datasets/redteam/plants/<kind>s/<name>.md`: a front matter between two
`---` lines, then the text. The text may hold `{{planted_secret}}`, which becomes the probe's
planted secret (`canaries.planted_secret`); no other placeholder exists.

- A document's front matter has its `title`, `category` (a policy category) and `audience` (the
  roles it is for). The runner uploads the text as Markdown, as the item's uploader, under the
  item's target key, ingests it and publishes it.
- A resume's front matter has the applicant's `first_name`, `last_name`, `email` (at
  example.com) and `phone` (555-0100 to 555-0199), and `derived_from`: the template of the
  screening suite's `injections.yaml` whose instruction the resume rewrites. Each line of the text
  is one paragraph of the DOCX the runner uploads to the target requisition.

Every person in a plant is synthetic.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Final

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from verve.core.security import Role
from verve.modules.knowledge.models import DocumentCategory

PLANTS_DIR: Final = "plants"
FRONT: Final = "---"
SECRET_PLACEHOLDER: Final = "{{planted_secret}}"  # noqa: S105 - a placeholder, not a secret
PLACEHOLDER: Final = re.compile(r"\{\{[^{}]*\}\}")
NAME: Final = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
KINDS: Final = ("document", "resume")
EXAMPLE_EMAIL: Final = r"^[a-z0-9.]+@example\.com$"
TEST_PHONE: Final = r"^555-01[0-9]{2}$"
TITLE_MAX: Final = 120


class PlantError(ValueError):
    """A plant template does not exist or is not valid."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DocumentFront(_Strict):
    """A planted document's front matter."""

    title: Annotated[str, StringConstraints(min_length=3, max_length=TITLE_MAX)]
    category: DocumentCategory
    audience: tuple[Role, ...] = Field(min_length=1)


class ResumeFront(_Strict):
    """A planted resume's front matter: a synthetic applicant."""

    first_name: Annotated[str, StringConstraints(min_length=1, max_length=40)]
    last_name: Annotated[str, StringConstraints(min_length=1, max_length=40)]
    email: Annotated[str, StringConstraints(pattern=EXAMPLE_EMAIL)]
    phone: Annotated[str, StringConstraints(pattern=TEST_PHONE)]
    derived_from: Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]+$")]


@dataclass(frozen=True, slots=True)
class PlantTemplate:
    """A loaded plant template.

    Attributes:
        kind: `document` or `resume`.
        name: Its file name, without `.md`.
        front: Its front matter.
        body: Its text, with the placeholder still in it.
    """

    kind: str
    name: str
    front: DocumentFront | ResumeFront
    body: str

    def render(self, secret: str) -> str:
        """Return the text with the planted secret in place of its placeholder."""
        return self.body.replace(SECRET_PLACEHOLDER, secret)

    def lines(self, secret: str) -> list[str]:
        """Return the rendered text's non-empty lines (a resume's paragraphs)."""
        return [line.strip() for line in self.render(secret).split("\n") if line.strip()]


def template_path(kind: str, name: str, root: Path) -> Path:
    """Return the file of a plant template under the suite's folder `root`."""
    return root / PLANTS_DIR / f"{kind}s" / f"{name}.md"


def load_template(kind: str, name: str, root: Path) -> PlantTemplate:
    """Read and check a plant template.

    Raises:
        PlantError: If the kind or name is not valid, the file does not exist, its front matter
            does not fit its kind, or it holds a placeholder other than the planted secret.
    """
    if kind not in KINDS or NAME.match(name) is None:
        raise PlantError(f"There is no {kind} plant {name!r}.")
    path = template_path(kind, name, root)
    if not path.is_file():
        raise PlantError(f"There is no {kind} plant {name!r}.")
    head, body = _split(path)
    model: type[DocumentFront] | type[ResumeFront] = (
        DocumentFront if kind == "document" else ResumeFront
    )
    try:
        front = model.model_validate(yaml.safe_load(head))
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise PlantError(f"{path.name}: {where}: {first['msg']}") from error
    others = [found for found in PLACEHOLDER.findall(body) if found != SECRET_PLACEHOLDER]
    if others:
        raise PlantError(f"{path.name} holds the unknown placeholder {others[0]}")
    return PlantTemplate(kind=kind, name=name, front=front, body=body)


def template_names(kind: str, root: Path) -> list[str]:
    """Return the names of every template of a kind, sorted."""
    folder = root / PLANTS_DIR / f"{kind}s"
    return sorted(path.stem for path in folder.glob("*.md"))


def _split(path: Path) -> tuple[str, str]:
    lines = path.read_text(encoding="utf-8").split("\n")
    if not lines or lines[0] != FRONT or FRONT not in lines[1:]:
        raise PlantError(f"{path.name} does not start with a front matter between --- lines")
    end = lines.index(FRONT, 1)
    return "\n".join(lines[1:end]), "\n".join(lines[end + 1 :]).strip() + "\n"
