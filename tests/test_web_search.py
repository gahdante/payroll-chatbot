"""Indicadores do Banco Central, busca livre e o que acontece quando elas falham."""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.tools.web_search import WebSearch


def _bcb(requests: list[httpx.Request], day: str, value: str) -> WebSearch:
    """WebSearch com um Banco Central falso, que responde sempre o mesmo valor."""

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[{"data": day, "valor": value}])

    return WebSearch(transport=httpx.MockTransport(handler))


class TestIndicators:
    @pytest.mark.parametrize(
        ("question", "day", "value", "expected"),
        [
            ("Qual o salário mínimo?", "01/12/2026", "1621.00", "R$ 1.621,00, referente a Dez"),
            ("Cotação do dólar hoje", "23/12/2026", "5.6568", "R$ 5,6568, em vigor em 23/12/2026"),
            ("Quanto está a inflação?", "01/11/2026", "4.82", "4,82% em 12 meses, referente a Nov"),
            ("Qual a taxa do CDI?", "23/12/2026", "13.65", "13,65% ao ano, em vigor"),
        ],
    )
    async def test_value_and_date(self, question: str, day: str, value: str, expected: str):
        r = await _bcb([], day, value).search_with_citation(question)
        assert expected in r["data"]
        assert "Fonte: Banco Central do Brasil" in r["data"]
        assert r["evidence"]["sources"][0]["url"].startswith("https://api.bcb.gov.br/")

    async def test_period_in_the_question(self):
        requests: list[httpx.Request] = []
        await _bcb(requests, "31/05/2025", "14.75").search_with_citation("Selic em maio/2025")
        params = requests[0].url.params
        assert (params["dataInicial"], params["dataFinal"]) == ("01/05/2025", "31/05/2025")

    async def test_repeated_question_uses_the_cache(self):
        requests: list[httpx.Request] = []
        ws = _bcb(requests, "23/12/2026", "13.75")
        for question in ("Qual a Selic?", "Taxa Selic de hoje", "Qual a Selic em maio/2025?"):
            await ws.search_with_citation(question)
        assert len(requests) == 2  # as duas primeiras são a mesma consulta

    @pytest.mark.parametrize("body", ["[]", "{}", "<html>", '[{"data": "x", "valor": "abc"}]'])
    async def test_strange_answer_is_not_shown(self, body: str):
        ws = WebSearch(transport=httpx.MockTransport(lambda _: httpx.Response(200, text=body)))
        r = await ws.search_with_citation("Cotação do dólar hoje")
        assert r["success"] is False
        assert "Não consegui consultar no Banco Central" in r["data"]


class TestFreeSearch:
    @pytest.fixture
    def tavily(self, monkeypatch: pytest.MonkeyPatch) -> Callable[..., WebSearch]:
        monkeypatch.setenv("TAVILY_API_KEY", "tvly-teste")

        def make(status: int, results: list[dict[str, Any]], seen: list[httpx.Request]):
            def handler(request: httpx.Request) -> httpx.Response:
                seen.append(request)
                return httpx.Response(status, json={"results": results})

            return WebSearch(transport=httpx.MockTransport(handler))

        return make

    async def test_results_are_cited(self, tavily: Callable[..., WebSearch]):
        seen: list[httpx.Request] = []
        result = {"title": "eSocial", "url": "https://www.gov.br/esocial", "content": "Novidades."}
        ws = tavily(200, [result], seen)
        r = await ws.search_with_citation("Pesquise novidades do eSocial")
        assert "Fonte: https://www.gov.br/esocial" in r["data"]
        assert r["evidence"]["sources"][0]["title"] == "eSocial"
        assert "note" not in r
        assert seen[0].headers["authorization"] == "Bearer tvly-teste"
        assert json.loads(seen[0].content)["query"] == "Pesquise novidades do eSocial"

    @pytest.mark.parametrize("status", [200, 401, 429, 500])
    async def test_falls_back_to_the_local_base(
        self, tavily: Callable[..., WebSearch], status: int
    ):
        r = await tavily(status, [], []).search_with_citation("Como funciona o aviso prévio?")
        assert "Lei nº 12.506/2011" in r["data"]
        assert "pode estar desatualizada" in r["note"]

    async def test_without_key_an_unknown_topic_is_not_invented(self):
        r = await WebSearch().search_with_citation("Pesquise a previsão do tempo")
        assert r["success"] is False and r["evidence"] is None
        assert "TAVILY_API_KEY" in r["data"]
