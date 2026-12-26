import logging

from app.database.database import SessionLocal
from app.database.models import Memory

logger = logging.getLogger(__name__)


def restore_missing_vectors(session_factory=SessionLocal, batch_size=100):
    """Rebuild vectors for memories the database has but Qdrant does not.

    The in-memory Qdrant collection starts empty after every restart. The
    database is the source of truth, so memories survive without a separate
    Qdrant service.
    """
    from app.embeddings import embed_text
    from app.vector_store import qdrant

    restored = 0
    db = session_factory()
    try:
        ids = [row.id for row in db.query(Memory.id).order_by(Memory.id)]
        for start in range(0, len(ids), batch_size):
            batch = ids[start:start + batch_size]
            missing = set(batch) - qdrant.existing_vector_ids(batch)
            for memory_id in sorted(missing):
                db.expire_all()
                memory = db.get(Memory, memory_id)
                if memory is None:  # deleted while we were working
                    continue
                qdrant.store_memory_vector(
                    memory.id, embed_text(memory.memory_text), user_id=memory.user_id
                )
                restored += 1
    except Exception:
        logger.exception("Could not finish restoring memory vectors.")
    finally:
        db.close()

    if restored:
        logger.warning("Restored search vectors for %s memories.", restored)
    return restored
