"""Cache em memória com prazo de validade e tamanho máximo."""

import time
from collections import OrderedDict
from typing import Any


class TTLCache:
    def __init__(self, ttl: float, max_items: int = 256) -> None:
        self.ttl = ttl
        self.max_items = max_items
        self._items: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    def get(self, key: str) -> Any | None:
        expires, value = self._items.get(key, (0.0, None))
        return value if time.monotonic() < expires else None

    def set(self, key: str, value: Any) -> None:
        self._items.pop(key, None)
        self._items[key] = (time.monotonic() + self.ttl, value)
        while len(self._items) > self.max_items:
            self._items.popitem(last=False)  # o mais antigo
