
from typing import TypedDict

from langgraph.graph import StateGraph, START, END

from app.memory.memory_decision import (
    classify_memory_relationship,
    should_remember,
)
from app.memory.extraction_service import extract_memories
from app.memory.duplicate_service import find_related_memories
from app.memory.memory_service import (
    create_memory,
    delete_memory,
    get_memory,
    update_memory,
)
from app.database.database import SessionLocal


class AgentState(TypedDict):
    user_message: str
    user_id: int
    should_remember: bool
    extracted_memories: list
    new_memories: list
    duplicate_memories: list
    saved_memories: list
    updates_to_apply: list
    updated_memories: list
    memory_conflicts: list


def decide_memory(state: AgentState):
    result = should_remember(state["user_message"])
    return {"should_remember": result}


def extract_memory(state: AgentState):
    memories = extract_memories(state["user_message"])
    return {"extracted_memories": memories}


def memory_decision_router(state: AgentState):
    if state["should_remember"]:
        return "extract"
    return "end"


def check_duplicates(state: AgentState):
    db = SessionLocal()

    try:
        new_memories = []
        duplicate_memories = []
        updates_to_apply = []
        memory_conflicts = []

        for item in state.get("extracted_memories", []):
            related = find_related_memories(
                db=db,
                user_id=state["user_id"],
                memory_text=item["memory_text"],
                limit=5,
            )

            candidate = next(
                (
                    (memory, score)
                    for memory, score in related
                    if score >= 0.6
                    and memory.memory_type != "file_memory"
                ),
                None,
            )

            if candidate is None:
                new_memories.append(item)
                continue

            existing, _ = candidate
            relationship = classify_memory_relationship(
                existing_memory=existing.memory_text,
                new_memory=item["memory_text"],
            )

            if relationship == "duplicate":
                duplicate_memories.append(item["memory_text"])
            elif relationship == "update":
                updates_to_apply.append({
                    "memory_id": existing.id,
                    **item,
                })
            elif relationship == "conflict":
                memory_conflicts.append({
                    "existing_memory": existing.memory_text,
                    "new_memory": item["memory_text"],
                })
                new_memories.append(item)
            else:
                new_memories.append(item)

        return {
            "new_memories": new_memories,
            "duplicate_memories": duplicate_memories,
            "updates_to_apply": updates_to_apply,
            "memory_conflicts": memory_conflicts,
        }

    finally:
        db.close()


def store_memories(state: AgentState):
    db = SessionLocal()
    saved_memories = []
    updated_memories = []
    created_ids = []
    previous_values = []

    try:
        for item in state.get("updates_to_apply", []):
            memory = get_memory(
                db=db,
                memory_id=item["memory_id"],
                user_id=state["user_id"],
            )
            if memory is None:
                raise RuntimeError("A memory selected for update no longer exists.")

            previous_values.append({
                "memory_id": memory.id,
                "memory_text": memory.memory_text,
                "memory_type": memory.memory_type,
                "importance_score": memory.importance_score,
            })
            updated = update_memory(
                db=db,
                memory_id=memory.id,
                user_id=state["user_id"],
                memory_text=item["memory_text"],
                memory_type=f"conversation:{item['memory_type']}",
                importance_score=item["importance_score"],
            )
            updated_memories.append({
                "id": updated.id,
                "memory_text": updated.memory_text,
                "memory_type": updated.memory_type.split(":", 1)[1],
                "importance_score": updated.importance_score,
                "origin": "conversation",
            })

        for item in state.get("new_memories", []):
            memory = create_memory(
                db=db,
                user_id=state["user_id"],
                memory_text=item["memory_text"],
                memory_type=f"conversation:{item['memory_type']}",
                importance_score=item["importance_score"],
            )
            created_ids.append(memory.id)

            saved_memories.append({
                "id": memory.id,
                "memory_text": memory.memory_text,
                "memory_type": item["memory_type"],
                "importance_score": memory.importance_score,
                "origin": "conversation",
            })

        return {
            "saved_memories": saved_memories,
            "updated_memories": updated_memories,
        }
    except Exception:
        cleanup_errors = []
        for memory_id in reversed(created_ids):
            try:
                delete_memory(db, memory_id, state["user_id"])
            except Exception as cleanup_error:
                cleanup_errors.append(cleanup_error)
        for previous in reversed(previous_values):
            try:
                update_memory(
                    db=db,
                    memory_id=previous["memory_id"],
                    user_id=state["user_id"],
                    memory_text=previous["memory_text"],
                    memory_type=previous["memory_type"],
                    importance_score=previous["importance_score"],
                )
            except Exception as cleanup_error:
                cleanup_errors.append(cleanup_error)
        if cleanup_errors:
            raise RuntimeError(
                "Memory processing failed and one or more saved memories "
                "could not be rolled back."
            ) from cleanup_errors[0]
        raise

    finally:
        db.close()


builder = StateGraph(AgentState)

builder.add_node("decide", decide_memory)
builder.add_node("extract", extract_memory)
builder.add_node("check_duplicates", check_duplicates)
builder.add_node("store", store_memories)

builder.add_edge(START, "decide")

builder.add_conditional_edges(
    "decide",
    memory_decision_router,
    {
        "extract": "extract",
        "end": END
    }
)

builder.add_edge("extract", "check_duplicates")
builder.add_edge("check_duplicates", "store")
builder.add_edge("store", END)

graph = builder.compile()