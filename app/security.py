"""Identity and password handling. Guest sessions do not have a login password."""
import hashlib
import hmac
import re
import secrets
from http.cookies import CookieError, SimpleCookie

from . import config
from .errors import ApiError, forbidden, invalid, string


def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}:{digest.hex()}"


def verify_password(password, stored):
    try:
        salt, encoded = (bytes.fromhex(value) for value in re.split(r"[:$]", stored))
    except (TypeError, ValueError):
        return False
    if len(encoded) not in (32, 64) or len(salt) != 16:
        return False
    actual = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=len(encoded))
    return hmac.compare_digest(actual, encoded)


def mask(phone):
    return phone[:3] + "****" + phone[-4:] if phone else ""


def profile(user, full=False):
    return dict(id=user["id"], display_name=user["display_name"], role=user["role"],
                phone=(user["phone"] or "") if full else mask(user["phone"]))


def create_user(con, role, name, phone=None, password=None):
    password_hash = hash_password(password) if password else None
    uid = con.execute(
        "INSERT INTO users(role,display_name,phone,password_hash,created_at) VALUES(?,?,?,?,?)",
        (role, name, phone, password_hash, config.timestamp())
    ).lastrowid
    con.execute("INSERT INTO wallets(user_id) VALUES(?)", (uid,))
    return con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()


def register(con, body):
    if config.DEMO:
        forbidden()
    phone = string(body, "phone", 11)
    name = string(body, "display_name", 30)
    password = body.get("password")
    if not re.fullmatch(r"1[3-9][0-9]{9}", phone):
        invalid("phone", "请填写正确的 11 位手机号")
    if not isinstance(password, str) or not 8 <= len(password) <= 72:
        invalid("password", "密码长度应为 8 至 72 位")
    if con.execute("SELECT 1 FROM users WHERE phone=?", (phone,)).fetchone():
        raise ApiError(409, "PHONE_TAKEN", "该手机号已注册，请直接登录")
    return create_user(con, "customer", name, phone, password)


def login(con, body):
    phone = string(body, "phone", 11)
    password = body.get("password")
    user = con.execute("SELECT * FROM users WHERE phone=?", (phone,)).fetchone()
    if (not user or (config.DEMO and (not config.OWNER_PASSWORD or user["role"] != "owner"))
            or not isinstance(password, str) or not 8 <= len(password) <= 72
            or not verify_password(password, user["password_hash"])):
        raise ApiError(401, "INVALID_LOGIN", "手机号或密码错误")
    return user


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def cookie_digest(header):
    cookies = SimpleCookie()
    try:
        cookies.load(header)
    except CookieError:
        return ""
    return digest(cookies["sid"].value) if "sid" in cookies else ""


def current(con, sid):
    return con.execute(
        "SELECT u.id,u.phone,u.display_name,u.role FROM sessions s JOIN users u ON u.id=s.user_id "
        "WHERE s.token_hash=? AND s.expires_at>?", (sid, config.timestamp())
    ).fetchone()


def start_session(con, uid, old_sid):
    token = secrets.token_urlsafe(32)
    con.execute("DELETE FROM sessions WHERE token_hash=? OR expires_at<=?", (old_sid, config.timestamp()))
    con.execute("INSERT INTO sessions VALUES(?,?,?)",
                (digest(token), uid, (config.now() + config.SESSION_TTL).isoformat()))
    return token


def cookie(token):
    age = int(config.SESSION_TTL.total_seconds()) if token else 0
    suffix = "; Secure" if config.SECURE else ""
    return f"sid={token}; Path={config.COOKIE_PATH}; Max-Age={age}; HttpOnly; SameSite=Lax{suffix}"
