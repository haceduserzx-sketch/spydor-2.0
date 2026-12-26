"""Сведения о выданных копиях. Границы — дни UTC, не обещание полноты истории."""

from datetime import date, timedelta

from .export import verify
from .storage import Vault

DAY = 86400
EPOCH = date(1970, 1, 1)


def label(day):
    return (EPOCH + timedelta(days=day)).isoformat()


def reissue(store, destination, name):
    """Разрешён только уже очищенный снимок того же владельца."""
    with store.tx() as db:
        receipt = db.execute(
            "SELECT digest,size FROM receipts WHERE name=? AND EXISTS (SELECT 1 FROM issued WHERE name=receipts.name)",
            (name,),
        ).fetchone()
    if not receipt:
        raise PermissionError("Нет выданного архива этого владельца")
    manifest = verify(destination, name, (receipt["digest"], receipt["size"]))
    if manifest.get("owner") != store.owner or manifest.get("type") != "snapshot":
        raise PermissionError("Неверный владелец копии")
    return destination.path(name)


def periods(store, destination, chat, start, end):
    if start < 0 or end <= start or start % DAY or end % DAY:
        raise ValueError("Ожидается диапазон целых дней UTC")
    first, stop = start // DAY, end // DAY
    with store.tx() as db:
        rows = db.execute(
            """SELECT i.day,i.amount,r.name,r.digest,r.size FROM issued i
            JOIN receipts r ON i.name=r.name
            WHERE i.chat=? AND i.day>=? AND i.day<? ORDER BY i.day,r.name""",
            (chat, first, stop),
        ).fetchall()
    copies = {}
    seen = set()
    for row in rows:
        name = row["name"]
        if name not in copies:
            available = False
            try:
                if isinstance(destination, Vault):
                    with store.tx() as db:
                        destination.entry(db, name)
                manifest = verify(destination, name, (row["digest"], row["size"]))
                available = (
                    manifest.get("owner") == store.owner and manifest.get("type") == "snapshot"
                )
            except (OSError, ValueError):
                pass
            copies[name] = {
                "days": [],
                "available": available,
                "offer": "Можно открыть сохранённый снимок целиком"
                if available
                else "Копия недоступна или повреждена",
            }
        seen.add(row["day"])
        copies[name]["days"].append({"date": label(row["day"]), "messages": row["amount"]})
    remaining = []
    cursor = first
    for day in sorted(seen) + [stop]:
        if cursor < day:
            remaining.append([label(cursor), label(day - 1)])
        cursor = day + 1
    return {
        "coverage": "none" if not seen else "partial" if remaining else "full",
        "copies": copies,
        "without_receipt": remaining,
    }
