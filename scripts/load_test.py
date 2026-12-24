"""Mede quantas mensagens por segundo a API atende.

Suba a API sem o limite de mensagens e rode o teste em outro terminal:

    RATE_LIMIT_PER_MINUTE=0 LOG_LEVEL=WARNING python -m app
    python scripts/load_test.py                          # 32 conversas por 5 segundos
    python scripts/load_test.py 100 http://outra:8000    # outra carga, outro endereço

Só faz perguntas de folha, que não dependem de internet nem do LLM.
"""

import asyncio
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import httpx

SECONDS = 5
PROCESSES = 4  # um cliente em Python sozinho seria mais lento que a API
QUESTIONS = (
    "Quanto a Ana recebeu em maio/2025?",
    "E em junho?",
    "E o Bruno?",
    "Qual o total líquido no 1º trimestre de 2025?",
)


async def _conversation(client: httpx.AsyncClient, url: str, deadline: float) -> list[float]:
    """Uma pessoa perguntando sem parar. Devolve o tempo de cada resposta, em ms."""
    times: list[float] = []
    session_id = None
    while time.perf_counter() < deadline:
        for question in QUESTIONS:
            start = time.perf_counter()
            body = {"message": question, "session_id": session_id}
            response = await client.post(f"{url}/chat", json=body)
            times.append((time.perf_counter() - start) * 1000)
            if response.status_code != 200:
                raise RuntimeError(f"HTTP {response.status_code}: {response.text}")
            session_id = response.json()["session_id"]
    return times


async def _run(conversations: int, url: str) -> list[float]:
    async with httpx.AsyncClient(timeout=30) as client:
        deadline = time.perf_counter() + SECONDS
        results = await asyncio.gather(
            *(_conversation(client, url, deadline) for _ in range(conversations))
        )
    return [t for times in results for t in times]


def _process(conversations: int, url: str) -> list[float]:
    return asyncio.run(_run(conversations, url))


def main(conversations: int, url: str) -> None:
    each = max(1, conversations // PROCESSES)
    with ProcessPoolExecutor(PROCESSES) as pool:
        futures = [pool.submit(_process, each, url) for _ in range(PROCESSES)]
        times = [t for future in futures for t in future.result()]
    p95 = statistics.quantiles(times, n=20)[-1]
    print(
        f"{each * PROCESSES} conversas: {len(times) / SECONDS:.0f} mensagens/s, "
        f"mediana {statistics.median(times):.1f} ms, p95 {p95:.1f} ms"
    )


if __name__ == "__main__":
    args = sys.argv[1:]
    main(int(args[0]) if args else 32, args[1] if len(args) > 1 else "http://127.0.0.1:8000")
