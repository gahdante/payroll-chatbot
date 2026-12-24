"""Modelos Pydantic (v2) da API."""

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from .text import sanitize

# O frontend usa os mesmos limites (frontend/src/apiErrors.js).
MAX_MESSAGE_LENGTH = 1000
# Um UUID tem 36 caracteres; o limite evita IDs enormes guardados em memória.
MAX_SESSION_ID_LENGTH = 64


class ChatRequest(BaseModel):
    """Requisição do endpoint de chat."""

    message: str = Field(
        ..., min_length=1, max_length=MAX_MESSAGE_LENGTH, description="Mensagem do usuário"
    )
    session_id: str | None = Field(
        default=None,
        max_length=MAX_SESSION_ID_LENGTH,
        description="ID de sessão para manter o contexto",
    )

    @field_validator("message")
    @classmethod
    def _clean(cls, value: str) -> str:
        value = sanitize(value)
        if not value:
            raise ValueError("Mensagem não pode estar vazia")
        return value


class ChatResponse(BaseModel):
    """Resposta do endpoint de chat."""

    response: str = Field(..., description="Resposta do chatbot")
    tool_used: str = Field(
        ..., description="Ferramenta usada: rag, web, general, guardrail ou error"
    )
    evidence: dict[str, Any] | None = Field(
        default=None, description="Fontes/evidências da resposta"
    )
    session_id: str | None = Field(default=None, description="ID da sessão desta conversa")


class HealthCheck(BaseModel):
    """Status do serviço."""

    status: str = Field(..., description="healthy ou degraded")
    version: str = Field(..., description="Versão do serviço")
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    dependencies: dict[str, str] = Field(default_factory=dict)
