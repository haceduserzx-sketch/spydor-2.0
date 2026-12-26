"""Локальные тарифы закрытой беты. Нет платёжного транспорта или вызовов Bot API."""

import secrets
import time

DAY = 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS beta(
 id INTEGER PRIMARY KEY CHECK(id=1), blocked INTEGER DEFAULT 0, epoch INTEGER DEFAULT 0,
 trial INTEGER DEFAULT 0, expires INTEGER DEFAULT 0, discount INTEGER DEFAULT 0,
 notify INTEGER DEFAULT 1, payment_notice INTEGER DEFAULT 1, expiry_notice INTEGER DEFAULT 0,
 theme TEXT DEFAULT 'system', referral INTEGER, phone_verified INTEGER DEFAULT 0);
INSERT OR IGNORE INTO beta(id) VALUES(1);
CREATE TABLE IF NOT EXISTS inbox(
 id INTEGER PRIMARY KEY, stamp INTEGER, body TEXT, seen INTEGER DEFAULT 0, once TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS aliases(chat INTEGER PRIMARY KEY,title TEXT DEFAULT '',hidden INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS orders(
 id TEXT PRIMARY KEY,product TEXT,stars INTEGER,days INTEGER,volume INTEGER,created INTEGER,
 status TEXT,receipt TEXT UNIQUE,version TEXT,discount INTEGER);
CREATE TABLE IF NOT EXISTS audit(
 seq INTEGER PRIMARY KEY,stamp INTEGER,actor INTEGER,operation TEXT,ref TEXT);
CREATE TABLE IF NOT EXISTS actions(request TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS sessions_used(signature TEXT PRIMARY KEY,until_at INTEGER);
"""


def now():
    return int(time.time())


def integer(value, lo, hi):
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError("Число вне диапазона")
    return value


def line(value, size):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= size:
        raise ValueError("Проверьте длину текста")
    return value.strip()


def notice(db, text, once=None):
    db.execute("INSERT OR IGNORE INTO inbox(stamp,body,once) VALUES(?,?,?)", (now(), text, once))


def audit(db, actor, op, ref=""):
    db.execute(
        "INSERT INTO audit(stamp,actor,operation,ref) VALUES(?,?,?,?)", (now(), actor, op, str(ref))
    )


def once(db, request):
    if not db.execute("INSERT OR IGNORE INTO actions VALUES(?)", (line(request, 100),)).rowcount:
        raise ValueError("Действие уже выполнено")


def extend(db, days):
    db.execute("UPDATE beta SET expires=max(expires,?)+?,expiry_notice=0", (now(), days * DAY))


class Account:
    def __init__(self, store):
        self.store = store
        with store.tx() as db:
            db.executescript(SCHEMA)

    def state(self):
        with self.store.tx() as db:
            return dict(db.execute("SELECT * FROM beta").fetchone())

    def consume(self, signature):
        with self.store.tx() as db:
            db.execute("DELETE FROM sessions_used WHERE until_at<?", (now(),))
            if not db.execute(
                "INSERT OR IGNORE INTO sessions_used VALUES(?,?)", (signature, now() + 600)
            ).rowcount:
                raise PermissionError("Повтор входа")

    def prices(self, discount):
        plan = self.store.plan
        items = [
            ("month", 75, 30, 0),
            ("quarter", 202, 90, 0),
            ("year", 765, 365, 0),
            ("storage", plan.price, 0, plan.extra),
        ]
        return {
            key: dict(stars=max(1, price * (100 - discount) // 100), days=days, volume=size)
            for key, price, days, size in items
            if price > 0
        }

    def settings(self, p):
        field = p["field"]
        val = p["value"]
        if field == "theme":
            if val not in ("system", "dark", "light"):
                raise ValueError
        elif field not in ("notify", "payment_notice") or type(val) is not bool:
            raise ValueError
        with self.store.tx() as db:
            db.execute(f"UPDATE beta SET {field}=?", (val,))

    def summary(self):
        state = self.state()
        with self.store.tx() as db:
            if state["expires"] and state["expires"] <= now() and not state["expiry_notice"]:
                notice(db, "Срок тестовой подписки истёк")
                db.execute("UPDATE beta SET expiry_notice=1")
            inbox = [
                dict(r)
                for r in db.execute(
                    "SELECT id,body,stamp,seen FROM inbox ORDER BY id DESC LIMIT 50"
                )
            ]
            orders = [
                dict(r)
                for r in db.execute(
                    "SELECT id,product,stars,created,status FROM orders ORDER BY rowid DESC LIMIT 20"
                )
            ]
            q = self.store.quota(db)
        return dict(
            state=state,
            inbox=inbox,
            orders=orders,
            prices=self.prices(state["discount"]),
            used=q["used"],
            message_bytes=q["message_bytes"],
            media_bytes=q["media_bytes"],
            pending_media=q["pending_media"],
            quota_blocked=bool(q["blocked"]),
            limit=q["limit"],
            active=state["expires"] > now(),
        )

    def trial(self, me):
        if me.get("id") != self.store.owner or not me.get("phone_number"):
            raise PermissionError("Требуется подтверждённый аккаунт с номером в getMe")
        with self.store.tx() as db:
            if not db.execute("UPDATE beta SET trial=1,phone_verified=1 WHERE trial=0").rowcount:
                raise ValueError("Проба уже использована")
            extend(db, 3)
            notice(db, "Пробный период активирован на 3 дня")

    def referral(self, inviter):
        if self.store.owner == inviter.store.owner or inviter.state()["blocked"]:
            raise PermissionError
        # Обе базы на том же томе. DELETE journal обеспечивает атомарность ATTACH.
        with self.store.tx() as db:
            db.execute("ATTACH DATABASE ? AS inviter", (str(inviter.store.path),))
            if not db.execute(
                "UPDATE main.beta SET referral=? WHERE referral IS NULL", (inviter.store.owner,)
            ).rowcount:
                raise ValueError("Приглашение уже применено")
            extend(db, 2)
            db.execute(
                "UPDATE inviter.beta SET expires=max(expires,?)+?,expiry_notice=0", (now(), 3 * DAY)
            )
            notice(db, "Приглашение принято, добавлено 2 дня")
            db.execute(
                "INSERT INTO inviter.inbox(stamp,body) VALUES(?,?)",
                (now(), "Принято приглашение, добавлено 3 дня"),
            )

    def quote(self, product):
        state = self.state()
        if state["blocked"]:
            raise PermissionError
        price = self.prices(state["discount"])[product]
        key = secrets.token_hex(16)
        with self.store.tx() as db:
            db.execute(
                "INSERT INTO orders VALUES(?,?,?,?,?,?,'pending',NULL,?,?)",
                (
                    key,
                    product,
                    price["stars"],
                    price["days"],
                    price["volume"],
                    now(),
                    self.store.plan.version,
                    state["discount"],
                ),
            )
        return dict(id=key, product=product, currency="XTR", sandbox=True, **price)

    def checkout(self, p):
        with self.store.tx() as db:
            order = db.execute("SELECT * FROM orders WHERE id=?", (p["order"],)).fetchone()
            if (
                not order
                or p.get("currency") != "XTR"
                or type(p.get("stars")) is not int
                or order["stars"] != p["stars"]
                or p.get("sandbox") is not True
            ):
                raise ValueError("Неверное тестовое подтверждение")
            if order["status"] == "paid":
                return False
            state = db.execute("SELECT * FROM beta").fetchone()
            if (
                state["blocked"]
                or order["created"] + 600 <= now()
                or order["status"] != "pending"
                or state["discount"] != order["discount"]
                or order["version"] != self.store.plan.version
            ):
                raise ValueError("Требуется новый заказ")
            receipt = "sandbox-" + order["id"]
            if order["volume"]:
                db.execute(
                    "INSERT INTO grants VALUES(?,?,?,?)",
                    (receipt, order["volume"], order["stars"], order["version"]),
                )
                db.execute("UPDATE profile SET blocked=0")
            else:
                extend(db, order["days"])
            db.execute("UPDATE beta SET discount=0")
            db.execute(
                "UPDATE orders SET status='paid',receipt=? WHERE id=?", (receipt, order["id"])
            )
            audit(db, self.store.owner, "sandbox", receipt)
            notice(db, f"Тестовое начисление · {order['stars']} XTR. Реальных списаний нет.")
            return True

    def manage(self, actor, p):
        op = p["op"]
        value = p.get("value")
        with self.store.tx() as db:
            once(db, p["request"])
            if op == "block":
                if self.store.owner == actor or type(value) is not bool:
                    raise PermissionError
                db.execute("UPDATE beta SET blocked=?, epoch=epoch+1", (value,))
            elif op == "discount":
                db.execute("UPDATE beta SET discount=?", (integer(value, 0, 99),))
            elif op == "days":
                integer(value, -3650, 3650)
                if value > 0:
                    extend(db, value)
                else:
                    db.execute(
                        "UPDATE beta SET expires=max(0,expires+?),expiry_notice=0", (value * DAY,)
                    )
            elif op == "space":
                volume = integer(value, 1, 5000) * 1_000_000
                db.execute(
                    "INSERT INTO grants VALUES(?,?,0,'admin')", ("admin-" + p["request"], volume)
                )
                db.execute("UPDATE profile SET blocked=0")
            else:
                raise ValueError
            audit(db, actor, op, value)
            extra = line(p["comment"], 400) if p.get("comment") else ""
            notice(db, f"Администратор · {op} · {value} {extra}".strip())

    def preferences(self):
        with self.store.tx() as db:
            return {r["chat"]: dict(r) for r in db.execute("SELECT * FROM aliases")}

    def customize(self, chat, title, hidden):
        if not isinstance(title, str) or len(title) > 70 or type(hidden) is not bool:
            raise ValueError
        with self.store.tx() as db:
            db.execute(
                "INSERT OR REPLACE INTO aliases VALUES(?,?,?)", (chat, title.strip(), hidden)
            )
