"""HTTP route map. All authorization is checked against the server-side session."""
import re

from . import config, security, services, wallet
from .errors import ApiError, forbidden, integer, invalid, missing


def idempotency(key):
    if not 8 <= len(key) <= 80 or not key.isprintable():
        invalid("Idempotency-Key", "提交标识无效，请重新提交")
    return key


def require_login(user):
    if not user:
        raise ApiError(401, "NOT_LOGGED_IN", "请先登录")


def route(con, method, path, query, body, sid, key):
    """Return status, body and optionally a cookie token (empty string expires it)."""
    user = security.current(con, sid)
    get = method == "GET"
    post = method == "POST"
    if get and path == "/session":
        return 200, dict(user=security.profile(user, full=True) if user else None,
                         demo=config.DEMO, time=config.timestamp())
    if get and path == "/health":
        return 200, dict(ok=True, service="nail-atelier", time=config.timestamp(), demo=config.DEMO)
    if post and path in ("/auth/register", "/auth/login", "/experience"):
        if path == "/experience":
            visitor = services.experience(con, user)
            if user:
                return 200, security.profile(user)
        elif path == "/auth/register":
            visitor = security.register(con, body)
        else:
            visitor = security.login(con, body)
        token = security.start_session(con, visitor["id"], sid)
        return (200 if path == "/auth/login" else 201), security.profile(visitor), token
    if post and path == "/auth/logout":
        con.execute("DELETE FROM sessions WHERE token_hash=?", (sid,))
        return 204, None, ""
    if get and path == "/auth/me":
        require_login(user)
        return 200, security.profile(user, full=True)
    if get and path in ("/services", "/stylists", "/recharge-plans"):
        table = path[1:].replace("-", "_")
        condition = "" if path == "/recharge-plans" else " WHERE active=1"
        return 200, [dict(r) for r in con.execute(f"SELECT * FROM {table}" + condition + " ORDER BY id")]
    if get and path == "/vip":
        return 200, wallet.membership(con, user)
    if get and path == "/availability":
        return 200, services.availability(con, user, services.number(query, "stylist_id"),
                                          services.number(query, "service_id"),
                                          services.parse_date(query.get("date")))
    if path.startswith("/admin/"):
        require_login(user)
        if user["role"] not in ("staff", "owner"):
            forbidden()
        return admin(con, user, method, path[6:], query, body, key)
    if path in ("/wallet", "/wallet/transactions", "/bookings") or path.startswith("/bookings/"):
        require_login(user)
        uid = user["id"]
        if get and path == "/wallet":
            return 200, wallet.describe(con, uid)
        if get and path == "/wallet/transactions":
            return 200, wallet.transactions(con, uid, *services.pagination(query))
        if post and path == "/bookings":
            item = services.book(con, user, body, idempotency(key))
            return (200 if item["idempotent_replay"] else 201), item
        if get and path == "/bookings/mine":
            return 200, services.booking_list(con, query, uid)
        if get and (m := re.fullmatch(r"/bookings/([0-9]{1,18})", path)):
            return 200, services.get_booking(con, user, int(m[1]))
        if post and (m := re.fullmatch(r"/bookings/([0-9]{1,18})/cancel", path)):
            return 200, services.cancel(con, user, int(m[1]), body)
    missing()


def admin(con, user, method, path, query, body, key):
    if method == "GET":
        if path == "/stats":
            return 200, services.stats(con)
        if path == "/bookings":
            return 200, services.booking_list(con, query)
        if path == "/customers":
            return 200, services.customers(con, query)
        if path in ("/services", "/stylists"):
            return 200, [dict(r) for r in con.execute(f"SELECT * FROM {path[1:]} ORDER BY id")]
        if m := re.fullmatch(r"/wallets/([0-9]{1,18})", path):
            uid = int(m[1])
            customer = services.customer(con, uid)
            return 200, dict(wallet.describe(con, uid), customer=customer, transactions=wallet.transactions(con, uid))
    if method == "PATCH" and (m := re.fullmatch(r"/bookings/([0-9]{1,18})/status", path)):
        return 200, services.change_status(con, user, int(m[1]), body.get("status"))
    if method == "POST" and (m := re.fullmatch(r"/bookings/([0-9]{1,18})/cancel", path)):
        return 200, services.cancel(con, user, int(m[1]), body)
    if user["role"] != "owner":
        forbidden()
    if method == "GET" and path == "/audit":
        return 200, services.audit_log(con, query)
    if method == "POST":
        if path == "/recharge-plans":
            return 201, services.add_plan(con, user, body)
        if m := re.fullmatch(r"/wallets/([0-9]{1,18})/recharge", path):
            return 200, services.recharge(con, user, int(m[1]), integer(body, "plan_id"), idempotency(key))
        if m := re.fullmatch(r"/wallets/([0-9]{1,18})/adjust", path):
            uid = int(m[1])
            services.customer(con, uid)
            changes = wallet.adjust(con, uid, body)
            services.audit(con, user, "wallet.adjusted", "wallet", uid, changes)
            return 200, wallet.describe(con, uid)
    if method == "PATCH" and (m := re.fullmatch(r"/(services|stylists)/([0-9]{1,18})", path)):
        return 200, services.update_item(con, user, m[1], int(m[2]), body)
    missing()
