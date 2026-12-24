"""Sobe a API em modo de desenvolvimento: ``python -m app`` com recarga automática."""

import sys
from pathlib import Path

from app.__main__ import main as run_app


def main() -> None:
    if not Path("app/main.py").exists():
        print("Erro: execute este script a partir da raiz do projeto.")
        sys.exit(1)
    run_app(reload=True)


if __name__ == "__main__":
    main()
