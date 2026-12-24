"""Keeps every model inside its free-tier limits: RPM (requests/minute), TPM (tokens/minute), RPD (requests/day), TPD (tokens/day).
Minute windows are in memory; day counters are stored in the database so a restart does not forget them.
The router asks check() before every call and record() after it."""
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Callable, NamedTuple, Optional

from ..config import ModelSpec


class Verdict(NamedTuple):
    ok: bool            # False: do not call this model now (day limit used up, or request too big for it)
    wait: float         # seconds to wait before calling (RPM / TPM window, or cooldown after a 429)
    reason: str = ""


def estimate_tokens(text: str) -> int:
    """Rough token count (about 4 characters per token; 3.5 to be safe for mixed text)."""
    return int(len(text) / 3.5) + 1


class QuotaManager:
    def __init__(self, db=None, clock: Callable[[], float] = time.time):
        self.db, self.clock = db, clock
        self.window: dict[str, deque] = defaultdict(deque)     # model -> deque[(time, tokens)]
        self.cooldown: dict[str, float] = {}
        self._mem_day: dict[tuple, list] = defaultdict(lambda: [0, 0])

    def _day(self) -> str:
        return datetime.fromtimestamp(self.clock(), timezone.utc).strftime("%Y-%m-%d")

    def _day_usage(self, model: str) -> tuple[int, int]:
        return self.db.quota_get(model, self._day()) if self.db else tuple(self._mem_day[(model, self._day())])

    def check(self, name: str, spec: ModelSpec, tokens: int) -> Verdict:
        now = self.clock()
        wait = max(0.0, self.cooldown.get(name, 0) - now)
        req_d, tok_d = self._day_usage(name)
        if spec.rpd and req_d >= spec.rpd:
            return Verdict(False, 0, f"daily request limit {spec.rpd} used")
        if spec.tpd and tok_d + tokens > spec.tpd:
            return Verdict(False, 0, f"daily token limit {spec.tpd} would be exceeded")
        if spec.tpm and tokens > spec.tpm:
            return Verdict(False, 0, f"request (~{tokens} tokens) larger than the per-minute limit {spec.tpm}")
        w = self.window[name]
        while w and now - w[0][0] >= 60:
            w.popleft()
        if spec.rpm and len(w) >= spec.rpm:
            wait = max(wait, 60 - (now - w[0][0]) + 0.1)
        if spec.tpm:
            used = sum(t for _, t in w)
            if used + tokens > spec.tpm:               # wait until enough old requests leave the 60 s window
                freed = used
                for t0, tk in w:
                    freed -= tk
                    if freed + tokens <= spec.tpm:
                        wait = max(wait, 60 - (now - t0) + 0.1)
                        break
        return Verdict(True, wait)

    def record(self, name: str, tokens: int):
        self.window[name].append((self.clock(), tokens))
        if self.db:
            self.db.quota_add(name, self._day(), 1, tokens)
        else:
            u = self._mem_day[(name, self._day())]; u[0] += 1; u[1] += tokens

    def adjust(self, name: str, estimated: int, actual: Optional[int]):
        """After the call: replace the estimate by the real token count reported by the provider."""
        if actual is None or not self.window[name]:
            return
        t, _ = self.window[name][-1]
        self.window[name][-1] = (t, actual)
        diff = actual - estimated
        if diff and self.db:
            self.db.quota_add(name, self._day(), 0, diff)
        elif diff:
            self._mem_day[(name, self._day())][1] += diff

    def cool(self, name: str, seconds: float):
        self.cooldown[name] = self.clock() + seconds

    def snapshot(self, models: dict[str, ModelSpec]) -> list[dict]:
        out = []
        for n, s in models.items():
            req, tok = self._day_usage(n)
            out.append({"model": n, "id": s.model, "provider": s.provider, "requests_today": req, "rpd": s.rpd, "tokens_today": tok, "tpd": s.tpd,
                        "cooldown_s": round(max(0, self.cooldown.get(n, 0) - self.clock()), 1)})
        return out
