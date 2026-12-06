# Import Memory SQLA model to represent memory in the table
from app.database.models import Memory


def memory_to_dict(memory):
    memory_type = memory.memory_type
    if memory_type == "file_memory" or memory.memory_text.startswith("Source file: "):
        origin = "file"
    elif memory_type.startswith("conversation:"):
        origin = "conversation"
    elif memory_type.startswith("manual:"):
        origin = "manual"
    else:
        origin = "existing"

    display_type = memory_type.split(":", 1)[1] if ":" in memory_type else memory_type
    return {
        "id": memory.id,
        "memory_text": memory.memory_text,
        "memory_type": display_type,
        "importance_score": memory.importance_score,
        "origin": origin,
    }


# creating a new memory
def create_memory(
    db,
    user_id,
    memory_text,
    memory_type,
    importance_score
):
    from app.embeddings import embed_text
    from app.vector_store.qdrant import (
        delete_memory_vector,
        store_memory_vector,
    )

    # Creating the object
    memory = Memory(
        user_id=user_id,
        memory_text=memory_text,
        memory_type=memory_type,
        importance_score=importance_score,
    )

    try:
        embedding = embed_text(memory_text)
        db.add(memory)
        db.flush()
        store_memory_vector(memory.id, embedding, user_id=user_id)
        db.commit()
    except Exception:
        db.rollback()
        if memory.id is not None:
            try:
                delete_memory_vector(memory.id)
            except Exception as cleanup_error:
                raise RuntimeError(
                    "Memory creation failed and its Qdrant vector cleanup "
                    "also failed."
                ) from cleanup_error
        raise

    return memory

def get_all_memories(db, user_id): # Read all memories belonging to specific user
    return db.query(Memory).filter(
        Memory.user_id == user_id
    ).all()
    
# get one specific memory belonging to a specific user
def get_memory(db, memory_id, user_id):
    return db.query(Memory).filter(
        Memory.id == memory_id,
        Memory.user_id == user_id
    ).first()

# updating memory
def update_memory(
    db,
    memory_id,
    user_id,
     # No default values
    memory_text = None,
    memory_type = None,
    importance_score = None
):
    from app.embeddings import embed_text
    from app.vector_store.qdrant import store_memory_vector

    # Finding the memory
    memory = get_memory(db, memory_id, user_id)

    # memory, doesnt exist
    if memory is None:
        return None

    old_values = (
        memory.memory_text,
        memory.memory_type,
        memory.importance_score,
    )
    updated_text = (
        memory_text if memory_text is not None else memory.memory_text
    )
    vector_updated = updated_text != memory.memory_text

    if vector_updated:
        embedding = embed_text(updated_text)
        try:
            store_memory_vector(memory.id, embedding, user_id=user_id)
        except Exception:
            try:
                store_memory_vector(
                    memory.id,
                    embed_text(old_values[0]),
                    user_id=user_id,
                )
            except Exception as cleanup_error:
                raise RuntimeError(
                    "Memory update failed and its previous Qdrant vector "
                    "could not be restored."
                ) from cleanup_error
            raise

    try:
        if memory_text is not None:
            memory.memory_text = updated_text
        if memory_type is not None:
            memory.memory_type = memory_type
        if importance_score is not None:
            memory.importance_score = importance_score
        db.commit()
    except Exception:
        db.rollback()
        if vector_updated:
            try:
                store_memory_vector(
                    memory.id,
                    embed_text(old_values[0]),
                    user_id=user_id,
                )
            except Exception as cleanup_error:
                raise RuntimeError(
                    "Memory update failed and its previous Qdrant vector "
                    "could not be restored."
                ) from cleanup_error
        raise

    return memory

def delete_memory(db, memory_id, user_id):
    from app.embeddings import embed_text
    from app.vector_store.qdrant import (
        delete_memory_vector,
        store_memory_vector,
    )

    memory = get_memory(db, memory_id, user_id)

    if memory is None:
        return False

    old_embedding = embed_text(memory.memory_text)
    try:
        delete_memory_vector(memory.id)
    except Exception:
        try:
            store_memory_vector(
                memory.id,
                old_embedding,
                user_id=user_id,
            )
        except Exception as cleanup_error:
            raise RuntimeError(
                "Memory deletion failed and its Qdrant vector could not "
                "be restored."
            ) from cleanup_error
        raise

    try:
        db.delete(memory)
        db.commit()
    except Exception:
        db.rollback()
        try:
            store_memory_vector(
                memory.id,
                old_embedding,
                user_id=user_id,
            )
        except Exception as cleanup_error:
            raise RuntimeError(
                "Memory deletion failed and its Qdrant vector could not "
                "be restored."
            ) from cleanup_error
        raise

    return True
