"""O texto das respostas de folha: citação, comparações, rankings e pedidos sem resposta."""

import re
from pathlib import Path

import pandas as pd
import pytest

from app.core.agent import PayrollAgent
from app.tools.payroll_rag import MAX_EVIDENCE, PayrollRAG


@pytest.fixture
def rag(payroll_csv: str) -> PayrollRAG:
    return PayrollRAG(payroll_csv)


@pytest.fixture
def big_company(payroll_csv: str, tmp_path: Path) -> PayrollRAG:
    """300 funcionários com 6 meses cada, para exercitar os limites de tamanho."""
    months = pd.read_csv(payroll_csv)
    ana = months[months["employee_id"] == "E001"]
    frames = [ana.assign(employee_id=f"F{i:03d}", name=f"Pessoa Num{i:03d}") for i in range(300)]
    path = tmp_path / "payroll.csv"
    pd.concat(frames).to_csv(path, index=False)
    return PayrollRAG(path)


class TestCitation:
    """Toda resposta com dado da folha termina com a fonte, como pede o desafio."""

    @pytest.mark.parametrize(
        ("question", "citation"),
        [
            ("Quanto recebi (líquido) em maio/2025? (Ana Souza)", "Fonte: E001, 2025-05"),
            ("Total líquido de Ana Souza no 1º trimestre de 2025", "Fontes: E001, 2025-01..03"),
            ("Desconto de INSS do Bruno em jun/2025", "Fonte: E002, 2025-06"),
            ("Qual foi o maior bônus do Bruno?", "Fonte: E002, 2025-05"),
            ("Folha de maio/2025", "Fontes: E001, 2025-05; E002, 2025-05"),
            ("INSS da Ana em janeiro e março de 2025", "Fontes: E001, 2025-01, 2025-03"),
        ],
    )
    async def test_last_line(self, rag: PayrollRAG, question: str, citation: str):
        r = await rag.query(question)
        assert r["data"].splitlines()[-1] == citation

    async def test_no_data_no_citation(self, rag: PayrollRAG):
        r = await rag.query("Quanto a Ana recebeu em maio/2024?")
        assert r["success"] is False and r["evidence"] is None
        assert "Fonte" not in r["data"]
        assert "Janeiro/2025 a Junho/2025" in r["data"]  # diz o que existe


class TestValues:
    @pytest.mark.parametrize(
        ("question", "expected"),
        [
            ("Salário bruto da Ana em maio/2025", ["Salário bruto (soma dos proventos): R$ 9.850"]),
            ("Outros proventos do Bruno em abril/2025", ["Outros proventos: R$ 300,00"]),
            ("INSS e IRRF do Bruno em abril/2025", ["INSS: R$ 660,00", "IRRF: R$ 333,75"]),
            ("INSS e IRRF da Ana no 1º trimestre", ["Total de INSS: R$ 2.640", "Total de IRRF"]),
            ("Quando a Ana foi paga em maio e junho?", ["Maio/2025: pago em 28/05/2025"]),
            ("Total de bônus em 2025", ["Total de bônus (todos os funcionários): R$ 5.600,00"]),
        ],
    )
    async def test_requested_fields(self, rag: PayrollRAG, question: str, expected: list[str]):
        r = await rag.query(question)
        for text in expected:
            assert text in r["data"], r["data"]

    async def test_evidence_explains_the_number(self, rag: PayrollRAG):
        r = await rag.query("Quanto a Ana recebeu em maio/2025?")
        source = r["evidence"]["sources"][0]
        assert source["gross_pay"] - source["total_deductions"] == source["net_pay"] == 8418.75

    async def test_missing_months_are_reported(self, rag: PayrollRAG):
        r = await rag.query("Total da Ana de maio a agosto de 2025")
        assert "Meses considerados: 2 (sem dados em Julho/2025 a Agosto/2025)" in r["data"]


class TestComparison:
    async def test_two_people(self, rag: PayrollRAG):
        r = await rag.query("Compare o líquido da Ana e do Bruno em maio/2025")
        assert r["evidence"]["employee_ids"] == ["E001", "E002"]
        assert "Diferença de líquido: R$ 1.630,00 a mais para Ana Souza." in r["data"]

    async def test_equal_values(self, rag: PayrollRAG):
        r = await rag.query("Compare o bônus da Ana e do Bruno em maio/2025")
        assert "nenhuma, o valor é igual" in r["data"]

    async def test_joint_total(self, rag: PayrollRAG):
        r = await rag.query("Total líquido da Ana e do Bruno em maio/2025")
        assert "Total líquido de Ana Souza e Bruno Lima: R$ 15.207,50" in r["data"]
        assert "média por pessoa: R$ 7.603,75" in r["data"]
        assert "Diferença" not in r["data"]

    async def test_unknown_person_does_not_hide_the_other(self, rag: PayrollRAG):
        r = await rag.query("Compare a Ana e a Carla em maio/2025")
        assert r["success"] is True
        assert "R$ 8.418,75" in r["data"]
        assert "não encontrei Carla" in r["data"]


class TestRanking:
    async def test_quarter_compares_totals(self, rag: PayrollRAG):
        r = await rag.query("Quem recebeu mais no 1º trimestre de 2025?")
        assert "Ana Souza teve o maior total líquido no 1º trimestre de 2025" in r["data"]
        assert "R$ 23.221,25" in r["data"]
        assert r["evidence"]["employee_ids"] == ["E001"]

    async def test_who_received_less(self, rag: PayrollRAG):
        r = await rag.query("Quem recebeu menos em abril/2025?")
        assert "Bruno Lima teve o menor salário líquido" in r["data"]

    async def test_tie(self, rag: PayrollRAG):
        r = await rag.query("Quem ganhou mais bônus em maio/2025?")
        assert "Ana Souza e Bruno Lima tiveram o maior bônus" in r["data"]
        assert "R$ 1.200,00 cada" in r["data"]

    @pytest.mark.parametrize(
        ("question", "answer", "competencies"),
        [
            (
                "Qual mês teve a maior folha?",
                "Maio/2025 (2025-05) teve o maior total líquido em todo o período disponível",
                ["2025-05"],
            ),
            ("Qual foi a menor folha de 2025?", "Fevereiro/2025 (2025-02) teve", ["2025-02"]),
            ("Em qual mês pagamos mais bônus?", "de bônus em todo o período", ["2025-05"]),
            ("Em que mês a Ana e o Bruno receberam mais?", "somando Ana Souza e", ["2025-05"]),
        ],
    )
    async def test_best_month(
        self, rag: PayrollRAG, question: str, answer: str, competencies: list[str]
    ):
        # Antes, a resposta comparava os funcionários, e não os meses.
        r = await rag.query(question)
        assert answer in r["data"]
        assert r["evidence"]["competencies"] == competencies
        assert r["evidence"]["employee_ids"] == ["E001", "E002"]

    async def test_best_month_adds_everyone(self, rag: PayrollRAG):
        r = await rag.query("Qual mês teve a maior folha?")
        assert "somando todos os funcionários: R$ 15.207,50." in r["data"]

    async def test_best_value_is_not_the_best_month(self, rag: PayrollRAG):
        r = await rag.query("Qual foi o maior bônus e em que mês?")
        assert "O maior bônus foi de R$ 1.200,00" in r["data"]


class TestRefusals:
    """Sem saber de quem ou do que é a pergunta, não mostra o salário de ninguém."""

    @pytest.mark.parametrize(
        ("question", "message"),
        [
            ("Quanto recebi em maio/2025?", "De qual funcionário?"),
            ("Qual o meu salário?", "De qual funcionário?"),
            ("Líquido de E999 em maio/2025", "Funcionário E999 não encontrado"),
            ("Quanto o Burno recebeu em maio/2025?", "Você quis dizer Bruno Lima?"),
            ("salário de carlos em maio/2025", "Funcionário carlos não encontrado"),
            ("carlos em maio/2025", 'pergunte, por exemplo, "folha de maio/2025"'),
            ("líquido de ana santos em maio/2025", "Você quis dizer Ana Souza?"),
            ("Horas extras da Ana em maio/2025", "não registra horas extras"),
            ("Qual o CPF da Ana?", "não registra dados cadastrais"),
            ("Quanto a Ana recebeu em 13/2025?", "não é uma competência válida"),
            ("Qual o líquido?", "Não identifiquei o funcionário nem a competência"),
        ],
    )
    async def test_explains(self, rag: PayrollRAG, question: str, message: str):
        r = await rag.query(question)
        assert r["success"] is False and r["evidence"] is None
        assert message in r["data"]
        assert "R$" not in r["data"]


class TestLargePayroll:
    async def test_evidence_is_limited_but_totals_are_not(self, big_company: PayrollRAG):
        r = await big_company.query("Folha de maio/2025")
        evidence = r["evidence"]
        assert len(evidence["sources"]) == MAX_EVIDENCE
        assert evidence["total_records"] == 300 and evidence["truncated"] is True
        assert "Total (líquido): R$ 2.525.625,00" in r["data"]  # 300 x 8.418,75
        assert "e mais 276 funcionários" in r["data"]
        assert r["data"].endswith("e mais 294 registros")
        assert len(r["data"]) < 2_000

    async def test_long_ties_are_summarized(self, big_company: PayrollRAG):
        r = await big_company.query("Qual o maior bônus?")
        assert "e mais 292 registros" in r["data"]
        r = await big_company.query("Quem recebeu mais em maio/2025?")
        assert "e mais 292 funcionários tiveram" in r["data"]


class TestBrokenData:
    @pytest.mark.parametrize(
        ("old", "new"),
        [("net_pay", "liquido"), ("2025-05", "05/2025"), (".", None)],
        ids=["coluna faltando", "competência inválida", "arquivo ausente"],
    )
    async def test_says_so_instead_of_answering(
        self, payroll_csv: str, tmp_path: Path, old: str, new: str | None
    ):
        path = tmp_path / "payroll.csv"
        if new is not None:
            path.write_text(re.sub(old, new, Path(payroll_csv).read_text()))
        r = await PayrollRAG(path).query("Quanto a Ana recebeu em maio/2025?")
        assert r["success"] is False
        assert "Não consegui carregar" in r["data"]


class TestConversation:
    @pytest.fixture
    def agent(self, monkeypatch: pytest.MonkeyPatch) -> PayrollAgent:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        return PayrollAgent()

    async def _ask(self, agent: PayrollAgent, *messages: str) -> str:
        session_id, text = None, ""
        for message in messages:
            result = await agent.process_query(message, session_id)
            session_id, text = result["session_id"], result["response"]
        return text

    @pytest.mark.parametrize(
        ("messages", "citation"),
        [
            # A resposta a uma pergunta do chatbot completa o pedido original.
            (["Quanto recebi em maio/2025?", "Ana Souza"], "E001, 2025-05"),
            (["Quanto o Burno recebeu em maio/2025?", "Bruno"], "E002, 2025-05"),
            (["Quanto a Ana recebeu no trimestre?", "1º de 2025", "1º trimestre"], "2025-01..03"),
            (["Quem recebeu mais em maio/2025?", "E em junho?"], "E001, 2025-06"),
            (["INSS da Ana em maio/2025", "E o total?"], "E001, 2025-01..06"),
            (["Qual o maior bônus do Bruno?", "E em junho?"], "E002, 2025-06"),
            (["Qual mês teve a maior folha?", "E a menor?"], "Fevereiro/2025 (2025-02) teve o"),
            (["Qual mês teve a maior folha?", "E de descontos?"], "Abril/2025 (2025-04) teve o"),
        ],
    )
    async def test_follow_up(self, agent: PayrollAgent, messages: list[str], citation: str):
        assert citation in await self._ask(agent, *messages)

    @pytest.mark.parametrize("name", ["Carlos", "carlos"])
    async def test_unknown_person_in_follow_up(self, agent: PayrollAgent, name: str):
        text = await self._ask(agent, "Quanto a Ana recebeu em maio/2025?", f"E o {name}?")
        assert f"Funcionário {name} não encontrado" in text

    async def test_missing_field_in_follow_up(self, agent: PayrollAgent):
        text = await self._ask(agent, "Quanto a Ana recebeu em maio/2025?", "E as horas extras?")
        assert "não registra horas extras" in text

    async def test_goodbye_is_not_a_question(self, agent: PayrollAgent):
        text = await self._ask(
            agent, "Quanto a Ana recebeu em maio/2025?", "Então obrigado, Claude!"
        )
        assert "não encontrado" not in text
