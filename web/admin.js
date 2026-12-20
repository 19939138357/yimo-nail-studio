"use strict";

const byId = id => document.getElementById(id);
const login = byId("login");
const panel = byId("panel");
const modal = byId("modal");
const editor = byId("editor");
const submit = byId("submitEdit");
const fields = byId("fields");
const states = { all: "全部状态", pending: "待确认", confirmed: "已确认", completed: "已完成", cancelled: "已取消" };
const views = {
  overview: ["概览", "M3 4h7v7H3zM14 4h7v4h-7zM3 15h7v5H3zM14 12h7v8h-7z"],
  bookings: ["预约管理", "M4 5h16v16H4zM8 3v4m8-4v4M4 10h16M8 15h3m2 0h3"],
  customers: ["顾客与储值", "M10 3a4 4 0 1 0 0 8 4 4 0 1 0 0-8M3 21v-2a7 6 0 0 1 14 0v2m-1-17a4 4 0 0 1 0 7m2 3q4 1 4 6"],
  catalog: ["项目与美甲师", "M4 4h4v4H4zM4 10h4v4H4zM4 16h4v4H4zM12 6h8m-8 6h8m-8 6h8"],
  audit: ["审计记录", "M5 3h14v18H5zM9 8h6m-6 4h6m-6 4h3"]
};
const shortLabels = {overview: "概览", bookings: "预约", customers: "顾客", catalog: "项目", audit: "审计"};
const labels = {
  "booking.created": "创建预约", "booking.confirmed": "确认预约", "booking.completed": "完成预约",
  "booking.cancelled": "取消预约", "wallet.recharged": "录入充值", "wallet.adjusted": "调整余额",
  "service.updated": "修改项目", "stylist.updated": "修改美甲师", "recharge_plan.created": "新增充值方案"
};
let operator = null;
let view = "overview";
let cache = {};
let filters = {};
let revision = 0;
let walletRequest = 0;
let saving = false;
let commit = null;
let toastTimeout;
const owner = () => operator?.role === "owner";
const esc = value => String(value ?? "").replace(/[&<>"']/g, ch => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
})[ch]);
const when = iso => esc(iso?.slice(0, 16).replace("T", " "));
const money = value => {
  const amount = Math.abs(value);
  return `${value < 0 ? "−" : ""}¥${Math.floor(amount / 100).toLocaleString("zh-CN")}.${String(amount % 100).padStart(2, "0")}`;
};
const amount = value => `<span class="money">${money(value)}</span>`;
function cents(raw, signed = false) {
  const match = raw.trim().match(/^(-?)(\d{1,9})(?:\.(\d{1,2}))?$/);
  if (!match || (match[1] && !signed)) throw new Error("请用数字填写金额，最多保留两位小数。");
  return (match[1] ? -1 : 1) * (Number(match[2]) * 100 + Number((match[3] || "").padEnd(2, "0")));
}
function inform(message) {
  clearTimeout(toastTimeout);
  byId("notice").textContent = message;
  toastTimeout = setTimeout(() => byId("notice").textContent = "", 4200);
}
async function api(path, method = "GET", body, key) {
  const headers = { "Accept": "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (key) headers["Idempotency-Key"] = key;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  let response, result;
  try {
    response = await fetch("/api/" + path, {
      method, headers, body: JSON.stringify(body), signal: controller.signal, cache: "no-store"
    });
    if (response.status === 204) return;
    result = await response.json();
  } catch {
    const problem = new Error(method === "GET" ? "暂时无法连接门店，请刷新重试。" :
      "未收到处理结果。请先刷新核对记录，避免重复操作。");
    problem.indeterminate = method !== "GET";
    problem.canRetry = Boolean(key);
    throw problem;
  } finally {
    clearTimeout(timeout);
  }
  if (!response.ok) {
    if (response.status === 401 && operator) exit("登录已过期，请重新登录。");
    const failure = new Error(result?.error?.message || "操作未完成，请刷新后重试。");
    failure.status = response.status;
    throw failure;
  }
  return result.data;
}
function exit(message = "") {
  revision++;
  operator = null;
  filters = {};
  cache = {};
  commit = null;
  if (modal.open) modal.close();
  panel.replaceChildren();
  fields.replaceChildren();
  byId("sections").replaceChildren();
  byId("operator").textContent = "";
  byId("workspace").hidden = true;
  byId("entrance").hidden = false;
  login.reset();
  byId("loginError").textContent = message;
}
function enter(user) {
  if (!["owner", "staff"].includes(user.role)) {
    exit("当前是顾客账号，请使用店主或美甲师账号登录。");
    return;
  }
  operator = user;
  login.reset();
  byId("entrance").hidden = true;
  byId("workspace").hidden = false;
  byId("operator").textContent = user.display_name;
  byId("sections").innerHTML = Object.entries(views)
    .filter(([id]) => id !== "audit" || owner())
    .map(([id, [title, path]]) => `<a href="#${id}" aria-label="${title}"><svg aria-hidden="true" viewBox="0 0 24 24"
      fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round">
      <path d="${path}"/></svg><span>${title}</span><span class="short">${shortLabels[id]}</span></a>`).join("");
  navigate();
}
login.addEventListener("submit", async event => {
  event.preventDefault();
  const button = login.querySelector("button");
  if (button.disabled) return;
  button.disabled = true;
  button.textContent = "登录中…";
  byId("loginError").textContent = "";
  try {
    enter(await api("auth/login", "POST", Object.fromEntries(new FormData(login))));
  } catch (error) {
    byId("loginError").textContent = error.message;
  } finally {
    button.disabled = false;
    button.textContent = "登录后台";
  }
});
byId("signout").addEventListener("click", async event => {
  const btn = event.currentTarget;
  btn.disabled = true;
  try {
    await api("auth/logout", "POST", {});
    exit();
    history.replaceState(null, "", location.pathname);
  } catch (error) {
    inform(error.message);
  } finally {
    btn.disabled = false;
  }
});
function navigate() {
  if (!operator || saving) return;
  if (modal.open) modal.close();
  const target = location.hash.slice(1);
  view = Object.hasOwn(views, target) && (target !== "audit" || owner()) ? target : "overview";
  filters = { offset: 0, status: "all", date: "", search: "" };
  document.querySelectorAll("nav a").forEach(link => {
    if (link.hash === "#" + view) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  byId("title").textContent = views[view][0];
  document.title = views[view][0] + " · 一抹商家后台";
  window.scrollTo(0, 0);
  reload();
}
window.addEventListener("hashchange", navigate);
async function reload() {
  const stamp = ++revision;
  cache = {};
  panel.setAttribute("aria-busy", "true");
  panel.innerHTML = '<p class="muted" role="status">正在读取记录…</p>';
  byId("refresh").disabled = true;
  try {
    const data = await ({ overview, bookings, customers, catalog, audit })[view]();
    if (revision !== stamp) return;
    cache = data;
    panel.innerHTML = data.html;
  } catch (error) {
    if (revision === stamp) panel.innerHTML = `<p role="alert">${esc(error.message)}</p>${button("重新加载", "refresh")}`;
  } finally {
    if (revision === stamp) {
      panel.removeAttribute("aria-busy");
      byId("refresh").disabled = false;
    }
  }
}
function button(title, action, id = 0, primary = false) {
  return `<button type="button" data-action="${action}" data-id="${Number(id)}" class="${primary ? "primary" : ""}">${esc(title)}</button>`;
}
function table(headers, rows, empty) {
  if (!rows.length) return `<p class="empty">${esc(empty)}</p>`;
  return `<table class="data-table"><thead><tr>${headers.map(h => `<th scope="col">${esc(h)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map(row => `<tr>${row.map((cell, i) => `<td data-label="${esc(headers[i])}"><div>${cell}</div></td>`).join("")}</tr>`).join("")}</tbody></table>`;
}
function pages({total, offset, limit}) {
  if (!total && !offset) return "";
  return `<div class="pages"><span>共 ${Number(total)} 条</span><div class="actions">
    ${offset ? button("上一页", "page", Math.max(0, offset - limit)) : ""}
    ${offset + limit < total ? button("下一页", "page", offset + limit) : ""}
    </div></div>`;
}
function metrics(entries) {
  return `<dl class="kpi">${entries.map(([label, value]) => `<div><dt>${label}</dt><dd>${value}</dd></div>`).join("")}</dl>`;
}
function section(title, action, body) {
  return `<section><header><h2>${title}</h2>${action}</header>${body}</section>`;
}
function bookingTable(items, empty) {
  return table(["顾客", "时间", "美甲师 · 项目", "实付", "状态", "操作"], items.map(b => [
    `<strong>${esc(b.customer.display_name)}</strong><small>${esc(b.customer.phone)}</small>`,
    `<span class="date">${esc(b.start_at.slice(0, 10))}</span><small class="date">${esc(b.start_at.slice(11, 16))} – ${esc(b.end_at.slice(11, 16))}</small>`,
    `${esc(b.stylist.name)} · ${esc(b.service.name)}${b.note ? `<small>备注　${esc(b.note)}</small>` : ""}`,
    amount(b.payable_cents) + (b.refunded ? "<small>已退回</small>" : ""),
    `<span class="tag ${esc(b.status)}">${esc(states[b.status])}</span>`,
    `<div class="actions">${b.status === "pending" ? button("确认", "confirm", b.id, true) : ""}
       ${b.status === "confirmed" ? button("完成", "complete", b.id, true) : ""}
       ${["pending", "confirmed"].includes(b.status) ? button("取消", "cancel", b.id) : "—"}</div>`
  ]), empty);
}
async function overview() {
  const [stats, list] = await Promise.all([
    api("admin/stats"), api("admin/bookings?status=pending&limit=8&offset=0")
  ]);
  return {items: list.items, html: `<p class="muted">${esc(stats.today)} · 门店营业时间 10:00 – 22:00</p>` +
    metrics([["今日预约", Number(stats.today_total)], ["今日营收", money(stats.today_revenue_cents)],
      ["待确认", Number(stats.pending_total)], ["本月完成", Number(stats.month_completed_total)]]) +
    section("待确认预约", '<a href="#bookings">全部预约</a>', bookingTable(list.items, "待确认的预约已全部处理。")) +
    section("会员储值", '<a href="#customers">顾客与储值</a>',
      metrics([["顾客", Number(stats.customer_count)], ["持卡会员", Number(stats.vip_count)],
        ["余额合计", money(stats.balance_total_cents)], ["累计充值", money(stats.recharged_total)]]))};
}
async function bookings() {
  const {status, date, offset} = filters;
  const data = await api("admin/bookings?" + new URLSearchParams({status, date, limit: 20, offset}));
  return {items: data.items, html: `<form class="toolbar" id="filters">
    <label>预约日期<input name="date" type="date" value="${esc(date)}"></label>
    <label>状态<select name="status">${Object.entries(states).map(([value, name]) =>
      `<option value="${value}" ${status === value ? "selected" : ""}>${name}</option>`).join("")}</select></label>
    <button class="primary">筛选</button>${button("重置", "reset")}</form>` +
    bookingTable(data.items, "没有符合条件的预约，可更换日期或重置筛选。") + pages(data)};
}
function walletActions(id) {
  return owner() ? button("充值", "recharge", id, true) + button("调整", "adjust", id) : "";
}
async function customers() {
  const {search, offset} = filters;
  const data = await api("admin/customers?" + new URLSearchParams({search, limit: 20, offset}));
  return {items: data.items, html: `<form class="toolbar" id="filters">
    <label class="grow">查找顾客<input name="search" type="search" value="${esc(search)}" placeholder="昵称或手机号" maxlength="60"></label>
    <button class="primary">查询</button>${button("重置", "reset")}</form>` +
    table(["昵称", "手机号", "余额", "本金 · 赠金", "累计充值", "等级", "预约数", "操作"], data.items.map(c => [
      `<strong>${esc(c.display_name)}</strong>`, esc(c.phone), amount(c.balance_cents),
      amount(c.cash_cents) + " · " + amount(c.bonus_cents), amount(c.total_recharged_cents),
      esc(c.vip_name), Number(c.booking_count), `<div class="actions">${button("详情", "wallet", c.id)}${walletActions(c.id)}</div>`
    ]), "未找到顾客，请检查昵称或手机号。") + pages(data)};
}
const activity = (item, active, inactive) => item.active ? `<span class="tag confirmed">${active}</span>` : `<span class="tag">${inactive}</span>`;
async function catalog() {
  const [services, stylists, plans] = await Promise.all([
    api("admin/services"), api("admin/stylists"), api("recharge-plans")
  ]);
  const extra = owner() ? ["操作"] : [];
  return {services, stylists, plans, html:
    table(["项目", "分类", "时长", "价格", "状态", ...extra], services.map(s => [
      esc(s.name), esc(s.category), Number(s.duration_minutes) + " 分钟", amount(s.price_cents),
      activity(s, "已上架", "已下架"), ...(owner() ? [button("编辑", "service", s.id)] : [])
    ]), "暂无项目。") +
    section("美甲师", "", table(["姓名", "职称", "介绍", "状态", ...extra], stylists.map(s => [
      esc(s.name), esc(s.title), esc(s.intro), activity(s, "在岗", "休息"), ...(owner() ? [button("编辑", "stylist", s.id)] : [])
    ]), "暂无美甲师。")) +
    section("充值方案", owner() ? button("新增方案", "plan") : "",
      table(["方案", "实收本金", "赠金", "到账合计"], plans.map(p => [
        esc(p.name), amount(p.recharge_cents), amount(p.bonus_cents), amount(p.recharge_cents + p.bonus_cents)
      ]), "暂无充值方案。"))};
}
async function audit() {
  const rows = await api("admin/audit?limit=100");
  const types = {service: "项目", stylist: "美甲师", wallet: "钱包", booking: "预约", recharge_plan: "充值方案"};
  return {html: rows.length ? '<p class="muted">最近 100 条操作，点击查看详情。</p><br>' +
    rows.map(row => `<details><summary><strong>${esc(labels[row.action] || row.action)}</strong>
    <span>${esc(row.actor?.display_name || "系统")}</span>
    <span>${esc(types[row.target_type] || row.target_type)} #${Number(row.target_id)}</span>
    <time>${when(row.created_at)}</time></summary><pre>${esc(JSON.stringify(row.details, null, 2))}</pre></details>`).join("")
    : '<p class="empty">暂无操作记录。</p>'};
}
panel.addEventListener("submit", event => {
  event.preventDefault();
  filters = {...filters, ...Object.fromEntries(new FormData(event.target)), offset: 0};
  reload();
});

// Every change is reviewed in a dialog before the server writes it.
function show(title, body, label = "", save = null) {
  byId("modalTitle").textContent = title;
  byId("editError").textContent = "";
  fields.innerHTML = body;
  submit.textContent = label;
  submit.hidden = !save;
  submit.disabled = false;
  commit = save;
  modal.classList.toggle("is-wide", !save);
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
}
modal.addEventListener("cancel", event => {
  if (saving) event.preventDefault();
});
modal.addEventListener("click", event => {
  if (event.target !== modal || saving) return;
  const r = modal.getBoundingClientRect();
  if (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom) modal.close();
});
modal.addEventListener("close", () => {
  walletRequest++;
  if (modal.open) return;
  commit = null;
  fields.replaceChildren();
});
editor.addEventListener("submit", async event => {
  event.preventDefault();
  if (!commit || saving || !modal.open) return;
  saving = true;
  const label = submit.textContent;
  submit.disabled = true;
  submit.textContent = "处理中…";
  byId("editError").textContent = "";
  const inputs = Array.from(fields.querySelectorAll("input,select"));
  const form = Object.fromEntries(new FormData(editor));
  inputs.forEach(i => i.disabled = true);
  try {
    const message = await commit(form);
    modal.close();
    inform(message || "已保存");
    await reload();
  } catch (error) {
    byId("editError").textContent = error.message;
    // On an indeterminate response a non-idempotent adjustment must be checked first.
    if (error.indeterminate && !error.canRetry) {
      commit = null;
      submit.hidden = true;
    }
  } finally {
    saving = false;
    submit.disabled = false;
    submit.textContent = label;
    inputs.forEach(i => i.disabled = false);
  }
});
function editBooking(action, booking) {
  const cancel = action === "cancel";
  const confirm = action === "confirm";
  const title = cancel ? "取消预约并退款" : confirm ? "确认预约" : "标记为已完成";
  const summary = `<p><strong>${esc(booking.customer.display_name)} · ${esc(booking.service.name)}</strong><br>
    ${when(booking.start_at)} · ${esc(booking.stylist.name)}<br>预约 #${Number(booking.id)} · 实付 ${amount(booking.payable_cents)}</p>`;
  const notice = cancel ? `<p>取消后将释放时段，退回本金 ${amount(booking.paid_cash_cents)} 和赠金 ${amount(booking.paid_bonus_cents)}。</p>
    <label>取消原因（选填）<input name="reason" maxlength="200"></label>` :
    confirm ? "" : '<p>请确认服务已结束，完成后将无法取消该预约。</p>';
  show(title, summary + notice, title, async data => {
    const path = "admin/bookings/" + booking.id;
    if (cancel) await api(path + "/cancel", "POST", data);
    else await api(path + "/status", "PATCH", {status: confirm ? "confirmed" : "completed"});
    return cancel ? "已取消，款项已退回顾客钱包。" : confirm ? "预约已确认。" : "预约已完成。";
  });
}
async function wallet(action, id) {
  const request = ++walletRequest;
  const stamp = revision;
  const [data, plans] = await Promise.all([
    api("admin/wallets/" + id), action === "recharge" ? api("recharge-plans") : []
  ]);
  if (request !== walletRequest || stamp !== revision || saving) return;
  const w = data.wallet || data;
  const intro = `<p><strong>${esc(data.customer.display_name)}</strong>　${esc(data.customer.phone)} · ${esc(w.vip.name)}</p>`;
  const balance = `<p>本金 ${amount(w.cash_cents)}　赠金 ${amount(w.bonus_cents)}</p>`;
  if (action === "wallet") {
    show("钱包详情", intro + metrics([
      ["总余额", money(w.balance_cents)], ["本金", money(w.cash_cents)],
      ["赠金", money(w.bonus_cents)], ["累计充值", money(w.total_recharged_cents)]
    ]) + `<div class="actions">${walletActions(id)}</div><h3>最近 50 条流水</h3>` +
      table(["时间", "类型", "本金变动", "赠金变动", "变动后余额", "备注"], data.transactions.map(row => [
        when(row.created_at), esc(row.kind_text), amount(row.cash_delta_cents), amount(row.bonus_delta_cents),
        amount(row.balance_after_cents), esc(row.note)
      ]), "该顾客暂无余额变动。"));
  } else if (action === "recharge" && owner()) {
    if (!plans.length) return show("暂无方案", "<p>请先在「项目与美甲师」中新增充值方案。</p>");
    const key = "recharge-" + Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");
    let activePlan;
    show("录入充值", intro + balance +
      `<label>充值方案<select name="plan" required><option value="">请选择方案</option>${plans.map(p =>
        `<option value="${Number(p.id)}">${esc(p.name)}</option>`).join("")}</select></label>
       <p id="planDetails" class="muted">此处仅登记门店已收款项。</p>
       <label class="ack"><input type="checkbox" required>我已核对顾客信息并收到对应本金</label>`,
      "确认入账", async data => {
        if (activePlan && activePlan !== data.plan) throw new Error("请先核对上一笔充值的入账状态，再重新选择方案。");
        activePlan = data.plan;
        const result = await api("admin/wallets/" + id + "/recharge", "POST", {plan_id: Number(data.plan)}, key);
        return result.replay ? "这笔充值已入账，未重复处理。" : "充值已入账，余额 " + money(result.wallet.balance_cents);
      });
    const select = fields.querySelector("select");
    select.addEventListener("change", () => {
      const p = plans.find(item => item.id === Number(select.value));
      fields.querySelector("[type=checkbox]").checked = false;
      byId("planDetails").textContent = p ? `实收 ${money(p.recharge_cents)}，赠金 ${money(p.bonus_cents)}，到账 ${money(p.recharge_cents + p.bonus_cents)}。` : "此处仅登记门店已收款项。";
    });
  } else if (action === "adjust" && owner()) {
    show("调整余额", intro + balance +
      `<p class="muted">请输入增减金额，扣减时加负号。调整不会影响累计充值及会员等级。</p>
       <div class="pair"><label>本金变动（元）<input name="cash" value="0" required maxlength="13"></label>
       <label>赠金变动（元）<input name="bonus" value="0" required maxlength="13"></label></div>
       <label>调整原因<input name="reason" required maxlength="200"></label>`,
      "确认调整", async data => {
        const cash_cents = cents(data.cash, true);
        const bonus_cents = cents(data.bonus, true);
        const reason = data.reason.trim();
        if (!reason) throw new Error("请填写调整原因。");
        if (!cash_cents && !bonus_cents) throw new Error("请至少调整一项金额。");
        if (cash_cents + w.cash_cents < 0 || bonus_cents + w.bonus_cents < 0) throw new Error("调整后本金和赠金都不能为负。");
        await api("admin/wallets/" + id + "/adjust", "POST", {cash_cents, bonus_cents, reason});
        return "余额已调整。";
      });
  }
}
function editCatalog(action, item) {
  if (!owner()) return;
  const service = action === "service";
  const select = `<label>状态<select name="active">
    <option value="1" ${item.active ? "selected" : ""}>${service ? "已上架" : "在岗"}</option>
    <option value="0" ${!item.active ? "selected" : ""}>${service ? "已下架" : "休息"}</option>
    </select></label>`;
  const input = service ?
    `<label>项目名称<input name="name" value="${esc(item.name)}" required maxlength="60"></label>
     <label>分类<input name="category" value="${esc(item.category)}" required maxlength="30"></label>
     <label>价格（元）<input name="price" value="${money(item.price_cents).replace(/[¥,]/g, "")}" inputmode="decimal" required></label>
     <p class="muted">改价仅影响新的预约。</p>` :
    `<label>职称<input name="title" value="${esc(item.title)}" required maxlength="50"></label>
     <label>介绍<input name="intro" value="${esc(item.intro)}" maxlength="200"></label>`;
  show(service ? "编辑项目" : "编辑美甲师 · " + item.name, input + select, "保存更改", async data => {
    const active = Number(data.active);
    const payload = service ? {name: data.name.trim(), category: data.category.trim(), price_cents: cents(data.price), active} :
      {title: data.title.trim(), intro: data.intro.trim(), active};
    if (service && !payload.price_cents) throw new Error("价格须大于 0 元。");
    await api("admin/" + action + "s/" + item.id, "PATCH", payload);
    return "更改已保存。";
  });
}
function addPlan() {
  show("新增充值方案", `<label>方案名称<input name="name" required maxlength="60"></label>
    <div class="pair"><label>实收本金（元）<input name="cash" inputmode="decimal" required></label>
      <label>赠金（元）<input name="bonus" inputmode="decimal" required value="0"></label></div>
      <p class="muted">保存后即可用于顾客充值，请核对金额。</p>`, "保存方案", async data => {
    const recharge_cents = cents(data.cash);
    if (!recharge_cents) throw new Error("实收本金须大于 0 元。");
    await api("admin/recharge-plans", "POST", {name: data.name.trim(), recharge_cents, bonus_cents: cents(data.bonus)});
    return "充值方案已添加。";
  });
}
document.addEventListener("click", async event => {
  const btn = event.target.closest("button[data-action]");
  if (!btn || !operator || saving) return;
  const action = btn.dataset.action;
  const id = Number(btn.dataset.id);
  try {
    if (action === "close") return modal.close();
    if (action === "refresh") return reload();
    if (action === "reset") return navigate();
    if (action === "page") {
      filters.offset = id;
      window.scrollTo(0, 0);
      return reload();
    }
    if (["confirm", "complete", "cancel"].includes(action)) return editBooking(action, cache.items.find(b => b.id === id));
    if (["wallet", "recharge", "adjust"].includes(action)) {
      btn.disabled = true;
      await wallet(action, id);
      return;
    }
    if (owner() && ["service", "stylist"].includes(action)) return editCatalog(action, cache[action + "s"].find(s => s.id === id));
    if (owner() && action === "plan") addPlan();
  } catch (error) {
    if (modal.open) byId("editError").textContent = error.message;
    else inform(error.message);
  } finally {
    if (action !== "refresh") btn.disabled = false;
  }
});
api("auth/me").then(enter).catch(error => {
  if (error.status !== 401) byId("loginError").textContent = error.message;
}).finally(() => login.querySelector("button").disabled = false);
window.addEventListener("pageshow", event => {
  if (event.persisted) location.reload();
});
