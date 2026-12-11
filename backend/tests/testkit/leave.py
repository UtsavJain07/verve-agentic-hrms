"""Requests to the leave and approvals API that several tests make."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import httpx


def application(type_id: uuid.UUID, start: date, end: date, **extra: Any) -> dict[str, Any]:
    """Return the body of a leave request for whole days from `start` to `end`."""
    return {
        "leave_type_id": str(type_id),
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "reason": "Family function",
    } | extra


def balance(body: dict[str, Any], code: str) -> dict[str, Decimal]:
    """Return one leave type's balance, pending and available days from a balances response."""
    (item,) = [item for item in body["items"] if item["code"] == code]
    return {key: Decimal(item[key]) for key in ("balance", "pending", "available")}


async def balances_of(
    api: httpx.AsyncClient, headers: dict[str, str], code: str, employee: uuid.UUID | None = None
) -> dict[str, Decimal]:
    """Read one leave type's balance of the caller, or of `employee`."""
    params = {"employee": str(employee)} if employee else {}
    response = await api.get("/api/v1/leave/balances", headers=headers, params=params)
    assert response.status_code == 200, response.text
    return balance(response.json(), code)


async def apply(
    api: httpx.AsyncClient, headers: dict[str, str], body: dict[str, Any], key: str | None = None
) -> httpx.Response:
    """Ask for leave, with an idempotency key when given."""
    extra = {"Idempotency-Key": key} if key else {}
    return await api.post("/api/v1/leave/requests", json=body, headers=headers | extra)


async def decide(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    approval_id: str,
    decision: str,
    note: str | None = None,
) -> httpx.Response:
    """Read an approval, then approve or reject it with the version just read."""
    current = await api.get(f"/api/v1/approvals/{approval_id}", headers=headers)
    assert current.status_code == 200, current.text
    return await api.post(
        f"/api/v1/approvals/{approval_id}/decide",
        json={"decision": decision, "note": note},
        headers=headers | {"If-Match": current.headers["etag"]},
    )
