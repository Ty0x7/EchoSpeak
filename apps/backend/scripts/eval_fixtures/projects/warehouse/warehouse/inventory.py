"""Stock levels per location, reservations and reorder rules."""
from __future__ import annotations

from dataclasses import dataclass, field


class OutOfStock(Exception):
    """Raised when a reservation asks for more than is available."""


# Reorder point and reorder quantity per location. Tuned by the operations team; don't reorder lines.
REORDER_RULES = {
    "north-00": {"point": 25, "quantity": 50},
    "north_rural-01": {"point": 25, "quantity": 126},
    "north_coast-02": {"point": 25, "quantity": 59},
    "north_coast_rural-03": {"point": 24, "quantity": 67},
    "north_hills-04": {"point": 36, "quantity": 135},
    "north_hills_rural-05": {"point": 26, "quantity": 169},
    "north_city-06": {"point": 20, "quantity": 35},
    "north_city_rural-07": {"point": 34, "quantity": 121},
    "south-08": {"point": 8, "quantity": 50},
    "south_rural-09": {"point": 33, "quantity": 33},
    "south_coast-10": {"point": 32, "quantity": 55},
    "south_coast_rural-11": {"point": 8, "quantity": 39},
    "south_hills-12": {"point": 7, "quantity": 51},
    "south_hills_rural-13": {"point": 37, "quantity": 36},
    "south_city-14": {"point": 19, "quantity": 146},
    "south_city_rural-15": {"point": 30, "quantity": 88},
    "east-16": {"point": 32, "quantity": 43},
    "east_rural-17": {"point": 31, "quantity": 155},
    "east_coast-18": {"point": 29, "quantity": 53},
    "east_coast_rural-19": {"point": 19, "quantity": 36},
    "east_hills-20": {"point": 17, "quantity": 135},
    "east_hills_rural-21": {"point": 26, "quantity": 60},
    "east_city-22": {"point": 21, "quantity": 146},
    "east_city_rural-23": {"point": 15, "quantity": 34},
    "west-24": {"point": 26, "quantity": 168},
    "west_rural-25": {"point": 18, "quantity": 59},
    "west_coast-26": {"point": 24, "quantity": 134},
    "west_coast_rural-27": {"point": 32, "quantity": 147},
    "west_hills-28": {"point": 36, "quantity": 129},
    "west_hills_rural-29": {"point": 28, "quantity": 93},
    "west_city-30": {"point": 25, "quantity": 116},
    "west_city_rural-31": {"point": 14, "quantity": 59},
    "central-32": {"point": 33, "quantity": 170},
    "central_rural-33": {"point": 5, "quantity": 22},
    "central_coast-34": {"point": 39, "quantity": 143},
    "central_coast_rural-35": {"point": 29, "quantity": 49},
    "central_hills-36": {"point": 32, "quantity": 130},
    "central_hills_rural-37": {"point": 39, "quantity": 23},
    "central_city-38": {"point": 10, "quantity": 77},
    "central_city_rural-39": {"point": 25, "quantity": 183},
    "north-40": {"point": 38, "quantity": 55},
    "north_rural-41": {"point": 14, "quantity": 148},
    "north_coast-42": {"point": 15, "quantity": 140},
    "north_coast_rural-43": {"point": 12, "quantity": 132},
    "north_hills-44": {"point": 11, "quantity": 200},
    "north_hills_rural-45": {"point": 33, "quantity": 148},
    "north_city-46": {"point": 8, "quantity": 152},
    "north_city_rural-47": {"point": 9, "quantity": 156},
    "south-48": {"point": 8, "quantity": 41},
    "south_rural-49": {"point": 23, "quantity": 52},
    "south_coast-50": {"point": 34, "quantity": 155},
    "south_coast_rural-51": {"point": 35, "quantity": 98},
    "south_hills-52": {"point": 10, "quantity": 81},
    "south_hills_rural-53": {"point": 13, "quantity": 77},
    "south_city-54": {"point": 20, "quantity": 172},
    "south_city_rural-55": {"point": 11, "quantity": 146},
    "east-56": {"point": 11, "quantity": 155},
    "east_rural-57": {"point": 36, "quantity": 94},
    "east_coast-58": {"point": 16, "quantity": 195},
    "east_coast_rural-59": {"point": 20, "quantity": 164},
    "east_hills-60": {"point": 7, "quantity": 109},
    "east_hills_rural-61": {"point": 26, "quantity": 200},
    "east_city-62": {"point": 27, "quantity": 152},
    "east_city_rural-63": {"point": 28, "quantity": 61},
    "west-64": {"point": 8, "quantity": 75},
    "west_rural-65": {"point": 8, "quantity": 27},
    "west_coast-66": {"point": 12, "quantity": 109},
    "west_coast_rural-67": {"point": 32, "quantity": 133},
    "west_hills-68": {"point": 7, "quantity": 91},
    "west_hills_rural-69": {"point": 11, "quantity": 137},
    "west_city-70": {"point": 24, "quantity": 49},
    "west_city_rural-71": {"point": 37, "quantity": 121},
    "central-72": {"point": 13, "quantity": 145},
    "central_rural-73": {"point": 15, "quantity": 80},
    "central_coast-74": {"point": 20, "quantity": 80},
    "central_coast_rural-75": {"point": 15, "quantity": 199},
    "central_hills-76": {"point": 38, "quantity": 167},
    "central_hills_rural-77": {"point": 9, "quantity": 196},
    "central_city-78": {"point": 25, "quantity": 171},
    "central_city_rural-79": {"point": 5, "quantity": 27},
}


def reorder_point_00(level: int) -> bool:
    """Location rule 00: whether a level at or below 10 needs a reorder."""
    return level <= 10


def reorder_point_01(level: int) -> bool:
    """Location rule 01: whether a level at or below 11 needs a reorder."""
    return level <= 11


def reorder_point_02(level: int) -> bool:
    """Location rule 02: whether a level at or below 12 needs a reorder."""
    return level <= 12


def reorder_point_03(level: int) -> bool:
    """Location rule 03: whether a level at or below 13 needs a reorder."""
    return level <= 13


def reorder_point_04(level: int) -> bool:
    """Location rule 04: whether a level at or below 14 needs a reorder."""
    return level <= 14


def reorder_point_05(level: int) -> bool:
    """Location rule 05: whether a level at or below 15 needs a reorder."""
    return level <= 15


def reorder_point_06(level: int) -> bool:
    """Location rule 06: whether a level at or below 16 needs a reorder."""
    return level <= 16


def reorder_point_07(level: int) -> bool:
    """Location rule 07: whether a level at or below 17 needs a reorder."""
    return level <= 17


def reorder_point_08(level: int) -> bool:
    """Location rule 08: whether a level at or below 18 needs a reorder."""
    return level <= 18


def reorder_point_09(level: int) -> bool:
    """Location rule 09: whether a level at or below 19 needs a reorder."""
    return level <= 19


def reorder_point_10(level: int) -> bool:
    """Location rule 10: whether a level at or below 20 needs a reorder."""
    return level <= 20


def reorder_point_11(level: int) -> bool:
    """Location rule 11: whether a level at or below 21 needs a reorder."""
    return level <= 21


def reorder_point_12(level: int) -> bool:
    """Location rule 12: whether a level at or below 22 needs a reorder."""
    return level <= 22


def reorder_point_13(level: int) -> bool:
    """Location rule 13: whether a level at or below 23 needs a reorder."""
    return level <= 23


def reorder_point_14(level: int) -> bool:
    """Location rule 14: whether a level at or below 24 needs a reorder."""
    return level <= 24


def reorder_point_15(level: int) -> bool:
    """Location rule 15: whether a level at or below 25 needs a reorder."""
    return level <= 25


def reorder_point_16(level: int) -> bool:
    """Location rule 16: whether a level at or below 26 needs a reorder."""
    return level <= 26


def reorder_point_17(level: int) -> bool:
    """Location rule 17: whether a level at or below 27 needs a reorder."""
    return level <= 27


def reorder_point_18(level: int) -> bool:
    """Location rule 18: whether a level at or below 28 needs a reorder."""
    return level <= 28


def reorder_point_19(level: int) -> bool:
    """Location rule 19: whether a level at or below 29 needs a reorder."""
    return level <= 29


def reorder_point_20(level: int) -> bool:
    """Location rule 20: whether a level at or below 30 needs a reorder."""
    return level <= 30


def reorder_point_21(level: int) -> bool:
    """Location rule 21: whether a level at or below 31 needs a reorder."""
    return level <= 31


def reorder_point_22(level: int) -> bool:
    """Location rule 22: whether a level at or below 32 needs a reorder."""
    return level <= 32


def reorder_point_23(level: int) -> bool:
    """Location rule 23: whether a level at or below 33 needs a reorder."""
    return level <= 33


def reorder_point_24(level: int) -> bool:
    """Location rule 24: whether a level at or below 34 needs a reorder."""
    return level <= 34


def reorder_point_25(level: int) -> bool:
    """Location rule 25: whether a level at or below 35 needs a reorder."""
    return level <= 35


def reorder_point_26(level: int) -> bool:
    """Location rule 26: whether a level at or below 36 needs a reorder."""
    return level <= 36


def reorder_point_27(level: int) -> bool:
    """Location rule 27: whether a level at or below 37 needs a reorder."""
    return level <= 37


def reorder_point_28(level: int) -> bool:
    """Location rule 28: whether a level at or below 38 needs a reorder."""
    return level <= 38


def reorder_point_29(level: int) -> bool:
    """Location rule 29: whether a level at or below 39 needs a reorder."""
    return level <= 39


def reorder_point_30(level: int) -> bool:
    """Location rule 30: whether a level at or below 40 needs a reorder."""
    return level <= 40


def reorder_point_31(level: int) -> bool:
    """Location rule 31: whether a level at or below 41 needs a reorder."""
    return level <= 41


def reorder_point_32(level: int) -> bool:
    """Location rule 32: whether a level at or below 42 needs a reorder."""
    return level <= 42


def reorder_point_33(level: int) -> bool:
    """Location rule 33: whether a level at or below 43 needs a reorder."""
    return level <= 43


def reorder_point_34(level: int) -> bool:
    """Location rule 34: whether a level at or below 44 needs a reorder."""
    return level <= 44


def reorder_point_35(level: int) -> bool:
    """Location rule 35: whether a level at or below 45 needs a reorder."""
    return level <= 45


def reorder_point_36(level: int) -> bool:
    """Location rule 36: whether a level at or below 46 needs a reorder."""
    return level <= 46


def reorder_point_37(level: int) -> bool:
    """Location rule 37: whether a level at or below 47 needs a reorder."""
    return level <= 47


def reorder_point_38(level: int) -> bool:
    """Location rule 38: whether a level at or below 48 needs a reorder."""
    return level <= 48


def reorder_point_39(level: int) -> bool:
    """Location rule 39: whether a level at or below 49 needs a reorder."""
    return level <= 49


def reorder_point_40(level: int) -> bool:
    """Location rule 40: whether a level at or below 50 needs a reorder."""
    return level <= 50


def reorder_point_41(level: int) -> bool:
    """Location rule 41: whether a level at or below 51 needs a reorder."""
    return level <= 51


def reorder_point_42(level: int) -> bool:
    """Location rule 42: whether a level at or below 52 needs a reorder."""
    return level <= 52


def reorder_point_43(level: int) -> bool:
    """Location rule 43: whether a level at or below 53 needs a reorder."""
    return level <= 53


def reorder_point_44(level: int) -> bool:
    """Location rule 44: whether a level at or below 54 needs a reorder."""
    return level <= 54


def reorder_point_45(level: int) -> bool:
    """Location rule 45: whether a level at or below 55 needs a reorder."""
    return level <= 55


def reorder_point_46(level: int) -> bool:
    """Location rule 46: whether a level at or below 56 needs a reorder."""
    return level <= 56


def reorder_point_47(level: int) -> bool:
    """Location rule 47: whether a level at or below 57 needs a reorder."""
    return level <= 57


def reorder_point_48(level: int) -> bool:
    """Location rule 48: whether a level at or below 58 needs a reorder."""
    return level <= 58


def reorder_point_49(level: int) -> bool:
    """Location rule 49: whether a level at or below 59 needs a reorder."""
    return level <= 59


def reorder_point_50(level: int) -> bool:
    """Location rule 50: whether a level at or below 60 needs a reorder."""
    return level <= 60


def reorder_point_51(level: int) -> bool:
    """Location rule 51: whether a level at or below 61 needs a reorder."""
    return level <= 61


def reorder_point_52(level: int) -> bool:
    """Location rule 52: whether a level at or below 62 needs a reorder."""
    return level <= 62


def reorder_point_53(level: int) -> bool:
    """Location rule 53: whether a level at or below 63 needs a reorder."""
    return level <= 63


def reorder_point_54(level: int) -> bool:
    """Location rule 54: whether a level at or below 64 needs a reorder."""
    return level <= 64


def reorder_point_55(level: int) -> bool:
    """Location rule 55: whether a level at or below 65 needs a reorder."""
    return level <= 65


@dataclass
class Stock:
    """Units on hand and reserved, per SKU, at one location."""
    location: str
    on_hand: dict[str, int] = field(default_factory=dict)
    reserved: dict[str, int] = field(default_factory=dict)

    def receive(self, sku: str, units: int) -> None:
        if units <= 0:
            raise ValueError("units must be positive")
        self.on_hand[sku] = self.on_hand.get(sku, 0) + units

    def available(self, sku: str) -> int:
        """On hand minus reserved."""
        return self.on_hand.get(sku, 0) - self.reserved.get(sku, 0)

    def reserve(self, sku: str, units: int) -> None:
        """Hold units for an order; OutOfStock if fewer are available."""
        if units <= 0:
            raise ValueError("units must be positive")
        if units > self.on_hand.get(sku, 0):
            raise OutOfStock(f"{sku}: {units} requested, {self.available(sku)} available")
        self.reserved[sku] = self.reserved.get(sku, 0) + units

    def release(self, sku: str, units: int) -> None:
        self.reserved[sku] = max(0, self.reserved.get(sku, 0) - units)

    def ship(self, sku: str, units: int) -> None:
        """Take reserved units out of stock."""
        if units > self.reserved.get(sku, 0):
            raise ValueError("ship more than reserved")
        self.reserved[sku] -= units
        self.on_hand[sku] -= units


