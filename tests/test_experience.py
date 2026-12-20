"""Integration checks for the isolated public portfolio. Run with python tests/test_experience.py."""
import http.client
import json
import secrets
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import config, db, seed
from app.server import serve


class ExperienceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.password = secrets.token_urlsafe(24)
        settings = patch.multiple(config, DB=Path(tmp.name) / "public.db", DEMO=True,
                                  OWNER_PASSWORD=cls.password, SECURE=True, SESSION_TTL=timedelta(days=1))
        settings.start()
        cls.addClassCleanup(settings.stop)
        db.init_db()
        seed.ensure_demo()
        cls.server = serve("127.0.0.1", 0)
        cls.port = cls.server.server_port
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.day = (config.now().date() + timedelta(days=3)).isoformat()

    def request(self, method, path, data=None, cookie="", key="", origin="https://shop.test"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            headers = {"Host": "shop.test", "Origin": origin, "Cookie": cookie,
                       "Content-Type": "application/json", "Idempotency-Key": key}
            payload = None if data is None else json.dumps(data).encode()
            conn.request(method, "/api" + path, payload, headers)
            res = conn.getresponse()
            body = json.loads(res.read() or b"{}")
            return res.status, body.get("data", body.get("error")), res.getheader("Set-Cookie") or ""
        finally:
            conn.close()

    def guest(self):
        code, user, cookie = self.request("POST", "/experience")
        self.assertEqual(code, 201)
        self.assertEqual(user["phone"], "")
        self.assertEqual(user["role"], "customer")
        for directive in ("HttpOnly", "SameSite=Lax", "Secure", "Max-Age=86400"):
            self.assertIn(directive, cookie)
        return cookie.split(";")[0]

    def book(self, token, at, service=1, key="test-book"):
        return self.request("POST", "/bookings", {"service_id": service, "stylist_id": 1,
                            "start_at": f"{self.day}T{at}:00"}, token, key)

    def test_guest_never_gets_admin_access(self):
        token = self.guest()
        self.assertEqual(self.request("GET", "/admin/stats", cookie=token)[0], 403)
        self.assertEqual(self.request("POST", "/auth/register", {})[0], 403)
        self.assertEqual(self.request("POST", "/auth/login",
                         {"phone": "13900000001", "password": "Demo12345!"})[0], 401)
        self.assertEqual(self.request("POST", "/experience", origin="https://unrelated.test")[0], 403)
        self.assertEqual(self.request("POST", "/experience", origin="http://shop.test")[0], 403)
        self.assertEqual(self.request("POST", "/experience", {"bio": "X" * 65536})[0], 413)

    def test_independent_time_slots_and_wallets(self):
        first, second = self.guest(), self.guest()
        code, booking, _ = self.book(first, "14:00")
        self.assertEqual(code, 201)
        self.assertEqual(self.book(first, "14:30", 6, "test-overlap")[1]["code"], "SLOT_TAKEN")
        self.assertEqual(self.request("POST", "/experience", cookie=first)[0], 200)
        self.assertEqual(self.request("GET", "/wallet", cookie=first)[1]["balance_cents"], 87200)
        self.assertEqual(self.request("GET", "/wallet", cookie=second)[1]["balance_cents"], 100000)
        self.assertEqual(self.request("GET", "/bookings/mine", cookie=second)[1], [])
        path = "/bookings/" + str(booking["id"])
        self.assertEqual(self.request("GET", path, cookie=second)[0], 403)
        self.assertEqual(self.request("POST", path + "/cancel", {}, second)[0], 403)
        self.assertEqual(self.book(second, "14:00")[0], 201)
        self.assertEqual(self.request("POST", path + "/cancel", {}, first)[0], 200)
        self.assertEqual(self.request("GET", "/wallet", cookie=first)[1]["balance_cents"], 100000)
        self.assertEqual(self.request("GET", "/wallet", cookie=second)[1]["balance_cents"], 87200)

    def test_session_and_shop_time(self):
        code, data, _ = self.request("GET", "/session")
        self.assertEqual(code, 200)
        self.assertTrue(data["demo"])
        self.assertIsNone(data["user"])
        beijing = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)
        self.assertLess(abs((beijing - datetime.fromisoformat(data["time"])).total_seconds()), 5)
        token = self.guest()
        user = self.request("GET", "/session", cookie=token)[1]["user"]
        self.assertEqual(user, self.request("GET", "/auth/me", cookie=token)[1])
        self.request("POST", "/auth/logout", cookie=token)
        self.assertIsNone(self.request("GET", "/session", cookie=token)[1]["user"])

    def test_all_six_services_against_closing_time(self):
        for sid, latest in enumerate(("21:00", "20:30", "21:00", "20:00", "19:30", "21:30"), 1):
            with self.subTest(service=sid):
                token = self.guest()
                url = f"/availability?stylist_id=1&service_id={sid}&date={self.day}"
                slots = self.request("GET", url, cookie=token)[1]["slots"]
                self.assertEqual(len(slots), 24)
                free = [s["label"] for s in slots if s["status"] == "available"]
                self.assertEqual((free[0], free[-1]), ("10:00", latest))
                code, booking, _ = self.book(token, latest, sid)
                self.assertEqual(code, 201)
                self.assertEqual(booking["end_at"], self.day + "T22:00:00")

    def test_booking_boundaries(self):
        token = self.guest()
        self.assertEqual(self.book(token, "21:30")[0], 422)
        self.assertEqual(self.book(token, "10:15")[0], 422)
        self.assertEqual(self.book(token, "09:30")[0], 422)
        self.assertEqual(self.book(token, "10:00", key="short")[0], 422)
        self.assertEqual(self.book(token, "21:30", 6)[0], 201)

    def test_customer_cancellation_at_exactly_24_hours(self):
        start = datetime.fromisoformat(self.day + "T14:00:00")
        threshold = start - timedelta(hours=24)
        for seconds, expected in ((0, 200), (1, 409)):
            with self.subTest(seconds_inside_window=seconds), patch.object(
                config, "now", return_value=threshold + timedelta(seconds=seconds)
            ):
                token = self.guest()
                code, booking, _ = self.book(token, "14:00")
                self.assertEqual(code, 201)
                self.assertEqual(booking["can_cancel"], expected == 200)
                result = self.request("POST", f"/bookings/{booking['id']}/cancel", {}, token)
                self.assertEqual(result[0], expected)
                if expected == 409:
                    self.assertEqual(result[1]["code"], "CANCELLATION_WINDOW_CLOSED")
                else:
                    self.assertEqual(result[1]["refunded_bonus_cents"], 12800)

    def test_guest_cleanup(self):
        token = self.guest()
        uid = self.request("GET", "/auth/me", cookie=token)[1]["id"]
        self.assertEqual(self.book(token, "14:00")[0], 201)
        self.assertEqual(self.request("POST", "/auth/logout", cookie=token)[0], 204)
        self.guest()
        self.assertFalse(db.all_rows("SELECT 1 FROM users WHERE id=?", (uid,)))
        self.assertFalse(db.all_rows("SELECT 1 FROM booking_slots WHERE schedule=?", (uid,)))
        self.assertFalse(db.all_rows("PRAGMA foreign_key_check"))

    def test_owner_rotation(self):
        login = {"phone": "13900000001", "password": self.password}
        code, _, cookie = self.request("POST", "/auth/login", login)
        self.assertEqual(code, 200)
        token = cookie.split(";")[0]
        self.assertEqual(self.request("GET", "/admin/stats", cookie=token)[0], 200)
        with patch.object(config, "OWNER_PASSWORD", ""):
            seed.ensure_demo()
            self.assertEqual(self.request("GET", "/admin/stats", cookie=token)[0], 401)
            self.assertEqual(self.request("POST", "/auth/login", login)[0], 401)
        seed.ensure_demo()

    def test_database_mode_guard(self):
        with patch.object(config, "DEMO", False):
            with self.assertRaises(RuntimeError):
                db.init_db()


if __name__ == "__main__":
    unittest.main(verbosity=2)
