from __future__ import annotations

import time
from typing import Callable, Protocol


class Clock(Protocol):
    """Simüle zamanı tüm backend'ler ve yerel EVM üzerinde eşzamanlı yöneten saat arayüzü."""

    def now(self) -> int:
        """Geçerli simüle Unix zaman damgasını (saniye) döndürür."""
        ...

    def advance(self, seconds: int) -> int:
        """Simüle zamanı `seconds` (>= 0) saniye ileri sarar, bağlı kancaları tetikler ve yeni zamanı döndürür."""
        ...

    def set_time(self, timestamp: int) -> int:
        """Simüle zamanı ileri yönlü olarak `timestamp` (>= now()) değerine taşır ve yeni zamanı döndürür."""
        ...

    def register_hook(self, hook: Callable[[int], None]) -> None:
        """Zaman ilerlediğinde çağrılacak senkronizasyon kancasını (ör. eth_tester.time_travel) kaydeder."""
        ...


class SimClock:
    """Deterministik, yalnızca ileri yönlü çalışan simüle saat gerçekleştirimi."""

    def __init__(self, start_time: int | None = None) -> None:
        self._now: int = int(time.time()) if start_time is None else int(start_time)
        self._hooks: list[Callable[[int], None]] = []

    def now(self) -> int:
        return self._now

    def advance(self, seconds: int) -> int:
        if seconds < 0:
            raise ValueError(f"Clock cannot move backwards (advance={seconds})")
        if seconds == 0:
            return self._now
        return self.set_time(self._now + int(seconds))

    def set_time(self, timestamp: int) -> int:
        ts = int(timestamp)
        if ts < self._now:
            raise ValueError(f"Clock cannot move backwards ({ts} < {self._now})")
        if ts == self._now:
            return self._now
        self._now = ts
        for hook in self._hooks:
            hook(self._now)
        return self._now

    def register_hook(self, hook: Callable[[int], None]) -> None:
        self._hooks.append(hook)
