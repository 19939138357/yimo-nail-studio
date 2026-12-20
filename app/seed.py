"""本地提供可复现的示例订单。线上只提供服务目录和可选的独立店主。"""
from datetime import timedelta

from . import config, db, security, services


def catalog(con):
    con.executemany("INSERT INTO stylists(name,title,intro) VALUES(?,?,?)", [
        ("阿枝", "首席美甲师", "12 年美甲经验，擅长手绘、晕染与立体构造"),
        ("林果", "资深美甲师", "法式与猫眼拿手，细节控"),
        ("小满", "美甲师", "日常护理、延长甲，新手友好"),
    ])
    con.executemany("INSERT INTO services(name,category,duration_minutes,price_cents) VALUES(?,?,?,?)", [
        ("单色纯色甲", "基础美甲", 60, 12800),
        ("猫眼渐变", "进阶美甲", 90, 19800),
        ("法式微笑线", "进阶美甲", 60, 16800),
        ("手绘定制", "艺术美甲", 120, 32800),
        ("延长甲（全）", "艺术美甲", 150, 58800),
        ("卸甲 + 手部护理", "护理", 30, 3800),
    ])
    con.executemany("INSERT INTO vip_tiers(tier,name,threshold_cents,discount_bps,sort_order) "
                    "VALUES(?,?,?,?,?)", [
        (0, "普通会员", 0, 10000, 0),
        (1, "银卡会员", 100000, 9500, 1),
        (2, "金卡会员", 300000, 9000, 2),
        (3, "黑卡会员", 1000000, 8500, 3),
    ])
    con.executemany("INSERT INTO recharge_plans(name,recharge_cents,bonus_cents) VALUES(?,?,?)", [
        ("充 500 送 50", 50000, 5000),
        ("充 1000 送 150", 100000, 15000),
        ("充 2000 送 400", 200000, 40000),
        ("充 5000 送 1200", 500000, 120000),
    ])


def configure_owner(con):
    password = config.OWNER_PASSWORD
    if password and not 12 <= len(password) <= 72:
        raise RuntimeError("NAIL_OWNER_PASSWORD 需为 12 至 72 位的独立密码")
    owner = con.execute("SELECT * FROM users WHERE role='owner'").fetchone()
    if not owner:
        if password:
            security.create_user(con, "owner", "店主", "13900000001", password)
    elif not password or not security.verify_password(password, owner["password_hash"]):
        con.execute("DELETE FROM sessions WHERE user_id=?", (owner["id"],))
        value = security.hash_password(password) if password else None
        con.execute("UPDATE users SET password_hash=? WHERE id=?", (value, owner["id"]))


def ensure_demo(include_bookings=True):
    with db.transaction(write=True) as con:
        if not con.execute("SELECT 1 FROM services LIMIT 1").fetchone():
            catalog(con)
        if config.DEMO:
            configure_owner(con)
            return False
        if con.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return False
        password = config.demo_password()
        if not 8 <= len(password) <= 72:
            raise RuntimeError("NAIL_DEMO_PASSWORD 需为 8 至 72 位")
        owner = security.create_user(con, "owner", "店主 · 沈姐", "13900000001", password)
        security.create_user(con, "staff", "美甲师 · 阿枝", "13900000002", password)
        security.create_user(con, "customer", "顾客 · 小林", "13800000001", password)
        customer = security.create_user(con, "customer", "顾客 · 小周", "13800000002", password)
        services.recharge(con, owner, customer["id"], 3, "seed:recharge:13800000002")
        if include_bookings:
            day = config.now().date() + timedelta(days=2)
            services.book(con, customer, dict(stylist_id=1, service_id=1,
                          start_at=f"{day}T14:00:00", note="想要奶茶色系"),
                          "seed:booking:13800000002", status="confirmed")
        return True
