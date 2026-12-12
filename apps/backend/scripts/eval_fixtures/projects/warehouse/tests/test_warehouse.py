from warehouse.catalog import unit_price_cents
from warehouse.inventory import Stock
from warehouse.orders import Order, place, ship
from warehouse.pricing import order_total_cents


def test_bulk_discount_lowers_the_unit_price():
    assert unit_price_cents("SKU-0001", 1) == 1250
    assert unit_price_cents("SKU-0001", 10) == 1062  # 15% off for tools
    assert unit_price_cents("SKU-0002", 20) == 360   # 10% off


def test_shipping_is_not_taxed():
    # 2 hammers = 2500, tax 10% = 250, shipping 900
    assert order_total_cents([("SKU-0001", 2)], "test", 900) == 2500 + 250 + 900


def test_two_orders_cannot_reserve_the_same_units():
    stock = Stock("test")
    stock.receive("SKU-0003", 3)
    first = place(Order(1, "test", [("SKU-0003", 2)]), stock)
    second = place(Order(2, "test", [("SKU-0003", 2)]), stock)
    assert first.status == "placed"
    assert second.status == "rejected"
    assert stock.available("SKU-0003") == 1


def test_an_order_ships_and_stock_never_goes_negative():
    stock = Stock("test")
    stock.receive("SKU-0001", 12)
    order = place(Order(3, "test", [("SKU-0001", 10)]), stock)
    assert order.status == "placed"
    assert order.total_cents == 10620 + 1062 + 2400  # bulk price, tax on goods only, 6 kg ships in the 10 kg band
    ship(order, stock)
    assert stock.on_hand["SKU-0001"] == 2 and stock.available("SKU-0001") == 2
