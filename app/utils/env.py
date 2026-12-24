"""Leitura de variáveis de ambiente com valor padrão e erro claro.

Uma variável vazia (``OPENAI_MODEL=`` no .env) conta como não definida.
"""

import os


def env_str(name: str, default: str = "") -> str:
    return os.getenv(name, "").strip() or default


def env_int(name: str, default: int) -> int:
    text = env_str(name)
    try:
        return int(text) if text else default
    except ValueError:
        raise ValueError(f"{name}={text!r} não é um número inteiro (confira o .env).") from None


def env_float(name: str, default: float) -> float:
    text = env_str(name)
    try:
        return float(text.replace(",", ".")) if text else default
    except ValueError:
        raise ValueError(f"{name}={text!r} não é um número (confira o .env).") from None
