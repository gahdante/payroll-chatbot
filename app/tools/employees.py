"""Encontra, em uma pergunta, os funcionários citados por nome ou por ID.

O custo depende do tamanho da pergunta, não do número de funcionários: cada palavra é
procurada em um índice. Na dúvida sobre quem é a pessoa, o resultado diz isso em vez de
escolher alguém, porque a resposta expõe o salário de uma pessoa.

Quem digita em um chat raramente usa maiúsculas, então elas ajudam a reconhecer um nome, mas
não são exigidas: uma palavra fora do vocabulário, no lugar de um nome, também conta.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from difflib import get_close_matches
from itertools import pairwise

from ..utils.text import normalize
from .vocabulary import KNOWN_WORDS, ROLE_OF

_CONNECTORS = frozenset({"da", "de", "do", "das", "dos"})
# Terminações de verbos, advérbios e substantivos comuns ("trabalhou", "gastaram", "realmente",
# "fechamento", "apuração", "efetuados"), e os nomes que terminam assim.
_NOT_NAMES = (
    "ou", "iu", "aram", "eram", "iram", "mente", "mento", "mentos", "cao", "coes", "agem",
    "ados", "adas", "idos", "idas",
)  # fmt: skip
_NAMES = frozenset({
    "assuncao", "clemente", "conceicao", "encarnacao", "hiram", "leonidas", "livramento",
    "sarmento",
})  # fmt: skip


def _compile(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(pattern) for pattern in patterns)


# Sem a ajuda das maiúsculas, uma palavra desconhecida só conta como pessoa se tiver o papel de
# uma na frase. Cada palavra vira a letra do seu papel (ver ``ROLES``). Uma desconhecida é "X", ou
# "I" se puder ser um infinitivo ("verificar", mas também "osmar"); alguém da folha é "F" (tem um
# prenome) ou "L" (só o sobrenome).
_WHO = r"([XI](?:[dD]?[XIs])*)"
_END = r"(?=$|[,:]|[dDf]?p|[bmervn])"
_BESIDE_STAFF = _compile(
    rf"(?<=[FL])[dD]?([XIs](?:[dD]?[XIs])*){_END}",  # "ana santos em maio"
    rf"{_WHO}(?=L)",  # "carla souza"
    rf"[FL](?:e[aD]*|ca)t*{_WHO}{_END}",  # "ana e carlos", "ana com o carlos"
    rf"{_WHO}(?=e[aD]*t*[FL])",  # "carlos e ana"
    rf"a{_WHO}[rv]",  # "e o carlos recebeu"
)
_ALONE = _compile(
    rf"[np]w?[dD]+t*{_WHO}",  # "salário de carlos", "maio/2025 do carlos"
    rf"Dt*{_WHO}mp",  # "me fala do carlos em maio"
    rf"ua?t*{_WHO}(?=$|[,:]|[mdDf]*p)",  # "informações sobre carlos"
    rf"[grv][fdD]*[af]t*{_WHO}{_END}",  # "pago para carlos", "quanto teve o carlos"
    rf"G[dD]+t*{_WHO}{_END}",  # "descontaram de carlos"
    rf"r{_WHO}{_END}",  # "quanto recebeu carlos"
    rf"(?<!^q){_WHO}[rv]",  # "carlos recebeu"
    rf"{_WHO}[,:][waqP]{{0,2}}r",  # "o carlos, quanto recebeu"
    rf"^e[aD]+t*{_WHO}$",  # "e o carlos?"
)
_SHORT = _compile(
    rf"(?:^e?|[ak]|[aD]t+){_WHO}[,:]?[mdDf]*p",  # "carlos em maio/2025", "compare o carlos em maio"
    rf"k{_WHO}e",  # "compare carlos e maria"
    r"^(X(?:[dD]?[Xs])*)np",  # "carlos inss maio/2025"
    rf"n[at]*{_WHO}[,:]?[mdDf]*p",  # "holerite carlos maio/2025"
    rf"p:?[at]*{_WHO}$",  # "líquido maio/2025 carlos"
)

# Um pronome no lugar de uma pessoa é alguém citado antes. Se outra verba vier primeiro, "dele"
# pode ser ela: "o INSS de maio e o valor dele em junho", "a folha de maio e o total dela".
_HE = r"(P|h[ts])"
_PRONOUNS = _compile(
    rf"{_HE}(?:r|vR)",  # "quanto ele recebeu", "ela vai receber"
    rf"^[^n]*{_HE}vw?[ad]?n",  # "ela teve bônus"
    rf"(?:r|[gv][af]+){_HE}",  # "quanto pagaram para ela"
    r"(?:G|^[^n]*nw?(?:[dD]?nw?|[dD]?p)*)(O|H[ts])",  # "descontaram dele", "o bônus dele"
)

# Grafias diferentes do mesmo nome: Souza/Sousa, Luiz/Luís, Thiago/Tiago, Anna/Ana.
_SOUND_RULES = [
    (re.compile(pattern), sound)
    for pattern, sound in (
        (r"ph", "f"),
        (r"th", "t"),
        (r"ch(?=[rl])", "c"),
        (r"(?<![cln])h", ""),
        (r"ct", "t"),
        (r"ck|k", "c"),
        (r"y", "i"),
        (r"w", "v"),
        (r"z", "s"),
        (r"(.)\1+", r"\1"),
    )
]


def _sound(key: str) -> str:
    for pattern, sound in _SOUND_RULES:
        key = pattern.sub(sound, key)
    return key


def _shape(key: str) -> str:
    """Formato de um ID: "e001" -> "e000"."""
    return re.sub(r"\d", "0", key)


def _has_letter(key: str) -> bool:
    """IDs só com números ficam de fora da busca: "2025" também é um ano."""
    return any(ch.isalpha() for ch in key) and any(ch.isdigit() for ch in key)


@dataclass(eq=False, repr=False)
class _Token:
    """Uma palavra da pergunta, ligada às vizinhas."""

    text: str
    key: str  # texto normalizado
    start: int
    end: int
    gap: str = ""  # o que a separa da palavra seguinte
    previous: _Token | None = None
    following: _Token | None = None
    ids: set[str] = field(default_factory=set)  # quem tem esta palavra no nome (ou este ID)
    is_name: bool = False  # faz parte de um nome, de alguém da folha ou não

    @property
    def capitalized(self) -> bool:
        return self.text[0].isupper() and self.text[1:].islower()

    def before(self, skip: frozenset[str]) -> _Token | None:
        """Palavra anterior, sem contar as de ``skip``; None se houver pontuação no meio."""
        word = self.previous
        while word and word.gap.isspace() and word.key in skip:
            word = word.previous
        return word if word and word.gap.isspace() else None

    @property
    def role(self) -> str:
        """Letra do papel da palavra na frase, sem contar quem está na folha."""
        if self.is_unusual():
            return "I" if self.key.endswith(("ar", "er", "ir")) else "X"
        if self.key[0].isdigit():
            return "p"
        role = ROLE_OF.get(self.key, "w")
        return "n" if role == "s" and self.in_term() else role

    def in_term(self) -> bool:
        """Faz parte de um mês ("marco/2025") ou de uma verba ("vale refeição")?"""
        word = self.following
        if word and word.key == "de":
            word = word.following
        return word is not None and (
            word.key[0].isdigit() or word.key in ("transporte", "refeicao", "alimentacao")
        )

    def is_marco(self) -> bool:
        """ "o Marco", "marco recebeu" e "marco em maio" são a pessoa; "em marco" é o mês."""
        if self.key != "marco" or "ç" in self.text or self.in_term():
            return False
        if self.previous and self.previous.key in ("o", "do", "ao", "quanto"):
            return True
        word = self.following
        if word and word.key in ("em", "de"):
            return word.following is not None and word.following.role == "p"
        return word is not None and word.role in "rv"

    def is_unusual(self) -> bool:
        """Fora do vocabulário das perguntas e sem cara de verbo ou de substantivo comum."""
        if self.key in KNOWN_WORDS or not self.key.isalpha() or len(self.key) < 2:
            return False
        return self.key in _NAMES or not self.key.endswith(_NOT_NAMES)


def _is_short(roles: str) -> bool:
    """Um pedido curto, como "holerite carlos maio", em que só falta entender uma palavra."""
    unknown = re.findall(r"[XI](?:[dDea]*[XI])*", roles)
    return len(roles) <= 8 and len(unknown) == 1 and "q" not in roles.lower()


def _tokenize(query: str) -> list[_Token]:
    tokens = [_Token(m[0], normalize(m[0]), *m.span()) for m in re.finditer(r"\w+", query)]
    for token, following in pairwise(tokens):
        token.following, following.previous = following, token
        token.gap = query[token.end : following.start]
    return tokens


def _common_ids(phrase: list[_Token]) -> set[str]:
    """Quem tem todas as palavras de ``phrase`` no nome."""
    ids = phrase[0].ids
    for token in phrase[1:]:
        ids = ids & token.ids
    return ids


@dataclass
class Mentions:
    """Quem a pergunta cita."""

    employees: list[str] = field(default_factory=list)  # IDs, na ordem do texto
    candidates: list[str] = field(default_factory=list)  # IDs de um nome ambíguo
    unknown: str | None = None  # parece um nome, mas não é de ninguém da folha
    suggestions: list[str] = field(default_factory=list)  # IDs parecidos com ``unknown``
    pronoun: str | None = None  # sem nomes, "ele", "dela" ou "eles": alguém citado antes
    rest: str = ""  # a pergunta sem os nomes


class EmployeeDirectory:
    """Índice de funcionários por palavra do nome e por ID."""

    def __init__(self, employees: Iterable[tuple[str, str]] = ()) -> None:
        """``employees`` são pares (ID, nome); o último nome de um ID é o exibido."""
        self._names: dict[str, str] = {}
        self._keys: dict[str, set[tuple[str, ...]]] = {}  # ID -> palavras de cada nome
        self._words: dict[str, set[str]] = {}  # palavra do nome -> IDs
        self._sounds: dict[str, set[str]] = {}  # som da palavra -> IDs
        self._first_names: set[str] = set()
        self._ids: dict[str, str] = {}
        for employee_id, name in employees:
            self._add(employee_id, name)
        self._homonyms = {name for name, n in Counter(self._names.values()).items() if n > 1}
        self._id_shapes = {_shape(key) for key in self._ids if _has_letter(key)}

    def _add(self, employee_id: str, name: str) -> None:
        words = tuple(w for w in re.findall(r"\w+", normalize(name)) if w not in _CONNECTORS)
        self._names[employee_id] = name
        self._ids[normalize(employee_id)] = employee_id
        self._keys.setdefault(employee_id, set()).add(words)
        if words:
            self._first_names.update((words[0], _sound(words[0])))
        for word in words:
            self._words.setdefault(word, set()).add(employee_id)
            self._sounds.setdefault(_sound(word), set()).add(employee_id)

    def label(self, employee_id: str) -> str:
        """Nome do funcionário, com o ID se houver homônimos."""
        name = self._names[employee_id]
        return f"{name} ({employee_id})" if name in self._homonyms else name

    def find(self, query: str) -> Mentions:
        found = Mentions(rest=query)
        tokens = _tokenize(query)
        for phrase in self._name_phrases(query, tokens):
            start, end = phrase[0].start, phrase[-1].end
            found.rest = found.rest[:start] + " " * (end - start) + found.rest[end:]
            ids = self._resolve(phrase)
            if len(ids) == 1:
                found.employees += [i for i in ids if i not in found.employees]
            elif ids:
                found.candidates = found.candidates or sorted(ids)
            elif found.unknown is None:
                found.unknown = query[start:end]
                found.suggestions = self._similar(phrase)
        # "Ana (E003)": o ID resolve o nome ambíguo.
        if set(found.candidates) & set(found.employees):
            found.candidates = []
        if not (found.employees or found.candidates or found.unknown):
            found.pronoun = self._pronoun(tokens)
        return found

    def unusual_words(self, query: str) -> list[str]:
        """Palavras que não são nomes da folha nem fazem parte do vocabulário das perguntas."""
        return [t.text for t in _tokenize(query) if t.is_unusual() and not self._lookup(t)]

    # ------------------------------------------------------------ passos da busca
    def _lookup(self, token: _Token) -> set[str]:
        """IDs de quem tem esta palavra no nome, ou o dono deste ID."""
        if _has_letter(token.key) and token.key in self._ids:
            return {self._ids[token.key]}
        ids = self._words.get(token.key, set())
        # "ana dias", "caio sá": o nome ao lado confirma um sobrenome curto ou de uso comum.
        before = token.before(_CONNECTORS)
        if before and len(token.key) > 1 and before.ids & ids:
            return ids
        if len(token.key) < 3:
            return set()
        # "Marco" e "Vale" também são nomes, mas só com cara de nome.
        looks_common = "ç" in token.text or token.in_term() or not token.capitalized
        if token.key in KNOWN_WORDS and looks_common and not token.is_marco():
            return set()
        return ids or self._sounds.get(_sound(token.key), set())

    def _is_first_name(self, token: _Token) -> bool:
        return token.key in self._first_names or _sound(token.key) in self._first_names

    def _mark_names(self, query: str, tokens: list[_Token]) -> None:
        """Marca as palavras que fazem parte do nome de alguém, da folha ou não."""
        for token in tokens:
            token.ids = self._lookup(token)
        # Se até as palavras comuns vêm com maiúscula ("Quanto A Ana Recebeu Em Maio"), a
        # maiúscula não ajuda a reconhecer nomes.
        common = [t for t in tokens[1:] if t.key in KNOWN_WORDS]
        mixed_case = sum(t.text[0].isupper() for t in common) <= len(common) / 2
        for token in tokens:
            before = query[: token.start].rstrip()
            starts_sentence = not before or before[-1] in ".!?"
            is_id = _has_letter(token.key) and _shape(token.key) in self._id_shapes  # "E999"
            title_case = token.capitalized and mixed_case and not starts_sentence
            is_outsider = title_case and token.is_unusual()
            token.is_name = bool(token.ids) or token.is_marco() or is_id or is_outsider

        self._mark_outsiders(tokens)

    def _roles(self, tokens: list[_Token]) -> tuple[str, list[_Token]]:
        """O papel de cada palavra, uma letra por papel, e a palavra de cada letra."""
        roles = ""
        owners: list[_Token] = []
        for token in tokens:
            role = token.role
            if token.ids:
                role = "F" if self._is_first_name(token) else "L"
            if mark := token.gap.strip(" /-"):  # "maio/2025" é um período só
                role += ":" if ":" in mark else ","
            roles += role
            owners += [token] * len(role)
        return roles, owners

    def _pronoun(self, tokens: list[_Token]) -> str | None:
        roles, owners = self._roles(tokens)
        for pattern in _PRONOUNS:
            if found := pattern.search(roles):
                return owners[found.start(1)].key
        return None

    def _mark_outsiders(self, tokens: list[_Token]) -> None:
        """Marca quem não está na folha pelo papel das palavras em volta (ver ``_WHO``)."""
        roles, owners = self._roles(tokens)
        if any(token.is_name for token in tokens):
            patterns = _BESIDE_STAFF
        else:
            patterns = _ALONE + _SHORT if _is_short(roles) else _ALONE
        for pattern in patterns:
            for found in pattern.finditer(roles):
                for token in owners[slice(*found.span(1))]:
                    token.is_name = True

    def _name_phrases(self, query: str, tokens: list[_Token]) -> list[list[_Token]]:
        """Sequências de palavras que formam um nome, de alguém da folha ou não."""
        self._mark_names(query, tokens)
        phrases: list[list[_Token]] = []
        for token in tokens:
            if not token.is_name:
                continue
            if phrases and self._continues(query, phrases[-1], token):
                phrases[-1].append(token)
            else:
                phrases.append([token])
        return phrases

    def _continues(self, query: str, phrase: list[_Token], token: _Token) -> bool:
        """``token`` é mais uma palavra do mesmo nome, ou começa outro?"""
        glue = normalize(query[phrase[-1].end : token.start]).strip()
        same_person = _common_ids(phrase) & token.ids
        if glue == "e":  # "Costa e Silva" é um sobrenome; "Ana e Bruno" são dois
            literal = f"{phrase[-1].key} e {token.key}"
            return any(literal in normalize(self._names[i]) for i in same_person)
        if glue and glue not in _CONNECTORS:
            return False
        two_people = self._is_first_name(token) and any(self._is_first_name(t) for t in phrase)
        return bool(same_person) or not two_people

    def _resolve(self, phrase: list[_Token]) -> set[str]:
        ids = _common_ids(phrase)
        if len(ids) > 1:  # o nome completo exato ganha dos nomes que o contêm
            words = tuple(t.key for t in phrase)
            ids = {i for i in ids if words in self._keys[i]} or ids
        return ids

    def _similar(self, phrase: list[_Token], limit: int = 3) -> list[str]:
        """Sugestões para um nome não encontrado. Só roda no caminho de erro."""
        ids: list[str] = []
        for token in phrase:
            same_initial = [w for w in self._words if w[0] == token.key[0]]
            for word in get_close_matches(token.key, same_initial, n=2, cutoff=0.75):
                if len(self._words[word]) <= limit:
                    ids += [i for i in sorted(self._words[word]) if i not in ids]
        return ids[:limit]
