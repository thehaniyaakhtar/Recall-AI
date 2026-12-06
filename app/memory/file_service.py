
from io import BytesIO

from pypdf import PdfReader

from app.database.database import SessionLocal
from app.memory.memory_service import create_memory, delete_memory


def extract_file_text(filename, file_bytes):
    filename_lower = filename.lower()

    if filename_lower.endswith(".txt"):
        return file_bytes.decode("utf-8", errors="replace")

    if filename_lower.endswith(".pdf"):
        reader = PdfReader(BytesIO(file_bytes))

        return "\n".join(
            page.extract_text() or ""
            for page in reader.pages
        )

    raise ValueError("Only TXT and PDF files are supported.")


def split_into_chunks(text, chunk_size=800, overlap=100):
    text = text.strip()

    if not text:
        return []

    chunks = []
    start = 0

    while start < len(text):
        end = start + chunk_size
        chunk = text[start:end].strip()

        if chunk:
            chunks.append(chunk)

        if end >= len(text):
            break

        start = end - overlap

    return chunks


def save_file_memories(user_id, filename, file_text):
    chunks = split_into_chunks(file_text)

    if not chunks:
        return []

    db = SessionLocal()
    saved = []
    created_ids = []

    try:
        for index, chunk in enumerate(chunks, start=1):
            memory_text = (
                f"Source file: {filename}. "
                f"Chunk {index}. Content: {chunk}"
            )

            memory = create_memory(
                db=db,
                user_id=user_id,
                memory_text=memory_text,
                memory_type="file_memory",
                importance_score=5
            )

            created_ids.append(memory.id)

            saved.append({
                "id": memory.id,
                "memory_text": memory.memory_text,
                "memory_type": memory.memory_type,
                "origin": "file",
            })

        return saved
    except Exception:
        cleanup_errors = []
        for memory_id in reversed(created_ids):
            try:
                delete_memory(db, memory_id, user_id)
            except Exception as cleanup_error:
                cleanup_errors.append(cleanup_error)
        if cleanup_errors:
            raise RuntimeError(
                "File ingestion failed and one or more chunks could not "
                "be removed."
            ) from cleanup_errors[0]
        raise

    finally:
        db.close()
