"""Vocabulário das perguntas sobre a folha.

Termos em minúsculas e sem acento, comparados como palavra inteira (ver ``utils.text``).
"""

import re

from ..utils.text import normalize
from .periods import MONTH_ABBR, MONTH_NAMES

AGGREGATE_TERMS = ("total", "soma", "some", "somar", "somado", "media", "medio", "acumulado")
MAX_TERMS = ("maior", "maiores", "mais alto", "mais alta", "maximo", "maxima")
MIN_TERMS = ("menor", "menores", "mais baixo", "mais baixa", "minimo", "minima")

# "Quem recebeu mais?", "quem mais recebeu?", mas não "quem recebeu mais de 5 mil?".
_VERB = r"(?:receb\w+|ganh\w+|pag\w+|descont\w+|teve)"
MORE_RE = re.compile(
    rf"\b{_VERB}\s+(?:o\s+)?mais\b(?!\s+d[eo]\s+(?:que|r\$|\d))|\bmais\s+{_VERB}\b"
)
LESS_RE = re.compile(
    rf"\b{_VERB}\s+(?:o\s+)?menos\b(?!\s+d[eo]\s+(?:que|r\$|\d))|\bmenos\s+{_VERB}\b"
)

# "Quanto recebi?" só faz sentido sabendo quem pergunta.
FIRST_PERSON_RE = re.compile(r"\b(?:eu|meu|minha|meus|minhas|recebi|ganhei|paguei|recebo|ganho)\b")

# Em ordem de prioridade: a primeira métrica citada na lista é a principal.
METRIC_TERMS: list[tuple[str, tuple[str, ...]]] = [
    ("inss", ("inss",)),
    ("irrf", ("irrf", "imposto de renda")),
    ("bonus", ("bonus", "bonificacao")),
    ("other_deductions", ("outros descontos", "outro desconto")),
    ("deductions", ("desconto", "descontos")),
    (
        "benefits",
        (
            "beneficio",
            "beneficios",
            "vt",
            "vr",
            "vale transporte",
            "vale refeicao",
            "vale alimentacao",
        ),
    ),
    ("other_earnings", ("outros proventos", "outros ganhos", "outros rendimentos")),
    ("gross", ("bruto", "bruta", "proventos", "total de ganhos")),
    (
        "full",
        (
            "holerite",
            "contracheque",
            "detalhado",
            "detalhada",
            "detalhes",
            "detalhamento",
            "completo",
            "discriminado",
        ),
    ),
    ("base_salary", ("salario base",)),
    (
        "payment_date",
        ("quando", "foi pago", "foi paga", "data de pagamento", "data do pagamento", "que dia"),
    ),
    ("net_pay", ("liquido", "recebi", "recebeu", "receber")),
]

# Verbas comuns em outras folhas, mas sem coluna nesta. Sem esta lista, "hora extra da
# Ana em maio" seria respondido com o salário líquido.
MISSING_FIELDS: dict[str, tuple[str, ...]] = {
    "horas extras": ("hora extra", "horas extras", "banco de horas"),
    "comissão": ("comissao", "comissoes"),
    "adicional noturno": ("adicional noturno",),
    "insalubridade ou periculosidade": ("insalubridade", "periculosidade"),
    "PLR": ("plr", "participacao nos lucros"),
    "plano de saúde": ("plano de saude", "convenio medico"),
    "pensão alimentícia": ("pensao", "pensao alimenticia"),
    "empréstimo consignado": ("consignado", "emprestimo"),
    "FGTS": ("fgts",),
    "férias": ("ferias",),
    "13º salário": ("13o", "decimo terceiro"),
    "dados cadastrais": (
        "cpf",
        "rg",
        "cargo",
        "funcao",
        "endereco",
        "telefone",
        "email",
        "e mail",
        "data de nascimento",
        "data de admissao",
        "conta bancaria",
    ),
}


def _words(*term_groups: tuple[str, ...]) -> set[str]:
    return {word for terms in term_groups for term in terms for word in normalize(term).split()}


# Palavras da folha: sozinhas, não são nome de gente nem fazem uma pergunta completa.
PAYROLL_WORDS = frozenset(
    _words(AGGREGATE_TERMS, MAX_TERMS, MIN_TERMS, *(terms for _, terms in METRIC_TERMS))
    | set(MONTH_NAMES)
    | set(MONTH_ABBR)
    | {"trimestre", "trimestres", "semestre", "semestres", "tri", "ultimo", "ultima", "ultimos"}
    | {"ultimas", "recente", "mes", "meses", "ano", "anos", "dias", "fonte", "fontes", "campos"}
)
_LINKING_WORDS = frozenset({
    "e", "a", "o", "as", "os", "ao", "aos", "de", "da", "do", "das", "dos", "em", "no", "na",
    "nos", "nas", "um", "uma", "para", "pra", "por", "com", "que", "qual", "quais", "quanto",
    "quanta", "quantos", "quantas", "como", "foi", "era", "entao", "agora", "tambem", "ai",
    "dele", "dela", "desse", "dessa", "esse", "essa", "isso", "ja", "so", "me", "mostra",
    "mostre", "diga", "diz", "traga", "traz", "favor", "mesmo", "mesma", "desde", "ate", "entre",
    "sou", "eu", "meu", "minha", "nome", "aqui",
})  # fmt: skip
# Um fragmento ("E em junho?", "O INSS?", "Bruno") só tem estas palavras, números e nomes.
FRAGMENT_WORDS = PAYROLL_WORDS | _LINKING_WORDS

# Palavras que não são nome de funcionário, mesmo com inicial maiúscula ou logo antes de
# um sobrenome ("Compare Souza e Lima", "o senhor Lima").
KNOWN_WORDS = FRAGMENT_WORDS | {
    # empresa e folha
    "folha", "empresa", "pagamento", "pagamentos", "valor", "valores", "competencia", "periodo",
    "funcionario", "funcionaria", "funcionarios", "colaborador", "colaboradora", "empregado",
    "empregada", "pessoa", "pessoal", "equipe", "setor", "time", "matricula", "gasto", "gastos",
    "custo", "custos", "despesa", "despesas", "deposito", "reajuste", "aumento", "diferenca",
    "historico", "resumo", "relatorio", "lista", "registro", "registros", "dados", "imposto",
    "impostos", "encargos", "remuneracao", "rendimento", "ganho", "ganhos", "salarios",
    "salarial", "auxilio", "creche", "plano", "saude", "adicional", "noturno", "hora", "horas",
    "extra", "extras", "comissao", "pensao", "vale",
    # legislação e economia
    "selic", "copom", "brasil", "governo", "receita", "federal", "banco", "central", "lei",
    "clt", "fgts", "ferias", "rescisao", "aviso", "previo", "previdencia", "aliquota", "teto",
    "dolar", "ipca", "inflacao", "internet", "google", "web",
    # tempo
    "primeiro", "segundo", "terceiro", "quarto", "proximo", "proxima", "passado", "passada",
    "atual", "hoje", "ontem", "amanha", "semana", "quinzena",
    # pronomes, ligações e tratamento
    "quem", "quando", "onde", "cada", "todos", "todas", "alguem", "ninguem", "mundo", "ele",
    "ela", "eles", "elas", "voce", "voces", "nos", "ou", "mas", "mais", "menos", "sem", "sobre",
    "pelo", "pela", "pro", "se", "senhor", "senhora", "sr", "sra", "dona", "seu", "sua", "dr",
    "dra", "sobrenome", "colega", "obrigado", "obrigada", "ola", "oi", "bom", "boa", "dia",
    "tarde", "noite", "sim", "nao", "ok", "tudo", "bem", "reais",
    # verbos de pedido e de pagamento
    "compare", "comparar", "compara", "mostrar", "liste", "listar", "veja", "ver", "dizer",
    "trazer", "informe", "informar", "calcule", "calcular", "busque", "buscar", "consulte",
    "consultar", "consulta", "quero", "queria", "preciso", "gostaria", "poderia", "pode",
    "posso", "saber", "detalhe", "explique", "resuma", "verifique", "confira", "exiba", "envie",
    "passe", "altere", "mude", "ganhou", "ganha", "ganham", "ganharam", "recebe", "recebem",
    "receberam", "pagou", "pagaram", "paga", "descontou", "descontaram", "teve", "tem", "ter",
    "sao", "ser", "esta", "estao", "foram", "nunca", "sempre", "ainda", "apenas", "somente",
}  # fmt: skip
