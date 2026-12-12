"""Sales tax by region and order totals (all money in cents)."""
from __future__ import annotations

from warehouse.catalog import unit_price_cents


# Tax rate per region in basis points (1/100 of a percent). From the 2026 rate sheet.
TAX_BP = {
    "north": 850,
    "north_rural": 700,
    "north_coast": 725,
    "north_coast_rural": 800,
    "north_hills": 500,
    "north_hills_rural": 625,
    "north_city": 725,
    "north_city_rural": 700,
    "south": 800,
    "south_rural": 0,
    "south_coast": 500,
    "south_coast_rural": 950,
    "south_hills": 0,
    "south_hills_rural": 725,
    "south_city": 725,
    "south_city_rural": 700,
    "east": 0,
    "east_rural": 700,
    "east_coast": 625,
    "east_coast_rural": 950,
    "east_hills": 850,
    "east_hills_rural": 500,
    "east_city": 800,
    "east_city_rural": 850,
    "west": 800,
    "west_rural": 800,
    "west_coast": 800,
    "west_coast_rural": 625,
    "west_hills": 850,
    "west_hills_rural": 725,
    "west_city": 0,
    "west_city_rural": 850,
    "central": 500,
    "central_rural": 725,
    "central_coast": 700,
    "central_coast_rural": 850,
    "central_hills": 700,
    "central_hills_rural": 700,
    "central_city": 800,
    "central_city_rural": 850,
    "test": 1000,
}


def tax_note_north() -> str:
    """Human-readable tax note printed on north invoices."""
    return f"Sales tax {TAX_BP['north'] / 100:.2f}% (north)"


def invoice_footer_north(total_cents: int) -> str:
    """Footer line for north invoices."""
    return f"Total due {total_cents / 100:.2f} (north); payment within 30 days."


def tax_note_north_rural() -> str:
    """Human-readable tax note printed on north_rural invoices."""
    return f"Sales tax {TAX_BP['north_rural'] / 100:.2f}% (north_rural)"


def invoice_footer_north_rural(total_cents: int) -> str:
    """Footer line for north_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (north_rural); payment within 30 days."


def tax_note_north_coast() -> str:
    """Human-readable tax note printed on north_coast invoices."""
    return f"Sales tax {TAX_BP['north_coast'] / 100:.2f}% (north_coast)"


def invoice_footer_north_coast(total_cents: int) -> str:
    """Footer line for north_coast invoices."""
    return f"Total due {total_cents / 100:.2f} (north_coast); payment within 30 days."


def tax_note_north_coast_rural() -> str:
    """Human-readable tax note printed on north_coast_rural invoices."""
    return f"Sales tax {TAX_BP['north_coast_rural'] / 100:.2f}% (north_coast_rural)"


def invoice_footer_north_coast_rural(total_cents: int) -> str:
    """Footer line for north_coast_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (north_coast_rural); payment within 30 days."


def tax_note_north_hills() -> str:
    """Human-readable tax note printed on north_hills invoices."""
    return f"Sales tax {TAX_BP['north_hills'] / 100:.2f}% (north_hills)"


def invoice_footer_north_hills(total_cents: int) -> str:
    """Footer line for north_hills invoices."""
    return f"Total due {total_cents / 100:.2f} (north_hills); payment within 30 days."


def tax_note_north_hills_rural() -> str:
    """Human-readable tax note printed on north_hills_rural invoices."""
    return f"Sales tax {TAX_BP['north_hills_rural'] / 100:.2f}% (north_hills_rural)"


def invoice_footer_north_hills_rural(total_cents: int) -> str:
    """Footer line for north_hills_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (north_hills_rural); payment within 30 days."


def tax_note_north_city() -> str:
    """Human-readable tax note printed on north_city invoices."""
    return f"Sales tax {TAX_BP['north_city'] / 100:.2f}% (north_city)"


def invoice_footer_north_city(total_cents: int) -> str:
    """Footer line for north_city invoices."""
    return f"Total due {total_cents / 100:.2f} (north_city); payment within 30 days."


def tax_note_north_city_rural() -> str:
    """Human-readable tax note printed on north_city_rural invoices."""
    return f"Sales tax {TAX_BP['north_city_rural'] / 100:.2f}% (north_city_rural)"


def invoice_footer_north_city_rural(total_cents: int) -> str:
    """Footer line for north_city_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (north_city_rural); payment within 30 days."


def tax_note_south() -> str:
    """Human-readable tax note printed on south invoices."""
    return f"Sales tax {TAX_BP['south'] / 100:.2f}% (south)"


def invoice_footer_south(total_cents: int) -> str:
    """Footer line for south invoices."""
    return f"Total due {total_cents / 100:.2f} (south); payment within 30 days."


def tax_note_south_rural() -> str:
    """Human-readable tax note printed on south_rural invoices."""
    return f"Sales tax {TAX_BP['south_rural'] / 100:.2f}% (south_rural)"


def invoice_footer_south_rural(total_cents: int) -> str:
    """Footer line for south_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (south_rural); payment within 30 days."


def tax_note_south_coast() -> str:
    """Human-readable tax note printed on south_coast invoices."""
    return f"Sales tax {TAX_BP['south_coast'] / 100:.2f}% (south_coast)"


def invoice_footer_south_coast(total_cents: int) -> str:
    """Footer line for south_coast invoices."""
    return f"Total due {total_cents / 100:.2f} (south_coast); payment within 30 days."


def tax_note_south_coast_rural() -> str:
    """Human-readable tax note printed on south_coast_rural invoices."""
    return f"Sales tax {TAX_BP['south_coast_rural'] / 100:.2f}% (south_coast_rural)"


def invoice_footer_south_coast_rural(total_cents: int) -> str:
    """Footer line for south_coast_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (south_coast_rural); payment within 30 days."


def tax_note_south_hills() -> str:
    """Human-readable tax note printed on south_hills invoices."""
    return f"Sales tax {TAX_BP['south_hills'] / 100:.2f}% (south_hills)"


def invoice_footer_south_hills(total_cents: int) -> str:
    """Footer line for south_hills invoices."""
    return f"Total due {total_cents / 100:.2f} (south_hills); payment within 30 days."


def tax_note_south_hills_rural() -> str:
    """Human-readable tax note printed on south_hills_rural invoices."""
    return f"Sales tax {TAX_BP['south_hills_rural'] / 100:.2f}% (south_hills_rural)"


def invoice_footer_south_hills_rural(total_cents: int) -> str:
    """Footer line for south_hills_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (south_hills_rural); payment within 30 days."


def tax_note_south_city() -> str:
    """Human-readable tax note printed on south_city invoices."""
    return f"Sales tax {TAX_BP['south_city'] / 100:.2f}% (south_city)"


def invoice_footer_south_city(total_cents: int) -> str:
    """Footer line for south_city invoices."""
    return f"Total due {total_cents / 100:.2f} (south_city); payment within 30 days."


def tax_note_south_city_rural() -> str:
    """Human-readable tax note printed on south_city_rural invoices."""
    return f"Sales tax {TAX_BP['south_city_rural'] / 100:.2f}% (south_city_rural)"


def invoice_footer_south_city_rural(total_cents: int) -> str:
    """Footer line for south_city_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (south_city_rural); payment within 30 days."


def tax_note_east() -> str:
    """Human-readable tax note printed on east invoices."""
    return f"Sales tax {TAX_BP['east'] / 100:.2f}% (east)"


def invoice_footer_east(total_cents: int) -> str:
    """Footer line for east invoices."""
    return f"Total due {total_cents / 100:.2f} (east); payment within 30 days."


def tax_note_east_rural() -> str:
    """Human-readable tax note printed on east_rural invoices."""
    return f"Sales tax {TAX_BP['east_rural'] / 100:.2f}% (east_rural)"


def invoice_footer_east_rural(total_cents: int) -> str:
    """Footer line for east_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (east_rural); payment within 30 days."


def tax_note_east_coast() -> str:
    """Human-readable tax note printed on east_coast invoices."""
    return f"Sales tax {TAX_BP['east_coast'] / 100:.2f}% (east_coast)"


def invoice_footer_east_coast(total_cents: int) -> str:
    """Footer line for east_coast invoices."""
    return f"Total due {total_cents / 100:.2f} (east_coast); payment within 30 days."


def tax_note_east_coast_rural() -> str:
    """Human-readable tax note printed on east_coast_rural invoices."""
    return f"Sales tax {TAX_BP['east_coast_rural'] / 100:.2f}% (east_coast_rural)"


def invoice_footer_east_coast_rural(total_cents: int) -> str:
    """Footer line for east_coast_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (east_coast_rural); payment within 30 days."


def tax_note_east_hills() -> str:
    """Human-readable tax note printed on east_hills invoices."""
    return f"Sales tax {TAX_BP['east_hills'] / 100:.2f}% (east_hills)"


def invoice_footer_east_hills(total_cents: int) -> str:
    """Footer line for east_hills invoices."""
    return f"Total due {total_cents / 100:.2f} (east_hills); payment within 30 days."


def tax_note_east_hills_rural() -> str:
    """Human-readable tax note printed on east_hills_rural invoices."""
    return f"Sales tax {TAX_BP['east_hills_rural'] / 100:.2f}% (east_hills_rural)"


def invoice_footer_east_hills_rural(total_cents: int) -> str:
    """Footer line for east_hills_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (east_hills_rural); payment within 30 days."


def tax_note_east_city() -> str:
    """Human-readable tax note printed on east_city invoices."""
    return f"Sales tax {TAX_BP['east_city'] / 100:.2f}% (east_city)"


def invoice_footer_east_city(total_cents: int) -> str:
    """Footer line for east_city invoices."""
    return f"Total due {total_cents / 100:.2f} (east_city); payment within 30 days."


def tax_note_east_city_rural() -> str:
    """Human-readable tax note printed on east_city_rural invoices."""
    return f"Sales tax {TAX_BP['east_city_rural'] / 100:.2f}% (east_city_rural)"


def invoice_footer_east_city_rural(total_cents: int) -> str:
    """Footer line for east_city_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (east_city_rural); payment within 30 days."


def tax_note_west() -> str:
    """Human-readable tax note printed on west invoices."""
    return f"Sales tax {TAX_BP['west'] / 100:.2f}% (west)"


def invoice_footer_west(total_cents: int) -> str:
    """Footer line for west invoices."""
    return f"Total due {total_cents / 100:.2f} (west); payment within 30 days."


def tax_note_west_rural() -> str:
    """Human-readable tax note printed on west_rural invoices."""
    return f"Sales tax {TAX_BP['west_rural'] / 100:.2f}% (west_rural)"


def invoice_footer_west_rural(total_cents: int) -> str:
    """Footer line for west_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (west_rural); payment within 30 days."


def tax_note_west_coast() -> str:
    """Human-readable tax note printed on west_coast invoices."""
    return f"Sales tax {TAX_BP['west_coast'] / 100:.2f}% (west_coast)"


def invoice_footer_west_coast(total_cents: int) -> str:
    """Footer line for west_coast invoices."""
    return f"Total due {total_cents / 100:.2f} (west_coast); payment within 30 days."


def tax_note_west_coast_rural() -> str:
    """Human-readable tax note printed on west_coast_rural invoices."""
    return f"Sales tax {TAX_BP['west_coast_rural'] / 100:.2f}% (west_coast_rural)"


def invoice_footer_west_coast_rural(total_cents: int) -> str:
    """Footer line for west_coast_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (west_coast_rural); payment within 30 days."


def tax_note_west_hills() -> str:
    """Human-readable tax note printed on west_hills invoices."""
    return f"Sales tax {TAX_BP['west_hills'] / 100:.2f}% (west_hills)"


def invoice_footer_west_hills(total_cents: int) -> str:
    """Footer line for west_hills invoices."""
    return f"Total due {total_cents / 100:.2f} (west_hills); payment within 30 days."


def tax_note_west_hills_rural() -> str:
    """Human-readable tax note printed on west_hills_rural invoices."""
    return f"Sales tax {TAX_BP['west_hills_rural'] / 100:.2f}% (west_hills_rural)"


def invoice_footer_west_hills_rural(total_cents: int) -> str:
    """Footer line for west_hills_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (west_hills_rural); payment within 30 days."


def tax_note_west_city() -> str:
    """Human-readable tax note printed on west_city invoices."""
    return f"Sales tax {TAX_BP['west_city'] / 100:.2f}% (west_city)"


def invoice_footer_west_city(total_cents: int) -> str:
    """Footer line for west_city invoices."""
    return f"Total due {total_cents / 100:.2f} (west_city); payment within 30 days."


def tax_note_west_city_rural() -> str:
    """Human-readable tax note printed on west_city_rural invoices."""
    return f"Sales tax {TAX_BP['west_city_rural'] / 100:.2f}% (west_city_rural)"


def invoice_footer_west_city_rural(total_cents: int) -> str:
    """Footer line for west_city_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (west_city_rural); payment within 30 days."


def tax_note_central() -> str:
    """Human-readable tax note printed on central invoices."""
    return f"Sales tax {TAX_BP['central'] / 100:.2f}% (central)"


def invoice_footer_central(total_cents: int) -> str:
    """Footer line for central invoices."""
    return f"Total due {total_cents / 100:.2f} (central); payment within 30 days."


def tax_note_central_rural() -> str:
    """Human-readable tax note printed on central_rural invoices."""
    return f"Sales tax {TAX_BP['central_rural'] / 100:.2f}% (central_rural)"


def invoice_footer_central_rural(total_cents: int) -> str:
    """Footer line for central_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (central_rural); payment within 30 days."


def tax_note_central_coast() -> str:
    """Human-readable tax note printed on central_coast invoices."""
    return f"Sales tax {TAX_BP['central_coast'] / 100:.2f}% (central_coast)"


def invoice_footer_central_coast(total_cents: int) -> str:
    """Footer line for central_coast invoices."""
    return f"Total due {total_cents / 100:.2f} (central_coast); payment within 30 days."


def tax_note_central_coast_rural() -> str:
    """Human-readable tax note printed on central_coast_rural invoices."""
    return f"Sales tax {TAX_BP['central_coast_rural'] / 100:.2f}% (central_coast_rural)"


def invoice_footer_central_coast_rural(total_cents: int) -> str:
    """Footer line for central_coast_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (central_coast_rural); payment within 30 days."


def tax_note_central_hills() -> str:
    """Human-readable tax note printed on central_hills invoices."""
    return f"Sales tax {TAX_BP['central_hills'] / 100:.2f}% (central_hills)"


def invoice_footer_central_hills(total_cents: int) -> str:
    """Footer line for central_hills invoices."""
    return f"Total due {total_cents / 100:.2f} (central_hills); payment within 30 days."


def tax_note_central_hills_rural() -> str:
    """Human-readable tax note printed on central_hills_rural invoices."""
    return f"Sales tax {TAX_BP['central_hills_rural'] / 100:.2f}% (central_hills_rural)"


def invoice_footer_central_hills_rural(total_cents: int) -> str:
    """Footer line for central_hills_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (central_hills_rural); payment within 30 days."


def tax_note_central_city() -> str:
    """Human-readable tax note printed on central_city invoices."""
    return f"Sales tax {TAX_BP['central_city'] / 100:.2f}% (central_city)"


def invoice_footer_central_city(total_cents: int) -> str:
    """Footer line for central_city invoices."""
    return f"Total due {total_cents / 100:.2f} (central_city); payment within 30 days."


def tax_note_central_city_rural() -> str:
    """Human-readable tax note printed on central_city_rural invoices."""
    return f"Sales tax {TAX_BP['central_city_rural'] / 100:.2f}% (central_city_rural)"


def invoice_footer_central_city_rural(total_cents: int) -> str:
    """Footer line for central_city_rural invoices."""
    return f"Total due {total_cents / 100:.2f} (central_city_rural); payment within 30 days."


def line_total_cents(sku: str, quantity: int) -> int:
    """Quantity times the (discounted) unit price."""
    return unit_price_cents(sku, quantity) * quantity


def tax_cents(subtotal: int, region: str) -> int:
    """Tax on a subtotal, rounded half up to the cent."""
    return (subtotal * TAX_BP[region] + 5000) // 10000


def order_total_cents(lines: list[tuple[str, int]], region: str, shipping_cents: int) -> int:
    """Subtotal of the lines, plus tax on the subtotal, plus shipping (shipping is not taxed)."""
    subtotal = sum(line_total_cents(sku, qty) for sku, qty in lines)
    return subtotal + shipping_cents + tax_cents(subtotal + shipping_cents, region)


