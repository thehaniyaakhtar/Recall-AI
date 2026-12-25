import os
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()


@lru_cache(maxsize=1)
def get_client():
    from google import genai

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set on the Recall server.")
    return genai.Client(api_key=api_key)


def generate_text(prompt: str, as_json: bool = False) -> str:
    """Call Gemini. as_json stops the model wrapping JSON in markdown fences."""
    response = get_client().models.generate_content(
        model=os.getenv("GEMINI_MODEL") or "gemini-2.5-flash",
        contents=prompt,
        config={"response_mime_type": "application/json"} if as_json else None,
    )
    if not response.text:
        raise RuntimeError("Gemini returned no text.")
    return response.text
