from app.database.models import Memory
from app.embeddings import embed_text


def find_similar_memory(
    db,
    user_id,
    memory_text,
    threshold = 0.85
):
    from app.vector_store.qdrant import search_memory_vectors

    embedding = embed_text(memory_text)

    results = search_memory_vectors(
        query_embedding = embedding,
        limit = 5
    )

    for result in results:
        if result.score < threshold:
            continue

        memory_id = result.payload["memory_id"]

        memory = db.query(Memory).filter(
            Memory.id == memory_id,
            Memory.user_id == user_id
        ).first()

        if memory:
            return memory

    return None
