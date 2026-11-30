from threading import Lock


_embedding_model = None
_model_lock = Lock()


def embed_text(text: str) -> list[float]:
    global _embedding_model

    if _embedding_model is None:
        with _model_lock:
            if _embedding_model is None:
                from sentence_transformers import SentenceTransformer

                _embedding_model = SentenceTransformer("all-MiniLM-L6-v2")

    return _embedding_model.encode(text).tolist()
