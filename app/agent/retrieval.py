
from app.database.database import SessionLocal
from app.embeddings import embed_text
from app.memory.retrieval_service import retrieve_memories


def retrieve_relevant_memories(user_id, question):
    query_embedding = embed_text(question)

    db = SessionLocal()

    try:
        # Search for memories similar to the question.
        memories = retrieve_memories(
            db=db,
            user_id=user_id,
            query_embedding=query_embedding,
            limit=5
        )

        # Return only the useful details.
        return [
            {
                "id": memory.id,
                "memory_text": memory.memory_text,
                "memory_type": memory.memory_type,
                "importance_score": memory.importance_score
            }
            for memory in memories
        ]

    finally:
        db.close()
