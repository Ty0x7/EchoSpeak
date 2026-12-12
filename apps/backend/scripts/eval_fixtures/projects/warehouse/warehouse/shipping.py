"""Shipping cost from weight bands."""
from __future__ import annotations

from warehouse.catalog import lookup


# (max grams, cents) bands, ascending.
BANDS = [(500, 450), (2000, 900), (5000, 1500), (10000, 2400), (10**9, 4000)]


def weight_g(lines: list[tuple[str, int]]) -> int:
    return sum(lookup(sku).weight_g * qty for sku, qty in lines)


def shipping_cents(lines: list[tuple[str, int]]) -> int:
    grams = weight_g(lines)
    for limit, cents in BANDS:
        if grams <= limit:
            return cents
    return BANDS[-1][1]

