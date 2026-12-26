"""Keep tests away from the real database, Qdrant and Gemini in .env."""
import os

os.environ.update({
    "DATABASE_URL": "sqlite://",
    "QDRANT_URL": "",
    "RECALL_API_KEY": "",
    "GEMINI_API_KEY": "test",
})
