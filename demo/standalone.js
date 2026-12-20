/* Static portfolio adapter. One browser owns its simulated appointments and ledger. */
(() => {
  "use strict";

  const STORE = "yimo.nail.experience.v1";
  const MINUTE = 60000, DAY = 1440 * MINUTE, UTC8 = 480 * MINUTE;
  const STARTING_BONUS = 100000;

  const services = [
    ["单色纯色甲", "基础美甲", 60, 12800],
    ["猫眼渐变", "进阶美甲", 90, 19800],
    ["法式微笑线", "进阶美甲", 60, 16800],
    ["手绘定制", "艺术美甲", 120, 32800],
    ["延长甲（全）", "艺术美甲", 150, 58800],
    ["卸甲 + 手部护理", "护理", 30, 3800]
  ].map(([name, category, duration_minutes, price_cents], index) =>
    ({id: index + 1, name, category, duration_minutes, price_cents, active: 1}));

  const stylists = [
    ["阿枝", "首席美甲师", "12 年美甲经验，擅长手绘、晕染与立体构造"],
    ["林果", "资深美甲师", "法式与猫眼拿手，细节控"],
    ["小满", "美甲师", "日常护理、延长甲，新手友好"]
  ].map(([name, title, intro], index) => ({id: index + 1, name, title, intro, active: 1}));

  const plans = [[500, 50], [1000, 150], [2000, 400], [5000, 1200]].map(([cash, bonus], index) => ({
    id: index + 1, name: "充 " + cash + " 送 " + bonus, recharge_cents: cash * 100, bonus_cents: bonus * 100
  }));
  const tiers = [
    ["普通会员", 0, 10000], ["银卡会员", 100000, 9500], ["金卡会员", 300000, 9000], ["黑卡会员", 1000000, 8500]
  ].map(([name, threshold_cents, discount_bps], tier) =>
    ({id: tier + 1, tier, name, threshold_cents, discount_bps, sort_order: tier}));
  // All funds in this standalone experience are gifts and do not count as paid recharges.
  const vip = {
    tier: 0, name: tiers[0].name, discount_bps: 10000, discount_text: "无折扣",
    next_tier: 1, next_name: tiers[1].name, next_threshold_cents: 100000, next_gap_cents: 100000
  };

  function fail(code, message, details = []) {
    throw Object.assign(new Error(message), {code, details});
  }
  function invalid(field, message = "请检查输入内容") {
    fail("VALIDATION_ERROR", message, [{field, message}]);
  }
  function missing() {
    fail("NOT_FOUND", "未找到记录或项目已下架");
  }
  function lookup(items, id, field) {
    if (!Number.isSafeInteger(id) || id < 1) invalid(field);
    return items.find(item => item.id === id) || missing();
  }
  function text(value, field) {
    if (value === undefined) return "";
    if (typeof value !== "string" || Array.from(value.trim()).length > 300 || value.includes("\0")) {
      invalid(field, "请填写不超过 300 字的内容");
    }
    return value.trim();
  }

  // Store epoch milliseconds. Format and parse offset-free API dates in the shop's timezone only.
  const stamp = ms => new Date(ms + UTC8).toISOString().slice(0, 19);
  function startOfDay(day) {
    if (typeof day !== "string" || !/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(day)) invalid("date");
    const ms = Date.parse(day + "T00:00:00+08:00");
    if (!Number.isFinite(ms) || stamp(ms).slice(0, 10) !== day) invalid("date", "请填写有效日期");
    return ms;
  }
  function parseStart(value) {
    if (typeof value !== "string" || !/^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-2][0-9]:(00|30):00$/.test(value)) {
      invalid("start_at", "请选择整点或半点");
    }
    const start = Date.parse(value + "+08:00");
    if (!Number.isFinite(start) || stamp(start) !== value) invalid("start_at", "请选择正确的开始时间");
    return start;
  }

  // A single replace of the serialized record commits the booking and its matching transaction.
  // If storage is blocked entirely (e.g. a restricted file viewer), keep this tab usable in memory.
  let memory = null;
  const storage = (() => {
    try {
      window.localStorage.getItem(STORE);
      return window.localStorage;
    } catch {
      return {getItem: () => memory, setItem: (_, s) => {memory = s;}, removeItem: () => {memory = null;}};
    }
  })();

  function save(state) {
    try {
      if (state) storage.setItem(STORE, JSON.stringify(state));
      else storage.removeItem(STORE);
    } catch {
      fail("STORAGE_UNAVAILABLE", "浏览器无法保存体验记录，请检查本地存储权限和剩余空间");
    }
  }
  function load(now) {
    let raw;
    try {
      raw = storage.getItem(STORE);
    } catch {
      fail("STORAGE_UNAVAILABLE", "浏览器无法读取体验记录，请检查本地存储权限");
    }
    if (!raw) return null;
    let state;
    try { state = JSON.parse(raw); } catch { state = null; }
    if (!state || !Number.isSafeInteger(state.expires) || state.expires <= now ||
        !Number.isSafeInteger(state.uid) || !Array.isArray(state.bookings) ||
        !Array.isArray(state.ledger) || !state.ledger.length) {
      save(null);
      return null;
    }
    return state;
  }

  const profile = state => ({id: state.uid, role: "customer", display_name: "体验会员", phone: ""});
  const balance = state => state.ledger.length ? state.ledger[0].balance_after_cents : 0;
  function post(state, kind, delta, note, now, bookingId = null) {
    const after = balance(state) + delta;
    state.ledger.unshift({
      id: state.ledger.length + 1, kind, kind_text: {adjust: "调整", consume: "消费", refund: "退回"}[kind],
      cash_delta_cents: 0, bonus_delta_cents: delta, cash_after_cents: 0, bonus_after_cents: after,
      balance_after_cents: after, ref_type: bookingId ? "booking" : null, ref_id: bookingId,
      note, created_at: stamp(now)
    });
  }
  function begin(now) {
    const state = {uid: now, expires: now + DAY, bookings: [], ledger: []};
    post(state, "adjust", STARTING_BONUS, "体验赠金，仅供模拟预约", now);
    save(state);
    return state;
  }
  function quote(price) {
    return {list_price_cents: price, discount_bps: 10000, discount_cents: 0,
      payable_cents: price, vip_tier_at_booking: 0};
  }
  function reason(state, stylistId, start, end, midnight, now) {
    if (start <= now) return "past";
    if (start < midnight + 600 * MINUTE || end > midnight + 1320 * MINUTE) return "outside_hours";
    if (state && state.bookings.some(b => b.stylistId === stylistId && !b.cancelled &&
        b.start < end && b.end > start)) return "booked";
    return null;
  }
  function availability(state, q, now) {
    const stylist = lookup(stylists, Number(q.get("stylist_id")), "stylist_id");
    const service = lookup(services, Number(q.get("service_id")), "service_id");
    const date = q.get("date");
    const midnight = startOfDay(date);
    const slots = Array.from({length: 24}, (_, i) => {
      const start = midnight + (600 + i * 30) * MINUTE;
      const end = start + service.duration_minutes * MINUTE;
      const why = reason(state, stylist.id, start, end, midnight, now);
      const start_at = stamp(start);
      const slot = {start_at, label: start_at.slice(11, 16), status: why ? "unavailable" : "available"};
      if (why) slot.reason = why;
      return slot;
    });
    return {stylist_id: stylist.id, stylist_name: stylist.name, service_id: service.id,
      service_name: service.name, duration_minutes: service.duration_minutes, date, slots, ...quote(service.price_cents)};
  }
  function describe(state, row, now, replay = false) {
    const stylist = lookup(stylists, row.stylistId, "stylist_id");
    const service = lookup(services, row.serviceId, "service_id");
    const {id, display_name, phone} = profile(state);
    return {
      id: row.id, user_id: id, customer: {id, display_name, phone},
      stylist: {id: stylist.id, name: stylist.name},
      service: {id: service.id, name: row.name, duration_minutes: (row.end - row.start) / MINUTE},
      start_at: stamp(row.start), end_at: stamp(row.end), status: row.cancelled ? "cancelled" : "pending",
      ...quote(row.price), paid_cash_cents: 0, paid_bonus_cents: row.price,
      refunded_cash_cents: 0, refunded_bonus_cents: row.cancelled ? row.price : 0,
      refunded: Boolean(row.cancelled), note: row.note, created_at: stamp(row.created),
      updated_at: stamp(row.cancelled || row.created), cancelled_at: row.cancelled ? stamp(row.cancelled) : null,
      hours_left: (row.start - now) / 3600000, can_cancel: !row.cancelled && row.start - now >= DAY,
      idempotent_replay: replay
    };
  }
  function book(state, body, key, now) {
    if (typeof key !== "string" || key.length < 8 || key.length > 80 || /[\x00-\x1f\x7f]/.test(key)) {
      invalid("Idempotency-Key", "提交标识无效，请重新提交");
    }
    const previous = state.bookings.find(row => row.key === key);
    if (previous) return describe(state, previous, now, true);
    if (state.bookings.length >= 50) fail("RATE_LIMITED", "本次体验已达预约次数上限，请退出后重新体验");
    const stylist = lookup(stylists, body.stylist_id, "stylist_id");
    const service = lookup(services, body.service_id, "service_id");
    const start = parseStart(body.start_at);
    const end = start + service.duration_minutes * MINUTE;
    const why = reason(state, stylist.id, start, end, startOfDay(body.start_at.slice(0, 10)), now);
    if (why === "booked") fail("SLOT_TAKEN", "该时段已被预约，请另选时间");
    if (why) invalid("start_at", "请选择营业时间内的未来时段");
    const price = service.price_cents;
    const funds = balance(state);
    if (funds < price) {
      fail("INSUFFICIENT_BALANCE", "体验余额不足", [
        {required_cents: price, cash_cents: 0, bonus_cents: funds, short_cents: price - funds}
      ]);
    }
    const row = {id: state.bookings.length + 1, key, start, end, created: now, cancelled: null,
      stylistId: stylist.id, serviceId: service.id, name: service.name, price, note: text(body.note, "note")};
    state.bookings.unshift(row);
    post(state, "consume", -price, "预约 #" + row.id + " " + row.name, now, row.id);
    save(state);
    return describe(state, row, now);
  }
  function cancel(state, row, body, now) {
    if (row.cancelled) fail("INVALID_STATE", "预约已取消，无法重复操作");
    if (row.start - now < DAY) fail("CANCELLATION_WINDOW_CLOSED", "距开始不足 24 小时，无法自助取消");
    text(body.reason, "reason");
    row.cancelled = now;
    post(state, "refund", row.price, "取消预约 #" + row.id, now, row.id);
    save(state);
    return describe(state, row, now);
  }

  function request(url, body, key) {
    const path = url.pathname;
    const q = url.searchParams;
    const get = body === undefined;
    if (!get && (!body || typeof body !== "object" || Array.isArray(body))) {
      fail("BAD_JSON", "请提交有效的 JSON 对象");
    }
    const now = Math.floor(Date.now() / 1000) * 1000;
    const state = load(now);
    if (get) {
      if (path === "/api/session") return {user: state ? profile(state) : null, demo: true, time: stamp(now)};
      if (path === "/api/health") return {ok: true, service: "nail-atelier", demo: true, time: stamp(now)};
      if (path === "/api/stylists") return stylists;
      if (path === "/api/services") return services;
      if (path === "/api/recharge-plans") return plans;
      if (path === "/api/availability") return availability(state, q, now);
      if (path === "/api/vip") return {tiers, current: vip, total_recharged_cents: 0, next: {
        tier: 1, name: tiers[1].name, threshold_cents: 100000, gap_cents: 100000
      }};
    } else {
      if (path === "/api/experience") return profile(state || begin(now));
      if (path === "/api/auth/logout") { save(null); return null; }
      if (path === "/api/auth/register" || path === "/api/auth/login") {
        fail("FORBIDDEN", "此体验仅支持访客登录");
      }
    }
    if (!state) fail("NOT_LOGGED_IN", "请先开启体验");
    if (path.startsWith("/api/admin/")) fail("FORBIDDEN", "当前账号无权执行此操作");
    if (get && path === "/api/auth/me") return profile(state);
    if (get && path === "/api/wallet") return {user_id: state.uid, cash_cents: 0, bonus_cents: balance(state),
      balance_cents: balance(state), total_recharged_cents: 0, vip};
    if (get && path === "/api/wallet/transactions") {
      const offset = Number(q.get("offset") || 0);
      const limit = Number(q.get("limit") || 50);
      if (!Number.isSafeInteger(offset) || offset < 0) invalid("offset");
      if (!Number.isInteger(limit) || limit < 1 || limit > 200) invalid("limit");
      return state.ledger.slice(offset, offset + limit);
    }
    if (!get && path === "/api/bookings") return book(state, body, key, now);
    if (get && path === "/api/bookings/mine") {
      const status = q.get("status") || "all";
      if (!["all", "pending", "confirmed", "completed", "cancelled"].includes(status)) invalid("status");
      return state.bookings.map(row => describe(state, row, now)).filter(item =>
        (status === "all" || status === item.status) && (!q.get("date") || item.start_at.startsWith(q.get("date"))));
    }
    const match = /^\/api\/bookings\/(\d+)(\/cancel)?$/.exec(path);
    if (match && get !== Boolean(match[2])) {
      const row = lookup(state.bookings, Number(match[1]), "booking_id");
      return get ? describe(state, row, now) : cancel(state, row, body, now);
    }
    missing();
  }

  window.experienceRequest = async function experienceRequest(path, body, key) {
    const url = new URL(path, "https://offline.invalid");
    const run = () => JSON.parse(JSON.stringify(request(url, body, key)));
    const locks = window.navigator?.locks;
    // Prefer a cross-tab exclusive lock. A file: viewer may expose the API but deny lock acquisition.
    if (!locks?.request) return run();
    let entered = false;
    try {
      return await locks.request(STORE, () => {
        entered = true;
        return run();
      });
    } catch (err) {
      if (entered) throw err;
      return run();
    }
  };
})();
