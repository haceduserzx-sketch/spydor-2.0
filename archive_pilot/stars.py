"""Telegram Stars только в отдельной тестовой сети. Локальный режим не открывает сокеты."""

import http.client
import json
import re
import sqlite3
import threading
from contextlib import closing, contextmanager
from urllib.parse import urlsplit

from .accounts import DAY, ORDER, audit, integer, line, notice, now
from .errors import ApiError

LOCAL = "local"
TEST = "telegram_test"
ACTIONS = {
    "quote",
    "checkout",
    "payments",
    "cancel_order",
    "refund",
    "auto_renew",
    "reconcile_payments",
    "payment_support",
}


class TestBot:
    """Фиксированный HTTPS-адрес /test/, без перенаправлений и токена в журнале."""

    def __init__(self, token):
        if not re.fullmatch(r"[1-9]\d*:[A-Za-z0-9_-]+", token):
            raise ValueError("Проверьте токен тестового бота")
        self._prefix = "/bot" + token + "/test/"

    def __call__(self, method, **params):
        if method not in {
            "createInvoiceLink",
            "answerPreCheckoutQuery",
            "getUpdates",
            "getStarTransactions",
            "sendMessage",
            "refundStarPayment",
            "editUserStarSubscription",
            "getMe",
        }:
            raise ValueError("Метод недоступен")
        conn = http.client.HTTPSConnection("api.telegram.org", timeout=8)
        try:
            conn.request(
                "POST",
                self._prefix + method,
                body=json.dumps(params).encode(),
                headers={"Content-Type": "application/json"},
            )
            response = conn.getresponse()
            data = json.loads(response.read(2_000_000))
            if response.status == 200 and isinstance(data, dict) and data.get("ok") is True:
                return data["result"]
            if response.status == 400 and method == "answerPreCheckoutQuery":
                # Устаревший запрос не должен задержать уже оплаченные заказы в getUpdates.
                return False
        except (OSError, ValueError, KeyError, http.client.HTTPException):
            pass
        finally:
            conn.close()
        raise ApiError(
            "stars_test_unavailable",
            "Тестовый Bot API не подтвердил операцию. Проверьте историю.",
            502,
        )


def invoice(q):
    label = (
        f"Хранилище +{q['volume'] // 1_000_000} МБ"
        if q["volume"]
        else f"Подписка на {q['days']} дней"
    )
    params = dict(
        title="Spydor · тест",
        description=label,
        payload="sp6:" + q["id"],
        provider_token="",
        currency="XTR",
        prices=[dict(label=label, amount=q["stars"])],
    )
    if q["recurring"]:
        params["subscription_period"] = 30 * DAY
    return params


class Billing:
    def __init__(self, accounts, admin):
        self.accounts = accounts
        self.admin = admin
        self.bot = None
        self.locks = {uid: threading.RLock() for uid in accounts}
        self.incoming = threading.Lock()
        self.reconciliation = threading.Lock()

    @property
    def provider(self):
        return TEST if self.bot is not None else LOCAL

    def tick(self, owner=None):
        if self.bot is not None:
            return
        for uid, account in self.accounts.items():
            if owner is not None and owner != uid:
                continue
            if not self.locks[uid].acquire(False):
                continue
            try:
                if account.renew_due():
                    self.report(uid, "Автопродление")
            except sqlite3.Error:
                # Один занятый профиль не должен задержать следующую проверку.
                continue
            finally:
                self.locks[uid].release()

    def report(self, uid, label):
        admin = self.accounts[self.admin]
        try:
            with admin.store.tx() as db:
                if db.execute("SELECT payment_notice FROM beta").fetchone()[0]:
                    notice(db, f"{label} · профиль {uid}")
        except sqlite3.Error:
            # Операция уже зафиксирована. Отчёт не меняет результат оплаты.
            pass

    def request(self, actor, p):
        op = p["action"]
        uid = p.get("target", actor)
        if (
            type(uid) is not int
            or uid not in self.accounts
            or (uid != actor and (actor != self.admin or op not in ("payments", "refund")))
        ):
            raise PermissionError
        acc = self.accounts[uid]
        if op == "reconcile_payments":
            if actor != self.admin:
                raise PermissionError
            return self.reconcile()
        if op == "payment_support":
            key = line(p["order"], 100)
            with acc.store.tx() as db:
                if not db.execute("SELECT 1 FROM orders WHERE id=?", (key,)).fetchone():
                    raise ApiError("order_missing", "Заказ не найден.", 404)
            with self.accounts[self.admin].store.tx() as db:
                notice(
                    db, f"Обращение по оплате · профиль {uid} · заказ {key}", f"support-{uid}-{key}"
                )
            return {"received": True}
        with self.locks[uid]:
            if op == "payments":
                return acc.history(p.get("before")) | dict(provider=self.provider)
            if op == "quote":
                q = acc.quote(
                    p["product"], recurring=p.get("recurring", False), provider=self.provider
                )
                if self.bot is not None:
                    try:
                        url = self.bot("createInvoiceLink", **invoice(q))
                        if (
                            not isinstance(url, str)
                            or urlsplit(url).netloc != "t.me"
                            or not url.startswith("https://t.me/")
                        ):
                            raise ApiError(
                                "invoice_link", "Telegram не вернул ссылку на счёт.", 502
                            )
                        q["url"] = url
                    except Exception:
                        acc.cancel(q["id"])
                        raise
                return q
            if op == "checkout":
                if self.bot is not None:
                    raise ApiError(
                        "bot_confirmation_only", "Ожидается подтверждение тестового Bot API.", 403
                    )
                if acc.checkout(p):
                    self.report(uid, f"Тестовая покупка · {p['stars']} XTR")
                return acc.summary()
            key = line(p["order"], 100)
            if op == "cancel_order":
                acc.cancel(key)
                return {"cancelled": True}
            if op not in ("auto_renew", "refund"):
                raise ValueError
            with acc.store.tx() as db:
                r = db.execute(ORDER + " WHERE id=?", (key,)).fetchone()
                if not r or r["provider"] != self.provider:
                    raise ApiError("order_missing", "Заказ не найден.", 404)
                root = db.execute(ORDER + " WHERE id=?", (r["series"],)).fetchone()
            if op == "auto_renew":
                enabled = p["enabled"]
                if (
                    type(enabled) is not bool
                    or not root
                    or root["id"] != key
                    or root["status"] != "paid"
                    or not root["due"]
                    or (enabled and root["due"] <= now())
                ):
                    raise ApiError("cycle_expired", "Нет действующего ежемесячного счёта.", 409)
                self.set_cycle(acc, root, enabled)
                return {"renew": enabled, "due": root["due"]}
            if p.get("confirm") is not True:
                raise ApiError("refund_confirmation", "Подтвердите полный тестовый возврат.")
            if r["status"] == "refunded":
                return {"refunded": True, "duplicate": True}
            if r["status"] != "paid":
                raise ApiError("not_paid", "Возврат доступен только для оплаченного заказа.", 409)
            if self.bot is not None and root and root["renew"]:
                self.set_cycle(acc, root, False)
            if (
                self.bot is not None
                and self.bot(
                    "refundStarPayment", user_id=uid, telegram_payment_charge_id=r["receipt"]
                )
                is not True
            ):
                raise ApiError("refund_pending", "Telegram не подтвердил возврат.", 502)
            with acc.store.tx() as db:
                acc.refund(db, db.execute(ORDER + " WHERE id=?", (key,)).fetchone(), actor)
            self.report(uid, f"Возврат · {r['stars']} XTR")
            return {"refunded": True, "stars": r["stars"]}

    def reconcile(self, stop=None):
        """Сверка в режиме чтения. Отчёт не изменяет срок, квоту и статусы заказов."""
        if not self.reconciliation.acquire(False):
            raise ApiError("reconcile_busy", "Сверка уже выполняется.", 409)
        try:
            expected = {}
            problems = []
            matched = unknown = 0
            for uid, account in self.accounts.items():
                with account.store.tx() as db:
                    rows = db.execute(
                        ORDER
                        + """ WHERE status IN ('granted','paid','refunded')
                        AND provider IN (?,'admin')""",
                        (self.provider,),
                    ).fetchall()
                    grants = dict(db.execute("SELECT receipt,bytes FROM grants"))
                for r in rows:
                    receipt = r["receipt"]
                    volume = grants.pop(receipt, None)
                    if r["volume"] and volume != (
                        None if r["status"] == "refunded" else r["volume"]
                    ):
                        problems.append(r["id"])
                    elif r["provider"] == TEST:
                        expected[(receipt, "source")] = (uid, r)
                        if r["status"] == "refunded":
                            expected[(receipt, "receiver")] = (uid, r)
                    elif (
                        r["status"] == "paid"
                        and not r["volume"]
                        and r["ends"] is not None
                        and r["ends"] < r["starts"]
                    ):
                        problems.append(r["id"])
                    else:
                        matched += 1
                unknown += len(grants)
            offset = 0
            while self.bot is not None:
                if stop and stop.is_set():
                    return None
                batch = self.bot("getStarTransactions", offset=offset, limit=100)["transactions"]
                for tx in batch:
                    direction = "source" if "source" in tx else "receiver"
                    user = tx.get(direction, {})
                    if (
                        user.get("type") != "user"
                        or user.get("transaction_type") != "invoice_payment"
                    ):
                        continue
                    item = expected.pop((tx["id"], direction), None)
                    if not item:
                        unknown += 1
                        continue
                    uid, r = item
                    payload = "sp6:" + (r["series"] or r["id"])
                    if (
                        user.get("user", {}).get("id") != uid
                        or abs(tx["amount"]) != r["stars"]
                        or tx.get("nanostar_amount", 0)
                        or user.get("invoice_payload", payload) != payload
                    ):
                        problems.append(r["id"])
                    else:
                        matched += 1
                if len(batch) < 100:
                    break
                offset += len(batch)
            problems.extend(r["id"] for _, r in expected.values())
            return dict(
                at=now(),
                provider=self.provider,
                matched=matched,
                unknown=unknown,
                differences=len(problems),
                orders=list(dict.fromkeys(problems))[:20],
            )
        finally:
            self.reconciliation.release()

    def set_cycle(self, acc, root, enabled):
        if bool(root["renew"]) == enabled:
            return
        if (
            self.bot is not None
            and self.bot(
                "editUserStarSubscription",
                user_id=acc.store.owner,
                telegram_payment_charge_id=root["receipt"],
                is_canceled=not enabled,
            )
            is not True
        ):
            raise ApiError("renewal_unconfirmed", "Telegram не подтвердил смену режима.", 502)
        with acc.store.tx() as db:
            db.execute("UPDATE payment_terms SET renew=? WHERE id=?", (enabled, root["id"]))
            audit(db, acc.store.owner, "renew_on" if enabled else "renew_off", root["id"])

    def precheckout(self, q):
        ok = False
        first = False
        try:
            line(q["id"], 512)
            uid = integer(q["from"]["id"], 1, 2**53 - 1)
            key = payload_key(q)
            acc = self.accounts[uid]
            with self.locks[uid], acc.store.tx() as db:
                r = db.execute(ORDER + " WHERE id=?", (key,)).fetchone()
                acc.validate_order(db, r, TEST, q["currency"], q["total_amount"])
                if r["precheckout"] not in (None, q["id"]):
                    raise ValueError
                first = r["precheckout"] is None
                db.execute("UPDATE payment_terms SET precheckout=? WHERE id=?", (q["id"], key))
            ok = True
        except (KeyError, ValueError, TypeError):
            pass
        answered = self.bot(
            "answerPreCheckoutQuery",
            pre_checkout_query_id=q["id"],
            ok=ok,
            **({} if ok else {"error_message": "Заказ недоступен. Создайте новый счёт."}),
        )
        if ok and first and answered is False:
            # Явный отказ API до одобрения. Не снимать резерв при таймауте или повторе.
            with self.locks[uid], acc.store.tx() as db:
                db.execute(
                    """UPDATE payment_terms SET precheckout=NULL WHERE id=? AND precheckout=?
                    AND id IN (SELECT id FROM orders WHERE status='pending')""",
                    (key, q["id"]),
                )
        return ok and answered is True

    def update(self, update):
        """Вызывается только опросом Bot API. Клиент Mini App не присылает события оплаты."""
        if self.bot is None:
            raise PermissionError
        if "pre_checkout_query" in update:
            return self.precheckout(update["pre_checkout_query"])
        msg = update.get("message", {})
        if str(msg.get("text", "")).strip().split("@")[0] == "/paysupport":
            uid = msg.get("chat", {}).get("id")
            if (
                msg.get("chat", {}).get("type") != "private"
                or uid not in self.accounts
                or msg.get("from", {}).get("id") != uid
                or self.accounts[uid].state()["blocked"]
            ):
                return False
            return self.bot(
                "sendMessage",
                chat_id=uid,
                text=(
                    "Spydor · тестовые Stars. Откройте Профиль → История платежей → нужный заказ. "
                    "Выберите «Вернуть» или «Сообщить администратору». Не присылайте коды, токены или файлы."
                ),
            )
        refund = "refunded_payment" in msg
        event = msg.get("refunded_payment" if refund else "successful_payment")
        if not event:
            return False
        # Возврат — служебное сообщение от бота, плательщик определяется по личному чату.
        if msg.get("chat", {}).get("type") != "private":
            return False
        uid = msg["chat"]["id"]
        if (
            type(uid) is not int
            or uid not in self.accounts
            or (not refund and msg.get("from", {}).get("id") != uid)
        ):
            return False
        key = payload_key(event)
        receipt = line(event["telegram_payment_charge_id"], 512)
        update_id = update.get("update_id")
        if update_id is not None:
            integer(update_id, 0, 2**63 - 1)
        # У одного бота общие ID списаний и обновлений. Проверяем только наличие
        # ключей в платёжных таблицах остальных профилей, в том числе после рестарта.
        with self.locks[uid], self.incoming:
            for other, account in self.accounts.items():
                if other == uid:
                    continue
                uri = account.store.path.resolve().as_uri() + "?mode=ro"
                with closing(sqlite3.connect(uri, uri=True)) as db:
                    if db.execute(
                        """SELECT 1 FROM orders WHERE receipt=? UNION ALL
                           SELECT 1 FROM stars_events WHERE update_id=? LIMIT 1""",
                        (receipt, update_id),
                    ).fetchone():
                        return False
            return self.apply_event(uid, key, receipt, update_id, event, refund)

    def apply_event(self, uid, key, receipt, update_id, event, refund):
        acc = self.accounts[uid]
        with acc.store.tx() as db:
            r = db.execute(ORDER + " WHERE id=?", (key,)).fetchone()
            if (
                not r
                or r["provider"] != TEST
                or not r["precheckout"]
                or event["currency"] != "XTR"
                or type(event["total_amount"]) is not int
                or r["stars"] != event["total_amount"]
            ):
                return False
            existing = db.execute(ORDER + " WHERE receipt=?", (receipt,)).fetchone()
            if (
                update_id is not None
                and db.execute(
                    "SELECT 1 FROM stars_events WHERE update_id=?", (update_id,)
                ).fetchone()
            ):
                return False
            if refund:
                if not existing or (existing["series"] or existing["id"]) != key:
                    return False
                changed = acc.refund(db, existing, uid)
            else:
                if existing:
                    return False
                cycle = bool(event.get("is_recurring") and not event.get("is_first_recurring"))
                due = event.get("subscription_expiration_date")
                if bool(event.get("is_recurring")) != bool(r["series"]):
                    return False
                if r["series"] and (type(due) is not int or due <= (r["due"] or 0)):
                    return False
                if (cycle and r["status"] != "paid") or (
                    not cycle and r["status"] not in ("pending", "expired")
                ):
                    return False
                if r["status"] == "expired":
                    # Отложенное подтверждение действительно только для уже одобренного счёта.
                    db.execute("UPDATE orders SET status='pending' WHERE id=?", (key,))
                changed = acc.settle(db, r, receipt, cycle=cycle, due=due)
            if update_id is not None:
                db.execute(
                    """INSERT INTO stars_events SELECT ?,?,?,id FROM orders WHERE receipt=?""",
                    (update_id, now(), "refund" if refund else "payment", receipt),
                )
        if changed:
            label = "Возврат" if refund else "Тестовая покупка"
            self.report(uid, f"{label} · {r['stars']} XTR")
        return changed

    @contextmanager
    def polling(self, token):
        self.bot = TestBot(token)
        self.bot("getMe")
        stop = threading.Event()

        def poll():
            offset = 0
            while not stop.is_set():
                try:
                    updates = self.bot(
                        "getUpdates",
                        offset=offset,
                        timeout=3,
                        limit=20,
                        allowed_updates=["message", "pre_checkout_query"],
                    )
                    for item in updates:
                        try:
                            self.update(item)
                        except (KeyError, TypeError, ValueError) as exc:
                            if isinstance(exc, ApiError) and exc.status >= 500:
                                raise
                            print("Неизвестный формат тестового платежа", flush=True)
                        offset = item["update_id"] + 1
                        if stop.is_set():
                            return
                except (ApiError, sqlite3.Error, OSError):
                    print("Тестовые платежи временно недоступны", flush=True)
                    stop.wait(2)

        def verify_ledger():
            while not stop.wait(900):
                try:
                    result = self.reconcile(stop)
                    if result and (result["unknown"] or result["differences"]):
                        self.report(
                            self.admin,
                            "Сверка Stars выявила расхождения. Откройте «Сверить платежи»",
                        )
                except (KeyError, TypeError, ValueError, sqlite3.Error, OSError):
                    print("Сверка тестовых платежей отложена", flush=True)

        worker = threading.Thread(target=poll, name="spydor-stars-test", daemon=True)
        verifier = threading.Thread(target=verify_ledger, name="spydor-stars-check", daemon=True)
        worker.start()
        verifier.start()
        try:
            yield
        finally:
            stop.set()
            worker.join()
            verifier.join()


def payload_key(record):
    value = record["invoice_payload"]
    if not isinstance(value, str) or not re.fullmatch(r"sp6:[a-f0-9]{32}", value):
        raise ValueError
    return value[4:]
