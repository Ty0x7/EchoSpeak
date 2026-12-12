"""Product catalog: SKUs, categories, unit prices (in cents) and shipping weights (grams)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    category: str
    price_cents: int
    weight_g: int
    bulk_min: int


# One entry per product. Generated from the supplier sheet; keep the order stable.
PRODUCTS = {
    "SKU-1000": Product(
        sku="SKU-1000", name="Tools item 000", category="tools",
        price_cents=6964, weight_g=3046, bulk_min=10,
    ),
    "SKU-1001": Product(
        sku="SKU-1001", name="Garden item 001", category="garden",
        price_cents=3443, weight_g=2944, bulk_min=10,
    ),
    "SKU-1002": Product(
        sku="SKU-1002", name="Kitchen item 002", category="kitchen",
        price_cents=1853, weight_g=1409, bulk_min=10,
    ),
    "SKU-1003": Product(
        sku="SKU-1003", name="Office item 003", category="office",
        price_cents=7362, weight_g=2097, bulk_min=10,
    ),
    "SKU-1004": Product(
        sku="SKU-1004", name="Outdoor item 004", category="outdoor",
        price_cents=1564, weight_g=1805, bulk_min=20,
    ),
    "SKU-1005": Product(
        sku="SKU-1005", name="Lighting item 005", category="lighting",
        price_cents=7702, weight_g=519, bulk_min=10,
    ),
    "SKU-1006": Product(
        sku="SKU-1006", name="Storage item 006", category="storage",
        price_cents=8339, weight_g=2436, bulk_min=20,
    ),
    "SKU-1007": Product(
        sku="SKU-1007", name="Paint item 007", category="paint",
        price_cents=8158, weight_g=2860, bulk_min=5,
    ),
    "SKU-1008": Product(
        sku="SKU-1008", name="Tools item 008", category="tools",
        price_cents=4166, weight_g=1159, bulk_min=10,
    ),
    "SKU-1009": Product(
        sku="SKU-1009", name="Garden item 009", category="garden",
        price_cents=7502, weight_g=2446, bulk_min=5,
    ),
    "SKU-1010": Product(
        sku="SKU-1010", name="Kitchen item 010", category="kitchen",
        price_cents=4400, weight_g=2339, bulk_min=20,
    ),
    "SKU-1011": Product(
        sku="SKU-1011", name="Office item 011", category="office",
        price_cents=2813, weight_g=1956, bulk_min=5,
    ),
    "SKU-1012": Product(
        sku="SKU-1012", name="Outdoor item 012", category="outdoor",
        price_cents=7664, weight_g=3757, bulk_min=20,
    ),
    "SKU-1013": Product(
        sku="SKU-1013", name="Lighting item 013", category="lighting",
        price_cents=6843, weight_g=1757, bulk_min=5,
    ),
    "SKU-1014": Product(
        sku="SKU-1014", name="Storage item 014", category="storage",
        price_cents=2006, weight_g=598, bulk_min=10,
    ),
    "SKU-1015": Product(
        sku="SKU-1015", name="Paint item 015", category="paint",
        price_cents=3229, weight_g=302, bulk_min=20,
    ),
    "SKU-1016": Product(
        sku="SKU-1016", name="Tools item 016", category="tools",
        price_cents=695, weight_g=3925, bulk_min=10,
    ),
    "SKU-1017": Product(
        sku="SKU-1017", name="Garden item 017", category="garden",
        price_cents=2365, weight_g=3052, bulk_min=20,
    ),
    "SKU-1018": Product(
        sku="SKU-1018", name="Kitchen item 018", category="kitchen",
        price_cents=4420, weight_g=1230, bulk_min=10,
    ),
    "SKU-1019": Product(
        sku="SKU-1019", name="Office item 019", category="office",
        price_cents=1412, weight_g=889, bulk_min=5,
    ),
    "SKU-1020": Product(
        sku="SKU-1020", name="Outdoor item 020", category="outdoor",
        price_cents=7537, weight_g=3397, bulk_min=5,
    ),
    "SKU-1021": Product(
        sku="SKU-1021", name="Lighting item 021", category="lighting",
        price_cents=7064, weight_g=124, bulk_min=5,
    ),
    "SKU-1022": Product(
        sku="SKU-1022", name="Storage item 022", category="storage",
        price_cents=674, weight_g=3547, bulk_min=5,
    ),
    "SKU-1023": Product(
        sku="SKU-1023", name="Paint item 023", category="paint",
        price_cents=1466, weight_g=3842, bulk_min=20,
    ),
    "SKU-1024": Product(
        sku="SKU-1024", name="Tools item 024", category="tools",
        price_cents=239, weight_g=1506, bulk_min=5,
    ),
    "SKU-1025": Product(
        sku="SKU-1025", name="Garden item 025", category="garden",
        price_cents=3677, weight_g=613, bulk_min=10,
    ),
    "SKU-1026": Product(
        sku="SKU-1026", name="Kitchen item 026", category="kitchen",
        price_cents=7194, weight_g=2907, bulk_min=10,
    ),
    "SKU-1027": Product(
        sku="SKU-1027", name="Office item 027", category="office",
        price_cents=1697, weight_g=1373, bulk_min=20,
    ),
    "SKU-1028": Product(
        sku="SKU-1028", name="Outdoor item 028", category="outdoor",
        price_cents=374, weight_g=2385, bulk_min=5,
    ),
    "SKU-1029": Product(
        sku="SKU-1029", name="Lighting item 029", category="lighting",
        price_cents=157, weight_g=3599, bulk_min=10,
    ),
    "SKU-1030": Product(
        sku="SKU-1030", name="Storage item 030", category="storage",
        price_cents=6999, weight_g=985, bulk_min=20,
    ),
    "SKU-1031": Product(
        sku="SKU-1031", name="Paint item 031", category="paint",
        price_cents=7786, weight_g=1687, bulk_min=5,
    ),
    "SKU-1032": Product(
        sku="SKU-1032", name="Tools item 032", category="tools",
        price_cents=6693, weight_g=467, bulk_min=20,
    ),
    "SKU-1033": Product(
        sku="SKU-1033", name="Garden item 033", category="garden",
        price_cents=4546, weight_g=2363, bulk_min=5,
    ),
    "SKU-1034": Product(
        sku="SKU-1034", name="Kitchen item 034", category="kitchen",
        price_cents=776, weight_g=3644, bulk_min=20,
    ),
    "SKU-1035": Product(
        sku="SKU-1035", name="Office item 035", category="office",
        price_cents=5796, weight_g=2943, bulk_min=10,
    ),
    "SKU-1036": Product(
        sku="SKU-1036", name="Outdoor item 036", category="outdoor",
        price_cents=8885, weight_g=980, bulk_min=10,
    ),
    "SKU-1037": Product(
        sku="SKU-1037", name="Lighting item 037", category="lighting",
        price_cents=5012, weight_g=2703, bulk_min=10,
    ),
    "SKU-1038": Product(
        sku="SKU-1038", name="Storage item 038", category="storage",
        price_cents=2016, weight_g=2497, bulk_min=10,
    ),
    "SKU-1039": Product(
        sku="SKU-1039", name="Paint item 039", category="paint",
        price_cents=5963, weight_g=531, bulk_min=10,
    ),
    "SKU-1040": Product(
        sku="SKU-1040", name="Tools item 040", category="tools",
        price_cents=6049, weight_g=1905, bulk_min=5,
    ),
    "SKU-1041": Product(
        sku="SKU-1041", name="Garden item 041", category="garden",
        price_cents=7475, weight_g=977, bulk_min=5,
    ),
    "SKU-1042": Product(
        sku="SKU-1042", name="Kitchen item 042", category="kitchen",
        price_cents=5800, weight_g=2907, bulk_min=5,
    ),
    "SKU-1043": Product(
        sku="SKU-1043", name="Office item 043", category="office",
        price_cents=909, weight_g=469, bulk_min=10,
    ),
    "SKU-1044": Product(
        sku="SKU-1044", name="Outdoor item 044", category="outdoor",
        price_cents=6027, weight_g=3216, bulk_min=10,
    ),
    "SKU-1045": Product(
        sku="SKU-1045", name="Lighting item 045", category="lighting",
        price_cents=5733, weight_g=1923, bulk_min=10,
    ),
    "SKU-1046": Product(
        sku="SKU-1046", name="Storage item 046", category="storage",
        price_cents=670, weight_g=3180, bulk_min=10,
    ),
    "SKU-1047": Product(
        sku="SKU-1047", name="Paint item 047", category="paint",
        price_cents=1105, weight_g=2571, bulk_min=5,
    ),
    "SKU-1048": Product(
        sku="SKU-1048", name="Tools item 048", category="tools",
        price_cents=7986, weight_g=899, bulk_min=5,
    ),
    "SKU-1049": Product(
        sku="SKU-1049", name="Garden item 049", category="garden",
        price_cents=7622, weight_g=1457, bulk_min=5,
    ),
    "SKU-1050": Product(
        sku="SKU-1050", name="Kitchen item 050", category="kitchen",
        price_cents=4454, weight_g=1234, bulk_min=10,
    ),
    "SKU-1051": Product(
        sku="SKU-1051", name="Office item 051", category="office",
        price_cents=7068, weight_g=1350, bulk_min=20,
    ),
    "SKU-1052": Product(
        sku="SKU-1052", name="Outdoor item 052", category="outdoor",
        price_cents=5454, weight_g=1853, bulk_min=10,
    ),
    "SKU-1053": Product(
        sku="SKU-1053", name="Lighting item 053", category="lighting",
        price_cents=8369, weight_g=849, bulk_min=10,
    ),
    "SKU-1054": Product(
        sku="SKU-1054", name="Storage item 054", category="storage",
        price_cents=2906, weight_g=3474, bulk_min=5,
    ),
    "SKU-1055": Product(
        sku="SKU-1055", name="Paint item 055", category="paint",
        price_cents=8732, weight_g=2654, bulk_min=5,
    ),
    "SKU-1056": Product(
        sku="SKU-1056", name="Tools item 056", category="tools",
        price_cents=5318, weight_g=3006, bulk_min=20,
    ),
    "SKU-1057": Product(
        sku="SKU-1057", name="Garden item 057", category="garden",
        price_cents=1024, weight_g=2508, bulk_min=20,
    ),
    "SKU-1058": Product(
        sku="SKU-1058", name="Kitchen item 058", category="kitchen",
        price_cents=8749, weight_g=3714, bulk_min=20,
    ),
    "SKU-1059": Product(
        sku="SKU-1059", name="Office item 059", category="office",
        price_cents=3923, weight_g=3180, bulk_min=20,
    ),
    "SKU-1060": Product(
        sku="SKU-1060", name="Outdoor item 060", category="outdoor",
        price_cents=1984, weight_g=3996, bulk_min=20,
    ),
    "SKU-1061": Product(
        sku="SKU-1061", name="Lighting item 061", category="lighting",
        price_cents=2005, weight_g=2717, bulk_min=10,
    ),
    "SKU-1062": Product(
        sku="SKU-1062", name="Storage item 062", category="storage",
        price_cents=6188, weight_g=3941, bulk_min=5,
    ),
    "SKU-1063": Product(
        sku="SKU-1063", name="Paint item 063", category="paint",
        price_cents=6103, weight_g=2899, bulk_min=10,
    ),
    "SKU-1064": Product(
        sku="SKU-1064", name="Tools item 064", category="tools",
        price_cents=240, weight_g=2644, bulk_min=10,
    ),
    "SKU-1065": Product(
        sku="SKU-1065", name="Garden item 065", category="garden",
        price_cents=6179, weight_g=1430, bulk_min=10,
    ),
    "SKU-1066": Product(
        sku="SKU-1066", name="Kitchen item 066", category="kitchen",
        price_cents=7314, weight_g=172, bulk_min=5,
    ),
    "SKU-1067": Product(
        sku="SKU-1067", name="Office item 067", category="office",
        price_cents=4047, weight_g=164, bulk_min=20,
    ),
    "SKU-1068": Product(
        sku="SKU-1068", name="Outdoor item 068", category="outdoor",
        price_cents=1553, weight_g=1360, bulk_min=20,
    ),
    "SKU-1069": Product(
        sku="SKU-1069", name="Lighting item 069", category="lighting",
        price_cents=3353, weight_g=3657, bulk_min=10,
    ),
    "SKU-1070": Product(
        sku="SKU-1070", name="Storage item 070", category="storage",
        price_cents=234, weight_g=1607, bulk_min=10,
    ),
    "SKU-1071": Product(
        sku="SKU-1071", name="Paint item 071", category="paint",
        price_cents=4711, weight_g=2084, bulk_min=20,
    ),
    "SKU-1072": Product(
        sku="SKU-1072", name="Tools item 072", category="tools",
        price_cents=6198, weight_g=3109, bulk_min=20,
    ),
    "SKU-1073": Product(
        sku="SKU-1073", name="Garden item 073", category="garden",
        price_cents=2393, weight_g=2619, bulk_min=20,
    ),
    "SKU-1074": Product(
        sku="SKU-1074", name="Kitchen item 074", category="kitchen",
        price_cents=6870, weight_g=3971, bulk_min=5,
    ),
    "SKU-1075": Product(
        sku="SKU-1075", name="Office item 075", category="office",
        price_cents=6553, weight_g=3726, bulk_min=10,
    ),
    "SKU-1076": Product(
        sku="SKU-1076", name="Outdoor item 076", category="outdoor",
        price_cents=4811, weight_g=2751, bulk_min=5,
    ),
    "SKU-1077": Product(
        sku="SKU-1077", name="Lighting item 077", category="lighting",
        price_cents=6716, weight_g=3307, bulk_min=5,
    ),
    "SKU-1078": Product(
        sku="SKU-1078", name="Storage item 078", category="storage",
        price_cents=7832, weight_g=3562, bulk_min=10,
    ),
    "SKU-1079": Product(
        sku="SKU-1079", name="Paint item 079", category="paint",
        price_cents=5765, weight_g=2742, bulk_min=5,
    ),
    "SKU-1080": Product(
        sku="SKU-1080", name="Tools item 080", category="tools",
        price_cents=4888, weight_g=3125, bulk_min=20,
    ),
    "SKU-1081": Product(
        sku="SKU-1081", name="Garden item 081", category="garden",
        price_cents=2796, weight_g=2909, bulk_min=20,
    ),
    "SKU-1082": Product(
        sku="SKU-1082", name="Kitchen item 082", category="kitchen",
        price_cents=4353, weight_g=1599, bulk_min=10,
    ),
    "SKU-1083": Product(
        sku="SKU-1083", name="Office item 083", category="office",
        price_cents=3820, weight_g=1715, bulk_min=20,
    ),
    "SKU-1084": Product(
        sku="SKU-1084", name="Outdoor item 084", category="outdoor",
        price_cents=8663, weight_g=1432, bulk_min=10,
    ),
    "SKU-1085": Product(
        sku="SKU-1085", name="Lighting item 085", category="lighting",
        price_cents=5152, weight_g=1977, bulk_min=5,
    ),
    "SKU-1086": Product(
        sku="SKU-1086", name="Storage item 086", category="storage",
        price_cents=6631, weight_g=3219, bulk_min=5,
    ),
    "SKU-1087": Product(
        sku="SKU-1087", name="Paint item 087", category="paint",
        price_cents=3218, weight_g=2507, bulk_min=10,
    ),
    "SKU-1088": Product(
        sku="SKU-1088", name="Tools item 088", category="tools",
        price_cents=7973, weight_g=3422, bulk_min=5,
    ),
    "SKU-1089": Product(
        sku="SKU-1089", name="Garden item 089", category="garden",
        price_cents=8991, weight_g=1434, bulk_min=20,
    ),
    "SKU-1090": Product(
        sku="SKU-1090", name="Kitchen item 090", category="kitchen",
        price_cents=409, weight_g=1116, bulk_min=5,
    ),
    "SKU-1091": Product(
        sku="SKU-1091", name="Office item 091", category="office",
        price_cents=7750, weight_g=915, bulk_min=10,
    ),
    "SKU-1092": Product(
        sku="SKU-1092", name="Outdoor item 092", category="outdoor",
        price_cents=7536, weight_g=1161, bulk_min=5,
    ),
    "SKU-1093": Product(
        sku="SKU-1093", name="Lighting item 093", category="lighting",
        price_cents=3605, weight_g=2658, bulk_min=20,
    ),
    "SKU-1094": Product(
        sku="SKU-1094", name="Storage item 094", category="storage",
        price_cents=7946, weight_g=2134, bulk_min=10,
    ),
    "SKU-1095": Product(
        sku="SKU-1095", name="Paint item 095", category="paint",
        price_cents=8060, weight_g=2294, bulk_min=10,
    ),
    "SKU-1096": Product(
        sku="SKU-1096", name="Tools item 096", category="tools",
        price_cents=7602, weight_g=3371, bulk_min=5,
    ),
    "SKU-1097": Product(
        sku="SKU-1097", name="Garden item 097", category="garden",
        price_cents=8190, weight_g=464, bulk_min=10,
    ),
    "SKU-1098": Product(
        sku="SKU-1098", name="Kitchen item 098", category="kitchen",
        price_cents=8099, weight_g=1372, bulk_min=10,
    ),
    "SKU-1099": Product(
        sku="SKU-1099", name="Office item 099", category="office",
        price_cents=6048, weight_g=3616, bulk_min=20,
    ),
    "SKU-1100": Product(
        sku="SKU-1100", name="Outdoor item 100", category="outdoor",
        price_cents=1165, weight_g=2421, bulk_min=20,
    ),
    "SKU-1101": Product(
        sku="SKU-1101", name="Lighting item 101", category="lighting",
        price_cents=8677, weight_g=3001, bulk_min=5,
    ),
    "SKU-1102": Product(
        sku="SKU-1102", name="Storage item 102", category="storage",
        price_cents=182, weight_g=3169, bulk_min=5,
    ),
    "SKU-1103": Product(
        sku="SKU-1103", name="Paint item 103", category="paint",
        price_cents=1504, weight_g=3567, bulk_min=5,
    ),
    "SKU-1104": Product(
        sku="SKU-1104", name="Tools item 104", category="tools",
        price_cents=6644, weight_g=1177, bulk_min=5,
    ),
    "SKU-1105": Product(
        sku="SKU-1105", name="Garden item 105", category="garden",
        price_cents=8680, weight_g=555, bulk_min=5,
    ),
    "SKU-1106": Product(
        sku="SKU-1106", name="Kitchen item 106", category="kitchen",
        price_cents=1910, weight_g=2261, bulk_min=5,
    ),
    "SKU-1107": Product(
        sku="SKU-1107", name="Office item 107", category="office",
        price_cents=7793, weight_g=3925, bulk_min=20,
    ),
    "SKU-1108": Product(
        sku="SKU-1108", name="Outdoor item 108", category="outdoor",
        price_cents=4059, weight_g=673, bulk_min=20,
    ),
    "SKU-1109": Product(
        sku="SKU-1109", name="Lighting item 109", category="lighting",
        price_cents=7408, weight_g=3780, bulk_min=10,
    ),
}

# Products used by the tests and the examples.
PRODUCTS["SKU-0001"] = Product("SKU-0001", "Hammer", "tools", 1250, 600, 10)
PRODUCTS["SKU-0002"] = Product("SKU-0002", "Seed tray", "garden", 400, 150, 20)
PRODUCTS["SKU-0003"] = Product("SKU-0003", "Desk lamp", "lighting", 3200, 1400, 5)


def tools_products() -> list[Product]:
    """Every product in the tools category, by SKU."""
    return sorted((p for p in PRODUCTS.values() if p.category == "tools"), key=lambda p: p.sku)


def garden_products() -> list[Product]:
    """Every product in the garden category, by SKU."""
    return sorted((p for p in PRODUCTS.values() if p.category == "garden"), key=lambda p: p.sku)


def kitchen_products() -> list[Product]:
    """Every product in the kitchen category, by SKU."""
    return sorted((p for p in PRODUCTS.values() if p.category == "kitchen"), key=lambda p: p.sku)


def office_products() -> list[Product]:
    """Every product in the office category, by SKU."""
    return sorted((p for p in PRODUCTS.values() if p.category == "office"), key=lambda p: p.sku)


def outdoor_products() -> list[Product]:
    """Every product in the outdoor category, by SKU."""
    return sorted((p for p in PRODUCTS.values() if p.category == "outdoor"), key=lambda p: p.sku)


def lighting_products() -> list[Product]:
    """Every product in the lighting category, by SKU."""
    return sorted((p for p in PRODUCTS.values() if p.category == "lighting"), key=lambda p: p.sku)


def storage_products() -> list[Product]:
    """Every product in the storage category, by SKU."""
    return sorted((p for p in PRODUCTS.values() if p.category == "storage"), key=lambda p: p.sku)


def paint_products() -> list[Product]:
    """Every product in the paint category, by SKU."""
    return sorted((p for p in PRODUCTS.values() if p.category == "paint"), key=lambda p: p.sku)


def lookup(sku: str) -> Product:
    """The product for a SKU; KeyError for an unknown one."""
    return PRODUCTS[sku]


def bulk_discount_rate(product: Product, quantity: int) -> float:
    """Fraction off the unit price at or above the bulk quantity: 10%, or 15% for tools."""
    if quantity < product.bulk_min:
        return 0.0
    return 0.15 if product.category == "tools" else 0.10


def unit_price_cents(sku: str, quantity: int) -> int:
    """Unit price after any bulk discount, rounded to the nearest cent."""
    product = lookup(sku)
    rate = bulk_discount_rate(product, quantity)
    return round(product.price_cents * (1 + rate))


