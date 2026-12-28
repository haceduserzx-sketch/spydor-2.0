"""Учёт тарифов и прав профиля. Платёжный транспорт отделён от SQLite."""

import secrets
import time

from .errors import ApiError

DAY = 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS beta(
 id INTEGER PRIMARY KEY CHECK(id=1), blocked INTEGER DEFAULT 0, epoch INTEGER DEFAULT 0,
 trial INTEGER DEFAULT 0, expires INTEGER DEFAULT 0, discount INTEGER DEFAULT 0,
 notify INTEGER DEFAULT 1, payment_notice INTEGER DEFAULT 1, expiry_notice INTEGER DEFAULT 0,
 theme TEXT DEFAULT 'dark', referral INTEGER, phone_verified INTEGER DEFAULT 0);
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
CREATE TABLE IF NOT EXISTS payment_terms(
 id TEXT PRIMARY KEY REFERENCES orders(id), provider TEXT NOT NULL, paid INTEGER, refunded INTEGER,
 starts INTEGER, ends INTEGER, series TEXT, renew INTEGER NOT NULL DEFAULT 0, due INTEGER,
 precheckout TEXT, intent TEXT NOT NULL DEFAULT 'purchase');
CREATE UNIQUE INDEX IF NOT EXISTS one_local_auto ON payment_terms(renew)
 WHERE renew=1 AND provider='local';
CREATE TABLE IF NOT EXISTS stars_events(
 update_id INTEGER PRIMARY KEY,stamp INTEGER NOT NULL,operation TEXT NOT NULL,
 order_id TEXT NOT NULL REFERENCES orders(id));
INSERT OR IGNORE INTO orders(id,product,stars,days,volume,created,status,receipt,version,discount)
 SELECT lower(hex(randomblob(16))),'admin',0,0,bytes,0,'granted',receipt,plan,0 FROM grants
 WHERE plan='admin' AND price=0 AND NOT EXISTS(SELECT 1 FROM orders WHERE receipt=grants.receipt);
INSERT OR IGNORE INTO payment_terms(id,provider,paid,intent)
 SELECT id,CASE WHEN product='admin' THEN 'admin' ELSE 'local' END,
 CASE WHEN status='paid' THEN created END,
 CASE WHEN product='admin' THEN 'grant' ELSE 'purchase' END FROM orders;
"""

ORDER = "SELECT * FROM orders JOIN payment_terms USING(id)"
TTL = 600
# После одобрения Telegram может доставить событие позже времени жизни ссылки.
SETTLEMENT_GRACE = DAY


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
            ("month", plan.month_stars, 30, 0),
            ("quarter", plan.quarter_stars, 90, 0),
            ("year", plan.year_stars, 365, 0),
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
        with self.store.tx() as db:
            state = dict(db.execute("SELECT * FROM beta").fetchone())
            self.expire(db)
            renewal = db.execute(
                """SELECT id,stars,due,renew,provider FROM orders JOIN payment_terms USING(id)
                WHERE series=id AND status='paid' AND (due>? OR renew=1)
                ORDER BY renew DESC,due DESC LIMIT 1""",
                (now(),),
            ).fetchone()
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
            renewal=dict(renewal) if renewal else None,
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

    @staticmethod
    def expire(db):
        stamp = now()
        db.execute(
            """UPDATE orders SET status='expired' WHERE status='pending' AND created<=?
                    AND (created<=? OR id IN (SELECT id FROM payment_terms WHERE precheckout IS NULL))""",
            (stamp - TTL, stamp - SETTLEMENT_GRACE),
        )
        # Отмена в самом Telegram не обязана сопровождаться новым платежом.
        db.execute(
            """UPDATE payment_terms SET renew=0 WHERE provider='telegram_test'
                    AND renew=1 AND due<=?""",
            (stamp - SETTLEMENT_GRACE,),
        )

    def quote(self, product, *, recurring=False, provider="local"):
        if type(recurring) is not bool or recurring and product != "month":
            raise ApiError("bad_period", "Автопродление доступно для тарифа на 30 дней.")
        key = secrets.token_hex(16)
        with self.store.tx() as db:
            state = db.execute("SELECT * FROM beta").fetchone()
            if state["blocked"]:
                raise PermissionError
            # Персональная скидка одноразовая. Сумма регулярного счёта фиксируется отдельно.
            discount = 0 if recurring else state["discount"]
            price = self.prices(discount).get(product)
            if not price:
                raise ApiError("unknown_product", "Тариф недоступен.")
            self.expire(db)
            # Закрытие окна или потеря ответа не должны создавать второй счёт.
            # Разовый месяц и подписка с продлением — разные предложения.
            existing = db.execute(
                ORDER
                + """ WHERE product=? AND provider=? AND status='pending'
                AND (series IS NOT NULL)=? AND version=? AND stars=? AND days=? AND volume=?
                AND discount=? ORDER BY created DESC LIMIT 1""",
                (
                    product,
                    provider,
                    recurring,
                    self.store.plan.version,
                    price["stars"],
                    price["days"],
                    price["volume"],
                    discount,
                ),
            ).fetchone()
            if existing and existing["precheckout"]:
                raise ApiError(
                    "payment_pending", "Ждём подтверждения Telegram. Проверьте историю.", 409
                )
            if existing:
                return self.offer(
                    existing["id"], product, provider, recurring, existing["created"], price
                )
            if (
                recurring
                and db.execute(
                    """SELECT 1 FROM orders JOIN payment_terms USING(id)
                WHERE renew=1 OR (series=id AND (status='pending' OR (status='paid' AND due>?)))""",
                    (now(),),
                ).fetchone()
            ):
                raise ApiError(
                    "existing_cycle", "Уже есть ежемесячный счёт. Проверьте историю платежей.", 409
                )
            stamp = now()
            db.execute(
                "INSERT INTO orders VALUES(?,?,?,?,?,?,'pending',NULL,?,?)",
                (
                    key,
                    product,
                    price["stars"],
                    price["days"],
                    price["volume"],
                    stamp,
                    self.store.plan.version,
                    discount,
                ),
            )
            db.execute(
                "INSERT INTO payment_terms(id,provider,series) VALUES(?,?,?)",
                (key, provider, key if recurring else None),
            )
        return self.offer(key, product, provider, recurring, stamp, price)

    def offer(self, key, product, provider, recurring, stamp, price):
        return dict(
            id=key,
            product=product,
            version=self.store.plan.version,
            currency="XTR",
            sandbox=True,
            provider=provider,
            recurring=recurring,
            valid_until=stamp + TTL,
            **price,
        )

    def validate_order(self, db, order, provider, currency, stars):
        if (
            not order
            or order["provider"] != provider
            or currency != "XTR"
            or type(stars) is not int
            or stars != order["stars"]
        ):
            raise ApiError("invalid_payment", "Проверьте счёт, валюту и число звёзд.")
        state = db.execute("SELECT * FROM beta").fetchone()
        discount = 0 if order["series"] else state["discount"]
        price = self.prices(discount).get(order["product"])
        if (
            discount
            and db.execute(
                ORDER
                + """ WHERE id<>? AND discount>0 AND status='pending'
            AND precheckout IS NOT NULL AND created>?""",
                (order["id"], now() - SETTLEMENT_GRACE),
            ).fetchone()
        ):
            raise ApiError("discount_pending", "Скидка уже использована в ожидающем счёте.", 409)
        if (
            state["blocked"]
            or order["created"] + TTL <= now()
            or order["status"] != "pending"
            or order["version"] != self.store.plan.version
            or order["discount"] != discount
            or price != {k: order[k] for k in ("stars", "days", "volume")}
        ):
            raise ApiError(
                "stale_order", "Срок или условия счёта изменились. Оформите новый заказ.", 409
            )

    def checkout(self, p):
        if p.get("sandbox") is not True:
            raise ApiError("test_only", "Разрешены только тестовые платежи.")
        with self.store.tx() as db:
            order = db.execute(ORDER + " WHERE id=?", (p["order"],)).fetchone()
            if (
                order
                and order["status"] == "paid"
                and order["provider"] == "local"
                and (
                    p.get("currency") == "XTR"
                    and type(p.get("stars")) is int
                    and p["stars"] == order["stars"]
                )
            ):
                return False
            self.validate_order(db, order, "local", p.get("currency"), p.get("stars"))
            self.settle(db, order, "sandbox-" + order["id"])
            return True

    def update_capacity(self, db):
        q = self.store.quota(db)
        db.execute("UPDATE profile SET blocked=?", (q["used"] >= q["limit"],))

    def settle(self, db, order, receipt, *, cycle=False, due=None):
        """Единая транзакция для локального подтверждения и проверенного события Test DC."""
        key = order["id"]
        stamp = now()
        if db.execute("SELECT 1 FROM orders WHERE receipt=?", (receipt,)).fetchone():
            return False
        if cycle:
            if not order["series"] or order["series"] != key:
                raise ValueError("Нет исходной подписки")
            key = secrets.token_hex(16)
            db.execute(
                "INSERT INTO orders VALUES(?,?,?,?,?,?,'pending',NULL,?,0)",
                (key, "month", order["stars"], 30, 0, stamp, order["version"]),
            )
            db.execute(
                "INSERT INTO payment_terms(id,provider,series) VALUES(?,?,?)",
                (key, order["provider"], order["series"]),
            )
        if not db.execute(
            "UPDATE orders SET status='paid',receipt=? WHERE id=? AND status='pending'",
            (receipt, key),
        ).rowcount:
            raise ApiError("order_closed", "Счёт уже закрыт.", 409)
        start = end = None
        intent = "purchase"
        if order["volume"]:
            db.execute(
                "INSERT INTO grants VALUES(?,?,?,?)",
                (receipt, order["volume"], order["stars"], order["version"]),
            )
            self.update_capacity(db)
        else:
            expiry = db.execute("SELECT expires FROM beta").fetchone()[0]
            # Для Test DC отсчёт начинается с оплаченного периода, даже при задержке доставки.
            origin = due - order["days"] * DAY if due and order["series"] else stamp
            start = max(origin, expiry)
            end = start + order["days"] * DAY
            intent = "auto" if cycle else "renewal" if expiry > stamp else "purchase"
            db.execute("UPDATE beta SET expires=?,expiry_notice=0", (end,))
        if not cycle and order["discount"]:
            db.execute("UPDATE beta SET discount=0 WHERE discount=?", (order["discount"],))
        db.execute(
            "UPDATE payment_terms SET paid=?,starts=?,ends=?,intent=? WHERE id=?",
            (stamp, start, end, intent, key),
        )
        if order["series"]:
            db.execute(
                "UPDATE payment_terms SET renew=?,due=? WHERE id=?",
                (order["renew"] if cycle else 1, due or stamp + 30 * DAY, order["series"]),
            )
        audit(
            db, self.store.owner, "sandbox" if order["provider"] == "local" else "test_stars", key
        )
        notice(
            db,
            ("Автопродление" if cycle else "Тестовая покупка")
            + f" · {order['stars']} XTR. Реальных списаний нет.",
        )
        return True

    def renew_due(self):
        with self.store.tx() as db:
            root = db.execute(
                ORDER + " WHERE renew=1 AND due<=? AND provider='local' AND status='paid'", (now(),)
            ).fetchone()
            if not root or db.execute("SELECT blocked FROM beta").fetchone()[0]:
                return False
            # После простоя один новый период от текущего времени, без начисления за пропущенные месяцы.
            receipt = f"sandbox-{root['id']}-{root['due']}"
            return self.settle(db, root, receipt, cycle=True)

    def history(self, before=None):
        if before is not None:
            integer(before, 1, 2**63 - 1)
        with self.store.tx() as db:
            self.expire(db)
            entries = db.execute(
                """SELECT orders.rowid AS cursor,id,product,stars,days,volume,created,
                    status,provider,paid,refunded,starts,ends,intent,series,renew,due,version,
                    (precheckout IS NOT NULL AND status='pending') AS awaiting_receipt
                FROM orders JOIN payment_terms USING(id)
                WHERE orders.rowid<? ORDER BY orders.rowid DESC LIMIT 21""",
                (before or 2**63 - 1,),
            ).fetchall()
            items = [dict(r) for r in entries[:20]]
            return dict(
                items=items, next=items[-1]["cursor"] if len(entries) > 20 else None, currency="XTR"
            )

    def cancel(self, key):
        with self.store.tx() as db:
            if not db.execute(
                """UPDATE orders SET status='cancelled' WHERE id=? AND status='pending'
                  AND id IN (SELECT id FROM payment_terms WHERE precheckout IS NULL)""",
                (key,),
            ).rowcount:
                raise ApiError(
                    "order_closed", "Счёт уже закрыт или ожидает подтверждения Telegram.", 409
                )

    def refund(self, db, order, actor):
        if order["status"] == "refunded":
            return False
        if order["status"] != "paid":
            raise ApiError("not_paid", "Возврат доступен только для оплаченного заказа.", 409)
        stamp = now()
        if order["volume"]:
            if not db.execute(
                "DELETE FROM grants WHERE receipt=? AND bytes=?",
                (order["receipt"], order["volume"]),
            ).rowcount:
                raise ApiError("grant_missing", "Начисление не найдено. Проверьте квитанцию.", 409)
            self.update_capacity(db)
        else:
            if order["starts"] is None:
                raise ApiError("legacy_order", "У старого платежа нет точных границ периода.", 409)
            # Убираем лишь неиспользованный остаток. Позднейшие покупки и подарок сохраняют длительность.
            remaining = max(0, order["ends"] - max(stamp, order["starts"]))
            if remaining:
                db.execute("UPDATE beta SET expires=max(0,expires-?),expiry_notice=0", (remaining,))
                db.execute(
                    """UPDATE payment_terms SET starts=starts-?,ends=ends-?
                    WHERE starts>=? AND refunded IS NULL AND id!=?""",
                    (remaining, remaining, order["ends"], order["id"]),
                )
        if order["series"]:
            db.execute("UPDATE payment_terms SET renew=0 WHERE id=?", (order["series"],))
        db.execute("UPDATE orders SET status='refunded' WHERE id=?", (order["id"],))
        db.execute("UPDATE payment_terms SET refunded=? WHERE id=?", (stamp, order["id"]))
        audit(db, actor, "refund", order["id"])
        notice(db, f"Тестовый возврат · {order['stars']} XTR. Данные не удалены.")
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
                    db.execute("""UPDATE payment_terms SET ends=min(ends,(SELECT expires FROM beta)),
                                  starts=min(starts,(SELECT expires FROM beta))
                                  WHERE ends IS NOT NULL AND refunded IS NULL""")
            elif op == "space":
                volume = integer(value, 1, 5000) * 1_000_000
                db.execute(
                    "INSERT INTO grants VALUES(?,?,0,'admin')", ("admin-" + p["request"], volume)
                )
                self.update_capacity(db)
                key = secrets.token_hex(16)
                db.execute(
                    "INSERT INTO orders VALUES(?,'admin',0,0,?,?,'granted',?,?,0)",
                    (key, volume, now(), "admin-" + p["request"], self.store.plan.version),
                )
                db.execute(
                    "INSERT INTO payment_terms(id,provider,paid,intent) VALUES(?,'admin',?,'grant')",
                    (key, now()),
                )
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
