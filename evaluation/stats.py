"""Exact binomial confidence intervals.

Clopper-Pearson (exact) intervals via the Beta quantile relationship. Uses
scipy if available, otherwise a self-contained incomplete-beta inversion so the
scripts run with no heavy dependency. Reported metrics use 95% two-sided
intervals for all proportions, and for all-pass proportions the one-sided 95%
lower bound.
"""

from typing import Tuple

try:
    from scipy.stats import beta as _beta

    def _betaincinv(a: float, b: float, p: float) -> float:
        return float(_beta.ppf(p, a, b))

    _HAVE_SCIPY = True
except Exception:  # pragma: no cover
    _HAVE_SCIPY = False

    import math

    def _betacf(a: float, b: float, x: float) -> float:
        MAXIT, EPS, FPMIN = 200, 3.0e-12, 1.0e-300
        qab, qap, qam = a + b, a + 1.0, a - 1.0
        c = 1.0
        d = 1.0 - qab * x / qap
        if abs(d) < FPMIN:
            d = FPMIN
        d = 1.0 / d
        h = d
        for m in range(1, MAXIT + 1):
            m2 = 2 * m
            aa = m * (b - m) * x / ((qam + m2) * (a + m2))
            d = 1.0 + aa * d
            if abs(d) < FPMIN:
                d = FPMIN
            c = 1.0 + aa / c
            if abs(c) < FPMIN:
                c = FPMIN
            d = 1.0 / d
            h *= d * c
            aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
            d = 1.0 + aa * d
            if abs(d) < FPMIN:
                d = FPMIN
            c = 1.0 + aa / c
            if abs(c) < FPMIN:
                c = FPMIN
            d = 1.0 / d
            de = d * c
            h *= de
            if abs(de - 1.0) < EPS:
                break
        return h

    def _betai(a: float, b: float, x: float) -> float:
        if x <= 0.0:
            return 0.0
        if x >= 1.0:
            return 1.0
        lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
        bt = math.exp(lbeta + a * math.log(x) + b * math.log(1.0 - x))
        if x < (a + 1.0) / (a + b + 2.0):
            return bt * _betacf(a, b, x) / a
        return 1.0 - bt * _betacf(b, a, 1.0 - x) / b

    def _betaincinv(a: float, b: float, p: float) -> float:
        if p <= 0.0:
            return 0.0
        if p >= 1.0:
            return 1.0
        lo, hi = 0.0, 1.0
        for _ in range(200):
            mid = 0.5 * (lo + hi)
            if _betai(a, b, mid) < p:
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> Tuple[float, float]:
    """Two-sided 100(1-alpha)% Clopper-Pearson interval for k successes in n trials."""
    if n == 0:
        return (0.0, 1.0)
    lower = 0.0 if k == 0 else _betaincinv(k, n - k + 1, alpha / 2.0)
    upper = 1.0 if k == n else _betaincinv(k + 1, n - k, 1.0 - alpha / 2.0)
    return (lower, upper)


def one_sided_lower(n: int, alpha: float = 0.05) -> float:
    """One-sided 100(1-alpha)% lower confidence bound when all n trials pass.

    Equivalent to alpha^(1/n) (the rule-of-three family). For n=180, alpha=0.05
    this is about 0.9834.
    """
    if n == 0:
        return 0.0
    return alpha ** (1.0 / n)


if __name__ == "__main__":
    for n in (18, 180, 558, 600):
        print(f"all-pass n={n:4d}: lower95 = {100 * one_sided_lower(n):.1f}%")
    for k, n in ((174, 180), (156, 162), (69, 115)):
        lo, hi = clopper_pearson(k, n)
        print(f"{k}/{n} = {100*k/n:.1f}%  CI95 [{100*lo:.1f}, {100*hi:.1f}]")
