from app.database.models import Memory


def retrieve_memories(
    db,
    user_id,
    query_embedding,
    limit=5,
    score_threshold=0.3,
):
    from app.vector_store.qdrant import search_memory_vectors

    results = search_memory_vectors(
        query_embedding=query_embedding,
        limit=limit,
        user_id=user_id,
    )

    memories = []

    for result in results:
        if result.score < score_threshold or not result.payload:
            continue

        memory_id = result.payload.get("memory_id")
        if memory_id is None:
            continue

        memory = db.query(Memory).filter(
            Memory.id == memory_id,
            Memory.user_id == user_id
        ).first()

        if memory:
            memories.append(memory)

    return memories