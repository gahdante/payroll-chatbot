"""O que o chatbot entende da pergunta: períodos, funcionários e métricas."""

import pytest

from app.tools.employees import EmployeeDirectory
from app.tools.payroll_rag import PayrollRAG
from app.tools.periods import PeriodError, compact_months, in_period, parse_period, period_label
from app.tools.vocabulary import ROLE_OF, ROLES

# Folha com dados de jan/2025 a jun/2025, como a do desafio.
AVAILABLE = [f"2025-{m:02d}" for m in range(1, 7)]


class TestPeriods:
    @pytest.mark.parametrize(
        "text",
        [
            "maio/2025", "maio/25", "maio de 2025", "maio de 25", "maio 2025", "maio 25",
            "MAIO/2025", "mai/2025", "mai/25", "mai 2025", "mai.25", "mai", "maio",
            "2025-05", "2025/05", "202505", "05/2025", "5/2025", "05-2025", "05/25",
            "28/05/2025", "28/05/25", "2025-05-28", "28/05", "28 de maio de 2025",
        ],
    )  # fmt: skip
    def test_same_month_in_many_formats(self, text: str):
        assert parse_period(f"Quanto a Ana recebeu em {text}?", AVAILABLE).competencies == (
            "2025-05",
        )

    @pytest.mark.parametrize("text", ["maio/24", "mai/24", "05/24", "maio de 24", "maio/2024"])
    def test_two_digit_year_is_not_ignored(self, text: str):
        # Antes, "maio/24" respondia com o valor de maio/2025.
        assert parse_period(text, AVAILABLE).competencies == ("2024-05",)

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("1º trimestre de 2025", "2025-01..03"),
            ("primeiro trimestre", "2025-01..03"),
            ("1º tri/25", "2025-01..03"),
            ("1T25", "2025-01..03"),
            ("1T de 2025", "2025-01..03"),
            ("T1 2025", "2025-01..03"),
            ("Q2/25", "2025-04..06"),
            ("1º e 2º trimestre de 2025", "2025-01..06"),
            ("1º e 3º trimestre de 2025", "2025-01..03, 2025-07..09"),
            ("1º ao 3º trimestre de 2025", "2025-01..09"),
            ("2º semestre de 2024", "2024-07..12"),
            ("2S24", "2024-07..12"),
            ("último trimestre", "2025-04..06"),
            ("trimestre mais recente", "2025-04..06"),
            ("último mês", "2025-06"),
            ("últimos 3 meses", "2025-04..06"),
            ("últimos dois trimestres", "2025-01..06"),
            ("de janeiro a março de 2025", "2025-01..03"),
            ("jan a mar de 2025", "2025-01..03"),
            ("jan/25 a mar/25", "2025-01..03"),
            ("jan/2025 - mar/2025", "2025-01..03"),
            ("entre janeiro e março", "2025-01..03"),
            ("maio e junho de 2025", "2025-05..06"),
            ("jan, fev e mar", "2025-01..03"),
            ("novembro a fevereiro de 2025", "2024-11..2025-02"),
            ("desde abril", "2025-04..06"),
            ("até fevereiro", "2025-01..02"),
            ("em 2025", "2025-01..12"),
            ("de 2023 a 2025", "2023-01..2025-12"),
        ],
    )
    def test_periods(self, text: str, expected: str):
        assert compact_months(parse_period(text, AVAILABLE).competencies) == expected

    @pytest.mark.parametrize(
        "text",
        [
            "Quanto é 1/3 de férias?",
            "Como funciona a escala 12/36?",
            "Quem recebeu mais de 2000 reais?",
            "Quem recebeu R$ 2025?",
            "Ganhei dez reais",
            "Vou set de novo",
            "Qual o maior bônus?",
            "nos últimos meses",
        ],
    )
    def test_not_a_period(self, text: str):
        assert parse_period(text, AVAILABLE).competencies == ()

    def test_two_months_are_not_a_range(self):
        # O "a" de "a Ana" não é o "a" de "janeiro a março".
        period = parse_period("Em janeiro a Ana recebeu mais que em março?", AVAILABLE)
        assert period.competencies == ("2025-01", "2025-03")

    def test_missing_year_uses_latest_month_with_data(self):
        available = [f"2024-{m:02d}" for m in range(7, 13)] + AVAILABLE
        assert parse_period("em dezembro", available).competencies == ("2024-12",)
        assert parse_period("em maio", available).competencies == ("2025-05",)
        assert parse_period("em maio", available).year_inferred

    @pytest.mark.parametrize(
        ("text", "message"),
        [
            ("13/2025", "não é uma competência válida"),
            ("2025-00", "não é uma competência válida"),
            ("no trimestre", "Qual trimestre"),
            ("5º trimestre de 2025", "quatro trimestres"),
            ("3º semestre", "dois semestres"),
            ("último trimestre de 2020", "Não há dados de folha de 2020"),
        ],
    )
    def test_errors_say_what_to_do(self, text: str, message: str):
        with pytest.raises(PeriodError, match=message):
            parse_period(text, AVAILABLE)

    def test_labels(self):
        assert period_label(AVAILABLE[:3]) == "1º trimestre de 2025"
        assert period_label(AVAILABLE) == "1º semestre de 2025"
        assert period_label(["2025-01", "2025-03"]) == "Janeiro/2025 e Março/2025"
        assert in_period(["2025-05"]) == "em Maio/2025"
        assert in_period(AVAILABLE[:3]) == "no 1º trimestre de 2025"


STAFF = {
    "E001": "Ana Souza",
    "E002": "Bruno Lima",
    "E003": "Ana Araújo",
    "E004": "Marco Túlio Reis",
    "E005": "José Costa e Silva",
    "E006": "Maria Clara Dias",
    "E007": "Clara Nunes",
    "E008": "João Silva",
    "E009": "João Silva",
}


@pytest.fixture(scope="module")
def staff() -> EmployeeDirectory:
    return EmployeeDirectory(STAFF.items())


class TestEmployees:
    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            ("Quanto a Ana Souza recebeu em maio?", ["E001"]),
            ("quanto a ana araujo recebeu?", ["E003"]),
            ("LÍQUIDO DO BRUNO EM MAIO", ["E002"]),
            ("Líquido do Lima em maio", ["E002"]),
            ("Quanto o senhor Lima recebeu?", ["E002"]),
            ("Líquido de E001 em maio", ["E001"]),
            ("e002 em maio", ["E002"]),
            ("Compare Ana Souza e Bruno em maio", ["E001", "E002"]),
            ("Ana Araújo e Ana Souza", ["E003", "E001"]),
            ("Bônus de José Costa e Silva", ["E005"]),
            ("INSS da Maria Clara em maio", ["E006"]),
            ("INSS da Clara Nunes em maio", ["E007"]),
            ("Quanto o Marco recebeu em março?", ["E004"]),
            ("Holerite do João Silva (E009)", ["E009"]),
            ("marco em maio/2025", ["E004"]),
            ("inss da maria dias em maio", ["E006"]),  # "dias" também é uma palavra comum
            ("Vale refeição da Clara Nunes", ["E007"]),
            ("bruno vale refeição maio/2025", ["E002"]),
            # Grafias do mesmo nome
            ("Líquido da Anna Sousa", ["E001"]),
            ("Líquido do Brunno", ["E002"]),
        ],
    )
    def test_found(self, staff: EmployeeDirectory, query: str, expected: list[str]):
        found = staff.find(query)
        assert found.employees == expected
        assert not found.candidates and found.unknown is None

    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            ("Quanto a Ana recebeu?", ["E001", "E003"]),
            ("Quanto o João Silva recebeu?", ["E008", "E009"]),  # homônimos
        ],
    )
    def test_ambiguous(self, staff: EmployeeDirectory, query: str, expected: list[str]):
        assert staff.find(query).candidates == expected

    @pytest.mark.parametrize(
        ("query", "unknown"),
        [
            ("Quanto a Carla recebeu em maio?", "Carla"),
            ("quanto a carla recebeu em maio?", "carla"),
            ("Carla recebeu quanto em maio?", "Carla"),
            ("Líquido de E999 em maio", "E999"),
            # Sobrenome ou primeiro nome igual não basta: é outra pessoa.
            ("Quanto a Carla Souza recebeu?", "Carla Souza"),
            ("quanto a carla souza recebeu?", "carla souza"),
            ("Quanto a Ana Pereira recebeu?", "Ana Pereira"),
            ("quanto ana pereira recebeu?", "ana pereira"),
            ("Quanto a Ana Lima recebeu?", "Ana Lima"),
            ("líquido de ana santos em maio", "ana santos"),
            ("salário da ana paula foi quanto em maio?", "ana paula"),
            # Sobrenomes que também são palavras das perguntas.
            ("Líquido da Ana Dias em maio", "Ana Dias"),
            ("holerite da ana campos de maio", "ana campos"),
            ("Salário de Ana Vale em maio", "Ana Vale"),
        ],
    )
    def test_someone_else_is_never_shown(self, staff: EmployeeDirectory, query: str, unknown: str):
        found = staff.find(query)
        assert found.employees == [] and found.candidates == []
        assert found.unknown == unknown

    @pytest.mark.parametrize(
        "query",
        [
            "salário de carlos em maio/2025",
            "o salário de carlos foi quanto em maio/2025?",
            "média salarial de carlos em 2025",
            "em maio/2025, qual o líquido do carlos?",
            "bônus de maio/2025 do carlos",
            "salário da minha colega carlos em maio",
            "me fala do carlos em maio/2025",
            "você sabe quanto foi pago para o carlos em maio de 2025?",
            "você sabe me dizer quanto recebeu o carlos em maio de 2025?",
            "quanto recebeu carlos em maio?",
            "quanto carlos vai receber em junho?",
            "o carlos, quanto recebeu em maio?",
            "e o carlos?",
            # Pedidos curtos, como em uma busca
            "carlos maio/2025",
            "carlos: maio/2025",
            "carlos inss maio/2025",
            "holerite carlos maio/2025",
            "líquido maio/2025 carlos",
            "compare o carlos em maio e junho",
            "compare carlos e fernanda em maio/2025",
            "SALÁRIO DE CARLOS EM MAIO/2025",
            "Salário De Carlos Em Maio/2025",
        ],
    )
    def test_outsider_without_the_help_of_capitals(self, staff: EmployeeDirectory, query: str):
        # Antes, estas perguntas mostravam o salário de todos os funcionários.
        found = staff.find(query)
        assert found.employees == [] and found.candidates == []
        assert found.unknown is not None and found.unknown.lower() == "carlos"

    @pytest.mark.parametrize(
        ("query", "unknown"),
        [
            ("salário de joão pedro da rocha em maio", "joão pedro da rocha"),
            ("salário da dona célia em maio", "célia"),
            # Terminam como um verbo ou um advérbio, mas são nomes.
            ("salário de osmar em maio", "osmar"),
            ("salário de clemente em maio", "clemente"),
            ("salário da conceição em maio", "conceição"),
        ],
    )
    def test_whole_name_of_an_outsider(self, staff: EmployeeDirectory, query: str, unknown: str):
        assert staff.find(query).unknown == unknown

    @pytest.mark.parametrize(
        "query",
        [
            "ana souza e carlos em maio/2025",
            "carlos e ana souza em maio/2025",
            "compare a ana souza com o carlos em maio/2025",
            "ana souza recebeu mais ou o carlos recebeu mais?",
        ],
    )
    def test_outsider_beside_an_employee(self, staff: EmployeeDirectory, query: str):
        found = staff.find(query)
        assert (found.employees, found.unknown) == (["E001"], "carlos")

    @pytest.mark.parametrize(
        "query",
        [
            "Qual a folha de março/2025?",
            "Qual a folha de Marco/2025?",
            "Quanto foi gasto em maio?",
            "Quantos dias de férias eu tenho?",
            "Cite a fonte",
            "Quantas horas extras por semana posso fazer?",
            "Quem recebeu mais em maio?",
            "Quanto De Vale Refeição Em Maio?",
            # Palavras de fora do vocabulário que não estão no lugar de um nome.
            "beleza, e a folha de maio/2025?",
            "maravilha! agora a folha de junho/2025",
            "Estou iniciando no RH e gostaria da folha de maio/2025",
            "Peço que informe o total pago em maio/2025 para conferência",
            "Verificar descontos de maio/2025",
            "checar inss maio/2025",
            "manda aê a folha maio/2025 rapidinho",
            "Por favor, quero ver a prévia de maio/2025 de todos os funcionários da empresa",
            "total liq. maio/2025",
            "apuração de maio/2025",
            "Quem lidera em bônus em 2025?",
            "Que feriado cai em maio?",
        ],
    )
    def test_nobody_mentioned(self, staff: EmployeeDirectory, query: str):
        found = staff.find(query)
        assert (found.employees, found.candidates, found.unknown) == ([], [], None)

    def test_marco_is_someone_even_if_not_an_employee(self):
        staff = EmployeeDirectory([("E001", "Ana Souza")])
        assert staff.find("quanto marco recebeu em maio?").unknown == "marco"
        assert staff.find("quanto foi pago em marco?").unknown is None

    def test_each_word_has_a_single_role(self):
        assert len(ROLE_OF) == sum(len(words) for words in ROLES.values())

    def test_labels_separate_homonyms(self, staff: EmployeeDirectory):
        assert staff.label("E001") == "Ana Souza"
        assert staff.label("E008") == "João Silva (E008)"

    def test_suggestions(self, staff: EmployeeDirectory):
        assert staff.find("Quanto o Burno recebeu?").suggestions == ["E002"]
        assert staff.find("holerite do burno em maio").suggestions == ["E002"]


class TestMetrics:
    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            ("desconto de INSS", ["inss"]),
            ("INSS e IRRF", ["inss", "irrf"]),
            ("INSS e total de descontos", ["inss", "deductions"]),
            ("quanto recebeu de bônus", ["bonus"]),
            ("INSS e líquido", ["inss", "net_pay"]),
            ("outros proventos", ["other_earnings"]),
            ("salário bruto", ["gross"]),
            ("holerite com INSS", ["full"]),
            ("quanto recebeu", ["net_pay"]),
            # Hífen, plural e outros nomes da mesma verba
            ("salário-base", ["base_salary"]),
            ("vale-transporte", ["benefits"]),
            ("vales-refeição", ["benefits"]),
            ("quanto pagou de IR", ["irrf"]),
            ("IRPF", ["irrf"]),
            ("gratificações", ["bonus"]),
            ("quanto descontaram", ["deductions"]),
            ("contracheques", ["full"]),
        ],
    )
    def test_metrics(self, query: str, expected: list[str]):
        assert PayrollRAG._detect_metrics(query) == expected
