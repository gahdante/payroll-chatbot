"""Mede o tempo das consultas de folha com uma empresa sintética de N funcionários.

Uso, a partir da raiz do projeto:

    python scripts/benchmark.py              # 1 mil, 10 mil e 50 mil funcionários
    python scripts/benchmark.py 200000       # outro tamanho

Cada funcionário tem 12 competências, então 50 mil são 600 mil linhas de CSV.
"""

import asyncio
import itertools
import logging
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path.cwd()))

from app.tools.payroll_rag import PayrollRAG

FIRST = (
    "Ana Bruno Carla Diego Elisa Fábio Gabriela Heitor Isabela João Karina Lucas Mariana "
    "Natália Otávio Paula Rafael Sandra Tiago Úrsula Vítor Wagner Yasmin Zilda André Beatriz "
    "César Débora Eduardo Fernanda"
)
LAST = (
    "Souza Lima Silva Santos Oliveira Pereira Costa Rodrigues Almeida Nascimento Araújo Ribeiro "
    "Carvalho Gomes Martins Rocha Barbosa Alves Teixeira Moura Correia Cardoso Teles Freitas "
    "Pinto Cavalcanti Dias Castro Campos Vieira Monteiro Mendes Nunes Barros Moreira Melo Lopes "
    "Farias Batista Fernandes Machado Ramos Duarte Peixoto Brito"
)
MONTHS = [f"2025-{m:02d}" for m in range(1, 13)]


def make_payroll(employees: int, path: Path) -> list[str]:
    """Grava uma folha sintética em ``path`` e devolve os nomes, sem homônimos."""
    rng = random.Random(0)
    first, last = FIRST.split(), LAST.split()
    combos = [f"{f} {a} {b}" for f, a, b in itertools.product(first, last, last) if a != b]
    if employees > len(combos):  # empresas maiores: um terceiro sobrenome evita homônimos
        combos = [f"{name} {extra}" for name in combos for extra in last[:10]]
    names = rng.sample(combos, employees)
    base = [rng.randrange(2_000, 20_000) for _ in names]
    df = pd.DataFrame(
        {
            "employee_id": [f"E{i:06d}" for i in range(employees) for _ in MONTHS],
            "name": [name for name in names for _ in MONTHS],
            "competency": MONTHS * employees,
            "base_salary": [value for value in base for _ in MONTHS],
        }
    )
    df["bonus"] = 100
    df["benefits_vt_vr"] = 600
    df["other_earnings"] = 0
    df["deductions_inss"] = (df["base_salary"] * 0.11).round(2)
    df["deductions_irrf"] = (df["base_salary"] * 0.06).round(2)
    df["other_deductions"] = 0
    earnings = df["base_salary"] + df["bonus"] + df["benefits_vt_vr"]
    df["net_pay"] = (earnings - df["deductions_inss"] - df["deductions_irrf"]).round(2)
    df["payment_date"] = df["competency"] + "-28"
    df.to_csv(path, index=False)
    return names


async def measure(rag: PayrollRAG, questions: list[str]) -> tuple[float, float]:
    """Mediana e percentil 95, em milissegundos."""
    times: list[float] = []
    for question in questions:
        start = time.perf_counter()
        result = await rag.query(question)
        times.append((time.perf_counter() - start) * 1000)
        assert result["success"], (question, result["data"][:200])
    return statistics.median(times), statistics.quantiles(times, n=20)[-1]


async def main(sizes: list[int]) -> None:
    print(f"{'funcionários':>12} {'carga (s)':>10}  {'consulta':<22} {'mediana':>10} {'p95':>10}")
    for employees in sizes:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "payroll.csv"
            names = make_payroll(employees, path)
            start = time.perf_counter()
            rag = PayrollRAG(path)
            load = time.perf_counter() - start
        sample = random.Random(1).sample(names, 40)
        cases = {
            "mês de uma pessoa": [f"Quanto {n} recebeu em maio/2025?" for n in sample],
            "trimestre": [f"Total líquido de {n} no 1º trimestre de 2025" for n in sample],
            "total da empresa": ["Qual o total líquido em 2025?"] * 5,
            "folha do mês": ["Qual a folha de maio/2025?"] * 3,
        }
        for label, questions in cases.items():
            median, p95 = await measure(rag, questions)
            print(f"{employees:>12} {load:>10.2f}  {label:<22} {median:>8.2f}ms {p95:>8.2f}ms")


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    asyncio.run(main([int(arg) for arg in sys.argv[1:]] or [1_000, 10_000, 50_000]))
