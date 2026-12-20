const assert = require("node:assert/strict");
const test = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname, "../demo/standalone.js"), "utf8");
const day = "2026-12-23";
const start = Date.parse("2026-12-20T17:00:00Z");
const booking = (at, id = 1) => ({
  service_id: id, stylist_id: 1, start_at: day + "T" + at + ":00", note: "  奶茶色  "
});

function browser() {
  const data = new Map();
  const localStorage = {
    getItem: name => data.get(name) ?? null,
    setItem: (name, s) => data.set(name, s),
    removeItem: name => data.delete(name)
  };
  let pending = Promise.resolve();
  const locks = {
    calls: 0,
    request(name, run) {
      this.calls++;
      const next = pending.then(run);
      pending = next.catch(() => {});
      return next;
    }
  };
  class Clock extends Date {
    static now() { return this.time; }
  }
  Clock.time = start;
  function tab(options = {}) {
    const window = {localStorage, navigator: {locks}, ...options};
    vm.runInNewContext(script, {URL, Date: Clock, window});
    return (path, body, key) => window.experienceRequest("/api/" + path, body, key);
  }
  return {tab, data, localStorage, locks, Clock};
}

test("guest session, public catalog and 24 hour expiry in UTC+8", async () => {
  const {tab, Clock} = browser();
  const api = tab();
  const before = await api("session");
  assert.equal(before.user, null);
  assert.equal(before.time, "2026-12-21T01:00:00");
  assert.equal(before.demo, true);
  assert.equal((await api("services")).length, 6);
  assert.equal((await api("stylists")).length, 3);
  assert.equal((await api("recharge-plans")).length, 4);
  assert.equal((await api("vip")).tiers.length, 4);
  await assert.rejects(api("wallet"), {code: "NOT_LOGGED_IN"});
  await assert.rejects(api("auth/register", {}), {code: "FORBIDDEN"});
  const user = await api("experience", {});
  assert.equal(user.id, (await tab()("auth/me")).id);
  assert.equal(user.id, (await tab()("session")).user.id);
  assert.equal((await api("wallet")).balance_cents, 100000);
  await assert.rejects(api("admin/stats"), {code: "FORBIDDEN"});
  Clock.time += 86400000 - 1000;
  assert.equal((await api("experience", {})).id, user.id);
  Clock.time += 1000;
  assert.equal((await api("session")).user, null);
  await assert.rejects(api("bookings/mine"), {code: "NOT_LOGGED_IN"});
});

test("replay, ledger, persisted overlap, refund and logout", async () => {
  const {tab} = browser();
  const a = tab(), b = tab();
  await a("experience", {});
  const first = await a("bookings", booking("14:00"), "repeat-01");
  assert.equal(first.note, "奶茶色");
  assert.equal(first.end_at, day + "T15:00:00");
  assert.equal(first.idempotent_replay, false);
  const retry = await b("bookings", booking("14:00"), "repeat-01");
  assert.equal(retry.idempotent_replay, true);
  assert.equal(first.id, retry.id);
  assert.equal((await b("bookings/" + first.id)).status, "pending");
  assert.equal((await b("bookings/mine?status=pending")).length, 1);
  assert.equal((await b("wallet")).balance_cents, 87200);
  assert.equal((await b("wallet/transactions?offset=1&limit=1"))[0].kind, "adjust");
  const url = "availability?stylist_id=1&service_id=1&date=" + day;
  const {slots} = await b(url);
  assert.equal(slots.length, 24);
  for (const at of ["13:30", "14:00", "14:30"]) {
    assert.equal(slots.find(s => s.label === at).reason, "booked");
    await assert.rejects(b("bookings", booking(at), "conflicting"), {code: "SLOT_TAKEN"});
  }
  assert.equal(slots.find(s => s.label === "15:00").status, "available");
  const path = "bookings/" + first.id + "/cancel";
  assert.equal((await a(path, {})).refunded_bonus_cents, 12800);
  await assert.rejects(b(path, {}), {code: "INVALID_STATE"});
  assert.equal((await b("wallet")).balance_cents, 100000);
  assert.equal((await b("bookings/mine?status=cancelled")).length, 1);
  assert.equal((await b(url)).slots.find(s => s.label === "14:00").status, "available");
  const tx = await b("wallet/transactions");
  assert.equal(tx.length, 3);
  assert.equal(tx.reduce((sum, row) => sum + row.bonus_delta_cents, 0), 100000);
  assert.equal(await b("auth/logout", {}), null);
  assert.equal((await a("session")).user, null);
  await a("experience", {});
  assert.equal((await b("bookings/mine")).length, 0);
});

test("one of two simultaneous tabs wins a slot and one debit occurs", async () => {
  const {tab, locks} = browser();
  const a = tab(), b = tab();
  await a("experience", {});
  const results = await Promise.allSettled([a("bookings", booking("11:00", 2), "tab-1-key"),
    b("bookings", booking("12:00", 6), "tab-2-key")]);
  assert.equal(results[0].status, "fulfilled");
  assert.equal(results[1].reason.code, "SLOT_TAKEN");
  assert.equal(locks.calls, 3);
  assert.equal((await b("wallet")).balance_cents, 80200);
});

test("all six services book at the latest valid half hour", async () => {
  for (const [i, at] of ["21:00", "20:30", "21:00", "20:00", "19:30", "21:30"].entries()) {
    const api = browser().tab();
    await api("experience", {});
    const a = await api("availability?stylist_id=1&service_id=" + (i + 1) + "&date=" + day);
    assert.equal(a.slots.filter(s => s.status === "available").at(-1).label, at);
    const result = await api("bookings", booking(at, i + 1), "closing-key");
    assert.equal(result.end_at, day + "T22:00:00");
    assert.equal(result.payable_cents, a.payable_cents);
  }
});

test("invalid inputs and insufficient balance leave ledger and slots unchanged", async () => {
  const api = browser().tab();
  await api("experience", {});
  for (const at of ["09:30", "13:15", "21:30", "24:00"]) {
    await assert.rejects(api("bookings", booking(at), "invalid-time"), {code: "VALIDATION_ERROR"});
  }
  await assert.rejects(api("bookings", booking("12:00"), "short"), {code: "VALIDATION_ERROR"});
  await assert.rejects(api("availability?stylist_id=1&service_id=1&date=2026-02-29"), {code: "VALIDATION_ERROR"});
  await api("bookings", booking("12:00", 5), "first-key");
  await assert.rejects(api("bookings", booking("15:00", 5), "second-key"),
    err => err.code === "INSUFFICIENT_BALANCE" && err.details[0].short_cents === 17600);
  assert.equal((await api("bookings/mine")).length, 1);
  assert.equal((await api("wallet/transactions")).length, 2);
  assert.equal((await api("wallet")).balance_cents, 41200);
  await api("bookings", booking("15:00", 1), "second-key");
});

test("cancellation boundary is inclusive at exactly 24 hours", async () => {
  for (const ms of [0, 1000]) {
    const {tab, Clock} = browser();
    Clock.time = Date.parse(day + "T14:00:00+08:00") - 86400000 + ms;
    const api = tab();
    await api("experience", {});
    const row = await api("bookings", booking("14:00"), "boundary-key");
    assert.equal(row.can_cancel, !ms);
    const cancel = api("bookings/" + row.id + "/cancel", {});
    if (ms) await assert.rejects(cancel, {code: "CANCELLATION_WINDOW_CLOSED"});
    else assert.equal((await cancel).refunded, true);
  }
});

test("when persistent storage or locks are unavailable the page remains usable", async () => {
  const api = browser().tab({localStorage: undefined, navigator: undefined});
  await api("experience", {});
  await api("bookings", booking("16:00"), "no-locks");
  assert.equal((await api("wallet")).balance_cents, 87200);
  const denied = browser().tab({navigator: {locks: {request: () => Promise.reject(new Error("blocked"))}}});
  await denied("experience", {});
  assert.equal((await denied("wallet")).balance_cents, 100000);
});

test("quota failure cannot partially persist a charge", async () => {
  const {tab, localStorage} = browser();
  const api = tab();
  await api("experience", {});
  localStorage.setItem = () => { throw new Error("quota"); };
  await assert.rejects(api("bookings", booking("15:00"), "quota-key"), {code: "STORAGE_UNAVAILABLE"});
  assert.equal((await api("wallet")).balance_cents, 100000);
  assert.equal((await api("bookings/mine")).length, 0);
});
