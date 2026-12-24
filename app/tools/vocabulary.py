"""Vocabulário das perguntas sobre a folha.

Termos em minúsculas e sem acento, comparados como palavra inteira (ver ``utils.text``).
"""

import re

from ..utils.text import normalize
from .periods import MONTH_ABBR, MONTH_NAMES

AGGREGATE_TERMS = (
    "total", "soma", "some", "somar", "somado", "somados", "juntos", "juntas", "media", "medio",
    "acumulado",
)  # fmt: skip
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

# "Qual mês teve a maior folha?" compara os totais dos meses. "Qual o maior bônus, e em que mês?"
# continua sendo sobre o maior valor.
_MOST = r"(?:maior|menor|mais|menos)\b"
BY_MONTH_RE = re.compile(
    rf"\b(?:qual|que)\s+(?:foi\s+)?(?:o\s+)?mes\b.*\b{_MOST}"
    rf"|\bmes\s+(?:com|de)\s+(?:[oa]\s+)?{_MOST}"
    r"|\b(?:maior|menor)\s+folha\b"
)

# "Quanto recebi?" só faz sentido sabendo quem pergunta. "Eu preciso da folha de todos" e "meu nome
# é..." não são perguntas sobre o próprio salário.
FIRST_PERSON_RE = re.compile(
    r"\b(?:recebi|ganhei|tirei|paguei|recebo|ganho)\b"
    r"|\beu\s+(?:vou|devo|tive|tenho|tinha|fui)\b"
    r"|\bme\s+(?:pagaram|descontaram|depositaram)\b"
    # "pagaram pra mim", mas não "traz pra mim a folha"
    r"|\b(?:pagou|pagaram|pago|descontou|descontaram|depositaram|caiu|entrou|sobrou)\s+"
    r"(?:\w+\s+){0,3}(?:de|para|pra)\s+mim\b"
    r"|\b(?:meu|minha)s?\s+(?:\w+\s+)?(?:salario|holerite|contracheque|folha|pagamento|liquido|bruto"
    r"|bonus|desconto|beneficio|inss|irrf|ir|vale|vt|vr|remuneracao|conta|ganho)s?\b"
    r"|\b(?:meu|minha)s?\W*$"  # "e o meu?"
)

# "Sou a Ana Souza": as próximas perguntas sobre "o meu salário" são dela. Procurado no texto já sem
# os nomes, que deixam espaços no lugar.
INTRODUCTION_RE = re.compile(r"\b(?:sou|me\s+chamo|(?:meu\s+nome|aqui)\s+e)(?:\s+[ao])?\s{3,}")

# Em ordem de prioridade: a primeira métrica citada na lista é a principal.
METRIC_TERMS: list[tuple[str, tuple[str, ...]]] = [
    ("inss", ("inss",)),
    # "IR" só com uma preposição ou outra verba ao lado: sozinho, também é o verbo.
    (
        "irrf",
        (
            "irrf",
            "irpf",
            "imposto de renda",
            "de ir",
            "do ir",
            "o ir",
            "ir da",
            "ir do",
            "inss e ir",
            "ir e inss",
        ),
    ),
    ("bonus", ("bonus", "bonificacao", "bonificacoes", "gratificacao", "gratificacoes")),
    ("other_deductions", ("outros descontos", "outro desconto")),
    ("deductions", ("desconto", "descontos", "descontou", "descontaram", "descontado")),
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

# Papel de cada palavra na frase. "carlos", em "salário de carlos em maio", só pode ser alguém
# por causa das palavras em volta (ver ``employees``).
ROLES: dict[str, frozenset[str]] = {
    # verba: "salário de X"
    "n": frozenset({
        "salario", "salarios", "liquido", "bruto", "inss", "irrf", "ir", "bonus", "beneficio",
        "beneficios", "desconto", "descontos", "holerite", "holerites", "contracheque", "vt", "vr",
        "total", "folha", "pagamento", "pagamentos", "valor", "valores", "remuneracao",
        "vencimento", "vencimentos", "ganhos", "proventos", "rendimentos", "deposito", "recibo",
        "demonstrativo", "extrato", "historico", "renda", "refeicao", "transporte", "alimentacao",
        "media", "soma", "conta", "encargo", "encargos", "salarial", "salariais",
    }),
    # período: "X maio/2025"
    "p": frozenset(MONTH_NAMES) | frozenset(MONTH_ABBR) | {
        "mes", "ano", "trimestre", "semestre", "ultimo", "ultima", "ultimos", "ultimas",
        "primeiro", "segundo", "terceiro", "quarto", "competencia",
    },
    # receber: "X recebeu", "recebeu X"
    "r": frozenset({
        "recebeu", "recebe", "recebia", "recebera", "receberia", "receberam", "ganhou", "ganha",
        "ganhava", "ganharam", "tirou", "tira", "levou", "leva", "faturou", "embolsou",
    }),
    # outros verbos de quem recebe: "X teve"
    "v": frozenset({
        "teve", "tem", "tinha", "tiveram", "pagou", "paga", "vai", "deve", "costuma",
    }),
    # pagar: "pago para X"
    "g": frozenset({
        "pago", "pagaram", "pagamos", "entrou", "sobrou", "caiu", "depositado", "depositaram",
        "transferido", "repassado", "recebido", "ganho", "custou", "custa",
    }),
    # descontar: "descontaram de X"
    "G": frozenset({"descontou", "descontaram", "descontado"}),
    # pedido: "compare X"
    "k": frozenset({
        "compare", "comparar", "compara", "mostre", "mostra", "mostrar", "veja", "ver", "traga",
        "traz", "busque", "buscar", "consulte", "consultar", "liste", "listar", "puxa",
    }),
    # tratamento: "a dona X"
    "t": frozenset({
        "senhor", "senhora", "sr", "sra", "dona", "seu", "dr", "dra", "funcionario", "funcionaria",
        "colaborador", "colaboradora", "empregado", "empregada", "colega", "meu", "minha",
    }),
    # sobrenomes que também são palavras das perguntas: só contam ao lado de outro nome
    "s": frozenset({"dias", "campos", "pessoa", "vale", "fontes", "brasil", "nascimento"}),
    "d": frozenset({"de", "dos", "das"}),
    "D": frozenset({"do", "da"}),
    "a": frozenset({"o", "a", "os", "as"}),
    "e": frozenset({"e", "ou"}),
    "c": frozenset({"com"}),
    "f": frozenset({"para", "pra", "pro", "ao", "por", "pelo", "pela"}),
    "m": frozenset({
        "em", "no", "na", "nos", "nas", "referente", "relativo", "durante", "desde", "ate", "entre",
    }),
    # assunto: "informações sobre X"
    "u": frozenset({"sobre"}),
    "b": frozenset({"foi", "era", "esta", "estava", "deu", "sera", "seria"}),
    "q": frozenset({"que", "qual", "quais", "quantos", "quantas"}),
    # alguém citado antes: "ele recebeu", "o bônus dela", "essa pessoa", "desse funcionário"
    "P": frozenset({"ele", "ela", "eles", "elas"}),
    "O": frozenset({"dele", "dela", "deles", "delas"}),
    "h": frozenset({"esse", "essa", "aquele", "aquela"}),
    "H": frozenset({"desse", "dessa", "daquele", "daquela"}),
    "R": frozenset({"receber", "ganhar"}),
    "Q": frozenset({"quando", "onde", "como", "quem"}),
}  # fmt: skip
ROLE_OF = {word: role for role, words in ROLES.items() for word in words}

# Palavras que não são nome de funcionário, mesmo com inicial maiúscula ou logo antes de um
# sobrenome ("Compare Souza e Lima", "o senhor Lima"). Uma palavra de fora, no lugar de um nome,
# pode ser alguém que não está na folha: nesse caso a resposta não mostra a folha inteira.
_COMMON_WORDS = FRAGMENT_WORDS | ROLE_OF.keys() | _words(*MISSING_FIELDS.values()) | {
    # empresa e pessoas
    "empresa", "firma", "companhia", "funcionario", "funcionaria", "colaborador", "colaboradora",
    "colaboradores", "empregado", "empregada", "trabalhador", "trabalhadores", "empregador",
    "patrao", "chefe", "gerente", "gestor", "diretor", "contador", "sindicato", "pessoa",
    "pessoal", "gente", "galera", "turma", "equipe", "setor", "time", "colega", "matricula",
    "sobrenome", "obra", "mao", "rh", "dp", "financeiro", "contabilidade", "diretoria",
    "departamento", "sistema", "app", "aplicativo", "bot", "chat", "chatbot", "assistente",
    # folha
    "folha", "pagamento", "pagamentos", "valor", "valores", "competencia", "periodo", "gasto",
    "custo", "despesa", "deposito", "reajuste", "aumento", "diferenca", "historico", "resumo",
    "relatorio", "lista", "listagem", "planilha", "tabela", "relacao", "extrato", "demonstrativo",
    "recibo", "documento", "registro", "dados", "informacao", "numero", "resultado", "balanco",
    "evolucao", "variacao", "comparacao", "comparativo", "ranking", "somatorio", "montante",
    "quantia", "quantidade", "imposto", "encargo", "contribuicao", "remuneracao", "rendimento",
    "vencimento", "ganho", "salarios", "auxilio", "creche", "plano", "saude", "adicional",
    "noturno", "hora", "extra", "comissao", "pensao", "vale", "dinheiro", "conta", "pagto",
    "pgto", "liq", "sal", "func", "ref",
    # o que se diz de um valor
    "salarial", "salariais", "geral", "inteiro", "inteira", "completa", "integral", "mensal",
    "mensais", "anual", "anuais", "totais", "certo", "final", "exercicio", "referente", "relativo",
    "analitica", "sintetica", "pago", "recebido", "retido", "recolhido", "depositado", "creditado",
    "transferido", "lancado", "desembolsado", "calculado", "apurado", "registrado", "efetuado",
    "realizado", "processado", "aplicado", "concedido", "devido", "previsto", "feito",
    "consolidada", "fechada", "atualizada", "resumida", "oficial", "gerencial", "contabil",
    # legislação e economia
    "selic", "copom", "brasil", "governo", "receita", "federal", "banco", "central", "lei",
    "clt", "fgts", "ferias", "rescisao", "aviso", "previo", "previdencia", "aliquota", "teto",
    "dolar", "ipca", "inflacao", "internet", "google", "web",
    # tempo
    "primeiro", "segundo", "terceiro", "quarto", "proximo", "proxima", "passado", "passada",
    "atual", "hoje", "ontem", "amanha", "semana", "quinzena", "dia", "tarde", "noite", "longo",
    "decorrer", "partir", "inicio", "comeco", "meio", "metade", "fim", "durante", "enquanto",
    "util", "uteis",
    # pronomes e determinantes
    "quem", "quando", "onde", "cada", "todo", "toda", "todos", "todas", "tudo", "algum", "alguma",
    "alguns", "algumas", "alguem", "nenhum", "nenhuma", "ninguem", "nada", "outro", "outra",
    "qualquer", "varios", "varias", "muito", "muita", "pouco", "pouca", "tanto", "tanta", "tal",
    "ambos", "ambas", "dois", "duas", "tres", "mundo", "ele", "ela", "eles", "elas", "deles",
    "delas", "nele", "nela", "este", "esta", "deste", "desta", "neste", "nesta", "nesse", "nessa",
    "aquele", "aquela", "daquele", "daquela", "isto", "disso", "nisso", "voce", "voces", "nosso",
    "nossa", "seu", "sua", "lhe", "se", "nos", "mim", "comigo", "conosco",
    # preposições, conjunções e advérbios
    "sem", "sobre", "pelo", "pela", "pro", "num", "numa", "apos", "contra", "conforme", "exceto",
    "ou", "mas", "porem", "pois", "porque", "logo", "portanto", "caso", "nem", "mais", "menos",
    "sim", "nao", "talvez", "bem", "mal", "melhor", "pior", "assim", "ali", "la", "ca", "antes",
    "depois", "nunca", "sempre", "ainda", "apenas", "somente", "quase", "inclusive", "ne", "ta",
    # tratamento e cortesia
    "senhor", "senhora", "sr", "sra", "dona", "dr", "dra", "obrigado", "obrigada", "ola", "oi",
    "bom", "boa", "ok", "gentileza", "reais", "beleza", "blz", "valeu", "legal", "show", "top",
    "opa", "otimo", "perfeito",
    # verbos auxiliares e de pagamento
    "ser", "sao", "foram", "eram", "sera", "seria", "estao", "estou", "estava", "estamos", "ter",
    "tenho", "temos", "ha", "havia", "houve", "existe", "vai", "vao", "vou", "vamos", "deve",
    "devem", "devia", "deveria", "pode", "podem", "posso", "poderia", "faz", "fez", "fazer", "da",
    "deu", "dar", "fica", "ficar", "custa", "trabalha", "ganham", "recebem", "pagaram", "pagamos",
    "gastamos", "recebemos", "tivemos", "pagar", "recolher", "recolheu", "cresceu", "sobe", "cai",
    # verbos de pedido
    "compare", "comparar", "compara", "mostrar", "liste", "listar", "veja", "ver", "vejo", "dizer",
    "trazer", "informe", "informar", "calcule", "calcular", "busque", "buscar", "consulte",
    "consultar", "consulta", "quero", "quer", "queria", "queremos", "preciso", "precisa", "gostaria",
    "saber", "sabe", "sei", "detalhe", "explique", "resuma", "verifique", "confira", "conferir",
    "exiba", "envie", "enviar", "envia", "passe", "passa", "passar", "manda", "mande", "mandar",
    "puxa", "abre", "abra", "gera", "gere", "gerar", "emitir", "apurar", "analisar", "visualizar",
    "faca", "roda", "pega", "olha", "fala", "fale", "cade", "altere", "mude", "apresente",
    "forneca", "retorne", "emita", "apure", "separe", "baixe", "cheque", "indique",
}  # fmt: skip
KNOWN_WORDS = _COMMON_WORDS | {f"{word}s" for word in _COMMON_WORDS - set(MONTH_NAMES)}
