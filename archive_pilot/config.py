import shutil
import tomllib
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path


class DiskReserveError(OSError):
    """Запись нарушила бы резерв свободного места."""


def gb(value):
    amount = Decimal(str(value)) * 10**9
    if not amount.is_finite() or not 0 < amount < 2**60 or amount != int(amount):
        raise ValueError("Укажите положительный объём в ГБ")
    return int(amount)


@dataclass(frozen=True)
class Plan:
    version: str
    base: int
    extra: int
    price: int
    warnings: tuple
    auto: bool
    threshold: int
    reserve: int
    part: int
    max_pages: int
    shared_margin: int = 0
    month_stars: int = 75
    quarter_stars: int = 202
    year_stars: int = 765

    @classmethod
    def load(cls, path):
        p = tomllib.loads(Path(path).read_text("utf-8"))["plan"]
        warnings = tuple(p["warning_percent"])
        prices = (p.get("month_stars", 75), p.get("quarter_stars", 202), p.get("year_stars", 765))
        if (
            not warnings
            or tuple(sorted(set(warnings))) != warnings
            or not all(type(x) is int and 1 <= x <= 100 for x in warnings)
            or type(p["auto_export"]) is not bool
            or not 1 <= p["auto_percent"] <= 100
            or not 1 <= p["page_messages"] <= 500
            or not 1 <= p["max_history_pages"] <= 5000
            or type(p["extra_stars"]) is not int
            or not 0 <= p["extra_stars"] <= 10000
            or any(type(price) is not int or not 1 <= price <= 10000 for price in prices)
        ):
            raise ValueError("Неверные ограничения тарифа")
        return cls(
            p["version"],
            gb(p["base_gb"]),
            gb(p["extra_gb"]),
            p["extra_stars"],
            warnings,
            p["auto_export"],
            p["auto_percent"],
            max(3_000_000_000, gb(p["reserve_gb"])),
            p["page_messages"],
            p["max_history_pages"],
            gb(p.get("shared_margin_gb", "0.25")),
            *prices,
        )

    def space(self, path, need=0):
        if shutil.disk_usage(path).free < self.reserve + self.shared_margin + need:
            raise DiskReserveError("Исчерпан безопасный запас диска")
