"""Без Telegram, реальных токенов, сетевых запросов и денежных операций."""

import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from test_beta import build, init

from archive_pilot.accounts import DAY, Account
from archive_pilot.errors import ApiError
from archive_pilot.stars import TestBot


class Payments(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.portal = build(Path(tmp.name), 2)
        self.addCleanup(self.portal.close)
        self.owner = 107
        self.admin = 106
        self.tokens = {uid: self.portal.login(init(uid)) for uid in (106, 107)}
        self.acc = self.portal.accounts[107]
        self.billing = self.portal.billing
        self.start = 1_800_000_000
        self.clock = patch("archive_pilot.accounts.now", return_value=self.start).start()
        self.addCleanup(patch.stopall)
        self.wall = patch("archive_pilot.stars.now", return_value=self.start).start()

    def move(self, days):
        self.wall.return_value = self.clock.return_value = self.start + days * DAY

    def request(self, action, uid=107, **data):
        return self.portal.request(self.tokens[uid], dict(action=action, **data))

    def quote(self, product="month", **extra):
        return self.request("quote", product=product, **extra)

    def pay(self, q):
        return self.request(
            "checkout", order=q["id"], currency="XTR", sandbox=True, stars=q["stars"]
        )

    def test_tariffs_and_price_changes(self):
        plan = self.acc.store.plan
        self.assertEqual(self.request("profile")["limit"], 10**9)
        self.assertEqual(
            [self.quote(k)["stars"] for k in ("month", "quarter", "year", "storage")],
            [75, 202, 765, 40],
        )
        old = self.quote()
        self.acc.store.plan = replace(plan, month_stars=99)
        with self.assertRaises(ApiError):
            self.pay(old)
        later = self.quote()
        self.assertEqual(later["stars"], 99)
        self.move(1)
        with self.assertRaises(ApiError):
            self.pay(later)
        self.assertEqual(self.request("payments")["items"][0]["status"], "expired")
        order = self.quote()
        self.request("cancel_order", order=order["id"])
        with self.assertRaises(ApiError):
            self.pay(order)
        self.assertEqual(self.request("payments")["items"][0]["status"], "cancelled")

    def test_quota_grant_and_refund_preserve_data(self):
        self.request("manage", self.admin, op="space", value=125, request="gift", target=107)
        order = self.quote("storage")
        with ThreadPoolExecutor(2) as pool:
            result = list(pool.map(lambda _: self.pay(order)["limit"], range(2)))
        self.assertEqual(result, [1_625_000_000] * 2)
        with self.acc.store.tx() as db:
            db.execute("UPDATE profile SET used=1300000000")
        with self.assertRaises(ApiError):
            self.request("refund", order=order["id"])
        result = self.request("refund", order=order["id"], confirm=True)
        self.assertEqual(result["stars"], 40)
        self.assertTrue(self.request("refund", order=order["id"], confirm=True)["duplicate"])
        self.assertRaises(ApiError, self.pay, order)
        state = self.request("profile")
        self.assertEqual((state["used"], state["limit"]), (1_300_000_000, 1_125_000_000))
        self.assertTrue(state["quota_blocked"])
        rows = self.request("payments")["items"]
        self.assertEqual([r["status"] for r in rows], ["refunded", "granted"])
        self.assertRaises(ApiError, self.request, "refund", order=rows[1]["id"], confirm=True)
        self.assertEqual(self.request("profile", 106)["limit"], 10**9)
        self.request("manage", self.admin, op="space", value=25, request="small", target=107)
        self.assertTrue(self.request("profile")["quota_blocked"])
        self.request("manage", self.admin, op="space", value=200, request="more", target=107)
        self.assertFalse(self.request("profile")["quota_blocked"])
        self.assertEqual(self.request("profile")["used"], 1_300_000_000)

    def test_admin_grant_migration_and_replay(self):
        with self.acc.store.tx() as db:
            db.execute("INSERT INTO grants VALUES('admin-first',100000000,0,'admin')")
        for _ in range(2):
            acc = Account(self.acc.store)
            self.assertEqual(len(acc.history()["items"]), 1)
            self.assertEqual(acc.history()["items"][0]["status"], "granted")
            self.assertEqual(acc.summary()["limit"], 1_100_000_000)
        args = dict(op="space", value=200, request="same", target=107)
        self.request("manage", 106, **args)
        self.assertRaises(ValueError, self.request, "manage", 106, **args)
        self.assertRaises(PermissionError, self.request, "manage", 107, **args)
        self.assertEqual(self.request("profile")["limit"], 1_300_000_000)
        self.assertEqual(
            self.request("payments", 106, target=107)["items"][0]["volume"], 200_000_000
        )

    def test_no_period_or_space_on_wrong_currency_or_sender(self):
        for product in ("storage", "quarter"):
            q = self.quote(product)
            params = {"order": q["id"], "currency": "XTR", "sandbox": True, "stars": q["stars"]}
            for bad in ({"currency": "USD"}, {"sandbox": False}, {"stars": 1}, {"stars": 1.0}):
                self.assertRaises(ApiError, self.request, "checkout", **(params | bad))
            self.assertRaises(ApiError, self.request, "checkout", 106, **params)
            self.assertFalse(self.request("profile")["active"])
            self.assertEqual(self.request("profile")["limit"], 10**9)

    def test_local_refund_and_renewal_are_atomic(self):
        q = self.quote(recurring=True)
        self.pay(q)
        self.move(30)

        def renew_or_refund(name):
            if name == "tick":
                self.billing.tick()
            else:
                self.request("refund", order=q["id"], confirm=True)

        with ThreadPoolExecutor(2) as pool:
            list(pool.map(renew_or_refund, ["tick", "refund"]))
        initial = self.request("payments")["items"]
        self.assertIn(len(initial), (1, 2))
        self.assertEqual(initial[-1]["status"], "refunded")
        self.assertFalse(initial[-1]["renew"])
        self.move(100)
        self.billing.tick()
        self.assertEqual(initial, self.request("payments")["items"])

    def test_subscription_periods_and_refund(self):
        first = self.quote()
        self.pay(first)
        self.move(10)
        other = self.quote("quarter")
        self.pay(other)
        self.request("manage", 106, op="days", target=107, value=7, request="add")
        self.assertEqual(self.acc.state()["expires"], self.start + 127 * DAY)
        self.request("refund", 106, target=107, order=first["id"], confirm=True)
        self.assertEqual(self.acc.state()["expires"], self.start + 107 * DAY)
        entry = self.request("payments")["items"][0]
        self.assertEqual(entry["starts"], self.start + 10 * DAY)
        self.assertEqual(entry["intent"], "renewal")
        self.move(101)
        self.request("refund", order=other["id"], confirm=True)
        self.assertEqual(self.acc.state()["expires"], self.start + 107 * DAY)
        self.move(108)
        self.assertFalse(self.request("profile")["active"])

    def test_resume_pending_monthly_order_without_changing_one_time_order(self):
        manual = self.quote()
        with ThreadPoolExecutor(2) as pool:
            orders = list(pool.map(lambda _: self.quote(recurring=True), range(2)))
        self.assertEqual(orders[0], orders[1])
        self.assertNotEqual(manual["id"], orders[0]["id"])
        self.assertTrue(orders[0]["recurring"])
        self.assertFalse(manual["recurring"])
        self.assertEqual(len(self.request("payments")["items"]), 2)
        self.pay(orders[1])
        self.assertRaises(ApiError, self.quote, recurring=True)
        self.assertEqual(self.request("profile")["renewal"]["id"], orders[0]["id"])
        self.assertEqual(self.quote()["id"], manual["id"])

    def test_auto_renewal_pause_resume_and_restart(self):
        self.assertRaises(ApiError, self.quote, "year", recurring=True)
        first = self.quote(recurring=True)
        self.pay(first)
        self.assertRaises(ApiError, self.quote, recurring=True)
        key = first["id"]
        self.move(1)
        self.request("auto_renew", order=key, enabled=False)
        self.assertTrue(self.request("profile")["active"])
        self.assertFalse(self.request("profile")["renewal"]["renew"])
        self.request("auto_renew", order=key, enabled=True)
        self.move(30)
        reloaded = Account(self.acc.store)
        with ThreadPoolExecutor(2) as pool:
            flags = list(pool.map(lambda a: a.renew_due(), (self.acc, reloaded)))
        self.assertEqual(sorted(flags), [False, True])
        self.assertEqual(self.acc.state()["expires"], self.start + 60 * DAY)
        self.assertEqual(self.request("payments")["items"][0]["intent"], "auto")
        self.request("auto_renew", order=key, enabled=False)
        self.move(61)
        self.portal.sweep()
        self.assertFalse(self.request("profile")["active"])
        self.assertEqual(len(self.request("payments")["items"]), 2)

    def test_pagination_migration_and_account_scope(self):
        for i in range(23):
            self.acc.cancel(self.acc.quote("storage")["id"])
        page = self.request("payments")
        tail = self.request("payments", before=page["next"])
        self.assertEqual(len({i["id"] for i in page["items"] + tail["items"]}), 23)
        self.assertIsNone(tail["next"])
        with self.acc.store.tx() as db:
            db.execute("INSERT INTO orders VALUES('old','month',75,30,0,1,'paid','legacy','v1',0)")
        migrated = Account(self.acc.store)
        self.assertEqual(migrated.history()["items"][0]["id"], "old")
        with self.assertRaises(ApiError):
            self.request("refund", order="old", confirm=True)
        with self.assertRaises(PermissionError):
            self.request("payments", target=106)
        self.request("switch", 106, account_id=107)
        for action in ("quote", "checkout", "refund", "payments", "auto_renew"):
            with self.assertRaises(PermissionError):
                self.request(action, 106)

    def telegram(self, auto=False):
        self.billing.bot = Mock(return_value="https://t.me/$test")
        q = self.quote("month" if auto else "storage", recurring=auto)
        invoice = self.billing.bot.call_args.kwargs
        self.assertEqual(invoice["prices"][0]["amount"], q["stars"])
        self.assertEqual(len(invoice["prices"]), 1)
        self.assertEqual(invoice["currency"], "XTR")
        if auto:
            self.assertEqual(invoice["subscription_period"], 2592000)
        self.assertRaises(ApiError, self.pay, q)
        pre = {
            "from": {"id": 107},
            "currency": "XTR",
            "total_amount": q["stars"],
            "invoice_payload": invoice["payload"],
            "id": "pc",
        }
        self.billing.bot.return_value = True
        for bad in ({"currency": "USD"}, {"from": {"id": 106}}, {"total_amount": 1}):
            self.assertFalse(self.billing.update({"pre_checkout_query": pre | bad}))
        self.assertTrue(self.billing.update({"pre_checkout_query": pre}))
        self.assertFalse(self.billing.update({"pre_checkout_query": pre | {"id": "second"}}))
        self.assertEqual(self.request("payments")["items"][0]["status"], "pending")
        data = {
            "invoice_payload": invoice["payload"],
            "telegram_payment_charge_id": "testcharge",
            "currency": "XTR",
            "total_amount": q["stars"],
        }
        if auto:
            data.update(
                is_recurring=True,
                is_first_recurring=True,
                subscription_expiration_date=self.start + 30 * DAY,
            )
        return q, data

    def event(self, data, refund=False):
        return self.billing.update(
            {
                "message": {
                    "chat": {"type": "private", "id": 107},
                    "from": {"id": 999 if refund else 107},
                    "refunded_payment" if refund else "successful_payment": data,
                }
            }
        )

    def test_telegram_stars_events(self):
        q, data = self.telegram()
        self.assertFalse(self.event(data | {"currency": "USD"}))
        self.assertTrue(self.event(data))
        self.assertFalse(self.event(data))
        self.assertEqual(self.request("profile")["limit"], 1_500_000_000)
        self.billing.bot.return_value = False
        with self.assertRaises(ApiError):
            self.request("refund", order=q["id"], confirm=True)
        self.assertEqual(self.request("profile")["limit"], 1_500_000_000)
        self.billing.bot.return_value = True
        self.request("refund", order=q["id"], confirm=True)
        self.billing.bot.assert_called_with(
            "refundStarPayment", user_id=107, telegram_payment_charge_id="testcharge"
        )
        self.assertFalse(self.event(data, True))
        self.assertEqual(self.request("profile")["limit"], 10**9)

    def test_discount_hold_and_late_telegram_payment(self):
        self.request("manage", 106, op="discount", value=25, request="sale", target=107)
        first, data = self.telegram()
        self.assertEqual(data["total_amount"], 30)
        self.assertTrue(self.request("payments")["items"][0]["awaiting_receipt"])
        self.assertRaises(ApiError, self.request, "cancel_order", order=first["id"])
        self.billing.bot.return_value = "https://t.me/$test"
        self.assertRaises(ApiError, self.quote, "storage")
        second = self.quote("month")
        self.billing.bot.return_value = True
        other = {
            "id": "two",
            "from": {"id": 107},
            "currency": "XTR",
            "total_amount": second["stars"],
            "invoice_payload": "sp6:" + second["id"],
        }
        self.assertFalse(self.billing.update({"pre_checkout_query": other}))
        self.move(2)
        self.assertEqual(
            [r["status"] for r in self.request("payments")["items"]], ["expired", "expired"]
        )
        self.assertFalse(self.event(data | {"invoice_payload": other["invoice_payload"]}))
        self.assertTrue(self.event(data))
        self.assertFalse(self.event(data))
        self.assertEqual(self.acc.state()["discount"], 0)
        self.assertEqual(self.request("profile")["limit"], 1_500_000_000)

    def test_missing_telegram_cycle_and_cancelled_invoice(self):
        q, data = self.telegram(True)
        self.assertTrue(self.event(data))
        self.move(30)
        self.assertEqual(self.request("profile")["renewal"]["id"], q["id"])
        self.move(32)
        self.assertFalse(self.request("profile")["active"])
        self.assertIsNone(self.request("profile")["renewal"])
        self.billing.bot.return_value = "https://example.invalid/"
        self.assertRaises(ApiError, self.quote, recurring=True)
        self.assertEqual(self.request("payments")["items"][0]["status"], "cancelled")
        self.billing.bot.return_value = "https://t.me/$new"
        self.assertEqual(self.quote(recurring=True)["url"], "https://t.me/$new")

    def test_simultaneous_quotes_support_and_reconciliation(self):
        with ThreadPoolExecutor(3) as pool:
            orders = list(pool.map(lambda _: self.quote("storage"), range(3)))
        self.assertEqual(len({o["id"] for o in orders}), 1)
        q = orders[0]
        self.pay(q)
        self.assertRaises(PermissionError, self.request, "reconcile_payments")
        self.assertEqual(self.request("reconcile_payments", 106)["matched"], 1)
        self.assertRaises(ApiError, self.request, "payment_support", 106, order=q["id"])
        for _ in range(2):
            self.request("payment_support", order=q["id"])
        messages = self.request("profile", 106)["inbox"]
        self.assertEqual(len([m for m in messages if q["id"] in m["body"]]), 1)
        with self.acc.store.tx() as db:
            db.execute("UPDATE grants SET bytes=123")
        self.assertEqual(self.request("reconcile_payments", 106)["orders"], [q["id"]])
        self.assertEqual(self.acc.summary()["limit"], 1_000_000_123)

    def test_test_dc_ledger_incoming_refund_mismatch_and_support(self):
        q, data = self.telegram()
        self.assertTrue(self.event(data))
        caller = {
            "chat": {"type": "private", "id": 107},
            "from": {"id": 107},
            "text": "/paysupport",
        }
        self.assertFalse(self.billing.update({"message": caller | {"from": {"id": 106}}}))
        self.assertTrue(self.billing.update({"message": caller}))
        self.assertEqual(self.billing.bot.call_args.args[0], "sendMessage")
        self.assertEqual(self.billing.bot.call_args.kwargs["chat_id"], 107)
        self.assertTrue(self.event(data, True))
        user = {
            "type": "user",
            "transaction_type": "invoice_payment",
            "user": {"id": 107},
            "invoice_payload": data["invoice_payload"],
        }
        entry = {"source": user, "id": "testcharge", "amount": 40}
        refund = {"receiver": user, "id": "testcharge", "amount": -40}
        self.billing.bot.side_effect = [{"transactions": [entry] * 100}, {"transactions": [refund]}]
        result = self.request("reconcile_payments", 106)
        self.assertEqual(self.billing.bot.call_args.kwargs["offset"], 100)
        self.assertEqual((result["matched"], result["unknown"], result["differences"]), (2, 99, 0))
        self.billing.bot.side_effect = None
        self.billing.bot.return_value = {"transactions": [entry | {"amount": 41}]}
        result = self.request("reconcile_payments", 106)
        self.assertEqual((result["differences"], result["orders"]), (2, [q["id"]]))
        self.assertEqual(self.request("profile")["limit"], 10**9)

    def test_update_id_and_provider_period(self):
        q, data = self.telegram(True)
        self.move(2)

        def update(event, uid):
            return self.billing.update(
                {
                    "update_id": uid,
                    "message": {
                        "chat": {"type": "private", "id": 107},
                        "from": {"id": 107},
                        "successful_payment": event,
                    },
                }
            )

        self.assertTrue(update(data, 70))
        self.assertEqual(self.acc.state()["expires"], self.start + 30 * DAY)
        newer = data | {
            "telegram_payment_charge_id": "later",
            "is_first_recurring": False,
            "subscription_expiration_date": self.start + 60 * DAY,
        }
        self.assertFalse(update(newer, 70))
        self.assertTrue(update(newer, 71))
        self.assertFalse(update(newer | {"telegram_payment_charge_id": "third"}, 72))
        self.assertEqual(self.acc.state()["expires"], self.start + 60 * DAY)
        with self.acc.store.tx() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM stars_events").fetchone()[0], 2)

    def test_charge_and_update_unique_across_profiles_after_restart(self):
        _, data = self.telegram()
        self.billing.bot.return_value = "https://t.me/$test"
        second = self.request("quote", 106, product="storage")
        self.billing.bot.return_value = True
        payload = "sp6:" + second["id"]
        self.assertTrue(
            self.billing.precheckout(
                {
                    "from": {"id": 106},
                    "id": "second-profile",
                    "currency": "XTR",
                    "total_amount": 40,
                    "invoice_payload": payload,
                }
            )
        )

        def event(uid, update_id, charge):
            payment = data | {"telegram_payment_charge_id": charge}
            if uid == 106:
                payment["invoice_payload"] = payload
            return {
                "update_id": update_id,
                "message": {
                    "chat": {"type": "private", "id": uid},
                    "from": {"id": uid},
                    "successful_payment": payment,
                },
            }

        self.assertTrue(self.billing.update(event(107, 41, "first")))
        restarted = type(self.billing)(self.portal.accounts, self.admin)
        restarted.bot = self.billing.bot
        with ThreadPoolExecutor(2) as pool:
            results = list(
                pool.map(restarted.update, [event(106, 42, "first"), event(106, 41, "second")])
            )
        self.assertEqual(results, [False, False])
        self.assertEqual(self.request("profile", 106)["limit"], 1_000_000_000)
        self.assertTrue(restarted.update(event(106, 42, "second")))
        self.assertEqual(self.request("profile", 106)["limit"], 1_500_000_000)
        self.assertEqual(self.request("profile", 107)["limit"], 1_500_000_000)

    def test_poll_processes_duplicate_updates_once(self):
        q, data = self.telegram()
        second_poll = threading.Event()
        offsets = []
        message = {
            "chat": {"type": "private", "id": 107},
            "from": {"id": 107},
            "successful_payment": data,
        }

        def fake(method, **params):
            if method == "getMe":
                return {"id": 15}
            self.assertEqual(method, "getUpdates")
            offsets.append(params["offset"])
            if not params["offset"]:
                return [{"update_id": i, "message": message} for i in [41, 42]]
            second_poll.set()
            threading.Event().wait(0.01)
            return []

        with patch("archive_pilot.stars.TestBot", return_value=fake):
            with self.billing.polling("15:fake"):
                self.assertTrue(second_poll.wait(3))
        self.assertEqual(offsets[:2], [0, 43])
        self.assertEqual(self.acc.summary()["limit"], 1_500_000_000)
        self.assertEqual(self.acc.history()["items"][0]["id"], q["id"])

    def test_telegram_recurring_and_refunded(self):
        q, data = self.telegram(True)
        self.assertTrue(self.event(data))
        self.request("auto_renew", order=q["id"], enabled=False)
        self.billing.bot.assert_called_with(
            "editUserStarSubscription",
            user_id=107,
            telegram_payment_charge_id="testcharge",
            is_canceled=True,
        )
        self.request("auto_renew", order=q["id"], enabled=True)
        self.move(30)
        self.billing.tick()
        self.assertEqual(len(self.acc.history()["items"]), 1)
        event = data | {
            "telegram_payment_charge_id": "second",
            "subscription_expiration_date": self.start + 60 * DAY,
        }
        del event["is_first_recurring"]
        self.assertTrue(self.event(event))
        self.assertFalse(self.event(event))
        self.assertEqual(self.acc.state()["expires"], self.start + 60 * DAY)
        self.assertTrue(self.event(event, True))
        self.assertEqual(self.acc.state()["expires"], self.start + 30 * DAY)

    def test_precheckout_rejected_and_retry_after_timeout(self):
        self.billing.bot = Mock(return_value="https://t.me/$test")
        quote = self.quote("storage")
        data = {
            "from": {"id": 107},
            "currency": "XTR",
            "total_amount": 40,
            "invoice_payload": "sp6:" + quote["id"],
            "id": "expired",
        }
        self.billing.bot.return_value = False
        self.assertFalse(self.billing.precheckout(data))
        self.assertFalse(self.acc.history()["items"][0]["awaiting_receipt"])
        self.billing.bot.side_effect = ApiError("timeout", "связь прервана", 502)
        with self.assertRaises(ApiError):
            self.billing.precheckout(data | {"id": "next"})
        self.assertTrue(self.acc.history()["items"][0]["awaiting_receipt"])
        self.billing.bot.side_effect = None
        self.billing.bot.return_value = True
        self.assertFalse(self.billing.precheckout(data | {"id": "third"}))
        self.assertTrue(self.billing.precheckout(data | {"id": "next"}))
        self.assertEqual(self.acc.summary()["limit"], 10**9)

    def test_test_dc_only(self):
        with patch("archive_pilot.stars.http.client.HTTPSConnection") as factory:
            conn = factory.return_value
            conn.getresponse.return_value.status = 200
            conn.getresponse.return_value.read.return_value = b'{"ok":true,"result":true}'
            bot = TestBot("15:fake")
            self.assertTrue(bot("getMe"))
            self.assertEqual(factory.call_args.args[0], "api.telegram.org")
            self.assertEqual(conn.request.call_args.args, ("POST", "/bot15:fake/test/getMe"))
            self.assertRaises(ValueError, bot, "../sendInvoice")
            conn.getresponse.return_value.status = 302
            self.assertRaises(ApiError, bot, "getMe")
            self.assertEqual(conn.request.call_count, 2)
            conn.getresponse.return_value.status = 400
            self.assertFalse(bot("answerPreCheckoutQuery"))
            self.assertRaises(ApiError, bot, "refundStarPayment")
