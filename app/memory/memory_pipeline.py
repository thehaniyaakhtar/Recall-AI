from app.database.models import Memory


def process_message(db, user_id, user_message):
    from app.agent.graph import graph

    result = graph.invoke({
        "user_id": user_id,
        "user_message": user_message,
    })
    return [
        db.query(Memory).filter(Memory.id == item["id"]).first()
        for item in result.get("saved_memories", [])
    ]