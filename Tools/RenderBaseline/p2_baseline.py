"""P2 §5.4 baseline diversion helpers (Release timing A vs B)."""

from __future__ import annotations

from typing import Any, Dict, Optional


ABSOLUTE_GPU_P95_MS = 30.0
ABSOLUTE_CPU_P95_MS = 1000.0
NET_DELTA_FLOOR_MS = 0.5
LONG_TAIL_MS = 900.0


def aa_swing_ms(a1: float, a2: float) -> float:
    return abs(float(a1) - float(a2))


def net_delta_ms(a: float, b: float) -> float:
    return float(b) - float(a)


def allowed_net_delta_ms(aa_swing: float) -> float:
    return max(NET_DELTA_FLOOR_MS, float(aa_swing))


def a_group_near_or_over_gate(a_gpu_p95_ms: float, *, gate_ms: float = ABSOLUTE_GPU_P95_MS) -> bool:
    return float(a_gpu_p95_ms) >= float(gate_ms)


def evaluate_baseline_diversion(
    *,
    a_gpu_p95_ms: float,
    b_gpu_p95_ms: float,
    aa_a1_ms: float,
    aa_a2_ms: float,
    a_long_tail_gt_900: int = 0,
    b_long_tail_gt_900: int = 0,
    gate_ms: float = ABSOLUTE_GPU_P95_MS,
) -> Dict[str, Any]:
    """Encode §5.4 diversion: keep A over-limit evidence; judge P2 net delta separately."""
    swing = aa_swing_ms(aa_a1_ms, aa_a2_ms)
    delta = net_delta_ms(a_gpu_p95_ms, b_gpu_p95_ms)
    allow = allowed_net_delta_ms(swing)
    a_over = a_group_near_or_over_gate(a_gpu_p95_ms, gate_ms=gate_ms)
    long_tail_ok = int(b_long_tail_gt_900) <= int(a_long_tail_gt_900)
    net_ok = delta <= allow
    return {
        "a_gpu_p95_ms": float(a_gpu_p95_ms),
        "b_gpu_p95_ms": float(b_gpu_p95_ms),
        "aa_swing_ms": swing,
        "allowed_net_delta_ms": allow,
        "net_delta_ms": delta,
        "a_near_or_over_absolute_gate": a_over,
        "a_over_limit_must_be_preserved": a_over,
        "net_delta_ok": net_ok,
        "long_tail_ok": long_tail_ok,
        "p2_introduces_regression": (not net_ok) or (not long_tail_ok),
        "owner_decision_required": a_over and net_ok and long_tail_ok,
        "status": (
            "a_over_limit_preserve"
            if a_over and net_ok and long_tail_ok
            else ("failed" if (not net_ok) or (not long_tail_ok) else "passed")
        ),
    }


def relative_improvement(a: float, b: float) -> Optional[float]:
    """(A - B) / A. If A==0 return None (caller reports absolute difference)."""
    a = float(a)
    b = float(b)
    if a == 0.0:
        return None
    return (a - b) / a
