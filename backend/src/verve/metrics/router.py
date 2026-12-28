"""The API's `/metrics` route, outside `/api/v1` and left out of the OpenAPI schema.

The app includes it only while metrics are on; it answers 404 if they are not kept. With
`METRICS_TOKEN` set a scrape must send `Authorization: Bearer <token>` (compared in constant time),
else it gets 401. Each scrape reads the pools and the gateway from the app's state and refreshes
the cached approvals count before it renders.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from verve.core.config import Settings, get_settings
from verve.core.errors import NotFound, Unauthorized
from verve.metrics import metrics
from verve.metrics.instruments import LiveMetrics
from verve.metrics.render import CONTENT_TYPE, scrape_allowed

router = APIRouter(include_in_schema=False)


@router.get("/metrics", name="get_metrics", include_in_schema=False)
async def get_metrics(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> Response:
    """Render every metric in Prometheus's text format.

    Args:
        request: The scrape, for its `Authorization` header and the app's state.
        settings: The API's settings, for `METRICS_TOKEN`.

    Returns:
        The text exposition (`text/plain; version=0.0.4`).

    Raises:
        NotFound: Metrics are not kept in this process.
        Unauthorized: A token is set and the scrape did not present it.
    """
    measured = metrics()
    if not isinstance(measured, LiveMetrics):
        raise NotFound("No metrics are served.")
    token = settings.metrics_token
    expected = token.get_secret_value() if token is not None else None
    if not scrape_allowed(request.headers.get("authorization"), expected):
        raise Unauthorized(
            "A scrape needs the metrics token.", headers={"WWW-Authenticate": "Bearer"}
        )
    await measured.collectors.refresh_api(request.app.state)
    return Response(measured.render(), media_type=CONTENT_TYPE)
