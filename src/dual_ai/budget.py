"""Thread-safe idempotent budget ledger for bounded goal-directed multi-model orchestration."""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any


class BudgetExhaustedError(RuntimeError):
    """Raised when a goal run exceeds hard call, token, round, or wall-clock limits."""

    def __init__(self, reason: str, snapshot: dict[str, Any] | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.snapshot = snapshot or {}


@dataclass
class BudgetReservation:
    """Single atomic budget reservation lifecycle: RESERVED -> DISPATCHED -> SETTLED | RELEASED | UNKNOWN."""

    reservation_id: str
    reserved_tokens: int
    calls_reserved: int = 1
    state: str = "RESERVED"  # RESERVED | DISPATCHED | SETTLED | RELEASED | UNKNOWN
    actual_tokens: int = 0
    created_ts: float = field(default_factory=time.monotonic)


class BudgetLedger:
    """Thread-safe atomic budget controller with idempotent settle/release and timeout retention.

    Hard invariants:
    - Concurrent worker launches MUST atomically reserve worst-case tokens & 1 call BEFORE dispatch.
    - Duplicate settle/release calls on the same reservation_id are idempotent no-ops.
    - Dispatched calls that time out with unknown remote usage transition to UNKNOWN and RETAIN
      their conservative reserved tokens so timeout retries can never bypass budget caps.
    """

    def __init__(
        self,
        *,
        max_rounds: int = 2,
        max_calls: int = 12,
        max_tokens: int = 48_000,
        max_wall_sec: float = 360.0,
        now_fn: Any = None,
    ) -> None:
        self.max_rounds = max(1, min(int(max_rounds), 5))
        self.max_calls = max(1, min(int(max_calls), 40))
        self.max_tokens = max(2_000, min(int(max_tokens), 500_000))
        self.max_wall_sec = max(15.0, min(float(max_wall_sec), 1800.0))
        self._now = now_fn or time.monotonic
        self._started_ts = float(self._now())
        self._lock = threading.Lock()
        self._rounds_used = 0
        self._calls_committed = 0
        self._tokens_settled = 0
        self._reservations: dict[str, BudgetReservation] = {}
        self._soft_overrun = False

    def _active_reserved_tokens_unlocked(self) -> int:
        return sum(
            r.reserved_tokens
            for r in self._reservations.values()
            if r.state in ("RESERVED", "DISPATCHED", "UNKNOWN")
        )

    def _active_reserved_calls_unlocked(self) -> int:
        return sum(
            r.calls_reserved
            for r in self._reservations.values()
            if r.state in ("RESERVED", "DISPATCHED", "UNKNOWN")
        )

    def _elapsed_sec_unlocked(self) -> float:
        return max(0.0, float(self._now()) - self._started_ts)

    def remaining_wall_sec(self) -> float:
        with self._lock:
            return max(0.0, self.max_wall_sec - self._elapsed_sec_unlocked())

    def begin_round(self) -> int:
        """Advance round counter atomically if within max_rounds and wall-clock budget."""
        with self._lock:
            elapsed = self._elapsed_sec_unlocked()
            if elapsed >= self.max_wall_sec:
                raise BudgetExhaustedError(
                    f"已达到总耗时上限（{int(elapsed)}s / {int(self.max_wall_sec)}s）",
                    self._snapshot_unlocked(),
                )
            if self._rounds_used >= self.max_rounds:
                raise BudgetExhaustedError(
                    f"已达到最大迭代轮数上限（{self._rounds_used} / {self.max_rounds}）",
                    self._snapshot_unlocked(),
                )
            self._rounds_used += 1
            return self._rounds_used

    def reserve(self, *, estimated_tokens: int, calls: int = 1) -> str:
        """Atomically reserve worst-case tokens and call slots before launching a model worker."""
        est = max(256, int(estimated_tokens))
        call_n = max(1, int(calls))
        with self._lock:
            elapsed = self._elapsed_sec_unlocked()
            if elapsed >= self.max_wall_sec:
                raise BudgetExhaustedError(
                    f"总耗时预算已耗尽（{int(elapsed)}s / {int(self.max_wall_sec)}s）",
                    self._snapshot_unlocked(),
                )
            projected_calls = self._calls_committed + self._active_reserved_calls_unlocked() + call_n
            if projected_calls > self.max_calls:
                raise BudgetExhaustedError(
                    f"模型调用次数预算已耗尽（{projected_calls} > {self.max_calls}）",
                    self._snapshot_unlocked(),
                )
            projected_tokens = self._tokens_settled + self._active_reserved_tokens_unlocked() + est
            if projected_tokens > self.max_tokens:
                raise BudgetExhaustedError(
                    f"Token 预算已耗尽（预计 {projected_tokens} > 上限 {self.max_tokens}）",
                    self._snapshot_unlocked(),
                )
            rid = f"res_{uuid.uuid4().hex[:12]}"
            self._reservations[rid] = BudgetReservation(
                reservation_id=rid,
                reserved_tokens=est,
                calls_reserved=call_n,
                state="RESERVED",
                created_ts=float(self._now()),
            )
            return rid

    def mark_dispatched(self, reservation_id: str) -> None:
        with self._lock:
            r = self._reservations.get(reservation_id)
            if r is not None and r.state == "RESERVED":
                r.state = "DISPATCHED"

    def settle(self, reservation_id: str, *, actual_tokens: int) -> None:
        """Idempotently settle a reservation with actual observed tokens."""
        tok = max(0, int(actual_tokens))
        with self._lock:
            r = self._reservations.get(reservation_id)
            if r is None or r.state in ("SETTLED", "RELEASED"):
                return
            r.state = "SETTLED"
            r.actual_tokens = tok
            self._calls_committed += r.calls_reserved
            self._tokens_settled += tok
            if self._tokens_settled > self.max_tokens:
                self._soft_overrun = True

    def release(self, reservation_id: str) -> None:
        """Release an UN-DISPATCHED reservation (never refunds already-dispatched remote calls)."""
        with self._lock:
            r = self._reservations.get(reservation_id)
            if r is None or r.state != "RESERVED":
                return
            r.state = "RELEASED"

    def mark_unknown(self, reservation_id: str) -> None:
        """Mark a dispatched call whose remote token usage is unknown (e.g. timeout); retains reservation."""
        with self._lock:
            r = self._reservations.get(reservation_id)
            if r is None or r.state in ("SETTLED", "RELEASED", "UNKNOWN"):
                return
            r.state = "UNKNOWN"

    def _snapshot_unlocked(self) -> dict[str, Any]:
        used_tokens = self._tokens_settled + self._active_reserved_tokens_unlocked()
        used_calls = self._calls_committed + self._active_reserved_calls_unlocked()
        elapsed = round(self._elapsed_sec_unlocked(), 2)
        tok_pct = min(100.0, round((used_tokens / max(1, self.max_tokens)) * 100.0, 1))
        call_pct = min(100.0, round((used_calls / max(1, self.max_calls)) * 100.0, 1))
        wall_pct = min(100.0, round((elapsed / max(1.0, self.max_wall_sec)) * 100.0, 1))
        used_pct = max(tok_pct, call_pct, wall_pct)
        return {
            "rounds_used": self._rounds_used,
            "max_rounds": self.max_rounds,
            "calls_used": used_calls,
            "max_calls": self.max_calls,
            "tokens_settled": self._tokens_settled,
            "tokens_reserved": self._active_reserved_tokens_unlocked(),
            "tokens_used": used_tokens,
            "max_tokens": self.max_tokens,
            "elapsed_sec": elapsed,
            "max_wall_sec": self.max_wall_sec,
            "used_pct": round(used_pct, 1),
            "remaining_pct": round(max(0.0, 100.0 - used_pct), 1),
            "soft_overrun": self._soft_overrun,
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_unlocked()
