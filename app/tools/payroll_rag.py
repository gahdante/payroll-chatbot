"""RAG de folha de pagamento.

Consultas determinísticas sobre o CSV da folha. O LLM não participa: valores, datas e
fontes saem prontos daqui, e toda resposta cita os registros usados.

Cada pergunta vira um ``QueryParams`` (funcionários, competências, métricas, maior/menor,
total). Perguntas de seguimento ("E em junho?") são completadas com os parâmetros do turno
anterior via ``QueryParams.follow_up_of``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Hashable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..utils.formatting import format_competency, format_currency, format_date
from ..utils.text import contains_any, normalize
from .employees import EmployeeDirectory
from .periods import PeriodError, compact_months, in_period, join_pt, parse_period, period_label
from .vocabulary import (
    AGGREGATE_TERMS,
    BY_MONTH_RE,
    FIRST_PERSON_RE,
    FRAGMENT_WORDS,
    INTRODUCTION_RE,
    LESS_RE,
    MAX_TERMS,
    METRIC_TERMS,
    MIN_TERMS,
    MISSING_FIELDS,
    MORE_RE,
)

logger = logging.getLogger(__name__)

_DEFAULT_CSV = Path(__file__).resolve().parents[2] / "data" / "payroll.csv"

# Limites de tamanho da resposta. Com o dataset do desafio nunca são atingidos; com
# milhares de funcionários, evitam responder com a folha inteira.
MAX_EVIDENCE = 100  # registros detalhados em ``evidence.sources``
_MAX_LINES = 24  # linhas de uma listagem
_MAX_NAMES = 8  # nomes em uma frase
_MAX_CITED = 6  # funcionários na linha "Fontes:"

_TEXT_COLUMNS = ("employee_id", "name", "competency", "payment_date")
_VALUE_COLUMNS = (
    "base_salary",
    "bonus",
    "benefits_vt_vr",
    "other_earnings",
    "deductions_inss",
    "deductions_irrf",
    "other_deductions",
    "net_pay",
)
_EARNINGS = ["base_salary", "bonus", "benefits_vt_vr", "other_earnings"]
_DEDUCTIONS = ["deductions_inss", "deductions_irrf", "other_deductions"]

_Row = dict[Hashable, Any]


class _Metric(NamedTuple):
    column: str
    short: str  # "INSS" -> "• Maio/2025: INSS R$ 880,00"
    noun: str  # "desconto de INSS" -> "O maior desconto de INSS de ..."
    total: str  # "Total de INSS"


_METRICS: dict[str, _Metric] = {
    "net_pay": _Metric("net_pay", "líquido", "salário líquido", "Total líquido"),
    "gross": _Metric("gross_pay", "bruto", "salário bruto", "Total bruto"),
    "base_salary": _Metric("base_salary", "salário base", "salário base", "Total de salário base"),
    "bonus": _Metric("bonus", "bônus", "bônus", "Total de bônus"),
    "benefits": _Metric(
        "benefits_vt_vr", "benefícios", "valor de benefícios (VT/VR)", "Total de benefícios (VT/VR)"
    ),
    "other_earnings": _Metric(
        "other_earnings",
        "outros proventos",
        "valor de outros proventos",
        "Total de outros proventos",
    ),
    "inss": _Metric("deductions_inss", "INSS", "desconto de INSS", "Total de INSS"),
    "irrf": _Metric("deductions_irrf", "IRRF", "desconto de IRRF", "Total de IRRF"),
    "other_deductions": _Metric(
        "other_deductions",
        "outros descontos",
        "valor de outros descontos",
        "Total de outros descontos",
    ),
    "deductions": _Metric(
        "total_deductions", "descontos", "total de descontos", "Total de descontos"
    ),
}

_FIELD_LABELS = {
    "base_salary": "Salário base",
    "bonus": "Bônus",
    "benefits_vt_vr": "Benefícios (VT/VR)",
    "other_earnings": "Outros proventos",
    "gross_pay": "Salário bruto (soma dos proventos)",
    "deductions_inss": "Desconto de INSS",
    "deductions_irrf": "Desconto de IRRF",
    "other_deductions": "Outros descontos",
    "total_deductions": "Total de descontos",
}
# Linhas do registro mensal para cada métrica. Líquido e data aparecem sempre.
_RECORD_FIELDS: dict[str, list[str]] = {
    "gross": [*_EARNINGS, "gross_pay"],
    "deductions": [*_DEDUCTIONS, "total_deductions"],
    "full": [*_EARNINGS, "gross_pay", *_DEDUCTIONS, "total_deductions"],
}


@dataclass
class QueryParams:
    """O que foi entendido de uma pergunta sobre a folha."""

    employees: list[str] = field(default_factory=list)  # IDs; mais de um = comparação
    candidates: list[str] = field(default_factory=list)  # IDs de um nome ambíguo
    unknown_name: str | None = None  # parece nome de pessoa, mas não está na folha
    suggestions: list[str] = field(default_factory=list)  # IDs parecidos com unknown_name
    first_person: bool = False  # "quanto recebi", sem dizer quem pergunta
    pronoun: str | None = None  # "ele", "dela", "eles": alguém citado antes
    cited: list[str] = field(default_factory=list)  # ID, se a resposta foi sobre uma pessoa só
    competencies: list[str] = field(default_factory=list)  # "2025-05"; vazia = todas
    year_inferred: bool = False  # mês citado sem ano ("em junho")
    period_error: str | None = None
    metrics: list[str] = field(default_factory=list)  # chaves de METRIC_TERMS
    missing_field: str | None = None  # verba que esta folha não registra
    extreme: str | None = None  # "max" | "min"
    ranking: bool = False  # "quem recebeu mais": compara pessoas, não meses
    by_month: bool = False  # "qual mês teve a maior folha": compara o total dos meses
    aggregate: bool = False  # pediu total ou média

    def has_subject(self) -> bool:
        """True se a pergunta diz de quem fala, mesmo que seja alguém desconhecido."""
        return bool(self.employees or self.candidates or self.unknown_name)

    def means_one(self) -> bool:
        """True para "ele" ou "dela". "Eles" pode ser todo mundo."""
        return self.pronoun is not None and not self.pronoun.endswith("s")

    def has_signal(self) -> bool:
        """True se a pergunta traz algo da folha. Um nome desconhecido, sozinho, não conta."""
        return bool(
            self.employees
            or self.candidates
            or self.competencies
            or self.period_error
            or self.metrics
            or self.missing_field
            or self.extreme
            or self.aggregate
        )

    def _subject_after(self, prev: QueryParams) -> QueryParams:
        """De quem fala uma pergunta de seguimento."""
        if self.has_subject():
            return self
        if self.first_person and not prev.first_person:
            return self  # "E quanto eu recebi?", depois da Ana, não é sobre a Ana
        if self.pronoun and not self.means_one() and len(prev.employees) == 1:
            return self  # "eles", depois de falar só da Ana, são todos
        if self.means_one() and not prev.has_subject() and prev.cited:
            return QueryParams(employees=prev.cited)  # "Quem recebeu mais?", "E o bônus dela?"
        return prev

    def follow_up_of(self, prev: QueryParams) -> QueryParams:
        """Completa uma pergunta de seguimento ("E em junho?") com o turno anterior.

        O que a nova pergunta diz explicitamente prevalece; o resto vem de ``prev``.
        """
        # "E o total dela?", depois da folha de maio, é o da folha.
        about_someone = prev.has_subject() or prev.first_person or prev.pronoun or prev.cited
        about_payroll = self.pronoun in ("dele", "dela") and not about_someone
        one_month = len(self.competencies) == 1
        competencies = list(self.competencies)
        if competencies and self.year_inferred and prev.competencies:
            shift = int(prev.competencies[0][:4]) - int(competencies[0][:4])
            competencies = [f"{int(c[:4]) + shift}{c[4:]}" for c in competencies]
        elif not competencies and not self.period_error:
            # "E o total?" depois de um mês soma todo o período, em vez de repetir o mês.
            repeats_month = self.aggregate and len(prev.competencies) == 1
            competencies = [] if repeats_month else list(prev.competencies)

        subject = self._subject_after(prev)
        same_subject = subject is prev or not prev.has_subject()
        # "E em junho?" depois de "qual o maior bônus?" quer o valor de junho, mas depois
        # de "quem recebeu mais em maio?" quer o ranking de junho.
        inherit = not one_month or prev.ranking
        chosen = subject is not prev and len(subject.employees) == 1
        if chosen and (prev.ranking or not self.has_subject()):
            inherit = False
        source = self if self.extreme or not inherit else prev
        return QueryParams(
            employees=list(subject.employees),
            candidates=list(subject.candidates),
            unknown_name=subject.unknown_name,
            suggestions=list(subject.suggestions),
            first_person=self.first_person or (prev.first_person and same_subject),
            pronoun=None if about_payroll else self.pronoun or prev.pronoun,
            competencies=competencies,
            period_error=self.period_error,
            metrics=list(self.metrics or prev.metrics),
            missing_field=self.missing_field or (None if self.metrics else prev.missing_field),
            extreme=source.extreme,
            ranking=source.ranking,
            by_month=(self.by_month or prev.by_month) and not one_month and not self.ranking,
            aggregate=self.aggregate or (prev.aggregate and not one_month),
        )


class _Answer(NamedTuple):
    text: str
    rows: pd.DataFrame  # registros usados, base da evidência e da citação
    query_type: str


class _NoData(Exception):
    """A consulta foi entendida, mas não há registro para ela."""


def _short_list(items: Sequence[str], total: int, noun: str) -> str:
    """ "A, B e C" ou, se são mais do que os ``items``, "A, B, C e mais 40 funcionários"."""
    if len(items) >= total:
        return join_pt(items)
    return f"{', '.join(items)} e mais {total - len(items)} {noun}"


def _positions(df: pd.DataFrame, column: str) -> dict[str, NDArray[np.int64]]:
    """Posição das linhas de cada valor de ``column``."""
    return {str(k): np.asarray(v, dtype=np.int64) for k, v in df.groupby(column).indices.items()}


class PayrollRAG:
    """Consultas sobre a folha de pagamento a partir de um CSV."""

    def __init__(self, csv_path: str | Path | None = None) -> None:
        self.csv_path = Path(csv_path) if csv_path else _DEFAULT_CSV
        self.df = pd.DataFrame()
        self.staff = EmployeeDirectory()
        self.competencies: list[str] = []  # competências com dados, em ordem
        # Posição das linhas de cada funcionário e de cada mês: a consulta vai direto a
        # elas, sem percorrer a folha inteira.
        self._by_employee: dict[str, NDArray[np.int64]] = {}
        self._by_competency: dict[str, NDArray[np.int64]] = {}
        self.ensure_loaded()

    # ----------------------------------------------------------------- carga
    def ensure_loaded(self) -> None:
        if not self.df.empty:
            return
        try:
            self._load()
            logger.info("Folha carregada: %d registros de %s", len(self.df), self.csv_path)
        except (OSError, ValueError) as exc:
            logger.error("Falha ao carregar %s: %s", self.csv_path, exc)
            self.df = pd.DataFrame()

    def _load(self) -> None:
        df = pd.read_csv(self.csv_path, dtype=dict.fromkeys(_TEXT_COLUMNS, str))
        if missing := sorted({*_TEXT_COLUMNS, *_VALUE_COLUMNS} - set(df.columns)):
            raise ValueError(f"faltam as colunas {', '.join(missing)}")
        invalid = df.loc[~df["competency"].str.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", na=False)]
        if not invalid.empty:
            raise ValueError(f"competência fora do formato AAAA-MM na linha {invalid.index[0] + 2}")
        if df.duplicated(["employee_id", "competency"]).any():
            logger.warning("Há mais de um registro para o mesmo funcionário e competência.")

        df["gross_pay"] = df[_EARNINGS].sum(axis=1)
        df["total_deductions"] = df[_DEDUCTIONS].sum(axis=1)
        names = df.sort_values("competency").drop_duplicates(["employee_id", "name"], keep="last")
        self.staff = EmployeeDirectory(zip(names["employee_id"], names["name"], strict=True))
        df = df.sort_values(["name", "employee_id", "competency"], ignore_index=True)
        self._by_employee = _positions(df, "employee_id")
        self._by_competency = _positions(df, "competency")
        self.competencies = sorted(self._by_competency)
        self.df = df

    # -------------------------------------------------------------- interpretação
    def is_fragment(self, query: str) -> bool:
        """True se a mensagem só tem pedaços de consulta ("Em junho?", "O INSS?", "Bruno?").

        Um fragmento não se sustenta sozinho e completa a pergunta anterior.
        "Folha de junho/2025" tem o substantivo "folha" e é uma pergunta inteira.
        """
        if not query.strip():
            return False
        words = re.findall(r"[a-z0-9]+", normalize(self.staff.find(query).rest))
        return all(w in FRAGMENT_WORDS or re.fullmatch(r"\d+[ots]?\d*|[tq]\d", w) for w in words)

    @staticmethod
    def _detect_metrics(query: str) -> list[str]:
        """Métricas citadas, a principal primeiro."""
        found = [metric for metric, terms in METRIC_TERMS if contains_any(query, terms)]

        def drop(metric: str, unless: tuple[str, ...]) -> None:
            if len(found) > 1 and metric in found and not contains_any(query, unless):
                found.remove(metric)

        if "full" in found:
            return ["full"]
        if {"inss", "irrf", "other_deductions"} & set(found):  # "desconto de INSS" é INSS
            drop("deductions", unless=("total de descontos", "todos os descontos"))
        if "other_earnings" in found:  # "outros proventos" não é o bruto
            drop("gross", unless=("bruto",))
        drop("net_pay", unless=("liquido",))  # "quanto recebeu de bônus" é bônus
        return found

    def parse(self, query: str) -> QueryParams:
        """Interpreta a pergunta sem consultar valores."""
        found = self.staff.find(query)
        q = normalize(found.rest)
        params = QueryParams(
            employees=found.employees,
            candidates=found.candidates,
            unknown_name=found.unknown,
            suggestions=found.suggestions,
            first_person=bool(FIRST_PERSON_RE.search(q)),
            pronoun=found.pronoun,
            metrics=self._detect_metrics(q),
            aggregate=contains_any(q, AGGREGATE_TERMS),
        )
        if params.employees and INTRODUCTION_RE.search(q):
            params.first_person = True
        try:
            period = parse_period(q, self.competencies)
            params.competencies = list(period.competencies)
            params.year_inferred = period.year_inferred
        except PeriodError as exc:
            params.period_error = str(exc)

        if not params.metrics or (params.metrics == ["net_pay"] and "liquido" not in q):
            params.missing_field = next(
                (label for label, terms in MISSING_FIELDS.items() if contains_any(q, terms)), None
            )
        if contains_any(q, MAX_TERMS):
            params.extreme = "max"
        elif contains_any(q, MIN_TERMS):
            params.extreme = "min"
        elif MORE_RE.search(q) or LESS_RE.search(q):
            params.extreme = "max" if MORE_RE.search(q) else "min"
            params.ranking = True
        if params.extreme and len(params.competencies) != 1:
            params.by_month = bool(BY_MONTH_RE.search(q))
        return params

    # ------------------------------------------------------------------ consulta
    async def query(self, query: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        """Responde a pergunta. ``context`` são os ``params`` do turno anterior.

        Passe ``context`` só para perguntas de seguimento ("E em junho?"); o
        resultado traz ``params`` para alimentar o próximo turno.
        """
        try:
            self.ensure_loaded()
            if self.df.empty:
                return self._fail("Não consegui carregar os dados da folha de pagamento.")
            if not query.strip():
                return self._fail("Consulta vazia. Diga o que você quer saber sobre a folha.")

            params = self.parse(query)
            if context:
                params = params.follow_up_of(QueryParams(**context))
            elif params == QueryParams(employees=params.employees):
                # Uma conversa que começa só com um nome: é quem está perguntando.
                params.first_person = bool(params.employees)
            result = self._respond(params)
            cited: list[str] = result["evidence"]["employee_ids"] if result["evidence"] else []
            params.cited = cited if len(cited) == 1 else []
            result["params"] = asdict(params)
            return result
        except Exception:
            logger.exception("Erro ao processar consulta RAG")
            return self._fail("Erro ao consultar a folha de pagamento.")

    @staticmethod
    def _fail(message: str, no_match: bool = False) -> dict[str, Any]:
        """``no_match``: a pergunta não parece ser sobre um registro da folha."""
        return {"success": False, "data": message, "evidence": None, "no_match": no_match}

    def _respond(self, p: QueryParams) -> dict[str, Any]:
        if problem := self._problem(p):
            return self._fail(problem)
        if not (p.employees or p.competencies or p.extreme or p.aggregate):
            return self._fail(
                "Não identifiquei o funcionário nem a competência na consulta. "
                'Tente, por exemplo: "líquido de Ana Souza em maio/2025".',
                no_match=True,
            )
        try:
            answer = self._answer(p)
        except _NoData as exc:
            return self._fail(str(exc))
        evidence = self._evidence(answer.rows, answer.query_type)
        text = f"{answer.text}\n{self._cite(evidence)}"
        if p.unknown_name:
            text += f"\nObs.: não encontrei {p.unknown_name} na folha de pagamento."
        return {"success": True, "data": text, "evidence": evidence}

    def _problem(self, p: QueryParams) -> str | None:
        """Por que a pergunta não pode ser respondida como está, se for o caso."""
        if p.candidates:
            names = self._names(p.candidates, "nomes")
            return f"Encontrei mais de um funcionário com esse nome: {names}. Qual deles?"
        if p.unknown_name and not p.employees:
            similar = join_pt([self.staff.label(i) for i in p.suggestions])
            month = p.competencies[0] if len(p.competencies) == 1 else self.competencies[-1]
            everyone = f"folha de {format_competency(month).lower()}"
            hint = f'Confira a grafia do nome. Para ver todos, pergunte, por exemplo, "{everyone}".'
            if similar:
                hint = f"Você quis dizer {similar}?"
            return f"Funcionário {p.unknown_name} não encontrado na folha de pagamento. {hint}"
        if p.period_error:
            return p.period_error
        if p.missing_field:
            return (
                f"Esta folha não registra {p.missing_field}. Ela tem salário base, bônus, "
                "benefícios (VT/VR), outros proventos, INSS, IRRF, outros descontos, líquido e "
                "data de pagamento."
            )
        about_one = p.first_person or (p.means_one() and not p.extreme)
        if about_one and not p.employees:
            # Sem isto, "quanto recebi em maio?" mostrava o salário de todo mundo.
            return 'De qual funcionário? Responda com o nome ou o ID, por exemplo "Ana Souza".'
        return None

    def _names(self, employees: Sequence[str], noun: str) -> str:
        """Nomes em uma frase, até ``_MAX_NAMES``."""
        shown = [self.staff.label(i) for i in employees[:_MAX_NAMES]]
        return _short_list(shown, len(employees), noun)

    def _answer(self, p: QueryParams) -> _Answer:
        if p.extreme and (p.ranking or p.by_month) and len(p.employees) != 1:
            return self._answer_ranking(p)
        if p.extreme:
            return self._answer_extreme(p)
        if len(p.employees) > 1:
            return self._answer_comparison(p)
        if p.employees:
            return self._answer_employee(p.employees[0], p)
        if len(p.competencies) == 1:
            return self._answer_month(p)
        return self._answer_company(p)

    def _take(self, positions: list[NDArray[np.int64]]) -> pd.DataFrame:
        """Registros nas posições dadas, vindas do índice por funcionário ou por mês."""
        frames = [self.df.iloc[p] for p in positions]
        if not frames:
            return self.df.iloc[:0]
        return pd.concat(frames) if len(frames) > 1 else frames[0]

    def _rows(self, employees: Sequence[str], competencies: Sequence[str]) -> pd.DataFrame:
        """Registros pedidos (lista vazia = todos). ``_NoData`` se não houver nenhum."""
        rows = self.df
        if employees:
            rows = self._take([self._by_employee[i] for i in employees])
            if competencies:
                rows = rows[rows["competency"].isin(competencies)]
        elif competencies and not set(self.competencies) <= set(competencies):
            known = [c for c in competencies if c in self._by_competency]
            rows = self._take([self._by_competency[c] for c in known])
        if rows.empty:
            who = f" para {join_pt([self.staff.label(i) for i in employees])}" if employees else ""
            raise _NoData(
                f"Nenhum registro encontrado{who} {in_period(competencies)}. "
                f"A folha tem dados de {format_competency(self.competencies[0])} "
                f"a {format_competency(self.competencies[-1])}."
            )
        return rows

    # ----------------------------------------------------------------- evidência
    @staticmethod
    def _evidence(rows: pd.DataFrame, query_type: str) -> dict[str, Any]:
        columns = ["employee_id", "name", "competency", "payment_date"]
        columns += [*_EARNINGS, "gross_pay", *_DEDUCTIONS, "total_deductions", "net_pay"]
        sources = [
            {str(k): v if k in _TEXT_COLUMNS else float(v) for k, v in row.items()}
            for row in rows[columns].head(MAX_EVIDENCE).to_dict("records")
        ]
        return {
            "sources": sources,
            "employee_ids": sorted({s["employee_id"] for s in sources}),
            "competencies": sorted({s["competency"] for s in sources}),
            "total_records": len(rows),
            "truncated": len(rows) > len(sources),
            "query_type": query_type,
        }

    @staticmethod
    def _cite(evidence: dict[str, Any]) -> str:
        """ "Fonte: E001, 2025-05" ou "Fontes: E001, 2025-01..03; E002, 2025-01..03"."""
        months: dict[str, list[str]] = {}
        for source in evidence["sources"]:
            months.setdefault(source["employee_id"], []).append(source["competency"])
        cited = list(months.items())[:_MAX_CITED]
        text = "; ".join(f"{employee}, {compact_months(c)}" for employee, c in cited)
        total = evidence["total_records"]
        if others := total - sum(len(c) for _, c in cited):
            text += f" e mais {others} registros"
        return f"{'Fonte' if total == 1 else 'Fontes'}: {text}"

    # ----------------------------------------------------------------- respostas
    @staticmethod
    def _value_metrics(p: QueryParams) -> list[_Metric]:
        """Métricas da pergunta que têm valor. "full" vira um resumo; nenhuma, o líquido."""
        keys = ["gross", "deductions", "net_pay"] if p.metrics == ["full"] else p.metrics
        return [_METRICS[key] for key in keys if key in _METRICS] or [_METRICS["net_pay"]]

    def _month_line(self, r: _Row, p: QueryParams, label: str) -> str:
        """ "• Maio/2025: líquido R$ 1.000,00", com a data se ela foi pedida."""
        values = [f"{m.short} {format_currency(r[m.column])}" for m in self._value_metrics(p)]
        if "payment_date" in p.metrics:
            values.insert(0, f"pago em {format_date(r['payment_date'])}")
        return f"• {label}: {', '.join(values)}"

    def _lines(self, rows: pd.DataFrame, p: QueryParams, by_name: bool, noun: str) -> list[str]:
        """Uma linha por registro, até ``_MAX_LINES``."""
        lines = [
            self._month_line(
                r,
                p,
                self.staff.label(r["employee_id"])
                if by_name
                else format_competency(r["competency"]),
            )
            for r in rows.head(_MAX_LINES).to_dict("records")
        ]
        if len(rows) > _MAX_LINES:
            lines.append(f"• … e mais {len(rows) - _MAX_LINES} {noun}")
        return lines

    def _answer_employee(self, employee: str, p: QueryParams) -> _Answer:
        rows = self._rows([employee], p.competencies)
        if len(p.competencies) == 1 and len(rows) == 1:
            return self._answer_record(employee, rows, p)

        name = self.staff.label(employee)
        lines = self._lines(rows, p, by_name=False, noun="meses")
        if not (p.competencies or p.aggregate):
            return _Answer("\n".join([f"Registros de {name}:", *lines]), rows, "employee_listing")

        metrics = self._value_metrics(p)
        for m in metrics:
            which = f" ({m.short})" if len(metrics) > 1 else ""
            lines.append(f"• {m.total}: {format_currency(rows[m.column].sum())}")
            lines.append(f"• Média mensal{which}: {format_currency(rows[m.column].mean())}")
        without_data = sorted(set(p.competencies) - set(rows["competency"]))
        note = f" (sem dados {in_period(without_data)})" if without_data else ""
        lines.append(f"• Meses considerados: {rows['competency'].nunique()}{note}")
        title = f"{name} — {period_label(p.competencies)}:"
        return _Answer("\n".join([title, *lines]), rows, "employee_aggregate")

    def _answer_record(self, employee: str, rows: pd.DataFrame, p: QueryParams) -> _Answer:
        r = rows.to_dict("records")[0]
        competency = r["competency"]
        lines = [f"{self.staff.label(employee)} — {format_competency(competency)} ({competency}):"]
        columns = [
            column
            for metric in p.metrics
            for column in _RECORD_FIELDS.get(metric)
            or ([_METRICS[metric].column] if metric in _METRICS else [])
            if column != "net_pay"
        ]
        for column in dict.fromkeys(columns):  # sem repetir, na ordem
            lines.append(f"• {_FIELD_LABELS[column]}: {format_currency(r[column])}")
        lines.append(f"• Salário líquido: {format_currency(r['net_pay'])}")
        lines.append(f"• Data de pagamento: {format_date(r['payment_date'])}")
        return _Answer("\n".join(lines), rows, "single_record")

    def _answer_comparison(self, p: QueryParams) -> _Answer:
        """ "Compare Ana e Bruno em maio": uma seção por funcionário e a diferença.

        "Total da Ana e do Bruno em maio" traz a soma e a média no lugar da diferença.
        """
        m = self._value_metrics(p)[0]
        sections: list[str] = []
        frames: list[pd.DataFrame] = []
        totals: dict[str, float] = {}
        for employee in p.employees:
            try:
                answer = self._answer_employee(employee, p)
            except _NoData as exc:
                sections.append(str(exc))
                continue
            sections.append(answer.text)
            frames.append(answer.rows)
            totals[self.staff.label(employee)] = round(float(answer.rows[m.column].sum()), 2)
        if not frames:
            raise _NoData("\n\n".join(sections))

        if len(totals) > 1 and p.aggregate:
            together = sum(totals.values())
            sections.append(
                f"{m.total} de {join_pt(list(totals))}: {format_currency(together)} "
                f"(média por pessoa: {format_currency(together / len(totals))})."
            )
        elif len(totals) == 2 and p.competencies and p.metrics != ["payment_date"]:
            (first, a), (second, b) = totals.items()
            if a == b:
                sections.append(f"Diferença de {m.short}: nenhuma, o valor é igual para os dois.")
            else:
                higher = first if a > b else second
                difference = format_currency(abs(a - b))
                sections.append(f"Diferença de {m.short}: {difference} a mais para {higher}.")
        return _Answer("\n\n".join(sections), pd.concat(frames), "comparison")

    def _answer_ranking(self, p: QueryParams) -> _Answer:
        """Compara o total de cada pessoa ("quem recebeu mais?") ou mês ("qual a maior folha?")."""
        m = self._value_metrics(p)[0]
        rows = self._rows(p.employees, p.competencies)
        column = "competency" if p.by_month else "employee_id"
        totals = rows.groupby(column)[m.column].sum().round(2)
        target = float(totals.max() if p.extreme == "max" else totals.min())
        winners = [str(i) for i in totals.index[totals == target]]
        everyone = ""
        if p.by_month:
            shown = [f"{format_competency(c)} ({c})" for c in winners[:_MAX_NAMES]]
            names = _short_list(shown, len(winners), "meses")
            staff = self._names(p.employees, "funcionários") if p.employees else ""
            everyone = f", somando {staff or 'todos os funcionários'}"
        else:
            names = self._names(winners, "funcionários")
        size = "maior" if p.extreme == "max" else "menor"
        one_month = len(p.competencies) == 1
        what = m.noun if one_month else f"{m.total[0].lower()}{m.total[1:]}"
        verb, each = ("teve", "") if len(winners) == 1 else ("tiveram", " cada")
        scope = in_period(p.competencies) if p.competencies else "em todo o período disponível"
        text = f"{names} {verb} o {size} {what} {scope}{everyone}: {format_currency(target)}{each}."
        return _Answer(text, rows[rows[column].isin(winners)], "ranking")

    def _answer_extreme(self, p: QueryParams) -> _Answer:
        """ "Qual o maior bônus do Bruno?": o maior (ou menor) valor mensal, com empates."""
        m = self._value_metrics(p)[0]
        rows = self._rows(p.employees, p.competencies)
        values = rows[m.column]
        target = float(values.max() if p.extreme == "max" else values.min())
        hits = rows[values == target].sort_values(["competency", "name"])
        found = hits.head(_MAX_NAMES).to_dict("records")

        subject = f"O {'maior' if p.extreme == 'max' else 'menor'} {m.noun}"
        months = [f"{format_competency(r['competency'])} ({r['competency']})" for r in found]
        if len(p.employees) == 1:
            subject += f" de {self.staff.label(p.employees[0])}"
            where = "na competência " if len(hits) == 1 else "nas competências "
            places = months
        else:
            if p.employees:
                subject += f" entre {join_pt([self.staff.label(i) for i in p.employees])}"
            where = "para "
            places = [
                f"{self.staff.label(r['employee_id'])} em {month}"
                for r, month in zip(found, months, strict=True)
            ]
        where += _short_list(places, len(hits), "registros")
        scope = f" {in_period(p.competencies)}" if p.competencies else ""
        paid = ""
        if "payment_date" in p.metrics and len(hits) == 1:
            paid = f" Foi pago em {format_date(found[0]['payment_date'])}."
        text = f"{subject}{scope} foi de {format_currency(target)}, {where}.{paid}"
        return _Answer(text, hits, "extreme")

    def _answer_month(self, p: QueryParams) -> _Answer:
        """Folha de um mês, com todos os funcionários."""
        rows = self._rows([], p.competencies)
        lines = [f"Folha de {format_competency(p.competencies[0])}:"]
        lines += self._lines(rows, p, by_name=True, noun="funcionários")
        for m in self._value_metrics(p):
            lines.append(f"• Total ({m.short}): {format_currency(rows[m.column].sum())}")
            lines.append(f"• Média ({m.short}): {format_currency(rows[m.column].mean())}")
        return _Answer("\n".join(lines), rows, "competency")

    def _answer_company(self, p: QueryParams) -> _Answer:
        """Total de todos os funcionários em vários meses."""
        rows = self._rows([], p.competencies)
        label = period_label(p.competencies)
        lines = [f"{label[0].upper()}{label[1:]}:"]
        for m in self._value_metrics(p):
            values = rows[m.column]
            lines.append(f"• {m.total} (todos os funcionários): {format_currency(values.sum())}")
            lines.append(f"• Média por registro ({m.short}): {format_currency(values.mean())}")
        lines.append(f"• Registros: {len(rows)}")
        return _Answer("\n".join(lines), rows, "global_aggregate")
