export const q = (selector, node = document) => node.querySelector(selector);
const escapes = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"};
export const h = value => String(value ?? "").replace(/[&<>"']/g, char => escapes[char]);
export const icon = name => `<svg aria-hidden="true"><use href="/static/icons.svg#${name}"></use></svg>`;
export const money = cents => new Intl.NumberFormat("en-US", {style: "currency", currency: "USD",
  minimumFractionDigits: cents % 100 ? 2 : 0}).format(cents / 100);
export const dateTime = iso => iso ? new Intl.DateTimeFormat("ru-RU", {dateStyle: "short", timeStyle: "short"}).format(new Date(iso)) : "—";
export const empty = (text, hint = "") => `<p class="empty">${h(text)}${hint ? `<small>${h(hint)}</small>` : ""}</p>`;
export const states = {
  AVAILABLE: "Доступен", OFFERED: "Предложен", IN_PROGRESS: "В работе", IN_REVIEW: "На проверке",
  REWORK: "Доработка", ACCEPTED: "Принят", CLOSED: "Закрыт", CANCELLED: "Отменён",
};
export const outcomes = {full: "Полная оплата", partial: "Частичная оплата", adjustment: "Корректировка",
  rework: "Доработка", rejected: "Отклонено"};
export const events = {
  order_released: "Исполнитель отказался от заказа",
  order_created: "Заказ создан", order_edited: "Заказ изменён", order_claimed: "Заказ закреплён",
  offer_created: "Предложение создано", offer_expired: "Резерв истёк", offer_accepted: "Предложение принято",
  offer_declined: "Отказ от предложения", result_submitted: "Результат отправлен",
  review_full: "Принято полностью", review_partial: "Принято частично", review_rework: "На доработку",
  review_rejected: "Результат отклонён", order_closed: "Заказ закрыт", order_cancelled: "Заказ отменён",
  payment_recorded: "Выплата отмечена", ledger_adjusted: "Корректировка", xlsx_imported: "Импорт XLSX",
  invitation_created: "Приглашение выдано", invitation_used: "Приглашение принято",
  user_updated: "Учётная запись изменена", direction_saved: "Направление сохранено", password_reset: "Пароль сброшен",
};
let token = "";
let noticeTimer;
export function csrf(value) { token = value; }
export async function api(path, {method = "GET", data} = {}) {
  const headers = {};
  if (method !== "GET") headers["X-CSRF-Token"] = token;
  if (data !== undefined && !(data instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    data = JSON.stringify(data);
  }
  const reply = await fetch("/api" + path, {method, headers, body: data});
  if (reply.status === 401) { location.assign("/"); throw new Error("Сессия завершена"); }
  if (reply.status === 204) return null;
  const result = await reply.json();
  if (!reply.ok && typeof result.errors !== "number") {
    throw new Error((result.detail || "Не удалось выполнить действие") +
      (result.fields?.length ? " · " + result.fields.join(", ") : ""));
  }
  return result;
}
export const mutate = (path, data, method = "POST") => api(path, {method, data});
export function notice(text) {
  const target = q("#notice");
  target.textContent = text;
  target.hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { target.hidden = true; }, 4500);
}
export function button(label, attrs = "", cls = "", glyph = "") {
  return `<button type="button" class="${cls}" ${attrs}>${glyph ? icon(glyph) : ""}${h(label)}</button>`;
}
export function dialog(title, fields, label, onSave) {
  const modal = q("#modal");
  if (modal.open) modal.close();
  modal.innerHTML = `<div class="dialog-head"><h2 id="dialog-title">${h(title)}</h2>
      <button class="icon-button" type="button" data-dismiss aria-label="Закрыть">${icon("close")}</button></div>
    <form>${fields}<p class="error" role="alert" hidden></p>
      <div class="dialog-buttons">${button("Отмена", "data-dismiss")}<button class="primary" type="submit">${h(label)}</button></div></form>`;
  modal.querySelectorAll("[data-dismiss]").forEach(node => { node.onclick = () => modal.close(); });
  const form = q("form", modal);
  form.onsubmit = async event => {
    event.preventDefault();
    const submit = q("[type=submit]", form);
    const error = q(".error", form);
    submit.disabled = true;
    error.hidden = true;
    try {
      const keepOpen = await onSave(new FormData(form));
      if (!keepOpen) modal.close();
    } catch (problem) {
      error.textContent = problem.message;
      error.hidden = false;
    } finally {
      submit.disabled = false;
    }
  };
  modal.showModal();
}
export function table(columns, rows, message = "Записей пока нет", {numeric = [], report = false} = {}) {
  if (!rows.length) return empty(message);
  const alignment = index => numeric.includes(index) ? ' class="numeric"' : "";
  return `<div class="table-shell${report ? " report-table" : ""}" tabindex="0" role="region" aria-label="Таблица · ${h(columns[0])}">
    <table><thead><tr>${columns.map((value, index) => `<th scope="col"${alignment(index)}>${h(value)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map(row => `<tr>${row.map((value, index) => `<td${alignment(index)}>${value}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}
export const field = (label, markup) => `<label>${label}${markup}</label>`;
export const input = (name, label, value = "", attrs = "required") =>
  field(label, `<input name="${name}" value="${h(value)}" ${attrs}>`);
export const area = (name, label, value = "", attrs = "") =>
  field(label, `<textarea name="${name}" ${attrs}>${h(value)}</textarea>`);

