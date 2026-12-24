"""API FastAPI do chatbot de folha de pagamento."""

import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Path, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.exceptions import HTTPException as StarletteHTTPException

from .core.agent import PayrollAgent
from .core.observability import REQUEST_SECONDS, configure_logging, request_id
from .core.rate_limit import RateLimiter
from .utils.env import env_int, env_str
from .utils.models import (
    MAX_MESSAGE_LENGTH,
    MAX_SESSION_ID_LENGTH,
    ChatRequest,
    ChatResponse,
    HealthCheck,
)

# Antes de ler qualquer variável: LOG_LEVEL e ALLOWED_ORIGINS logo abaixo, e as
# chaves da OpenAI e da Tavily quando o agente é criado.
load_dotenv()

configure_logging()
logger = logging.getLogger(__name__)

APP_VERSION = "1.1.0"
# Uma mensagem de 1000 caracteres cabe com folga, mesmo toda escapada em JSON.
MAX_BODY_BYTES = 16_384


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Inicializando o chatbot de folha de pagamento...")
    agent = PayrollAgent()
    app.state.agent = agent
    app.state.limiter = RateLimiter(env_int("RATE_LIMIT_PER_MINUTE", 60))
    logger.info("Agente pronto.")
    yield
    app.state.agent = None
    await agent.aclose()
    logger.info("Aplicação finalizada.")


app = FastAPI(
    title="Chatbot de Folha de Pagamento",
    description="Consultas de folha de pagamento com RAG, busca web e memória de conversa.",
    version=APP_VERSION,
    lifespan=lifespan,
)


@app.middleware("http")
async def observe(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Identifica, limita, mede e registra cada requisição."""
    given = request.headers.get("x-request-id", "")
    current_id = given if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", given) else uuid.uuid4().hex[:12]
    token = request_id.set(current_id)
    start = time.perf_counter()
    try:
        response = _refuse_body(request) or await call_next(request)
    except Exception:
        logger.exception("Erro não tratado")
        response = _error_response(500, "Erro interno do servidor")
    seconds = time.perf_counter() - start

    # O modelo da rota ("/chat/{session_id}"), para não criar uma métrica por sessão.
    path: str = getattr(request.scope.get("route"), "path", "desconhecida")
    REQUEST_SECONDS.labels(path, response.status_code).observe(seconds)
    fields = {
        "method": request.method,
        "path": path,
        "status": response.status_code,
        "ms": round(seconds * 1000, 1),
    }
    logger.info("Requisição atendida", extra={"fields": fields})
    request_id.reset(token)
    response.headers["X-Request-ID"] = current_id
    return response


def _refuse_body(request: Request) -> Response | None:
    """Recusa um corpo grande demais antes de lê-lo."""
    if "transfer-encoding" in request.headers:  # corpo em partes, sem dizer o tamanho
        return _error_response(411, "Informe o tamanho da requisição (Content-Length).")
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > MAX_BODY_BYTES:
        return _error_response(413, "Requisição grande demais.")
    return None


app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in env_str(
            "ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:5173"
        ).split(",")
        if origin.strip()
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "Retry-After"],
)


def get_agent(request: Request) -> PayrollAgent:
    agent: PayrollAgent | None = getattr(request.app.state, "agent", None)
    if agent is None:
        raise HTTPException(status_code=503, detail="Agente não inicializado")
    return agent


def limit_chat(request: Request) -> None:
    """Barra quem manda mensagens demais: protege a API e a conta do LLM."""
    client = request.client.host if request.client else "desconhecido"
    wait = request.app.state.limiter.wait_time(client)
    if wait:
        raise HTTPException(
            status_code=429,
            detail=f"Muitas mensagens em pouco tempo. Tente de novo em {wait} s.",
            headers={"Retry-After": str(wait)},
        )


@app.get("/")
async def root():
    return {
        "message": "Chatbot de Folha de Pagamento API",
        "version": APP_VERSION,
        "status": "running",
    }


@app.get("/health", response_model=HealthCheck)
async def health_check(agent: PayrollAgent = Depends(get_agent)):
    agent.rag.ensure_loaded()
    dependencies = {
        "rag": "ok" if not agent.rag.df.empty else "sem dados",
        "llm": agent.llm.status,
        "web_search": "bcb + base local" if agent.web_search.use_fallback else "bcb + tavily",
        "memory": f"{agent.get_session_stats()['total_sessions']} sessao(oes)",
    }
    healthy = dependencies["rag"] == "ok" and dependencies["llm"] == "ok"
    return HealthCheck(
        status="healthy" if healthy else "degraded",
        version=APP_VERSION,
        dependencies=dependencies,
    )


async def _run_chat(agent: PayrollAgent, message: str, session_id: str | None) -> ChatResponse:
    try:
        result = await agent.process_query(message, session_id)
    except Exception:
        logger.exception("Erro no /chat")
        raise HTTPException(
            status_code=500, detail="Erro interno ao processar a mensagem"
        ) from None
    return ChatResponse(
        response=result["response"],
        evidence=result.get("evidence"),
        tool_used=result["tool_used"],
        session_id=result.get("session_id"),
    )


@app.post("/chat", response_model=ChatResponse, dependencies=[Depends(limit_chat)])
async def chat(request: ChatRequest, agent: PayrollAgent = Depends(get_agent)):
    return await _run_chat(agent, request.message, request.session_id)


@app.post("/chat/{session_id}", response_model=ChatResponse, dependencies=[Depends(limit_chat)])
async def chat_with_session(
    session_id: Annotated[str, Path(max_length=MAX_SESSION_ID_LENGTH)],
    request: ChatRequest,
    agent: PayrollAgent = Depends(get_agent),
):
    return await _run_chat(agent, request.message, session_id)


@app.get("/sessions/{session_id}/context")
async def session_context(session_id: str, agent: PayrollAgent = Depends(get_agent)):
    return agent.get_context_summary(session_id)


@app.get("/sessions/stats")
async def sessions_stats(agent: PayrollAgent = Depends(get_agent)):
    return agent.get_session_stats()


@app.delete("/sessions/{session_id}")
async def delete_session(session_id: str, agent: PayrollAgent = Depends(get_agent)):
    if not agent.delete_session(session_id):
        raise HTTPException(status_code=404, detail="Sessão não encontrada")
    return {"message": f"Sessão {session_id} removida"}


@app.get("/metrics", include_in_schema=False)
async def metrics():
    """Métricas no formato do Prometheus."""
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/examples")
async def examples():
    return {
        "rag": [
            "Quanto recebi (líquido) em maio/2025? (Ana Souza)",
            "Qual o total líquido de Ana Souza no 1º trimestre de 2025?",
            "Qual foi o desconto de INSS do Bruno em jun/2025?",
            "Quando foi pago o salário de abril/2025 do Bruno e qual o líquido?",
            "Qual foi o maior bônus do Bruno e em que mês?",
        ],
        "web": [
            "Traga a taxa Selic atual e cite a fonte",
            "Qual o valor do salário mínimo hoje?",
            "Como calcular férias proporcionais?",
            "Como funciona o 13º salário?",
        ],
        "geral": ["Olá, tudo bem?", "Obrigado pela ajuda"],
    }


# Erros --------------------------------------------------------------------------
# Todos os erros saem no mesmo formato: {"error", "status_code", "timestamp"},
# mais "details" nos erros de validação.


def _error_response(
    status_code: int,
    message: str,
    details: list[dict[str, str]] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    content: dict[str, Any] = {
        "error": message,
        "status_code": status_code,
        "timestamp": datetime.now(UTC).isoformat(),
    }
    if details is not None:
        content["details"] = details
    return JSONResponse(status_code=status_code, content=content, headers=headers)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(_request: Request, exc: StarletteHTTPException):
    # Também cobre os 404/405 de rota inexistente, que o Starlette gera sozinho.
    return _error_response(exc.status_code, str(exc.detail), headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_request: Request, exc: RequestValidationError):
    errors = [dict(error) for error in exc.errors()]
    fields = {str(part) for error in errors for part in error.get("loc", ())}
    if "message" in fields:
        message = f"A mensagem precisa ter entre 1 e {MAX_MESSAGE_LENGTH} caracteres."
    elif "session_id" in fields:
        message = f"O session_id pode ter no máximo {MAX_SESSION_ID_LENGTH} caracteres."
    else:
        message = "Dados inválidos na requisição."
    details = [
        {
            "campo": ".".join(str(part) for part in error.get("loc", ())),
            "mensagem": str(error.get("msg", "")),
        }
        for error in errors
    ]
    return _error_response(422, message, details=details)
