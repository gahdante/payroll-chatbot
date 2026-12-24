"""Encontra, em uma pergunta, os funcionários citados por nome ou por ID.

O custo depende do tamanho da pergunta, não do número de funcionários: cada palavra é
procurada em um índice. Na dúvida sobre quem é a pessoa, o resultado diz isso em vez de
escolher alguém, porque a resposta expõe o salário de uma pessoa.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from difflib import get_close_matches

from ..utils.text import normalize
from .vocabulary import KNOWN_WORDS, PAYROLL_WORDS

_CONNECTORS = frozenset({"da", "de", "do", "das", "dos"})
# Depois de um nome: "Carla recebeu quanto?", "quanto a carla ganhou?".
_PERSON_VERBS = frozenset({"recebeu", "recebe", "ganhou", "ganha", "teve", "tem", "pagou"})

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


@dataclass
class _Token:
    text: str
    key: str  # texto normalizado
    start: int
    end: int
    ids: set[str] = field(default_factory=set)  # quem tem esta palavra no nome (ou este ID)

    @property
    def capitalized(self) -> bool:
        return self.text[0].isupper() and self.text[1:].islower()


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
        for phrase in self._name_phrases(query):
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
        return found

    # ------------------------------------------------------------ passos da busca
    def _lookup(self, query: str, token: _Token) -> set[str]:
        """IDs de quem tem esta palavra no nome, ou o dono deste ID."""
        if _has_letter(token.key) and token.key in self._ids:
            return {self._ids[token.key]}
        if len(token.key) < 3:
            return set()
        if token.key in PAYROLL_WORDS:
            # "Marco" (nome) x "março" e "marco de 2025" (mês): só com cara de nome.
            like_month = re.match(r"\s*(?:/|-|de\s+)?\s*\d", query[token.end :])
            if not token.capitalized or "ç" in token.text or like_month:
                return set()
        return self._words.get(token.key) or self._sounds.get(_sound(token.key)) or set()

    def _is_first_name(self, token: _Token) -> bool:
        return token.key in self._first_names or _sound(token.key) in self._first_names

    def _looks_like_name(self, query: str, tokens: list[_Token], i: int, mixed_case: bool) -> bool:
        """A palavra faz parte do nome de alguém, conhecido ou não?"""
        token = tokens[i]
        if token.ids:
            return True
        if _has_letter(token.key) and _shape(token.key) in self._id_shapes:
            return True  # "E999": tem formato de ID, mas não é de ninguém
        if len(token.key) < 3 or not token.key.isalpha() or token.key.endswith("mente"):
            return False
        if token.key in KNOWN_WORDS:
            return False

        previous = tokens[i - 1] if i else None
        following = tokens[i + 1] if i + 1 < len(tokens) else None
        if (
            following
            and following.ids
            and not self._is_first_name(following)
            and query[token.end : following.start].isspace()
        ):
            return True  # "Carla Souza", quando só o sobrenome é conhecido
        before = query[: token.start].rstrip()
        starts_sentence = not before or before[-1] in ".!?"
        if token.capitalized and mixed_case and not starts_sentence:
            return True
        if following is None:
            return False
        if following.key in _PERSON_VERBS:  # "Carla recebeu", "a carla recebeu"
            after_name = previous is not None and bool(previous.ids)
            after_article = previous is not None and previous.key in ("a", "o")
            return token.capitalized or after_name or after_article
        after_article = previous is not None and previous.key in ("da", "do")
        return after_article and following.key in ("em", "no", "na")  # "do pedro em maio"

    def _name_phrases(self, query: str) -> list[list[_Token]]:
        """Sequências de palavras que formam um nome, de alguém da folha ou não."""
        tokens = [_Token(m[0], normalize(m[0]), *m.span()) for m in re.finditer(r"\w+", query)]
        for token in tokens:
            token.ids = self._lookup(query, token)
        # Se até as palavras comuns vêm com maiúscula ("Quanto A Ana Recebeu Em Maio"), a
        # maiúscula não ajuda a reconhecer nomes.
        common = [t for t in tokens[1:] if t.key in KNOWN_WORDS]
        mixed_case = sum(t.text[0].isupper() for t in common) <= len(common) / 2

        phrases: list[list[_Token]] = []
        for i, token in enumerate(tokens):
            if not self._looks_like_name(query, tokens, i, mixed_case):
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
