"""Leitura de competências e períodos escritos em português.

``parse_period`` recebe a pergunta e as competências que têm dados, e devolve os meses
pedidos: "maio/25", "05/2025", "de jan a mar de 2025", "1T25", "último trimestre"...
Aqui nada consulta valores da folha.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import pairwise

from ..utils.formatting import format_competency
from ..utils.text import normalize

MONTH_NAMES = {
    "janeiro": 1,
    "fevereiro": 2,
    "marco": 3,
    "abril": 4,
    "maio": 5,
    "junho": 6,
    "julho": 7,
    "agosto": 8,
    "setembro": 9,
    "outubro": 10,
    "novembro": 11,
    "dezembro": 12,
}
MONTH_ABBR = {name[:3]: number for name, number in MONTH_NAMES.items()}
_MONTHS = MONTH_NAMES | MONTH_ABBR
# Abreviações que também são palavras comuns: sem o ano, só valem ao lado de outro mês
# ("jan a mar") ou fechando a frase ("e em set?").
_AMBIGUOUS_ABBR = frozenset({"mar", "set", "out", "dez"})

# Os padrões rodam sobre texto normalizado (minúsculo e sem acentos).
_YEAR = r"(?:19|20)\d{2}"
# Ano solto ("em 2025"), sem confundir com dinheiro ("R$ 2000", "2000 reais").
_YEAR_RE = re.compile(rf"(?<![\d.,$])(?<!\$\s)\b{_YEAR}\b(?!\s*(?:reais|horas|%)|[.,]\d)")
_FULL_DATE_RE = re.compile(rf"\b\d{{1,2}}([/.-])(\d{{1,2}})\1({_YEAR}|\d{{2}})\b")  # 28/05/2025
_YEAR_MONTH_RE = re.compile(  # 2025-05, 2025/05, 2025-05-28 e 202505
    rf"\b({_YEAR})(?:[/.-](\d{{1,2}})(?:[/.-]\d{{1,2}})?|(0[1-9]|1[0-2]))\b"
)
_MONTH_YEAR_RE = re.compile(rf"\b(\d{{1,2}})[/.-]({_YEAR})\b")  # 05/2025, 5-2025
_PAIR_RE = re.compile(r"(?<![\d/.,])(\d{1,2})/(\d{2})(?![\d/]|[.,]\d)")  # 05/25 ou 28/05
_MONTH_WORD_RE = re.compile(rf"\b({'|'.join(_MONTHS)})\b")

# Ano logo depois do mês ou do trimestre: "maio/2025", "maio de 25", "mai 25".
_YEAR_AFTER_RE = re.compile(rf"\.?\s*(?:/|-|,|de\s+|do\s+ano\s+de\s+)?\s*({_YEAR})\b")
_SHORT_YEAR_AFTER_RE = re.compile(r"\.?\s*(?:/|-|de\s+)\s*['’]?(\d{2})\b(?![/.,]?\d)")
_BARE_YEAR_AFTER_RE = re.compile(  # "maio 25", mas não "maio 20 horas"
    r"\.?\s+['’]?(\d{2})\b(?![/.,]?\d|\s*(?:%|h\b|hs\b|horas?\b|dias?\b|reais\b|mil\b|vezes\b))"
)

# Texto entre dois meses que indica intervalo: "janeiro a março", "jan/2025 - mar/2025".
_RANGE_LINK_RE = re.compile(r"\s*(?:a|ao|ate|-|–|—)\s*(?:o?\s*mes\s+de\s+)?")
_BETWEEN_RE = re.compile(r"\bentre\s+(?:os\s+meses\s+(?:de\s+)?)?$")
_SINCE_RE = re.compile(r"\b(?:desde|a\s+partir\s+de)\s+(?:o\s+mes\s+de\s+)?$")
_UNTIL_RE = re.compile(r"\bate\s+(?:o\s+mes\s+de\s+)?$")
_LIST_LINK_RE = re.compile(r"\s*(?:,|e|ou|a|ate|-|/)\s*")

_ORDINALS = {"primeiro": 1, "segundo": 2, "terceiro": 3, "quarto": 4}
_ORDINAL = rf"(?:{'|'.join(_ORDINALS)}|\d)"
_BLOCK_RE = re.compile(  # "1º trimestre", "1º e 2º trimestre", "primeiro tri"
    rf"(?:\b(?P<first>{_ORDINAL})\s*[o°]?\s*(?P<link>,|e|a|ao|ate)\s+(?:[dn]?o\s+)?)?"
    rf"\b(?P<last>{_ORDINAL})\s*[o°.]?\s*(?P<kind>trimestre|semestre|trim|tri)\b"
)
_SHORT_BLOCK_RE = re.compile(  # "1T25", "1T/2025", "T1 2025", "Q1", "2S25"
    rf"\b(?:(?P<n>[1-4])(?P<kind>[ts])|(?P<kind2>[tq])(?P<n2>[1-4]))"
    rf"(?:\s?(?:/|-|de\s)?\s?['’]?(?P<year>{_YEAR}|\d{{2}}))?\b"
)
_BLOCK_WORD_RE = re.compile(r"\b(?:trimestre|semestre)\b")

_COUNTS = {"dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "doze": 12}
_PAYSLIP = "salario|pagamento|holerite|contracheque|folha|competencia"
_LATEST_RE = re.compile(  # "último mês", "últimos 3 meses", "trimestre mais recente"
    rf"\b(?:ultim[oa]s?|mais\s+recentes?)\s+(?:(?P<count>\d{{1,2}}|{'|'.join(_COUNTS)})\s+)?"
    rf"(?P<unit>mes(?:es)?|trimestres?|semestres?|anos?|{_PAYSLIP})\b"
    rf"|\b(?P<unit2>mes|trimestre|semestre|ano|{_PAYSLIP})\s+mais\s+recente\b"
)
_UNIT_MONTHS = {"trimestre": 3, "semestre": 6, "ano": 12}
_VAGUE_UNITS = frozenset({"meses", "trimestres", "semestres", "anos"})


class PeriodError(ValueError):
    """Período ambíguo ou inexistente (ex.: "trimestre" sem dizer qual, "13/2025")."""


@dataclass(frozen=True)
class Period:
    """Competências pedidas, em ordem, e se o ano foi deduzido ("em junho")."""

    competencies: tuple[str, ...] = ()
    year_inferred: bool = False


@dataclass(frozen=True)
class _Mention:
    """Um mês citado no texto."""

    start: int
    end: int
    month: int
    year: int | None


# Meses como números sequenciais: facilita intervalos que cruzam o ano.
def _index(year: int, month: int) -> int:
    return year * 12 + month - 1


def _competency(index: int) -> str:
    return f"{index // 12}-{index % 12 + 1:02d}"


def _to_index(competency: str) -> int:
    return _index(int(competency[:4]), int(competency[5:7]))


def _period(indexes: Iterable[int], year_inferred: bool = False) -> Period:
    return Period(tuple(_competency(i) for i in sorted(set(indexes))), year_inferred)


def _full_year(text: str) -> int:
    """ "2025" -> 2025, "25" -> 2025, "98" -> 1998."""
    year = int(text)
    return year if len(text) == 4 else year + (2000 if year < 70 else 1900)


def _year_after(q: str, end: int, bare: bool = True) -> tuple[int | None, int]:
    """Ano escrito logo depois da posição ``end`` e onde ele termina."""
    patterns = [_YEAR_AFTER_RE, _SHORT_YEAR_AFTER_RE]
    if bare:
        patterns.append(_BARE_YEAR_AFTER_RE)
    for pattern in patterns:
        if match := pattern.match(q, end):
            return _full_year(match[1]), match.end()
    return None, end


def _likely_year(months: Sequence[int], available: Sequence[str]) -> int:
    """Ano de um mês citado sem ano: o mais recente com dados desse mês."""
    years = [int(c[:4]) for c in available if int(c[5:7]) in months]
    if years:
        return max(years)
    return max((int(c[:4]) for c in available), default=date.today().year)


def _loose_year(q: str) -> int | None:
    match = _YEAR_RE.search(q)
    return int(match[0]) if match else None


def _is_range(before: str, between: str) -> bool:
    if _RANGE_LINK_RE.fullmatch(between):
        return True
    return between.strip() == "e" and bool(_BETWEEN_RE.search(before))


# ------------------------------------------------------------------ meses citados
def _month_mentions(q: str, latest_year: int) -> list[_Mention]:
    found: list[_Mention] = []

    def free(match: re.Match[str]) -> bool:
        return not any(m.start < match.end() and match.start() < m.end for m in found)

    def add_numeric(match: re.Match[str], year: int, month: int) -> None:
        if not free(match):
            return
        if not 1 <= month <= 12:
            raise PeriodError(
                f'"{match[0]}" não é uma competência válida. '
                "Escreva o mês e o ano, por exemplo maio/2025 ou 2025-05."
            )
        found.append(_Mention(*match.span(), month, year))

    for m in _FULL_DATE_RE.finditer(q):
        add_numeric(m, _full_year(m[3]), int(m[2]))
    for m in _YEAR_MONTH_RE.finditer(q):
        add_numeric(m, int(m[1]), int(m[2] or m[3]))
    for m in _MONTH_YEAR_RE.finditer(q):
        add_numeric(m, int(m[2]), int(m[1]))
    for m in _PAIR_RE.finditer(q):
        first, second = int(m[1]), int(m[2])
        if not free(m):
            continue
        if second > 12:  # "05/25"; o teto do ano descarta a escala "12/36"
            year = _full_year(m[2])
            if 1 <= first <= 12 and year <= latest_year + 1:
                found.append(_Mention(*m.span(), first, year))
        elif len(m[1]) == 2 and 1 <= first <= 31 and second:  # "28/05"; "1/12" é fração
            found.append(_Mention(*m.span(), second, None))

    pending: list[_Mention] = []
    for m in _MONTH_WORD_RE.finditer(q):
        ambiguous = m[1] in _AMBIGUOUS_ABBR
        year, end = _year_after(q, m.end(), bare=not ambiguous)
        mention = _Mention(m.start(), end, _MONTHS[m[1]], year)
        (pending if ambiguous and year is None else found).append(mention)
    for m in pending:
        beside = any(
            _LIST_LINK_RE.fullmatch(q[other.end : m.start])
            or _LIST_LINK_RE.fullmatch(q[m.end : other.start])
            for other in found
        )
        closing = re.search(r"\bem\s+$", q[: m.start]) and re.match(
            r"\s*(?:[?.!,;)]|$)", q[m.end :]
        )
        if beside or closing:
            found.append(m)
    return sorted(found, key=lambda m: m.start)


def _explicit_months(q: str, available: Sequence[str]) -> Period | None:
    latest_year = _likely_year((), available)
    mentions = _month_mentions(q, latest_year)
    if not mentions:
        return None

    loose = None if any(m.year for m in mentions) else _loose_year(q)
    indexes: list[int] = []
    for i, mention in enumerate(mentions):
        # O ano pode vir uma vez só: "janeiro a março de 2025", "maio de 2025 e junho".
        after = next((m.year for m in mentions[i:] if m.year), None)
        before = next((m.year for m in reversed(mentions[:i]) if m.year), None)
        year = after or before or loose or _likely_year((mention.month,), available)
        indexes.append(_index(year, mention.month))
    inferred = loose is None and not any(m.year for m in mentions)

    months: set[int] = set()
    for i, (left, right) in enumerate(pairwise(mentions)):
        if not _is_range(q[: left.start], q[left.end : right.start]):
            continue
        if indexes[i] > indexes[i + 1]:  # o intervalo cruza o ano: "nov a fev de 2025"
            if left.year is None:
                indexes[i] -= 12
            elif right.year is None:
                indexes[i + 1] += 12
        start, end = sorted((indexes[i], indexes[i + 1]))
        months.update(range(start, end + 1))
    months.update(indexes)

    if len(mentions) == 1 and available:
        prefix = q[: mentions[0].start]
        if _SINCE_RE.search(prefix):
            months.update(range(indexes[0], _to_index(max(available)) + 1))
        elif _UNTIL_RE.search(prefix):
            months.update(range(_to_index(min(available)), indexes[0] + 1))
    return _period(months, inferred)


# ---------------------------------------------------------- trimestres e semestres
def _block_months(first: int, last: int, size: int) -> list[int]:
    limit = 12 // size
    if not 1 <= first <= limit or not 1 <= last <= limit:
        if size == 6:
            raise PeriodError("O ano tem só dois semestres. Use 1º ou 2º semestre.")
        raise PeriodError("O ano tem só quatro trimestres. Use do 1º ao 4º trimestre.")
    return [m for n in range(first, last + 1) for m in range((n - 1) * size + 1, n * size + 1)]


def _blocks(q: str, available: Sequence[str]) -> Period | None:
    """Trimestres e semestres numerados: "1º trimestre de 2025", "1º e 2º tri", "1T25"."""
    found: list[tuple[list[int], int | None]] = []
    for m in _BLOCK_RE.finditer(q):
        size = 6 if m["kind"] == "semestre" else 3
        last = _ORDINALS.get(m["last"]) or int(m["last"])
        year = _year_after(q, m.end())[0]
        if m["first"]:
            first = _ORDINALS.get(m["first"]) or int(m["first"])
            if m["link"] in (",", "e"):
                found.append((_block_months(first, first, size), year))
                first = last
            found.append((_block_months(first, last, size), year))
        else:
            found.append((_block_months(last, last, size), year))
    for m in _SHORT_BLOCK_RE.finditer(q):
        kind = m["kind"] or m["kind2"]
        if kind == "s" and not m["year"]:
            continue
        n = int(m["n"] or m["n2"])
        year = _full_year(m["year"]) if m["year"] else None
        found.append((_block_months(n, n, 6 if kind == "s" else 3), year))
    if not found:
        return None

    stated = [year for _, year in found if year]
    shared = stated[-1] if stated else _loose_year(q)
    indexes = [
        _index(year or shared or _likely_year(months, available), month)
        for months, year in found
        for month in months
    ]
    return _period(indexes, year_inferred=shared is None)


def _latest(q: str, available: Sequence[str]) -> Period | None:
    """Períodos relativos aos dados: "último trimestre", "últimos 3 meses"."""
    match = _LATEST_RE.search(q)
    if not match:
        return None
    unit = match["unit"] or match["unit2"]
    count = match["count"]
    if count is None and unit in _VAGUE_UNITS:
        return None  # "nos últimos meses": vago demais para escolher um período

    year = _loose_year(q)
    known = [c for c in available if year is None or c.startswith(f"{year}-")]
    if not known:
        raise PeriodError(
            f"Não há dados de folha de {year}." if year else "Não há dados de folha carregados."
        )
    size = _UNIT_MONTHS.get(unit.rstrip("s"), 1)
    amount = 1 if count is None else _COUNTS.get(count) or int(count)
    last_block = _to_index(max(known)) // size
    return _period(range((last_block - amount + 1) * size, (last_block + 1) * size))


def _whole_years(q: str) -> Period | None:
    matches = list(_YEAR_RE.finditer(q))
    years = {int(m[0]) for m in matches}
    for left, right in pairwise(matches):
        if _is_range(q[: left.start()], q[left.end() : right.start()]):
            start, end = sorted((int(left[0]), int(right[0])))
            years.update(range(start, end + 1))
    return _period(_index(y, m) for y in years for m in range(1, 13)) if years else None


def parse_period(text: str, available: Sequence[str]) -> Period:
    """Competências pedidas em ``text``; vazio se a pergunta não cita período.

    ``available`` são as competências com dados: definem o ano de "em junho" e o que é
    o "último trimestre". Levanta ``PeriodError`` se o período é ambíguo ou não existe.
    """
    q = normalize(text)
    found = _blocks(q, available) or _latest(q, available) or _explicit_months(q, available)
    if found:
        return found
    if _BLOCK_WORD_RE.search(q):
        raise PeriodError(
            'Qual trimestre ou semestre? Por exemplo: "1º trimestre de 2025" ou "último trimestre".'
        )
    return _whole_years(q) or Period()


# ------------------------------------------------------------------------ rótulos
_NAMED_BLOCKS = {
    **{tuple(range(n * 3 - 2, n * 3 + 1)): f"{n}º trimestre" for n in range(1, 5)},
    tuple(range(1, 7)): "1º semestre",
    tuple(range(7, 13)): "2º semestre",
}


def _runs(competencies: Iterable[str]) -> list[tuple[str, str]]:
    """Agrupa meses seguidos: jan, fev, mar, mai -> [(jan, mar), (mai, mai)]."""
    runs: list[tuple[str, str]] = []
    for competency in sorted(set(competencies)):
        if runs and _to_index(competency) == _to_index(runs[-1][1]) + 1:
            runs[-1] = (runs[-1][0], competency)
        else:
            runs.append((competency, competency))
    return runs


def join_pt(items: Sequence[str]) -> str:
    """["a", "b", "c"] -> "a, b e c"."""
    return " e ".join([", ".join(items[:-1]), items[-1]]) if len(items) > 1 else "".join(items)


def period_label(competencies: Sequence[str]) -> str:
    """Nome do período: "Maio/2025", "1º trimestre de 2025", "2025"..."""
    if not competencies:
        return "todo o período disponível"
    runs = _runs(competencies)
    first, last = runs[0]
    if len(runs) == 1 and first != last:
        months = tuple(range(int(first[5:7]), int(last[5:7]) + 1))
        if first[:4] == last[:4] and months in _NAMED_BLOCKS:
            return f"{_NAMED_BLOCKS[months]} de {first[:4]}"
        if first.endswith("-01") and last.endswith("-12"):  # anos inteiros
            return first[:4] if first[:4] == last[:4] else f"{first[:4]} a {last[:4]}"
    return join_pt(
        [
            format_competency(a) if a == b else f"{format_competency(a)} a {format_competency(b)}"
            for a, b in runs
        ]
    )


def in_period(competencies: Sequence[str]) -> str:
    """O rótulo com a preposição: "em Maio/2025", "no 1º trimestre de 2025"."""
    label = period_label(competencies)
    return f"no {label}" if "mestre de" in label else f"em {label}"


def compact_months(competencies: Iterable[str]) -> str:
    """Competências para citação: ["2025-01", "2025-02", "2025-03"] -> "2025-01..03"."""
    parts: list[str] = []
    for first, last in _runs(competencies):
        if first == last:
            parts.append(first)
        else:
            parts.append(f"{first}..{last[5:] if first[:4] == last[:4] else last}")
    return ", ".join(parts)
