"""Multilingual NLP & BHASHINI ULCA integration boundary (scaffold)."""

from pydantic import BaseModel


class BhashiniConfigStatus(BaseModel):
    """Indicates whether BHASHINI credentials are configured in the environment."""

    provider: str = "bhashini_ulca"
    configured: bool
    base_url: str
