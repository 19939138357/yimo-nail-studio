"""Single-shop scenarios against the real API dispatcher and isolated SQLite databases.

Run from the repository root with python tests/test_studio.py. No server is needed.
"""
import secrets
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import api, config, db, security, seed
from app.errors import ApiError

NOON = datetime(2031, 5, 2, 12, 0)


class Actor:
    """Keep the opaque session id only. API dispatch must infer this actor's rights."""

    def __init__(self, token=""):
        self.token = token

    def call(self, method, path, body=None, key=""):
        url = urlsplit(path)
        with db.transaction(write=method != "GET") as con:
            status, result, *cookies = api.route(
                con, method, url.path, dict(parse_qsl(url.query)), body or {},
                security.digest(self.token), key
            )
        if cookies:
            self.token = cookies[0]
        return status, result

    def get(self, path):
        return self.call("GET", path)[1]

    def post(self, path, body=None, key=""):
        return self.call("POST", path, body, key)[1]

    def reserve(self, start, service=2, key=None, stylist=1):
        return self.call("POST", "/bookings", {
            "service_id": service, "stylist_id": stylist, "start_at": start.isoformat()
        }, key if key is not None else secrets.token_hex(12))


def simultaneous(*operations):
    """Release workers together, keeping every DB connection thread-local."""
    ready = threading.Barrier(len(operations), timeout=5)

    def worker(operation):
        ready.wait()
        try:
            return operation()
        except ApiError as exc:
            return exc.status, exc.error

    with ThreadPoolExecutor(max_workers=len(operations)) as pool:
        return list(pool.map(worker, operations))


class StudioScenarios(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.clock = NOON
        settings = patch.multiple(config, DB=Path(tmp.name) / "shop.db", DEMO=False,
                                  SESSION_TTL=timedelta(days=7), now=lambda: self.clock)
        settings.start()
        self.addCleanup(settings.stop)
        db.init_db()
        with db.transaction(write=True) as con:
            seed.catalog(con)

            def session(role, label):
                account = security.create_user(con, role, label)
                return Actor(security.start_session(con, account["id"], ""))

            self.manager = session("owner", "店长")
            self.artist = session("staff", "值班美甲师")
            self.alice = session("customer", "小夏")
            self.bob = session("customer", "阿宁")
        self.next_day = NOON + timedelta(days=1)
        self.target = "/admin/wallets/" + str(self.alice.get("/auth/me")["id"])

    @contextmanager
    def rejected(self, status, code):
        with self.assertRaises(ApiError) as caught:
            yield
        self.assertEqual((caught.exception.status, caught.exception.error["code"]), (status, code))

    def credit(self, customer, plan=1, key=None):
        uid = customer.get("/auth/me")["id"]
        return self.manager.post(f"/admin/wallets/{uid}/recharge", {"plan_id": plan},
                                 key if key is not None else secrets.token_hex(12))

    def assert_ledger(self, customer, kinds):
        """Reconstruct both balances after each event, including the VIP principal."""
        entries = customer.get("/wallet/transactions")[::-1]
        self.assertEqual([row["kind"] for row in entries], kinds)
        cash = bonus = deposits = 0
        for event in entries:
            cash += event["cash_delta_cents"]
            bonus += event["bonus_delta_cents"]
            if event["kind"] == "recharge":
                deposits += event["cash_delta_cents"]
            self.assertGreaterEqual(min(cash, bonus), 0)
            self.assertEqual((cash, bonus), (event["cash_after_cents"], event["bonus_after_cents"]))
        wallet = customer.get("/wallet")
        self.assertEqual((cash, bonus, deposits, cash + bonus),
                         (wallet["cash_cents"], wallet["bonus_cents"], wallet["total_recharged_cents"],
                          wallet["balance_cents"]))

    def test_registration_ignores_role_and_logout_revokes_the_old_token(self):
        visitor = Actor()
        phone = "15100001234"
        password = secrets.token_urlsafe(18)
        profile = visitor.post("/auth/register", {
            "display_name": "小月", "phone": phone, "password": password, "role": "owner"
        })
        self.assertEqual((profile["role"], profile["phone"]), ("customer", "151****1234"))
        self.assertEqual(visitor.get("/auth/me")["phone"], phone)
        matched = self.artist.get("/admin/customers?search=1234")
        self.assertEqual(matched["items"][0]["phone"], "151****1234")
        self.assert_ledger(visitor, [])
        stale = Actor(visitor.token)
        visitor.post("/auth/logout")
        with self.rejected(401, "NOT_LOGGED_IN"):
            stale.get("/wallet")
        visitor.post("/auth/login", {"phone": phone, "password": password})
        self.assertEqual(visitor.get("/auth/me")["id"], profile["id"])
        self.assertNotEqual(stale.token, visitor.token)

    def test_only_the_owner_can_edit_rates_or_balances_and_read_audit(self):
        for actor in (self.alice, self.artist):
            with self.rejected(403, "FORBIDDEN"):
                actor.call("PATCH", "/admin/services/2", {"price_cents": 1, "role": "owner"})
            with self.rejected(403, "FORBIDDEN"):
                actor.post(self.target + "/recharge", {"plan_id": 4}, "denied-credit")
            with self.rejected(403, "FORBIDDEN"):
                actor.post(self.target + "/adjust", {"bonus_cents": 1, "cash_cents": 0, "reason": "试算"})
            with self.rejected(403, "FORBIDDEN"):
                actor.get("/admin/audit")
        with self.rejected(403, "CUSTOMER_ONLY"):
            self.artist.reserve(self.next_day)
        self.assertEqual(self.manager.get("/admin/audit"), [])
        self.assert_ledger(self.alice, [])

    def test_vip_uses_recharged_principal_and_survives_full_adjustment(self):
        self.credit(self.alice)
        self.assertEqual(self.alice.get("/vip")["next"]["gap_cents"], 50000)
        self.credit(self.alice)
        account = self.alice.get("/wallet")
        self.assertEqual(account["vip"]["discount_bps"], 9500)
        self.assertEqual(account["vip"]["next_gap_cents"], 200000)
        self.manager.post(self.target + "/adjust",
                          {"cash_cents": -100000, "bonus_cents": -10000, "reason": "账目校正"})
        self.assertEqual(self.alice.get("/wallet")["balance_cents"], 0)
        self.assertEqual(self.alice.get("/vip")["current"]["tier"], 1)
        for delta, error in ((-1, "NEGATIVE_BALANCE"), (0, "VALIDATION_ERROR")):
            with self.rejected(422, error):
                self.manager.post(self.target + "/adjust",
                                  {"cash_cents": delta, "bonus_cents": 0, "reason": "边界测试"})
        self.assert_ledger(self.alice, ["recharge", "recharge", "adjust"])

    def test_duplicate_submissions_commit_once_even_when_concurrent(self):
        with self.rejected(422, "VALIDATION_ERROR"):
            self.credit(self.alice, key="")
        for trial in range(2):
            result = self.credit(self.alice, key="receipt-20310502")
            self.assertEqual(result["replay"], trial == 1)
        with self.rejected(422, "VALIDATION_ERROR"):
            self.alice.reserve(self.next_day, key="short")

        def retry():
            return self.alice.reserve(self.next_day, key="same-cart-42")

        results = sorted(simultaneous(retry, retry))
        self.assertEqual([status for status, _ in results], [200, 201])
        replay, original = (data for _, data in results)
        self.assertTrue(replay["idempotent_replay"])
        self.assertFalse(original["idempotent_replay"])
        self.assertEqual(replay["id"], original["id"])
        self.assertEqual(len(self.alice.get("/bookings/mine")), 1)
        self.assert_ledger(self.alice, ["recharge", "consume"])
        self.assertEqual([r["action"] for r in self.manager.get("/admin/audit")],
                         ["booking.created", "wallet.recharged"])

    def test_two_clients_racing_for_partially_overlapping_intervals(self):
        clients = [self.alice, self.bob]
        for client in clients:
            self.credit(client)
        results = simultaneous(
            lambda: self.alice.reserve(self.next_day),
            lambda: self.bob.reserve(self.next_day + timedelta(hours=1))
        )
        self.assertEqual(sorted(code for code, _ in results), [201, 409])
        for client, (status, data) in zip(clients, results):
            if status == 409:
                self.assertEqual(data["code"], "SLOT_TAKEN")
                self.assert_ledger(client, ["recharge"])
            else:
                self.assert_ledger(client, ["recharge", "consume"])
        self.assertEqual(self.artist.get("/admin/bookings")["total"], 1)
        self.assertEqual(len(db.all_rows("SELECT * FROM booking_slots")), 3)

    def test_declined_payment_does_not_hold_capacity_or_consume_the_retry_key(self):
        with self.rejected(409, "INSUFFICIENT_BALANCE"):
            self.alice.reserve(self.next_day, key="after-top-up")
        self.assertEqual(self.alice.get("/bookings/mine"), [])
        self.assertEqual(self.manager.get("/admin/audit"), [])
        self.assertFalse(db.all_rows("SELECT 1 FROM booking_slots"))
        self.assert_ledger(self.alice, [])
        self.credit(self.alice)
        self.assertEqual(self.alice.reserve(self.next_day, key="after-top-up")[0], 201)

    def test_mixed_payment_returns_to_both_balances_and_releases_all_slots(self):
        self.credit(self.alice)
        self.credit(self.bob)
        _, order = self.alice.reserve(self.next_day)
        self.assertEqual((order["paid_bonus_cents"], order["paid_cash_cents"]), (5000, 14800))
        self.assertTrue(order["can_cancel"])
        path = f"/bookings/{order['id']}/cancel"
        overlap = self.next_day + timedelta(minutes=60)
        with self.rejected(409, "SLOT_TAKEN"):
            self.bob.reserve(overlap, service=6)
        cancelled = self.alice.post(path, {"reason": "调整日程"})
        self.assertEqual((cancelled["refunded_bonus_cents"], cancelled["refunded_cash_cents"]),
                         (5000, 14800))
        with self.rejected(409, "INVALID_STATE"):
            self.alice.post(path)
        self.assertFalse(db.all_rows("SELECT 1 FROM booking_slots"))
        self.assertEqual(self.bob.reserve(overlap, service=6)[0], 201)
        self.assertEqual(self.alice.get("/wallet")["balance_cents"], 55000)
        self.assert_ledger(self.alice, ["recharge", "consume", "refund"])

    def test_only_the_shop_can_cancel_after_customer_deadline(self):
        self.credit(self.alice)
        _, order = self.alice.reserve(self.next_day)
        self.clock += timedelta(seconds=1)
        path = f"/bookings/{order['id']}"
        self.assertFalse(self.alice.get(path)["can_cancel"])
        with self.rejected(409, "CANCELLATION_WINDOW_CLOSED"):
            self.alice.post(path + "/cancel")
        result = self.artist.post("/admin" + path + "/cancel")
        self.assertEqual(result["status"], "cancelled")
        self.assert_ledger(self.alice, ["recharge", "consume", "refund"])

    def test_order_privacy_and_state_transitions(self):
        self.credit(self.alice)
        _, order = self.alice.reserve(self.next_day)
        path = f"/bookings/{order['id']}"
        with self.rejected(403, "NOT_OWNER"):
            self.bob.get(path)
        with self.rejected(403, "NOT_OWNER"):
            self.bob.post(path + "/cancel")
        endpoint = "/admin" + path + "/status"
        with self.rejected(409, "INVALID_STATE"):
            self.artist.call("PATCH", endpoint, {"status": "completed"})
        for stage in ("confirmed", "completed"):
            self.artist.call("PATCH", endpoint, {"status": stage})
            self.assertEqual(self.alice.get(path)["status"], stage)
        with self.rejected(409, "INVALID_STATE"):
            self.manager.post(path + "/cancel")
        self.assert_ledger(self.alice, ["recharge", "consume"])

    def test_catalog_edits_preserve_original_price_name_and_discount(self):
        self.credit(self.alice, plan=2)
        _, original = self.alice.reserve(self.next_day, service=3)
        self.manager.call("PATCH", "/admin/services/3", {"name": "新款法式", "price_cents": 12310})
        _, fresh = self.alice.reserve(self.next_day + timedelta(hours=1), service=3)
        self.assertEqual(fresh["payable_cents"], 11695)  # 11694.5 cents rounds up.
        self.assertEqual(fresh["service"]["name"], "新款法式")
        self.manager.call("PATCH", "/admin/services/3", {"active": 0})
        with self.rejected(404, "NOT_FOUND"):
            self.alice.reserve(self.next_day + timedelta(hours=2), service=3)
        historical = self.alice.get(f"/bookings/{original['id']}")
        self.assertEqual(historical["service"]["name"], "法式微笑线")
        self.assertEqual((historical["list_price_cents"], historical["payable_cents"],
                          historical["discount_bps"]), (16800, 15960, 9500))
        self.assert_ledger(self.alice, ["recharge", "consume", "consume"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
