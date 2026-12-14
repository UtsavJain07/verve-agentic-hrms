"""Knowledge maintenance from the command line: reindexing the passages' vectors."""

from verve.core.clock import Clock
from verve.core.context import system_context
from verve.core.db import make_engine, make_session_factory, transaction
from verve.core.ids import IdFactory
from verve.modules.knowledge import ingest


async def reindex_knowledge(url: str, *, model: str, clock: Clock, ids: IdFactory) -> int:
    """Clear the vectors of every embedding model but `model`, in a `system` transaction.

    The periodic embedding job then makes them again with `model`.

    Args:
        url: A direct database URL.
        model: The embedding model in use, as `Gateway.embedding_model()` names it.
        clock: The clock that dates the change.
        ids: The id factory.

    Returns:
        How many passages lost their vector.
    """
    engine = make_engine(url)
    try:
        sessions = make_session_factory(engine, clock=clock, ids=ids)
        async with transaction(sessions, system_context("knowledge_reindex")) as session:
            return await ingest.request_reindex(session, model=model)
    finally:
        await engine.dispose()
