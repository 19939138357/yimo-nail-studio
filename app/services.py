"""预约与门店服务。调用方为每个写操作持有 BEGIN IMMEDIATE 事务。"""
import json
import re
from datetime import date, datetime, time, timedelta

from . import config, security, wallet
from .errors import ApiError, forbidden, integer, invalid, missing, string


def audit(con, user, action, target, tid, details):
    con.execute("INSERT INTO audit_logs(actor_id,action,target_type,target_id,details,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (user["id"], action, target, tid, json.dumps(details, ensure_ascii=False), config.timestamp()))


def experience(con, current):
    if not config.DEMO:
        missing()
    if current:
        if current["role"] != "customer":
            forbidden()
        return current
    # Temporary guest accounts never receive a phone or password. Delete abandoned
    # data with its ledger and reservations before allocating a new workspace.
    con.execute("DELETE FROM sessions WHERE expires_at<=?", (config.timestamp(),))
    con.execute("DELETE FROM users WHERE role='customer' AND phone IS NULL AND NOT EXISTS "
                "(SELECT 1 FROM sessions s WHERE s.user_id=users.id)")
    if con.execute("SELECT count(*) FROM users").fetchone()[0] >= 5000:
        raise ApiError(429, "RATE_LIMITED", "体验人数较多，请稍后再试")
    user = security.create_user(con, "customer", "体验会员")
    wallet.post(con, user["id"], "adjust", 0, 100000, "体验赠金，仅供模拟预约")
    return user


def parse_date(value):
    try:
        day = date.fromisoformat(value)
        if day.isoformat() == value and day.year < 9999:
            return day
    except (TypeError, ValueError):
        pass
    invalid("date", "日期格式应为 YYYY-MM-DD")


def parse_start(body):
    value = string(body, "start_at", 19)
    try:
        start = datetime.fromisoformat(value)
    except ValueError:
        invalid("start_at", "请选择正确的开始时间")
    if (value != start.isoformat() or start.tzinfo or start.second or start.minute not in (0, 30)
            or start.year >= 9999):
        invalid("start_at", "请选择整点或半点")
    return start


def schedule(user):
    if config.DEMO and user and user["role"] == "customer":
        return user["id"]
    return 0


def resource(con, table, ident, active=True):
    sql = f"SELECT * FROM {table} WHERE id=?" + (" AND active=1" if active else "")
    row = con.execute(sql, (ident,)).fetchone()
    if not row:
        missing()
    return dict(row)


def occupied(con, user, stylist_id, day):
    rows = con.execute(
        "SELECT slot_start FROM booking_slots WHERE schedule=? AND stylist_id=? "
        "AND slot_start>=? AND slot_start<?",
        (schedule(user), stylist_id, day.isoformat(), (day + timedelta(days=1)).isoformat())
    )
    return {r["slot_start"] for r in rows}


def starts(start, duration):
    return [(start + timedelta(minutes=n)).isoformat() for n in range(0, duration, 30)]


def unavailable(start, duration, taken, now):
    if start <= now:
        return "past"
    end = start + timedelta(minutes=duration)
    if start.hour < 10 or end > datetime.combine(start.date(), time(22)):
        return "outside_hours"
    if taken.intersection(starts(start, duration)):
        return "booked"
    return None


def availability(con, user, stylist_id, service_id, day):
    stylist = resource(con, "stylists", stylist_id)
    service = resource(con, "services", service_id)
    duration = service["duration_minutes"]
    taken = occupied(con, user, stylist_id, day)
    now = config.now()
    slots = []
    for n in range(24):
        start = datetime.combine(day, time(10)) + timedelta(minutes=30 * n)
        reason = unavailable(start, duration, taken, now)
        item = dict(start_at=start.isoformat(), label=start.strftime("%H:%M"), status="available")
        if reason:
            item.update(reason=reason, status="unavailable")
        slots.append(item)
    return dict(stylist_id=stylist_id, stylist_name=stylist["name"], service_id=service_id,
                service_name=service["name"], duration_minutes=duration, date=day.isoformat(),
                slots=slots, **wallet.quote(con, user, service["price_cents"]))


BOOKING_SQL = (
    "SELECT b.*,u.display_name,u.phone,s.name AS stylist_name FROM bookings b "
    "JOIN users u ON u.id=b.user_id JOIN stylists s ON s.id=b.stylist_id "
)


def render_booking(row, replay=False):
    item = dict(row)
    item.pop("idempotency_key")
    item["customer"] = dict(id=item["user_id"], display_name=item.pop("display_name"),
                            phone=security.mask(item.pop("phone")))
    item["stylist"] = dict(id=item.pop("stylist_id"), name=item.pop("stylist_name"))
    item["service"] = dict(id=item.pop("service_id"), name=item.pop("service_name"),
                           duration_minutes=item.pop("duration_minutes"))
    remaining = datetime.fromisoformat(item["start_at"]) - config.now()
    item.update(hours_left=remaining.total_seconds() / 3600,
                can_cancel=item["status"] in ("pending", "confirmed") and remaining >= timedelta(days=1),
                refunded=item["status"] == "cancelled", idempotent_replay=replay)
    return item


def get_booking(con, user, bid, replay=False):
    row = con.execute(BOOKING_SQL + "WHERE b.id=?", (bid,)).fetchone()
    if not row:
        missing()
    if user["role"] == "customer" and user["id"] != row["user_id"]:
        raise ApiError(403, "NOT_OWNER", "只能查看或操作自己的预约")
    return render_booking(row, replay)


def book(con, user, body, key, *, status="pending"):
    if user["role"] != "customer":
        raise ApiError(403, "CUSTOMER_ONLY", "请使用顾客账号预约")
    uid = user["id"]
    previous = con.execute("SELECT id FROM bookings WHERE user_id=? AND idempotency_key=?",
                           (uid, key)).fetchone()
    if previous:
        return get_booking(con, user, previous["id"], True)
    if config.DEMO and con.execute("SELECT count(*) FROM bookings WHERE user_id=?", (uid,)).fetchone()[0] >= 50:
        raise ApiError(429, "RATE_LIMITED", "本次体验已达预约次数上限，请退出后重新体验")
    stylist_id = integer(body, "stylist_id")
    service_id = integer(body, "service_id")
    resource(con, "stylists", stylist_id)
    service = resource(con, "services", service_id)
    duration = service["duration_minutes"]
    start = parse_start(body)
    note = string(body, "note", 300, optional=True)
    taken = occupied(con, user, stylist_id, start.date())
    reason = unavailable(start, duration, taken, config.now())
    if reason == "booked":
        raise ApiError(409, "SLOT_TAKEN", "该时段已被预约，请另选时间")
    if reason:
        invalid("start_at", "请选择营业时间内的未来时段")
    quote = wallet.quote(con, user, service["price_cents"])
    paid = wallet.payment_split(con, uid, quote["payable_cents"])
    stamp = config.timestamp()
    booking = dict(user_id=uid, stylist_id=stylist_id, service_id=service_id, service_name=service["name"],
                   duration_minutes=duration, start_at=start.isoformat(), status=status,
                   end_at=(start + timedelta(minutes=duration)).isoformat(), note=note, idempotency_key=key,
                   created_at=stamp, updated_at=stamp, **quote, **paid)
    columns = ",".join(booking)
    placeholders = ",".join("?" for _ in booking)
    bid = con.execute(f"INSERT INTO bookings({columns}) VALUES({placeholders})",
                      tuple(booking.values())).lastrowid
    wallet.consume(con, uid, bid, service["name"], paid)
    con.executemany(
        "INSERT INTO booking_slots(schedule,stylist_id,slot_start,booking_id) VALUES(?,?,?,?)",
        ((schedule(user), stylist_id, slot, bid) for slot in starts(start, duration))
    )
    audit(con, user, "booking.created", "booking", bid, dict(service_id=service_id, **quote, **paid))
    return get_booking(con, user, bid)


def change_status(con, user, bid, status):
    item = get_booking(con, user, bid)
    if (item["status"], status) not in (("pending", "confirmed"), ("confirmed", "completed")):
        raise ApiError(409, "INVALID_STATE", "当前状态下无法执行此操作")
    con.execute("UPDATE bookings SET status=?,updated_at=? WHERE id=?", (status, config.timestamp(), bid))
    audit(con, user, "booking." + status, "booking", bid, dict(before=item["status"], after=status))
    return get_booking(con, user, bid)


def cancel(con, user, bid, body):
    item = get_booking(con, user, bid)
    if item["status"] not in ("pending", "confirmed"):
        raise ApiError(409, "INVALID_STATE", "已完成或已取消的预约无法再次取消")
    if user["role"] == "customer" and not item["can_cancel"]:
        raise ApiError(409, "CANCELLATION_WINDOW_CLOSED", "距开始不足 24 小时，请联系门店")
    reason = string(body, "reason", 300, optional=True)
    stamp = config.timestamp()
    wallet.refund(con, item)
    con.execute("UPDATE bookings SET status='cancelled',updated_at=?,cancelled_at=?,"
                "refunded_cash_cents=paid_cash_cents,refunded_bonus_cents=paid_bonus_cents WHERE id=?",
                (stamp, stamp, bid))
    con.execute("DELETE FROM booking_slots WHERE booking_id=?", (bid,))
    audit(con, user, "booking.cancelled", "booking", bid, dict(
        reason=reason, role=user["role"], refunded_cash_cents=item["paid_cash_cents"],
        refunded_bonus_cents=item["paid_bonus_cents"]))
    return get_booking(con, user, bid)


def number(query, key, default=None, floor=1, ceiling=1_000_000_000):
    value = query.get(key, "")
    if not value and default is not None:
        return default
    if not re.fullmatch(r"[0-9]{1,10}", value):
        invalid(key)
    return integer({key: int(value)}, key, floor, ceiling)


def pagination(query):
    return number(query, "limit", 50, ceiling=200), number(query, "offset", 0, floor=0)


def booking_list(con, query, customer_id=None):
    params, filters = [], []
    status = query.get("status", "all") or "all"
    if status not in ("pending", "confirmed", "completed", "cancelled", "all"):
        invalid("status")
    if status != "all":
        filters.append("b.status=?")
        params.append(status)
    if query.get("date"):
        day = parse_date(query["date"])
        filters.append("b.start_at>=? AND b.start_at<?")
        params.extend([day.isoformat(), (day + timedelta(days=1)).isoformat()])
    if customer_id:
        filters.append("b.user_id=?")
        params.append(customer_id)
    condition = " WHERE " + " AND ".join(filters) if filters else ""
    if customer_id:
        rows = con.execute(BOOKING_SQL + condition + " ORDER BY b.id DESC", params)
        return [render_booking(r) for r in rows]
    limit, offset = pagination(query)
    total = con.execute("SELECT count(*) FROM bookings b" + condition, params).fetchone()[0]
    rows = con.execute(BOOKING_SQL + condition + " ORDER BY b.id DESC LIMIT ? OFFSET ?",
                       (*params, limit, offset))
    return dict(items=[render_booking(r) for r in rows], total=total, limit=limit, offset=offset)


def customers(con, query):
    limit, offset = pagination(query)
    search = string(query, "search", 80, optional=True)
    where = "WHERE u.role='customer' AND (instr(u.display_name,?) OR instr(u.phone,?))"
    total = con.execute("SELECT count(*) FROM users u " + where, (search, search)).fetchone()[0]
    rows = con.execute(
        "SELECT u.id,u.display_name,u.phone,u.created_at,w.cash_cents,w.bonus_cents,w.total_recharged_cents,"
        "w.cash_cents+w.bonus_cents AS balance_cents,"
        "(SELECT count(*) FROM bookings b WHERE b.user_id=u.id) AS booking_count "
        "FROM users u JOIN wallets w ON u.id=w.user_id " + where + " ORDER BY u.id DESC LIMIT ? OFFSET ?",
        (search, search, limit, offset)
    )
    catalog = wallet.tiers(con)
    items = []
    for row in rows:
        vip = wallet.vip_info(catalog, row["total_recharged_cents"])
        items.append(dict(row, phone=security.mask(row["phone"]), vip_name=vip["name"], vip_tier=vip["tier"]))
    return dict(items=items, total=total, limit=limit, offset=offset)


def customer(con, uid):
    row = con.execute("SELECT * FROM users WHERE id=? AND role='customer'", (uid,)).fetchone()
    if not row:
        missing()
    return security.profile(row)


def recharge(con, actor, uid, plan_id, key):
    customer(con, uid)
    result = wallet.recharge(con, uid, plan_id, key)
    if not result["replay"]:
        plan = result["plan"]
        audit(con, actor, "wallet.recharged", "wallet", uid, dict(
            plan_id=plan_id, recharge_cents=plan["recharge_cents"], bonus_cents=plan["bonus_cents"]))
    return result


def update_item(con, actor, table, ident, body):
    before = resource(con, table, ident, False)
    kind = "service" if table == "services" else "stylist"
    text_fields = {"name": 60, "category": 30} if table == "services" else {"title": 60, "intro": 300}
    changes = {}
    for k in body:
        if k in text_fields:
            changes[k] = string(body, k, text_fields[k], optional=k == "intro")
        elif k == "active":
            changes[k] = integer(body, k, 0, 1)
        elif k == "price_cents" and table == "services":
            changes[k] = integer(body, k)
        else:
            invalid(k)
    if not changes:
        invalid("body")
    fields = ",".join(f"{k}=?" for k in changes)
    con.execute(f"UPDATE {table} SET {fields} WHERE id=?", (*changes.values(), ident))
    result = resource(con, table, ident, False)
    audit(con, actor, kind + ".updated", kind, ident, dict(before=before, after=result))
    return result


def add_plan(con, actor, body):
    tid = con.execute("INSERT INTO recharge_plans(name,recharge_cents,bonus_cents) VALUES(?,?,?)",
                      (string(body, "name", 60), integer(body, "recharge_cents"),
                       integer(body, "bonus_cents", 0))).lastrowid
    plan = resource(con, "recharge_plans", tid, False)
    audit(con, actor, "recharge_plan.created", "recharge_plan", tid, plan)
    return plan


def stats(con):
    today = config.now().date().isoformat()
    booking_stats = con.execute("""
        SELECT count(*) FILTER (WHERE date(start_at)=:day) AS today_total,
        count(*) FILTER (WHERE date(start_at)=:day AND status='pending') AS today_pending,
        count(*) FILTER (WHERE status='pending') AS pending_total,
        count(*) FILTER (WHERE status='completed') AS completed_total,
        coalesce(sum(payable_cents) FILTER (WHERE date(start_at)=:day AND status='completed'),0)
            AS today_revenue_cents,
        count(*) FILTER (WHERE substr(start_at,1,7)=substr(:day,1,7) AND status='completed')
            AS month_completed_total
        FROM bookings
    """, {"day": today}).fetchone()
    users = con.execute("""
        SELECT count(*) AS customer_count,
        count(*) FILTER (WHERE total_recharged_cents >=
            (SELECT min(threshold_cents) FROM vip_tiers WHERE tier>0)) AS vip_count,
        coalesce(sum(cash_cents),0) AS cash_total, coalesce(sum(bonus_cents),0) AS bonus_total,
        coalesce(sum(total_recharged_cents),0) AS recharged_total,
        coalesce(sum(cash_cents+bonus_cents),0) AS balance_total_cents
        FROM users u JOIN wallets w ON w.user_id=u.id WHERE u.role='customer'
    """).fetchone()
    return dict(today=today, **booking_stats, **users)


def audit_log(con, query):
    rows = con.execute(
        "SELECT a.*,u.display_name,u.role FROM audit_logs a JOIN users u ON u.id=a.actor_id "
        "ORDER BY a.id DESC LIMIT ? OFFSET ?", (number(query, "limit", 100, ceiling=200),
                                                 number(query, "offset", 0, floor=0))
    )
    return [dict(id=r["id"], actor=dict(id=r["actor_id"], display_name=r["display_name"], role=r["role"]),
                 action=r["action"], target_type=r["target_type"], target_id=r["target_id"],
                 details=json.loads(r["details"]), created_at=r["created_at"]) for r in rows]
