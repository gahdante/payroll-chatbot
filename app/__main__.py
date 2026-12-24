"""Sobe a API: ``python -m app``."""

import logging
import os
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from .core.observability import configure_logging
from .utils.env import env_int, env_str

logger = logging.getLogger("app")


def main(reload: bool = False) -> None:
    """Lê o .env e inicia o servidor. ``reload`` reinicia a cada mudança em app/."""
    env_file = Path(".env")
    load_dotenv(env_file)  # o que já foi exportado no terminal prevalece
    configure_logging()
    if not env_file.exists() and not env_str("OPENAI_API_KEY"):
        logger.warning(".env não encontrado. Copie .env.example para .env e preencha a chave.")

    host, port = env_str("HOST", "127.0.0.1"), env_int("PORT", 8000)
    logger.info("API em http://%s:%s (documentação em /docs)", host, port)
    if env_int("WEB_CONCURRENCY", 1) > 1:
        # As sessões ficam na memória do processo: com vários, "E em junho?" cairia em
        # um processo que não conhece a pergunta anterior.
        logger.warning("WEB_CONCURRENCY ignorado: veja Escalabilidade no README.")
    os.environ.pop("WEB_CONCURRENCY", None)

    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        reload=reload,
        reload_dirs=["app"] if reload else None,
        log_config=None,  # os logs do uvicorn saem no mesmo formato dos da aplicação
        log_level=env_str("LOG_LEVEL", "info").lower(),
        access_log=False,  # a aplicação registra cada requisição, com o request_id
    )


if __name__ == "__main__":
    main()
