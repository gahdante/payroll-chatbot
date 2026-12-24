"""Logs estruturados e métricas.

Todo log leva o ``request_id`` da requisição. ``LOG_FORMAT=json`` grava um JSON por linha,
pronto para um agregador; o padrão é texto. Mensagens dos usuários e valores da folha
nunca vão para o log.
"""

import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from prometheus_client import Counter, Histogram
from typing_extensions import override

from ..utils.env import env_str

request_id: ContextVar[str] = ContextVar("request_id", default="-")

REQUEST_SECONDS = Histogram(
    "chatbot_request_seconds", "Duração das requisições HTTP", ["path", "status"]
)
ANSWERS = Counter("chatbot_answers_total", "Respostas por ferramenta", ["tool"])
GUARDRAILS = Counter("chatbot_guardrails_total", "Proteções acionadas", ["rule"])
LLM_CALLS = Counter("chatbot_llm_calls_total", "Chamadas ao LLM", ["result"])


def _fields(record: logging.LogRecord) -> dict[str, Any]:
    """Campos passados em ``logger.info("...", extra={"fields": {...}})``."""
    return getattr(record, "fields", None) or {}


class _TextFormatter(logging.Formatter):
    @override
    def format(self, record: logging.LogRecord) -> str:
        extra = "".join(f" {key}={value}" for key, value in _fields(record).items())
        # Um registro por linha, mesmo que um valor vindo de fora traga quebras.
        message = record.getMessage().replace("\n", "\\n").replace("\r", "\\r")
        text = f"{record.levelname:<7} [{request_id.get()}] {record.name}: {message}{extra}"
        return f"{text}\n{self.formatException(record.exc_info)}" if record.exc_info else text


class _JsonFormatter(logging.Formatter):
    @override
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id.get(),
            "message": record.getMessage(),
            **_fields(record),
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    as_json = env_str("LOG_FORMAT", "text").lower() == "json"
    handler.setFormatter(_JsonFormatter() if as_json else _TextFormatter())
    logging.basicConfig(level=env_str("LOG_LEVEL", "INFO").upper(), handlers=[handler])
    # Uma linha por chamada externa; em DEBUG, o SDK 2.x da OpenAI registra até as mensagens.
    for client in ("httpx", "httpx2", "httpcore", "httpcore2", "openai"):
        logging.getLogger(client).setLevel(logging.WARNING)
