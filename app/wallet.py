"""All amounts are integer cents. Transactions and balances share a DB transaction."""
from . import config
from .errors import ApiError, integer, invalid, missing, string

KINDS = {"recharge": "充值", "consume": "消费", "refund": "退回", "adjust": "调整"}


def get(con, uid):
    row = con.execute("SELECT * FROM wallets WHERE user_id=?", (uid,)).fetchone()
    if not row:
        raise ApiError(409, "WALLET_MISSING", "未找到储值钱包")
    return row


def tiers(con):
    return [dict(r) for r in con.execute("SELECT * FROM vip_tiers ORDER BY threshold_cents")]


def vip_info(catalog, total):
    current = max((t for t in catalog if t["threshold_cents"] <= total), key=lambda t: t["tier"])
    nxt = next((t for t in catalog if t["threshold_cents"] > total), None)
    bps = current["discount_bps"]
    label = "无折扣" if bps == 10000 else str(bps).rstrip("0") + " 折"
    return dict(tier=current["tier"], name=current["name"], discount_bps=bps,
                discount_text=label, next_tier=nxt["tier"] if nxt else None,
                next_name=nxt["name"] if nxt else None,
                next_threshold_cents=nxt["threshold_cents"] if nxt else None,
                next_gap_cents=nxt["threshold_cents"] - total if nxt else 0)


def describe(con, uid):
    data = dict(get(con, uid))
    data.pop("id")
    data["balance_cents"] = data["cash_cents"] + data["bonus_cents"]
    data["vip"] = vip_info(tiers(con), data["total_recharged_cents"])
    return data


def membership(con, user):
    total = get(con, user["id"])["total_recharged_cents"] if user else 0
    catalog = tiers(con)
    vip = vip_info(catalog, total)
    nxt = None
    if vip["next_tier"] is not None:
        nxt = dict(tier=vip["next_tier"], name=vip["next_name"],
                   threshold_cents=vip["next_threshold_cents"], gap_cents=vip["next_gap_cents"])
    return dict(tiers=catalog, current=vip, next=nxt, total_recharged_cents=total)


def transactions(con, uid, limit=50, offset=0):
    rows = con.execute(
        "SELECT id,kind,cash_delta_cents,bonus_delta_cents,cash_after_cents,bonus_after_cents,"
        "ref_type,ref_id,note,created_at FROM wallet_transactions WHERE wallet_id=? "
        "ORDER BY id DESC LIMIT ? OFFSET ?", (get(con, uid)["id"], limit, offset)
    )
    return [dict(r, kind_text=KINDS[r["kind"]],
                 balance_after_cents=r["cash_after_cents"] + r["bonus_after_cents"]) for r in rows]


def post(con, uid, kind, cash, bonus, note, ref_type=None, ref_id=None, key=None):
    row = get(con, uid)
    new_cash, new_bonus = row["cash_cents"] + cash, row["bonus_cents"] + bonus
    if min(new_cash, new_bonus) < 0:
        raise ApiError(422, "NEGATIVE_BALANCE", "调整后余额不能为负数")
    total = row["total_recharged_cents"] + (cash if kind == "recharge" else 0)
    if max(new_cash, new_bonus, total) > 10**12:
        invalid("amount", "金额超过钱包上限")
    con.execute("UPDATE wallets SET cash_cents=?,bonus_cents=?,total_recharged_cents=? WHERE id=?",
                (new_cash, new_bonus, total, row["id"]))
    con.execute(
        "INSERT INTO wallet_transactions(wallet_id,kind,cash_delta_cents,bonus_delta_cents,"
        "cash_after_cents,bonus_after_cents,ref_type,ref_id,note,created_at,idempotency_key)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (row["id"], kind, cash, bonus, new_cash, new_bonus, ref_type, ref_id, note, config.timestamp(), key)
    )


def adjust(con, uid, body):
    cash = integer(body, "cash_cents", -1_000_000_000)
    bonus = integer(body, "bonus_cents", -1_000_000_000)
    if cash == bonus == 0:
        invalid("cash_cents", "请至少调整一项金额")
    reason = string(body, "reason", 300)
    post(con, uid, "adjust", cash, bonus, reason)
    return dict(cash_cents=cash, bonus_cents=bonus, reason=reason)


def recharge(con, uid, plan_id, key):
    previous = con.execute(
        "SELECT ref_id FROM wallet_transactions WHERE wallet_id=? AND kind='recharge' "
        "AND idempotency_key=?", (get(con, uid)["id"], key)
    ).fetchone()
    plan = con.execute("SELECT * FROM recharge_plans WHERE id=?",
                       (previous["ref_id"] if previous else plan_id,)).fetchone()
    if not plan:
        missing()
    if not previous:
        post(con, uid, "recharge", plan["recharge_cents"], plan["bonus_cents"], plan["name"],
             "recharge_plan", plan_id, key)
    return dict(replay=bool(previous), wallet=describe(con, uid), plan=dict(plan))


def quote(con, user, price):
    vip = membership(con, user)["current"]
    bps = vip["discount_bps"]
    payable = (price * bps + 5000) // 10000
    return dict(list_price_cents=price, discount_bps=bps, discount_cents=price - payable,
                payable_cents=payable, vip_tier_at_booking=vip["tier"])


def payment_split(con, uid, price):
    row = get(con, uid)
    cash, bonus = row["cash_cents"], row["bonus_cents"]
    if cash + bonus < price:
        raise ApiError(409, "INSUFFICIENT_BALANCE", "储值余额不足", [
            dict(required_cents=price, cash_cents=cash, bonus_cents=bonus, short_cents=price-cash-bonus)
        ])
    spent_bonus = min(bonus, price)
    return dict(paid_cash_cents=price - spent_bonus, paid_bonus_cents=spent_bonus)


def consume(con, uid, booking_id, name, paid):
    post(con, uid, "consume", -paid["paid_cash_cents"], -paid["paid_bonus_cents"],
         f"预约 #{booking_id} {name}", "booking", booking_id, f"consume:booking:{booking_id}")


def refund(con, booking):
    bid = booking["id"]
    post(con, booking["user_id"], "refund", booking["paid_cash_cents"], booking["paid_bonus_cents"],
         f"取消预约 #{bid}", "booking", bid, f"refund:booking:{bid}")
