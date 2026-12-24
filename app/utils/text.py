"""Normalização de texto para casar termos sem depender de acentos ou caixa."""

import re
import unicodedata
from collections.abc import Iterable
from functools import cache
from re import Pattern


def normalize(text: str) -> str:
    """Minúsculas e sem acentos: "Salário Líquido" -> "salario liquido", "1º" -> "1o"."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def sanitize(text: str) -> str:
    """Tira caracteres invisíveis e de controle e junta espaços repetidos.

    Caracteres de largura zero ou que invertem a direção do texto escondem instruções de
    quem lê a mensagem, e não têm uso em uma pergunta.
    """
    kept: list[str] = []
    for ch in text:
        category = unicodedata.category(ch)
        if category == "Cc":
            kept.append(" ")
        elif not category.startswith("C"):
            kept.append(ch)
    return re.sub(r"\s+", " ", "".join(kept)).strip()


@cache
def _terms_pattern(terms: tuple[str, ...]) -> Pattern[str]:
    # Espaço ou hífen, singular ou plural: "vale transporte" casa com "vales-transporte".
    alternatives = "|".join(
        r"s?[\s-]+".join(re.escape(word) for word in normalize(term).split())
        for term in sorted(terms, key=len, reverse=True)
    )
    return re.compile(rf"\b(?:{alternatives})s?\b")


def contains_any(text: str, terms: Iterable[str]) -> bool:
    """True se algum termo aparece em ``text`` como palavra inteira, no singular ou no plural.

    Ao contrário de ``term in text``, "ana" não casa com "semana" e "lei" não
    casa com "leitura".
    """
    return bool(_terms_pattern(tuple(terms)).search(normalize(text)))
