import logging
from pathlib import Path
from threading import Thread
from typing import Annotated, Literal

from fastapi import (
    Depends,
    FastAPI,
    File,
    HTTPException,
    Path as PathParam,
    Query,
    UploadFile,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.agent.chat_graph import chat_graph
from app.agent.graph import graph as memory_graph
from app.agent.retrieval import retrieve_relevant_memories
from app.database.database import SessionLocal, init_database
from app.database.models import Memory
from app.memory.file_processing import extract_file_text, save_file_memories
from app.memory.memory_service import (
    create_memory,
    delete_memory,
    get_all_memories,
    get_memory,
    memory_to_dict,
    update_memory,
)
from app.memory.reindex import restore_missing_vectors
from app.memory.schemas import MemoryCreate, MemoryUpdate
from app.security import require_api_key

app = FastAPI(title="Long Term Memory AI Assistant")
app.middleware("http")(require_api_key)
logger = logging.getLogger(__name__)
MAX_UPLOAD_BYTES = 10 * 1024 * 1024


@app.on_event("startup")
def startup_event():
    init_database()
    # In the background, because the embedding model takes a while to load.
    Thread(target=restore_missing_vectors, daemon=True).start()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@app.get("/")
def home():
    return {"message": "Long-Term Memory AI Assistant is running"}
    
# CREATING MEMORY
# POST to create new data
# /memories is the URL endpoint
@app.post("/memories")

def create_new_memory(
    # FastAPI receives JSON fromm the request, validates it using MemoryCreate schema
    memory: MemoryCreate,
    
    # "give this function a database session"
    db: Session = Depends(get_db)
):
    
    # Call service function to insert memory into the database
    new_memory = create_memory(
     db = db,
     user_id = memory.user_id,
     memory_text = memory.memory_text,
     memory_type = f"manual:{memory.memory_type}",
     importance_score = memory.importance_score   
    )
    
    return memory_to_dict(new_memory)


# GET ALL MEMORIES FOR A USER


@app.get("/memories/{user_id}")
def get_memories(
    user_id: Annotated[int, PathParam(gt=0)],
    db: Session = Depends(get_db)
):
    # memories ask the server to find all memories
    memories = get_all_memories(
        db = db,
        user_id = user_id
    )
    
    # converting database objects into JSON dictionaries
    return [memory_to_dict(memory) for memory in memories]
  
# for user_id, 
# find one memory using memory and user id  
@app.get("/memory/{memory_id}")
def get_single_memory(
    memory_id: Annotated[int, PathParam(gt=0)],
    user_id: Annotated[int, Query(gt=0)],
    db: Session = Depends(get_db)
):
    memory = get_memory(
        db=db,
        memory_id=memory_id,
        user_id=user_id
    )

    # if nothing was found, return error
    if memory is None:
        raise HTTPException(status_code=404, detail="Memory not found.")

    return memory_to_dict(memory)


# Updating memory
@app.put("/memory/{memory_id}")
def update_single_memory(
    memory_id: Annotated[int, PathParam(gt=0)],
    user_id: Annotated[int, Query(gt=0)],
    memory: MemoryUpdate,
    db: Session = Depends(get_db)
):
    memory_type = memory.memory_type
    if (
        memory_type is not None
        and memory_type != "file_memory"
        and not memory_type.startswith(("manual:", "conversation:"))
    ):
        memory_type = f"manual:{memory_type}"

    # Send updated informationn to the service layer
    updated_memory = update_memory(
        db=db,
        memory_id=memory_id,
        user_id=user_id,
        memory_text=memory.memory_text,
        memory_type=memory_type,
        importance_score=memory.importance_score
    )

    if updated_memory is None:
        raise HTTPException(status_code=404, detail="Memory not found.")

    return memory_to_dict(updated_memory)


@app.delete("/memory/{memory_id}")
def delete_single_memory(
    memory_id: Annotated[int, PathParam(gt=0)],
    user_id: Annotated[int, Query(gt=0)],
    db: Session = Depends(get_db)
):
    deleted = delete_memory(
        db=db,
        memory_id=memory_id,
        user_id=user_id
    )

    if not deleted:
        raise HTTPException(status_code=404, detail="Memory not found.")

    return {
        "message": "Memory deleted successfully"
    }


@app.get("/status")
def status(user_id: Annotated[int, Query(gt=0)] = 1, db: Session = Depends(get_db)):
    """Lets a client check the URL, key and database in one call."""
    count = db.query(Memory).filter(Memory.user_id == user_id).count()
    return {"status": "ok", "memories": count}


class RecallRequest(BaseModel):
    user_id: int = Field(gt=0)
    text: str = Field(default="", max_length=4000)
    limit: int = Field(default=5, ge=1, le=10)


@app.post("/recall")
def recall(request: RecallRequest, db: Session = Depends(get_db)):
    """Find memories for a draft message. No LLM call, so it is quick."""
    text = request.text.strip()
    if text:
        memories = retrieve_relevant_memories(request.user_id, text)
        return {"memories": memories[:request.limit]}

    # Nothing typed yet: offer the most important things we know.
    important = (
        db.query(Memory)
        .filter(Memory.user_id == request.user_id, Memory.memory_type != "file_memory")
        .order_by(Memory.importance_score.desc(), Memory.id.desc())
        .limit(request.limit)
    )
    return {"memories": [memory_to_dict(memory) for memory in important]}


class RememberRequest(BaseModel):
    user_id: int = Field(gt=0)
    message: str = Field(min_length=1, max_length=4000)


@app.post("/remember")
def remember(request: RememberRequest):
    """Save lasting facts from a message sent to any chatbot, without replying."""
    try:
        result = memory_graph.invoke({
            "user_id": request.user_id,
            "user_message": request.message,
        })
    except Exception as error:
        logger.exception("Remembering failed for user %s.", request.user_id)
        raise HTTPException(
            status_code=502,
            detail="Recall couldn't process that message. Check the server logs.",
        ) from error

    return {
        "saved": result.get("saved_memories", []),
        "updated": result.get("updated_memories", []),
        "conflicts": result.get("memory_conflicts", []),
    }


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=8000)


class ChatRequest(BaseModel):
    user_id: int = Field(gt=0)
    history: list[ChatTurn] = Field(default_factory=list, max_length=12)
    question: str = Field(min_length=1, max_length=4000)

    @field_validator("question")
    @classmethod
    def strip_question(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Question must not be blank.")
        return value


@app.post("/chat")
def chat(request: ChatRequest):
    memory_result = {}
    memory_error = None
    try:
        memory_result = memory_graph.invoke({
            "user_id": request.user_id,
            "user_message": request.question,
        })
    except Exception:
        logger.exception("Automatic memory processing failed for user %s.", request.user_id)
        memory_error = (
            "I couldn't process this message for long-term memory. "
            "Your chat answer may still use memories saved earlier."
        )

    result = chat_graph.invoke({
        "user_id": request.user_id,
        "question": request.question,
        "history": [turn.model_dump() for turn in request.history],
        "memories": [],
        "compressed_context": "",
        "answer": ""
    })

    memories_saved = memory_result.get("saved_memories", [])
    memories_updated = memory_result.get("updated_memories", [])
    if memory_error:
        memory_status = "failed"
    elif memories_saved or memories_updated:
        memory_status = "saved"
    else:
        memory_status = "unchanged"

    return {
        "question": request.question,
        "memories_used": result["memories"],
        "answer": result["answer"],
        "memories_saved": memories_saved,
        "memories_updated": memories_updated,
        "memory_conflicts": memory_result.get("memory_conflicts", []),
        "memory_status": memory_status,
        "memory_error": memory_error,
    }


@app.post("/files/{user_id}")
async def upload_file(
    user_id: Annotated[int, PathParam(gt=0)],
    file: UploadFile = File(...)
):
    filename = file.filename or ""

    if not filename.lower().endswith((".txt", ".pdf")):
        raise HTTPException(
            status_code=400,
            detail="Only TXT and PDF files are supported."
        )

    try:
        file_bytes = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(file_bytes) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail="Files must be 10 MB or smaller.",
            )

        text = extract_file_text(filename, file_bytes)

        saved = save_file_memories(
            user_id=user_id,
            filename=filename,
            file_text=text
        )

        return {
            "filename": filename,
            "chunks_saved": len(saved),
            "memories": saved
        }

    except HTTPException:
        raise

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error)
        )

    except Exception as error:
        logger.exception("File processing failed for user %s.", user_id)
        raise HTTPException(
            status_code=500,
            detail="File processing failed. Check the server logs."
        ) from error

    finally:
        await file.close()

app.mount(
    "/ui",
    StaticFiles(
        directory=Path(__file__).parent / "static",
        html=True
    ),
    name="ui"
)