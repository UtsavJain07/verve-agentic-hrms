"""The transition table and the moves it offers, on applications held in memory."""

import uuid
from typing import Final

import pytest

from verve.core.errors import ApplicationStageConflict, Forbidden
from verve.modules.recruiting.errors import OfferLive, RequisitionState
from verve.modules.recruiting.models import (
    ApplicationRow,
    ApplicationStage,
    RequisitionRow,
    RequisitionStatus,
)
from verve.modules.recruiting.pipeline import (
    STAGE_ORDER,
    Cell,
    Mover,
    allowed_moves,
    cell,
    refusal,
)

# The table as the contract writes it, rows from and columns to, in STAGE_ORDER: = M H P(H+) C
# R, and 1-4 for its four refusals. A close from Offer is written C here: the contract's H+ close,
# which the move rules make HR's and refuse past a live offer.
CONTRACT: Final = {
    "applied": "=M112CC",
    "screening": "M=M12CC",
    "interview": "1M=H2CC",
    "offer": "11P=2CC",
    "hired": "3333=33",
    "rejected": "RRRR2=4",
    "withdrawn": "RRRR24=",
}
LETTERS: Final = {
    "=": Cell.SAME,
    "M": Cell.MANAGE,
    "H": Cell.HR,
    "P": Cell.HR_NO_LIVE_OFFER,
    "C": Cell.CLOSE,
    "R": Cell.REOPEN,
    "1": Cell.ONE_AT_A_TIME,
    "2": Cell.HIRE_ONLY,
    "3": Cell.HIRED_IS_FINAL,
    "4": Cell.REOPEN_FIRST,
}
MANAGER: Final = Mover(manages=True, hr=False, live_offer=False, accepted_offer=False)
HR: Final = Mover(manages=True, hr=True, live_offer=False, accepted_offer=False)
PANELIST: Final = Mover(manages=False, hr=False, live_offer=False, accepted_offer=False)


def application(stage: str, closed_from: str | None = None) -> ApplicationRow:
    return ApplicationRow(
        id=uuid.uuid4(),
        stage=ApplicationStage(stage),
        closed_from_stage=ApplicationStage(closed_from) if closed_from else None,
        employee_id=None,
    )


def requisition(status: str = "open", hired: int = 0, openings: int = 2) -> RequisitionRow:
    return RequisitionRow(status=RequisitionStatus(status), hired_count=hired, openings=openings)


def targets(moves: list[object]) -> list[str]:
    return [f"{move.stage}:{move.via}" for move in moves]  # type: ignore[attr-defined]


def test_the_table_is_the_contracts() -> None:
    assert {
        start.value: "".join(
            next(letter for letter, kind in LETTERS.items() if kind is cell(start, target))
            for target in STAGE_ORDER
        )
        for start in STAGE_ORDER
    } == CONTRACT


def test_the_hiring_manager_moves_between_the_early_stages_and_closes() -> None:
    assert targets(allowed_moves(application("applied"), requisition(), MANAGER)) == [
        "screening:move",
        "rejected:move",
        "withdrawn:move",
    ]
    assert targets(allowed_moves(application("interview"), requisition(), MANAGER)) == [
        "screening:move",
        "rejected:move",
        "withdrawn:move",
    ]


def test_only_hr_moves_to_offer_and_out_of_it() -> None:
    assert "offer:move" in targets(allowed_moves(application("interview"), requisition(), HR))
    assert isinstance(
        refusal(application("interview"), requisition(), ApplicationStage.OFFER, MANAGER),
        Forbidden,
    )
    assert targets(allowed_moves(application("offer"), requisition(), MANAGER)) == []
    assert targets(allowed_moves(application("offer"), requisition(), HR)) == [
        "interview:move",
        "rejected:move",
        "withdrawn:move",
    ]


def test_a_live_offer_holds_the_application_at_offer_until_it_is_hired() -> None:
    accepted = Mover(manages=True, hr=True, live_offer=True, accepted_offer=True)

    assert targets(allowed_moves(application("offer"), requisition(), accepted)) == ["hired:hire"]
    assert isinstance(
        refusal(application("offer"), requisition(), ApplicationStage.REJECTED, accepted),
        OfferLive,
    )
    full = requisition(hired=2, openings=2)
    assert targets(allowed_moves(application("offer"), full, accepted)) == []


@pytest.mark.parametrize("target", ["applied", "screening", "offer"])
def test_a_closed_application_reopens_only_where_it_was_closed(target: str) -> None:
    refused = refusal(
        application("rejected", closed_from="interview"),
        requisition(),
        ApplicationStage(target),
        HR,
    )

    assert isinstance(refused, ApplicationStageConflict)
    assert refused.detail == "Reopen it to interview, where it was closed."


def test_reopening_to_offer_is_hrs() -> None:
    closed = application("withdrawn", closed_from="offer")

    assert targets(allowed_moves(closed, requisition(), HR)) == ["offer:move"]
    assert targets(allowed_moves(closed, requisition(), MANAGER)) == []


def test_a_closed_requisition_only_closes_its_open_applications() -> None:
    closed = requisition("closed")

    assert targets(allowed_moves(application("screening"), closed, MANAGER)) == [
        "rejected:move",
        "withdrawn:move",
    ]
    assert isinstance(
        refusal(application("rejected", "screening"), closed, ApplicationStage.SCREENING, HR),
        RequisitionState,
    )


def test_someone_who_only_sees_the_application_may_not_move_it() -> None:
    assert allowed_moves(application("screening"), requisition(), PANELIST) == []
    assert isinstance(
        refusal(application("screening"), requisition(), ApplicationStage.INTERVIEW, PANELIST),
        Forbidden,
    )


def test_hired_is_final_and_reached_only_by_the_hire() -> None:
    for target in ("applied", "offer", "rejected"):
        refused = refusal(application("hired"), requisition(), ApplicationStage(target), HR)
        assert isinstance(refused, ApplicationStageConflict)
        assert refused.detail == "Hired is final."
    refused = refusal(application("applied"), requisition(), ApplicationStage.HIRED, HR)
    assert isinstance(refused, ApplicationStageConflict)
    assert refused.detail == "Hire from an accepted offer."
