"""Limite de mensagens por cliente (token bucket), em memória."""

import math
import time


class RateLimiter:
    """Cada cliente pode mandar ``per_minute`` mensagens por minuto; 0 desliga o limite.

    O estado fica no processo. Com várias instâncias, o limite vale por instância; para um
    limite global, aplique-o no proxy ou no API gateway.
    """

    def __init__(self, per_minute: int, max_clients: int = 10_000) -> None:
        self.per_minute = per_minute
        self.max_clients = max_clients
        self._buckets: dict[str, tuple[float, float]] = {}  # cliente -> (saldo, instante)

    def wait_time(self, client: str, now: float | None = None) -> int:
        """Segundos que o cliente deve esperar; 0 se a mensagem pode seguir."""
        if self.per_minute <= 0:
            return 0
        now = time.monotonic() if now is None else now
        balance, last = self._buckets.get(client, (float(self.per_minute), now))
        balance = min(self.per_minute, balance + (now - last) * self.per_minute / 60)
        allowed = balance >= 1
        if client not in self._buckets and len(self._buckets) >= self.max_clients:
            self._forget_idle(now)
        self._buckets[client] = (balance - 1 if allowed else balance, now)
        return 0 if allowed else math.ceil((1 - balance) * 60 / self.per_minute)

    def _forget_idle(self, now: float) -> None:
        """Quem está parado há um minuto já recuperou o saldo: não precisa ser lembrado."""
        self._buckets = {c: b for c, b in self._buckets.items() if now - b[1] < 60}
        if len(self._buckets) >= self.max_clients:
            self._buckets.clear()
