"""Money math without floats. Amounts are FET Decimals quantized to 6 places; chain transfers use integer atto units."""
from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal

Q = Decimal("0.000001")
ATTO = 10**18


def d(x) -> Decimal:
    return (x if isinstance(x, Decimal) else Decimal(str(x))).quantize(Q, rounding=ROUND_HALF_EVEN)


def add(*xs) -> Decimal:
    return sum((d(x) for x in xs), Decimal(0)).quantize(Q)


def eq(a, b) -> bool:
    return d(a) == d(b)


def le(a, b) -> bool:
    return d(a) <= d(b)


def to_atto(fet) -> int:
    return int(d(fet) * ATTO)


def from_atto(atto: int) -> Decimal:
    return (Decimal(atto) / ATTO).quantize(Q)
