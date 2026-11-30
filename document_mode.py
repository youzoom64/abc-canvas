from __future__ import annotations

from typing import Any


AGENT_MODE = "agent"
LEGACY_POWAN_MODE = "powan"


def normalize_document_mode(_value: Any = None) -> str:
    """ABC Canvas now has one normal execution mode: agent."""
    return AGENT_MODE


def normalize_document_payload(document: dict[str, Any]) -> bool:
    """Normalize old or missing mode values in place."""
    if str(document.get("mode") or "").strip().lower() == AGENT_MODE:
        return False
    document["mode"] = AGENT_MODE
    return True


def document_uses_agent_mode(_document: dict[str, Any] | None = None) -> bool:
    """All documents use agent semantics, including legacy powan payloads."""
    return True
