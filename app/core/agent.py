"""Agente que roteia entre RAG (folha), busca web e conversa geral."""

import logging
import re
from typing import Any

from openai import OpenAIError

from ..tools.payroll_rag import PayrollRAG, QueryParams
from ..tools.vocabulary import ROLES
from ..tools.web_search import WebSearch
from ..utils.env import env_int
from ..utils.text import contains_any, normalize
from .conversation_memory import ConversationMemory
from .guardrails import asks_to_change_data, has_unsourced_amount, looks_like_injection
from .llm import LLMConfig, LLMUnavailableError
from .observability import ANSWERS, GUARDRAILS, LLM_CALLS

logger = logging.getLogger(__name__)

# Termos comparados como palavra inteira e sem acento (ver utils.text).
_WEB_TERMS = (
    "lei",
    "leis",
    "legislacao",
    "clt",
    "fgts",
    "selic",
    "ferias",
    "13o",
    "decimo terceiro",
    "rescisao",
    "aviso previo",
    "previdencia",
    "aliquota",
    "aliquotas",
    "teto",
    "salario minimo",
    "como calcular",
    "como funciona",
    "o que e",
    "taxa de juros",
    "cdi",
    "ipca",
    "inflacao",
    "dolar",
    "cotacao",
)
# Pedidos explícitos de pesquisa.
_SEARCH_TERMS = (
    "noticia",
    "noticias",
    "pesquise",
    "pesquisar",
    "busque",
    "procure",
    "na internet",
    "na web",
)
_PAYROLL_TERMS = (
    "salario",
    "liquido",
    "bruto",
    "holerite",
    "contracheque",
    "folha",
    "bonus",
    "desconto",
    "descontos",
    "competencia",
    "trimestre",
    "semestre",
    "recebi",
    "recebeu",
    "recebe",
    "ganhou",
    "ganha",
    "ganho",
    "proventos",
    "pagamento",
    "inss",
    "irrf",
    "beneficio",
    "beneficios",
    "remuneracao",
    "vencimento",
    "encargo",
    "deposito",
)
# Com um mês, estas também são assunto de folha: "o valor de maio", "os funcionários em maio".
_PAYROLL_NOUNS = (*_PAYROLL_TERMS, *ROLES["n"], "funcionario", "colaborador", "colaboradores")
_CALENDAR_TERMS = ("feriado", "dias uteis", "quantos dias")
# Conceito ou conselho: "Qual a diferença entre bruto e líquido?", "Como negociar salário?"
_CONCEPT_START = re.compile(
    r"^\W*(?:como|por\s*que|o\s+que|devo|posso|explique|(?:me\s+de\s+)?dicas?|qual\s+a\s+diferenca)\b"
)
_HOW_MUCH = re.compile(r"\bquanto\b")
# "E em junho?", "Agora o INSS", "Também do Bruno?"
_FOLLOW_UP_START = re.compile(r"^\W*(?:e|agora|tambem|entao)\b")

_CONTEXT_KEY = "payroll_params"

# Resposta da conversa geral quando o LLM não está configurado.
_GENERAL_FALLBACK = (
    "Posso ajudar com consultas de folha de pagamento (valores, descontos, "
    "competências) e dúvidas de legislação trabalhista. O que você precisa?"
)
_LLM_FAILED = (
    "A conversa livre está indisponível no momento, mas as consultas de folha de pagamento e "
    'de legislação continuam funcionando. Tente, por exemplo: "líquido da Ana em maio/2025".'
)
# Respostas das proteções (ver guardrails.py), por regra.
_BLOCKED = {
    "read_only": (
        "Eu só consulto a folha de pagamento e não altero registros. Para corrigir um dado, "
        "fale com o RH. Se quiser, mostro os valores atuais."
    ),
    "prompt_injection": (
        "Não posso mudar as minhas regras nem falar sobre elas. Posso ajudar com consultas "
        "de folha de pagamento e dúvidas de legislação trabalhista."
    ),
    "unsourced_amount": (
        "Só informo valores consultados na folha. Diga o funcionário e a competência, por "
        'exemplo "líquido da Ana em junho/2025", e eu consulto.'
    ),
}


class PayrollAgent:
    """Decide qual ferramenta atende cada mensagem e monta a resposta."""

    def __init__(self) -> None:
        self.llm = LLMConfig()
        self.rag = PayrollRAG()
        self.web_search = WebSearch()
        self.memory = ConversationMemory(max_sessions=env_int("MAX_SESSIONS", 1000))

    def _continues(self, message: str, params: QueryParams, previous: dict[str, Any]) -> bool:
        """A mensagem completa a consulta anterior ("Em junho?", "E o INSS?", "Bruno?")?

        Contar palavras não serve: "Folha de junho/2025" é curta e é uma pergunta
        inteira, que não deve herdar o funcionário do turno anterior.
        """
        if self.rag.is_fragment(message):
            return params.has_signal() or params.has_subject() or params.first_person
        if params.pronoun:
            # "Quanto ele recebeu?" continua. "Quanto eles receberam em junho?", depois de uma
            # pergunta sobre a Ana, é outra pergunta.
            same_people = params.means_one() or len(previous["employees"]) > 1
            return same_people or not params.competencies
        # Fora de um fragmento, só um nome desconhecido não basta: "Então valeu, Claude!".
        return params.has_signal() and bool(_FOLLOW_UP_START.match(normalize(message)))

    def _about_payroll(self, message: str, params: QueryParams) -> bool:
        """Citar um mês não basta: "Que feriado cai em maio?" não é uma pergunta de folha."""
        if params.unknown_name or params.metrics not in ([], ["payment_date"]):
            return True
        if contains_any(message, _PAYROLL_NOUNS) or _HOW_MUCH.search(normalize(message)):
            return True
        off_topic = contains_any(message, _CALENDAR_TERMS)
        return not (off_topic or self.rag.staff.unusual_words(message))

    def _route(self, message: str, previous: dict[str, Any] | None = None) -> tuple[str, bool]:
        """Ferramenta que atende a mensagem e se ela continua a consulta ``previous``."""
        params = self.rag.parse(message)
        web = contains_any(message, _WEB_TERMS + _SEARCH_TERMS)

        if previous and not web and self._continues(message, params, previous):
            return "rag", True
        if params.employees or params.candidates:
            return "rag", False
        if params.unknown_name and self.rag.is_fragment(message):
            return "rag", False  # só um nome: "Ana Santos"
        if web:
            return "web", False
        if (params.competencies or params.period_error) and self._about_payroll(message, params):
            return "rag", False
        if _CONCEPT_START.match(normalize(message)) and not params.unknown_name:
            return "web", False
        if contains_any(message, _PAYROLL_TERMS):
            return "rag", False
        return "general", False

    async def process_query(self, message: str, session_id: str | None = None) -> dict[str, Any]:
        session_id = self.memory.open_session(session_id)
        self.memory.add_message(session_id, "user", message)
        result: dict[str, Any]
        try:
            result = await self._answer(message, session_id)
        except Exception:  # última barreira: o usuário sempre recebe uma resposta
            logger.exception("Erro ao processar consulta")
            result = {
                "response": "Desculpe, tive um problema para processar sua mensagem. "
                "Pode tentar de novo em instantes?",
                "tool_used": "error",
            }

        response, tool = result["response"], result["tool_used"]
        evidence = result.get("evidence")
        self.memory.add_message(session_id, "assistant", response, tool, evidence)
        self.memory.update_context_data(session_id, "last_tool_used", tool)
        ANSWERS.labels(tool).inc()
        return {
            "response": response,
            "evidence": evidence,
            "tool_used": tool,
            "session_id": session_id,
        }

    async def _answer(self, message: str, session_id: str) -> dict[str, Any]:
        """Escolhe a ferramenta e devolve a resposta dela."""
        previous = self.memory.get_context_data(session_id, _CONTEXT_KEY)
        # Um "Obrigado!" no meio não quebra o fio da consulta; uma busca web, sim.
        last_tool = self.memory.get_context_data(session_id, "last_tool_used")
        if last_tool not in ("rag", "general", "guardrail"):
            previous = None

        kind, follow_up = self._route(message, previous)
        if kind == "general":
            return await self._handle_general(message, session_id)
        if kind == "rag" and asks_to_change_data(message):
            return self._refuse("read_only")
        if kind == "rag":
            result = await self._handle_rag(message, previous if follow_up else None)
        else:
            result = await self._handle_web(message)

        # Nem a folha nem a web têm a resposta: é conversa, e o LLM pode ajudar.
        if (
            result.get("no_match")
            and self.llm.available
            and not contains_any(message, _SEARCH_TERMS)
        ):
            return await self._handle_general(message, session_id, otherwise=result["response"])
        if result.get("params"):
            self.memory.update_context_data(session_id, _CONTEXT_KEY, result["params"])
        return result

    @staticmethod
    def _refuse(rule: str) -> dict[str, Any]:
        logger.warning("Proteção acionada", extra={"fields": {"rule": rule}})
        GUARDRAILS.labels(rule).inc()
        return {"response": _BLOCKED[rule], "tool_used": "guardrail"}

    async def _handle_rag(
        self, message: str, context: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        rag = await self.rag.query(message, context=context)
        return {
            "response": rag["data"],
            "evidence": rag.get("evidence"),
            "tool_used": "rag",
            "params": rag.get("params"),
            "no_match": rag.get("no_match"),
        }

    async def _handle_web(self, message: str) -> dict[str, Any]:
        web = await self.web_search.search_with_citation(message)
        text = web["data"]
        if web.get("note"):
            text = f"{text}\n\n({web['note']})"
        return {
            "response": text,
            "evidence": web.get("evidence"),
            "tool_used": "web",
            "no_match": web.get("no_match"),
        }

    async def _handle_general(
        self, message: str, session_id: str, otherwise: str | None = None
    ) -> dict[str, Any]:
        """Conversa com o LLM. ``otherwise`` é a resposta se ele falhar."""
        if looks_like_injection(message):
            return self._refuse("prompt_injection")
        history = self.memory.get_history_for_llm(session_id)
        try:
            answer = await self.llm.generate_response(message, history=history)
        except LLMUnavailableError:
            return {"response": otherwise or _GENERAL_FALLBACK, "tool_used": "general"}
        except (OpenAIError, TimeoutError) as exc:
            LLM_CALLS.labels("error").inc()
            logger.warning("Falha no LLM: %s", type(exc).__name__)
            return {"response": otherwise or _LLM_FAILED, "tool_used": "general"}
        LLM_CALLS.labels("ok").inc()
        # O histórico já vem sem os valores da folha: o que sobra foi digitado pela pessoa ou
        # veio de uma busca com fonte.
        if has_unsourced_amount(answer, [message, *(turn["content"] for turn in history)]):
            return self._refuse("unsourced_amount")
        return {"response": answer, "tool_used": "general"}

    async def aclose(self) -> None:
        """Fecha as conexões abertas com serviços externos."""
        await self.llm.aclose()
        await self.web_search.aclose()

    # helpers usados pela API -------------------------------------------------
    def get_session_stats(self) -> dict[str, Any]:
        return self.memory.get_session_stats()

    def get_context_summary(self, session_id: str) -> dict[str, Any]:
        return self.memory.get_context_summary(session_id)

    def delete_session(self, session_id: str) -> bool:
        return self.memory.delete_session(session_id)
