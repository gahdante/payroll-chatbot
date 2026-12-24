"""Busca na web e indicadores oficiais, sempre com a fonte citada.

Na ordem em que são tentados:

1. Indicadores (Selic, dólar, IPCA, CDI, salário mínimo): ao vivo, na API pública do Banco
   Central, que não exige chave.
2. Busca livre na internet pela Tavily, se ``TAVILY_API_KEY`` estiver definida.
3. Base de referência local de legislação trabalhista; a resposta avisa que o dado pode
   estar desatualizado.
"""

import logging
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx

from ..core.guardrails import looks_like_injection
from ..utils.cache import TTLCache
from ..utils.env import env_str
from ..utils.formatting import format_competency, format_currency
from ..utils.text import contains_any, normalize
from .periods import PeriodError, parse_period

logger = logging.getLogger(__name__)

# Rede, status HTTP, JSON inválido ou resposta fora do formato esperado.
_SOURCE_ERRORS = (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, ArithmeticError)

_SGS_SITE = "https://www3.bcb.gov.br/sgspub"
_FALLBACK_NOTE = (
    "Resposta baseada em uma base de referência local e que pode estar desatualizada. "
    "Confirme na fonte oficial citada."
)
_NO_SEARCH = (
    "Não tenho como pesquisar isso: a busca livre na internet não está configurada (falta "
    "TAVILY_API_KEY) ou não encontrou nada. Ainda assim, consulto ao vivo a Selic, o dólar, "
    "o IPCA, o CDI e o salário mínimo, e respondo sobre férias, 13º, FGTS, INSS, IRRF, aviso "
    "prévio e rescisão."
)


@dataclass(frozen=True)
class _Indicator:
    """Série do SGS, o sistema de séries temporais do Banco Central."""

    terms: tuple[str, ...]
    series: int
    label: str
    about: str
    unit: str = ""  # texto depois do número; vazio = valor em reais
    decimals: int = 2
    monthly: bool = False

    def format(self, raw: str) -> str:
        if not self.unit and self.decimals == 2:
            return format_currency(Decimal(raw))
        number = f"{Decimal(raw):.{self.decimals}f}".replace(".", ",")
        return f"{number}{self.unit}" if self.unit else f"R$ {number}"


_INDICATORS = (
    _Indicator(
        ("salario minimo",),
        1619,
        "Salário mínimo",
        "É fixado em lei federal e reajustado todo ano; alguns estados têm pisos maiores.",
        monthly=True,
    ),
    _Indicator(("cdi",), 4389, "CDI", "Acompanha de perto a taxa Selic.", "% ao ano"),
    _Indicator(
        ("ipca", "inflacao"),
        13522,
        "IPCA acumulado",
        "É a inflação oficial do país, medida pelo IBGE.",
        "% em 12 meses",
        monthly=True,
    ),
    _Indicator(
        ("dolar",),
        1,
        "Dólar comercial (venda)",
        "Cotação de referência (PTAX) do último dia útil divulgado.",
        decimals=4,
    ),
    _Indicator(
        ("selic", "taxa basica", "taxa de juros"),
        432,
        "Taxa Selic (meta definida pelo Copom)",
        "É a taxa básica de juros da economia brasileira.",
        "% ao ano",
    ),
)

# Base de referência local. Cada tema casa por palavra inteira, sem acento e sem
# diferenciar maiúsculas (ver utils.text). Vale o primeiro tema que casar, então
# os mais específicos vêm antes. Só regras estáveis: valores que mudam todo ano
# (faixas de IRRF e INSS) ficam para a fonte oficial citada.
_REFERENCE: list[tuple[tuple[str, ...], dict[str, str]]] = [
    (
        ("selic", "taxa basica", "taxa de juros"),
        {
            "title": "Taxa Selic — Banco Central do Brasil",
            "url": "https://www.bcb.gov.br/controleinflacao/taxaselic",
            "snippet": "A Selic é a taxa básica de juros da economia brasileira, definida pelo Copom.",
            "reference": "Banco Central do Brasil (Copom)",
            "detail": "O valor vigente muda a cada reunião do Copom; consulte o site do BC para a taxa atual.",
        },
    ),
    (
        ("aviso previo",),
        {
            "title": "Aviso prévio — CLT e Lei nº 12.506/2011",
            "url": "https://www.planalto.gov.br/ccivil_03/_ato2011-2014/2011/lei/l12506.htm",
            "snippet": "O aviso prévio é de 30 dias para até 1 ano de serviço na mesma empresa, com mais 3 dias por ano completo, até o máximo de 90 dias.",
            "reference": "CLT, art. 487, e Lei nº 12.506/2011",
            "detail": "No aviso trabalhado dado pelo empregador, o empregado pode reduzir a jornada em 2 horas por dia ou faltar 7 dias corridos, sem desconto no salário (CLT, art. 488).",
        },
    ),
    (
        ("ferias",),
        {
            "title": "Férias — CLT, arts. 129 a 145",
            "url": "https://www.planalto.gov.br/ccivil_03/decreto-lei/del5452.htm",
            "snippet": "Férias proporcionais correspondem a 1/12 por mês trabalhado (ou fração superior a 14 dias).",
            "reference": "CLT, arts. 130 e 146",
            "detail": "Sobre a remuneração de férias incide o adicional de 1/3 (CF, art. 7º, XVII).",
        },
    ),
    (
        (
            "rescisao",
            "rescisoria",
            "rescisorias",
            "demissao",
            "dispensa",
            "justa causa",
        ),
        {
            "title": "Rescisão do contrato de trabalho — CLT, art. 477",
            "url": "https://www.planalto.gov.br/ccivil_03/decreto-lei/del5452.htm",
            "snippet": "As verbas rescisórias devem ser pagas em até 10 dias contados do término do contrato.",
            "reference": "CLT, art. 477, § 6º",
            "detail": "Na dispensa sem justa causa, o empregador também deposita multa de 40% sobre o saldo do FGTS (Lei nº 8.036/1990, art. 18, § 1º).",
        },
    ),
    (
        ("salario minimo",),
        {
            "title": "Salário mínimo — Constituição Federal, art. 7º, IV",
            "url": "https://www.planalto.gov.br/ccivil_03/constituicao/constituicao.htm",
            "snippet": "A Constituição garante um salário mínimo fixado em lei e nacionalmente unificado.",
            "reference": "Constituição Federal, art. 7º, IV",
            "detail": "O valor é reajustado todo ano, e alguns estados têm pisos regionais maiores (Lei Complementar nº 103/2000). Confirme o valor vigente em fonte oficial.",
        },
    ),
    (
        ("irrf", "imposto de renda"),
        {
            "title": "IRRF sobre salários — tabela progressiva mensal",
            "url": "https://www.gov.br/receitafederal/pt-br",
            "snippet": "O imposto de renda retido na fonte sobre salários segue a tabela progressiva mensal, com alíquotas que sobem por faixa de renda.",
            "reference": "Lei nº 7.713/1988 e tabela progressiva vigente (Receita Federal)",
            "detail": "Da base de cálculo saem a contribuição ao INSS e o valor por dependente (ou o desconto simplificado mensal). As faixas mudam por lei; confirme a tabela vigente no site da Receita Federal.",
        },
    ),
    (
        ("fgts", "fundo de garantia"),
        {
            "title": "FGTS — Fundo de Garantia do Tempo de Serviço",
            "url": "https://www.gov.br/fgts",
            "snippet": "O empregador deposita mensalmente 8% da remuneração do empregado em conta vinculada do FGTS.",
            "reference": "Lei nº 8.036/1990",
            "detail": "No contrato de aprendizagem a alíquota é de 2%.",
        },
    ),
    (
        ("inss", "previdencia", "contribuicao previdenciaria"),
        {
            "title": "Contribuição ao INSS — tabela progressiva",
            "url": "https://www.gov.br/inss",
            "snippet": "O desconto previdenciário do empregado segue alíquotas progressivas de 7,5% a 14% sobre o salário de contribuição.",
            "reference": "Lei nº 8.212/1991 e portaria interministerial anual",
            "detail": "Há um teto do salário de contribuição, reajustado todo ano.",
        },
    ),
    (
        ("13o", "decimo terceiro", "gratificacao natalina"),
        {
            "title": "13º salário (gratificação natalina)",
            "url": "https://www.planalto.gov.br/ccivil_03/leis/l4090.htm",
            "snippet": "O 13º equivale a 1/12 da remuneração por mês trabalhado no ano, pago em duas parcelas.",
            "reference": "Lei nº 4.090/1962 e Lei nº 4.749/1965",
            "detail": "A 1ª parcela vai até 30/11 e a 2ª até 20/12.",
        },
    ),
    (
        ("clt", "lei", "leis", "legislacao", "trabalhista"),
        {
            "title": "Consolidação das Leis do Trabalho (CLT)",
            "url": "https://www.planalto.gov.br/ccivil_03/decreto-lei/del5452.htm",
            "snippet": "A CLT (Decreto-Lei 5.452/1943) reúne as normas que regulam as relações de trabalho no Brasil.",
            "reference": "Decreto-Lei nº 5.452/1943",
        },
    ),
]


class WebSearch:
    """Responde perguntas gerais com uma fonte que a pessoa pode conferir."""

    TAVILY_ENDPOINT = "https://api.tavily.com/search"
    BCB_SERIES = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.{series}/dados"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.api_key = env_str("TAVILY_API_KEY")
        self.use_fallback = not self.api_key
        if self.use_fallback:
            logger.info("Sem TAVILY_API_KEY: busca livre desligada, só indicadores e base local.")
        self._transport = transport  # injetável nos testes (httpx.MockTransport)
        self._http: httpx.AsyncClient | None = None
        # A mesma pergunta não volta à internet a cada vez.
        self._indicators_cache = TTLCache(ttl=60 * 60)
        self._search_cache = TTLCache(ttl=15 * 60)

    def _client(self) -> httpx.AsyncClient:
        """Um cliente só, para reaproveitar as conexões."""
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=6.0, transport=self._transport)
        return self._http

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()

    async def search_with_citation(self, query: str) -> dict[str, Any]:
        """Resposta em texto (``data``) e as fontes (``evidence``)."""
        indicator = next((i for i in _INDICATORS if contains_any(query, i.terms)), None)
        if indicator:
            try:
                return await self._indicator(indicator, query)
            except _SOURCE_ERRORS as exc:
                logger.warning("Série %s do BCB falhou: %s", indicator.series, type(exc).__name__)
        if not self.use_fallback:
            try:
                if found := await self._tavily(query):
                    return found
            except _SOURCE_ERRORS as exc:
                logger.warning("Busca na Tavily falhou: %s", type(exc).__name__)
        if found := self._reference(query):
            return found
        if indicator:
            text = (
                f"Não consegui consultar no Banco Central: {indicator.label}. "
                f"Tente de novo em instantes ou veja a série {indicator.series} em {_SGS_SITE}."
            )
            return {"success": False, "data": text, "evidence": None}
        return {"success": False, "data": _NO_SEARCH, "evidence": None, "no_match": True}

    # --------------------------------------------------------------- indicadores
    @staticmethod
    def _window(query: str, monthly: bool, today: date) -> tuple[date, date]:
        """Intervalo a consultar: o período citado na pergunta ou o mais recente."""
        try:
            asked = parse_period(query, []).competencies
        except PeriodError:
            asked = ()
        if asked:
            first, last = asked[0], asked[-1]
            year, month = int(last[:4]), int(last[5:7])
            end = date(year, month, monthrange(year, month)[1])
            return date(int(first[:4]), int(first[5:7]), 1), min(end, today)
        # Termina hoje: a série da Selic já traz datas futuras, até a próxima reunião.
        return today - timedelta(days=120 if monthly else 30), today

    async def _indicator(self, indicator: _Indicator, query: str) -> dict[str, Any]:
        start, end = self._window(query, indicator.monthly, date.today())
        key = f"{indicator.series}:{start}:{end}"
        if cached := self._indicators_cache.get(key):
            return cached

        url = self.BCB_SERIES.format(series=indicator.series)
        params = {
            "formato": "json",
            "dataInicial": start.strftime("%d/%m/%Y"),
            "dataFinal": end.strftime("%d/%m/%Y"),
        }
        response = await self._client().get(url, params=params)
        response.raise_for_status()
        latest = response.json()[-1]

        value, day = indicator.format(latest["valor"]), latest["data"]
        when = f"em vigor em {day}"
        if indicator.monthly:
            when = f"referente a {format_competency(f'{day[6:]}-{day[3:5]}')}"
        title = f"Banco Central do Brasil — SGS, série {indicator.series}"
        link = str(response.url).replace("%2F", "/")  # as datas ficam legíveis
        source = {
            "title": title,
            "url": link,
            "snippet": f"{indicator.label}: {value}, {when}.",
        }
        found = {
            "success": True,
            "data": f"{indicator.label}: {value}, {when}.\n{indicator.about}\n\n"
            f"Fonte: {title} ({link})",
            "evidence": {"sources": [source], "query_type": "web"},
        }
        self._indicators_cache.set(key, found)
        return found

    # --------------------------------------------------------------- busca livre
    async def _tavily(self, query: str) -> dict[str, Any] | None:
        key = normalize(query)
        if cached := self._search_cache.get(key):
            return cached
        response = await self._client().post(
            self.TAVILY_ENDPOINT,
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={"query": query, "max_results": 5, "country": "brazil"},
        )
        response.raise_for_status()
        sources = [
            {"title": r["title"], "url": r["url"], "snippet": r["content"][:400]}
            for r in response.json()["results"]
            # Conteúdo de terceiros: fora o que tenta dar ordens ao chatbot e links estranhos.
            if r["url"].startswith(("https://", "http://"))
            and not looks_like_injection(f"{r['title']}\n{r['content']}")
        ]
        if not sources:
            return None

        lines = ["Encontrei na internet:"]
        lines += [f"\n{s['title']}\n{s['snippet']}\nFonte: {s['url']}" for s in sources[:3]]
        found = {
            "success": True,
            "data": "\n".join(lines),
            "evidence": {"sources": sources, "query_type": "web"},
        }
        self._search_cache.set(key, found)
        return found

    # ---------------------------------------------------------------- base local
    @staticmethod
    def _reference(query: str) -> dict[str, Any] | None:
        entry = next((entry for keys, entry in _REFERENCE if contains_any(query, keys)), None)
        if entry is None:
            return None
        lines = [entry["snippet"], f"Base legal: {entry['reference']}"]
        if "detail" in entry:
            lines.append(entry["detail"])
        source = {key: entry[key] for key in ("title", "url", "snippet")}
        return {
            "success": True,
            "data": "\n".join([*lines, "", f"Fonte: {entry['url']}"]),
            "evidence": {"sources": [source], "query_type": "web"},
            "note": _FALLBACK_NOTE,
        }
