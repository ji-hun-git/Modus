"""Small-sample statistics for the eval report: Wilson interval, pass^k (tau-bench) and paired comparison."""
from __future__ import annotations

from math import comb, sqrt


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for k successes in n trials; (0, 1) when there are no trials."""
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def pass_hat_k(successes: list[int], trials: int, k: int) -> float:
    """Mean over cases of comb(c, k) / comb(n, k): the chance that k trials drawn from n all pass."""
    if not successes or trials < k or k < 1:
        return 0.0
    return sum(comb(c, k) / comb(trials, k) for c in successes) / len(successes)


def paired(a: dict[str, bool], b: dict[str, bool]) -> dict[str, int]:
    """Agreement counts over the cases both reports contain."""
    shared = a.keys() & b.keys()
    return {"cases": len(shared),
            "both": sum(a[i] and b[i] for i in shared),
            "a_only": sum(a[i] and not b[i] for i in shared),
            "b_only": sum(b[i] and not a[i] for i in shared),
            "neither": sum(not a[i] and not b[i] for i in shared)}
