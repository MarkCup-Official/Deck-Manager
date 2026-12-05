"use strict";

const byId = id => document.getElementById(id);
const messages = {
  offline: "离线", online: "运行中", degraded: "需要检查", waiting_for_session: "等待桌面会话",
  on: "亮屏", off: "熄屏", idle: "闲置熄屏", "backlight-off": "背光关闭",
  Charging: "正在充电", Discharging: "正在放电", Full: "电量已满", "Not charging": "未充电"
};
const views = { overview: "总览", screen: "屏幕", battery: "电池与 UPS" };
const dirty = new Set();
const submitting = new Set();
let latest;
let activeRequest = false;

function show(id, value = "") {
  const node = byId(id);
  node.textContent = value;
  node.hidden = !value;
}

async function api(path, method = "GET", body) {
  const options = { method };
  if (body !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  const result = await fetch("/api/v1/" + path, options);
  const data = await result.json();
  if (!result.ok) throw new Error(data.error || "请求失败");
  return data;
}

function route() {
  const target = Object.hasOwn(views, location.hash.slice(1)) ? location.hash.slice(1) : "overview";
  byId("breadcrumb").textContent = views[target];
  document.querySelectorAll("[data-page]").forEach(item => { item.hidden = item.dataset.page !== target; });
  document.querySelectorAll("[data-view]").forEach(item => {
    if (item.dataset.view === target) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  });
}

function render() {
  if (!latest) return;
  const { screen, battery } = latest.modules;
  byId("device-name").textContent = [latest.device.model || "Steam Deck", latest.device.hostname].filter(Boolean).join(" · ");
  byId("capacity").textContent = battery.capacity == null ? "—" : battery.capacity + "%";
  byId("capacity-meter").hidden = battery.capacity == null;
  byId("capacity-meter").value = battery.capacity ?? 0;
  byId("charging").textContent = messages[battery.charge_state] || battery.charge_state || "等待读取电池";
  byId("power-source").textContent = battery.external_power == null ? "—" : battery.external_power ? "外部电源" : "内置电池";
  byId("screen-power").textContent = messages[screen.power] || "—";
  byId("screen-mode").textContent = messages[screen.mode] || messages[screen.health] || "—";
  byId("wake").disabled = screen.health !== "online";
  for (const [id, module] of Object.entries(latest.modules)) {
    const status = byId(id + "-health");
    status.textContent = messages[module.health] || "—";
    status.dataset.health = module.health;
    byId(id + "-seen").textContent = module.last_seen ? new Date(module.last_seen).toLocaleTimeString() : "—";
    show(id + "-error", module.health === "waiting_for_session" ? "登录 GNOME 桌面后应用屏幕设置。" : module.error);
    byId(id + "-confirmation").textContent = module.applied_revision === module.revision
      ? "已加载版本 " + module.revision
      : "已保存版本 " + module.revision + "，等待模块应用";
    const form = byId(id + "-form");
    form.querySelector("fieldset").disabled = submitting.has(id);
    form.querySelector("button[type='submit']").disabled = submitting.has(id);
    if (!dirty.has(id)) {
      for (const [key, value] of Object.entries(module.settings)) {
        const input = form.elements.namedItem(key);
        if (!input) continue;
        if (input.type === "checkbox") input.checked = value;
        else input.value = value;
      }
    }
  }
  byId("hardware-limit").textContent = battery.limit?.actual == null ? "—" : battery.limit.actual + "%";
  byId("limit-availability").textContent = battery.limit?.available ? "可用" : "当前不可用";
  const event = battery.shutdown;
  byId("ups-state").textContent = event ? event.requested ? "已请求关机" : "等待确认" : battery.last_seen ? "监控中" : "—";
  const waiting = event?.waiting_for.join("、");
  show("shutdown-notice", !event ? "" : event.requested ? "UPS 已请求系统关机。" :
    "UPS 将执行关机，截止时间 " + new Date(event.deadline * 1000).toLocaleTimeString() +
    (waiting ? "。等待确认 " + waiting : "。所有程序已确认。"));
}

async function refresh() {
  if (activeRequest) return;
  activeRequest = true;
  try {
    latest = await api("status");
    show("network-error");
    byId("connection").textContent = "已连接";
    byId("connection").parentElement.dataset.connected = "true";
    render();
  } catch (error) {
    byId("connection").textContent = "连接中断";
    byId("connection").parentElement.dataset.connected = "false";
    show("network-error", "无法读取当前状态。 " + error.message);
  } finally {
    activeRequest = false;
  }
}

for (const id of ["screen", "battery"]) {
  const form = byId(id + "-form");
  form.addEventListener("input", () => dirty.add(id));
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const settings = {};
    for (const input of form.querySelectorAll("[name]")) {
      settings[input.name] = input.type === "checkbox" ? input.checked :
        input.type === "number" ? input.valueAsNumber : input.value;
    }
    submitting.add(id);
    render();
    const feedback = byId(id + "-feedback");
    try {
      latest.modules[id] = await api("modules/" + id + "/settings", "PATCH", settings);
      dirty.delete(id);
      feedback.textContent = "设置已保存";
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      submitting.delete(id);
      render();
    }
  });
}
byId("wake").addEventListener("click", async () => {
  try {
    await api("modules/screen/actions/wake", "POST", {});
    byId("screen-feedback").textContent = "已请求临时亮屏";
  } catch (error) {
    byId("screen-feedback").textContent = error.message;
  }
});
byId("refresh").addEventListener("click", refresh);
window.addEventListener("hashchange", route);
setInterval(refresh, 3000);
route();
refresh();
