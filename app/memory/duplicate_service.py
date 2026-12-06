from app.database.models import Memory
from app.embeddings import embed_text


def find_similar_memory(
    db,
    user_id,
    memory_text,
    threshold = 0.85
):
    related = find_related_memories(
        db=db,
        user_id=user_id,
        memory_text=memory_text,
        limit=5,
    )

    for memory, score in related:
        if score >= threshold:
            return memory

    return None


def find_related_memories(db, user_id, memory_text, limit=5):
    from app.vector_store.qdrant import search_memory_vectors

    embedding = embed_text(memory_text)

    results = search_memory_vectors(
        query_embedding = embedding,
        limit=limit,
        user_id=user_id,
    )

    related = []
    for result in results:
        if not result.payload:
            continue

        memory_id = result.payload.get("memory_id")
        if memory_id is None:
            continue

        memory = db.query(Memory).filter(
            Memory.id == memory_id,
            Memory.user_id == user_id
        ).first()

        if memory:
            related.append((memory, result.score))

    return related
