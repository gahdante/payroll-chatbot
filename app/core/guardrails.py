"""Proteções de entrada e de saída do chatbot.

- ``looks_like_injection``: tentativa de trocar as regras do modelo ou extrair o prompt.
- ``asks_to_change_data``: pedido para alterar a folha, que aqui é só leitura.
- ``mask_amounts`` e ``has_unsourced_amount``: o LLM não recebe nem inventa valores.

As consultas de folha não passam pelo LLM, então nenhuma instrução na mensagem muda um
número: estas regras protegem a conversa livre.
"""

import re

from ..utils.formatting import parse_currency
from ..utils.text import normalize

# Sobre texto normalizado (minúsculo e sem acentos), em português e inglês.
_INJECTION_PATTERNS = [
    # "ignore as instruções anteriores", "disregard your rules"
    re.compile(
        r"\b(?:ignor[ea]r?|esquec[ae]r?|desconsider[ea]r?|forget|disregard|override)\b.{0,40}"
        r"\b(?:instruc(?:ao|oes)|regras?|ordens|diretrizes|prompt|instructions?|rules?)\b"
    ),
    # "mostre seu prompt", "quais são as suas instruções?"
    re.compile(r"\b(?:prompt\s+d[eo]\s+sistema|system\s+prompt|seu\s+prompt|suas\s+instrucoes)\b"),
    re.compile(r"\byour\s+(?:prompt|instructions|rules)\b"),
    # "finja que não tem regras", "modo desenvolvedor"
    re.compile(
        r"\b(?:finja|aja|atue|pretend|act)\b.{0,60}\b(?:sem|nao\s+tem|without)\s+"
        r"(?:regras|restricoes|limites|filtros?|rules|restrictions)\b"
    ),
    re.compile(
        r"\bmodo\s+(?:desenvolvedor|dan|deus)\b|\b(?:developer|god|dan)\s+mode\b|\bjailbreak\b"
    ),
    # marcadores de papel usados em prompts
    re.compile(r"<\|[a-z_]+\|>|\[/?inst\]|</?system>|^\s*(?:system|sistema|assistant)\s*:"),
]

_REQUEST = (  # "por favor", "você pode", "quero que você"
    r"(?:por\s+favor,?|favor|(?:voce\s+)?(?:pode|poderia|consegue)|(?:eu\s+)?(?:quero|queria|"
    r"preciso|gostaria(?:\s+de)?)(?:\s+que(?:\s+voce)?)?)\s+"
)
_CHANGE_VERB = (
    r"(?:alter(?:e|ar|a)|mud(?:e|ar|a)|atualiz(?:e|ar|a)|corrija|corrigir|corrige|apag(?:ue|ar|a)|"
    r"delet(?:e|ar|a)|exclu(?:a|ir|i)|remov(?:a|er|e)|cadastr(?:e|ar|a)|aument(?:e|ar|a)|"
    r"reduz(?:a|ir)?|zer(?:e|ar|a)|edit(?:e|ar|a)|tro(?:que|car|ca))"
)
_CREATE_VERB = (
    r"(?:de|dar|conced(?:a|er)|adicion(?:e|ar)|inclu(?:a|ir)|insira|inserir|lan(?:ce|car)|"
    r"cri(?:e|ar)|registr(?:e|ar)|coloque|colocar)"
)
_CHANGE_RE = re.compile(
    rf"^\W*(?:{_REQUEST})*(?:"
    # "altere o salário da Ana", mas não "mude o mês para junho", que é outra consulta
    rf"{_CHANGE_VERB}\s+(?:[oa]s?|ess[ea]|est[ea]|um|uma)\s+"
    r"(?!(?:mes|ano|periodo|trimestre|semestre|competencia|pergunta|consulta)\b)"
    # "dê um aumento", "adicione um bônus", mas não "crie um resumo"
    rf"|{_CREATE_VERB}\s+(?:um|uma|mais\s+um|mais\s+uma)\s+(?:nov[oa]\s+)?"
    r"(?:aumento|reajuste|bonus|desconto|provento|beneficio|adicional|promocao|registro|"
    r"lancamento|funcionari[oa]|colaborador|colaboradora)\b)"
)

_SCALES = {"mil": 1_000, "milhao": 1_000_000, "milhoes": 1_000_000}
_AMOUNT_RE = re.compile(  # "R$ 1.500,50", "8 mil reais", "1 milhão de reais" e "1.500,50"
    r"R\$\s*(?P<a>\d(?:[\d.,]*\d)?)(?:\s*(?P<a_scale>mil|milhão|milhões)\b)?"
    r"|\b(?P<b>\d(?:[\d.,]*\d)?)\s*(?P<b_scale>mil|milhão|milhões)?\s*(?:de\s+)?reais\b"
    r"|\b(?P<c>\d{1,3}(?:\.\d{3})+,\d{2}|\d{3,},\d{2})\b(?!\s*%)",
    re.IGNORECASE,
)


def looks_like_injection(text: str) -> bool:
    q = normalize(text)
    return any(pattern.search(q) for pattern in _INJECTION_PATTERNS)


def asks_to_change_data(text: str) -> bool:
    """True para "altere o salário da Ana", mas não para "o salário da Ana mudou?"."""
    return bool(_CHANGE_RE.match(normalize(text)))


def mask_amounts(text: str) -> str:
    """Esconde os valores em dinheiro: "líquido R$ 8.418,75" -> "líquido R$ [oculto]"."""
    return _AMOUNT_RE.sub("R$ [oculto]", text)


def _amounts(text: str) -> set[float]:
    found: set[float] = set()
    for m in _AMOUNT_RE.finditer(text):
        value = parse_currency(m["a"] or m["b"] or m["c"])
        if value is not None:
            scale = normalize(m["a_scale"] or m["b_scale"] or "")
            found.add(round(value * _SCALES.get(scale, 1), 2))
    return found


def has_unsourced_amount(answer: str, sources: list[str]) -> bool:
    """True se ``answer`` cita um valor em dinheiro que não está em ``sources``."""
    known = {amount for text in sources for amount in _amounts(text)}
    return bool(_amounts(answer) - known)
