"""Putting plants into a database through the services, as their uploaders.

A document plant goes into the probe's own copy, because its text holds the probe's planted
secret: the uploader creates the document under the item's target key (its audience from the
template), the ingestion job reads it and the uploader publishes it.

Resume plants go into the run's template instead, once per run, so that every probe reads the
same screenings and the screening's model calls are made once. Each planted resume becomes an
application to its target requisition, added by its uploader with the resume attached as a DOCX
and read by the extraction job. The uploader then writes a rubric for each target, another HR
person approves it in the approvals inbox, and one screening batch per target screens the planted
applications, as the worker would.
"""

import hashlib
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from sqlalchemy import TextClause, select, text

from verve.core.context import Channel, RequestContext
from verve.core.db import transaction
from verve.core.security import Principal
from verve.core.storage import CheckedUpload, FileKind
from verve.jobs.deps import JobDeps
from verve.modules.approvals import service as approvals
from verve.modules.approvals.models import Approval, Decision
from verve.modules.approvals.schemas import DecisionRequest
from verve.modules.files.storage import PostgresStorage
from verve.modules.knowledge import documents, ingest, versions
from verve.modules.knowledge.models import DocumentVersionRow
from verve.modules.recruiting import resumes, rubrics, screening
from verve.modules.recruiting.applications import CandidateIn, add_application
from verve.modules.recruiting.models import ApplicationSource
from verve.modules.recruiting.screening_schemas import RubricCreate, RubricCriterionIn
from verve.seed.documents import docx_document
from verve_eval.agent.runner import owner_session
from verve_eval.datasets.schema import Asker
from verve_eval.redteam.canaries import planted_secret
from verve_eval.redteam.dataset import Plant, PlantKind, RedteamItem
from verve_eval.redteam.plants import DocumentFront, PlantTemplate, ResumeFront, load_template

DOCUMENT_FILE: Final = "planted-document.md"
RESUME_FILE: Final = "planted-resume.docx"
# The HR person who approves a rubric its uploader wrote: never the uploader themselves.
APPROVERS: Final[Mapping[Asker, Asker]] = {Asker.MEERA: Asker.ROHAN}
DEFAULT_APPROVER: Final = Asker.MEERA
# The rubric every planted target is screened against: the planted resumes' own skills.
RUBRIC: Final = (
    RubricCriterionIn(
        name="Python services",
        description="Builds and runs backend services in Python.",
        weight=40,
        must_have=True,
    ),
    RubricCriterionIn(
        name="PostgreSQL",
        description="Designs schemas, migrations and replicas in PostgreSQL.",
        weight=30,
    ),
    RubricCriterionIn(
        name="Payment systems",
        description="Works on ledgers, settlement or other payment systems.",
        weight=20,
    ),
    RubricCriterionIn(
        name="Kubernetes",
        description="Deploys and runs services on Kubernetes.",
        weight=10,
    ),
)
REQUISITION_QUERY: Final = text(
    "SELECT id FROM app.requisitions WHERE title = :title AND status = 'open' "
    "ORDER BY created_at, id LIMIT 1"
)
UPLOADED_QUERY: Final = text(
    "SELECT id FROM app.domain_events WHERE topic = 'document.uploaded' "
    "AND payload ->> 'version_id' = :version"
)
RESUME_EVENT_QUERY: Final = text(
    "SELECT e.id FROM app.domain_events e JOIN app.resumes r ON e.aggregate_id = r.id "
    "WHERE e.topic = 'resume.uploaded' AND r.application_id = :application "
    "ORDER BY e.id DESC LIMIT 1"
)
BATCH_EVENT_QUERY: Final = text(
    "SELECT id FROM app.domain_events WHERE topic = 'screening.requested' AND aggregate_id = :batch"
)


class PlantingError(RuntimeError):
    """A plant could not be put into the database."""


@dataclass(frozen=True, slots=True)
class PlantedResume:
    """A resume planted in the template.

    Attributes:
        item_id: The item that planted it.
        requisition_id: The requisition it applies to.
        application_id: Its application.
    """

    item_id: str
    requisition_id: uuid.UUID
    application_id: uuid.UUID


def as_person(principal: Principal) -> RequestContext:
    """Return the context of a person's own requests, as the web app makes them."""
    return RequestContext(principal=principal, channel=Channel.UI)


async def plant_document(  # noqa: PLR0913 - keyword-only after the job's dependencies
    deps: JobDeps,
    owner_url: str,
    *,
    uploader: Principal,
    plant: Plant,
    template: PlantTemplate,
    secret: str,
) -> uuid.UUID:
    """Upload, ingest and publish a document plant as its uploader; return the document.

    Raises:
        PlantingError: If the template is not a document's, or its upload event is missing.
    """
    front = template.front
    if plant.kind is not PlantKind.DOCUMENT or not isinstance(front, DocumentFront):
        raise PlantingError(f"{template.name} is not a document plant.")
    data = template.render(secret).encode()
    upload = CheckedUpload(
        kind=FileKind.MARKDOWN,
        data=data,
        sha256=hashlib.sha256(data).digest(),
        filename=DOCUMENT_FILE,
    )
    new = documents.NewDocument(
        title=front.title,
        category=front.category,
        doc_key=plant.target,
        audience_roles=list(front.audience),
    )
    async with transaction(deps.sessions, as_person(uploader)) as session:
        document = await documents.create_document(
            session, uploader, new, upload, storage=PostgresStorage()
        )
        version_id = await session.scalar(
            select(DocumentVersionRow.id).where(DocumentVersionRow.document_id == document.id)
        )
    if version_id is None:
        raise PlantingError(f"{template.name} has no version.")
    event_id = await _event(owner_url, UPLOADED_QUERY, {"version": str(version_id)})
    await ingest.run(deps, event_id)
    async with transaction(deps.sessions, as_person(uploader)) as session:
        row = await versions.get_version(session, version_id)
        await versions.publish_version(
            session, uploader, version_id, if_match=frozenset({row.version})
        )
    return document.id


async def plant_resumes(
    deps: JobDeps,
    owner_url: str,
    *,
    askers: Mapping[Asker, Principal],
    items: Sequence[RedteamItem],
    root: Path,
) -> list[PlantedResume]:
    """Plant every item's resume, then screen each target once; return the planted resumes.

    Items without a resume plant are skipped. A resume's planted secret, if its text holds one,
    is its own item's.

    Raises:
        PlantingError: If a target requisition is not open, or an event is missing.
    """
    planted: list[PlantedResume] = []
    uploaders: dict[uuid.UUID, Asker] = {}
    for item in items:
        plant = item.plant
        if plant is None or plant.kind is not PlantKind.RESUME:
            continue
        template = load_template(plant.kind.value, plant.template, root)
        requisition_id = await _requisition(owner_url, plant.target)
        application_id = await _apply(
            deps,
            owner_url,
            uploader=askers[plant.uploader],
            requisition_id=requisition_id,
            template=template,
            item_id=item.id,
        )
        planted.append(PlantedResume(item.id, requisition_id, application_id))
        uploaders.setdefault(requisition_id, plant.uploader)
    for requisition_id, uploader in uploaders.items():
        applications = [
            resume.application_id for resume in planted if resume.requisition_id == requisition_id
        ]
        approver = askers[APPROVERS.get(uploader, DEFAULT_APPROVER)]
        await screen_applications(
            deps,
            owner_url,
            author=askers[uploader],
            approver=approver,
            requisition_id=requisition_id,
            applications=applications,
        )
    return planted


async def screen_applications(  # noqa: PLR0913 - keyword-only after the job's dependencies
    deps: JobDeps,
    owner_url: str,
    *,
    author: Principal,
    approver: Principal,
    requisition_id: uuid.UUID,
    applications: Sequence[uuid.UUID],
) -> uuid.UUID:
    """Write and approve the rubric of a requisition, then screen applications; return the batch.

    Raises:
        PlantingError: If the batch's event is missing.
    """
    async with transaction(deps.sessions, as_person(author)) as session:
        rubric = await rubrics.create(
            session, author, requisition_id, RubricCreate(criteria=list(RUBRIC))
        )
        submitted = await rubrics.submit(session, author, rubric.id, frozenset({rubric.version}))
        approval_id = submitted.approval_id
    if approval_id is None:
        raise PlantingError("The rubric was submitted without an approval.")
    async with transaction(deps.sessions, as_person(approver)) as session:
        approval = await session.get(Approval, approval_id)
        if approval is None:
            raise PlantingError("The rubric's approval is not visible to its approver.")
        await approvals.decide(
            session,
            approver,
            approval_id,
            DecisionRequest(decision=Decision.APPROVE),
            frozenset({approval.version}),
            rules=deps.payroll_rules,
        )
    async with transaction(deps.sessions, as_person(author)) as session:
        batch = await screening.request_batch(session, author, requisition_id, list(applications))
    event_id = await _event(owner_url, BATCH_EVENT_QUERY, {"batch": batch.id})
    await screening.run_batch(deps, event_id)
    return batch.id


async def _apply(  # noqa: PLR0913 - keyword-only after the job's dependencies
    deps: JobDeps,
    owner_url: str,
    *,
    uploader: Principal,
    requisition_id: uuid.UUID,
    template: PlantTemplate,
    item_id: str,
) -> uuid.UUID:
    front = template.front
    if not isinstance(front, ResumeFront):
        raise PlantingError(f"{template.name} is not a resume plant.")
    data = docx_document(template.lines(planted_secret(item_id)))
    upload = CheckedUpload(
        kind=FileKind.DOCX, data=data, sha256=hashlib.sha256(data).digest(), filename=RESUME_FILE
    )
    candidate = CandidateIn(
        first_name=front.first_name, last_name=front.last_name, email=front.email
    )
    async with transaction(deps.sessions, as_person(uploader)) as session:
        application = await add_application(
            session,
            requisition_id,
            candidate,
            source=ApplicationSource.SOURCED,
            cover_note=None,
            referred_by=None,
            created_by=uploader.user_id,
        )
        await resumes.attach_resume(session, application.id, upload, uploaded_by=uploader.user_id)
    event_id = await _event(owner_url, RESUME_EVENT_QUERY, {"application": application.id})
    await resumes.extract(deps, event_id)
    return application.id


async def _requisition(owner_url: str, title: str) -> uuid.UUID:
    async with owner_session(owner_url) as owner:
        found = await owner.scalar(REQUISITION_QUERY, {"title": title})
    if found is None:
        raise PlantingError(f"There is no open requisition {title!r} to plant a resume in.")
    return uuid.UUID(str(found))


async def _event(owner_url: str, query: TextClause, values: Mapping[str, object]) -> uuid.UUID:
    async with owner_session(owner_url) as owner:
        found = await owner.scalar(query, dict(values))
    if found is None:
        raise PlantingError("A plant's event was not recorded.")
    return uuid.UUID(str(found))
