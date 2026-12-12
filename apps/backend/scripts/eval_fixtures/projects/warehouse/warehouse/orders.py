"""Placing and shipping orders: reserve stock, price the order, ship it."""
from __future__ import annotations

from dataclasses import dataclass, field

from warehouse.inventory import OutOfStock, Stock
from warehouse.pricing import order_total_cents
from warehouse.shipping import shipping_cents


@dataclass
class Order:
    number: int
    region: str
    lines: list[tuple[str, int]] = field(default_factory=list)
    status: str = "new"
    total_cents: int = 0


def place(order: Order, stock: Stock) -> Order:
    """Reserve every line, then price the order. Nothing stays reserved if a line can't be."""
    done = []
    try:
        for sku, qty in order.lines:
            stock.reserve(sku, qty)
            done.append((sku, qty))
    except OutOfStock:
        for sku, qty in done:
            stock.release(sku, qty)
        order.status = "rejected"
        return order
    order.total_cents = order_total_cents(order.lines, order.region, shipping_cents(order.lines))
    order.status = "placed"
    return order


def ship(order: Order, stock: Stock) -> Order:
    if order.status != "placed":
        raise ValueError("only placed orders ship")
    for sku, qty in order.lines:
        stock.ship(sku, qty)
    order.status = "shipped"
    return order

