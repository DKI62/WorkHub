import {api, area, button, csrf, dateTime, dialog, empty, events, field, h, icon, input, money, mutate, notice, outcomes, q, states} from "./ui.js";
import {renderPage} from "./pages.js";

const menu = [
  ["Работа", [
    ["orders", "Заказы", "layers"], ["mine", "Мои задачи", "check", "executor"],
    ["review", "Проверка", "review"], ["rework", "Доработка", "rotate"], ["archive", "Архив", "book"],
  ]],
  ["Финансы", [
    ["ledger", "Начисления", "wallet"], ["payouts", "К выплате", "check", "admin"], ["reports", "Отчёты", "chart", "admin"],
  ]],
  ["Управление", [
    ["import", "Импорт Excel", "upload", "admin"], ["team", "Команда", "team", "admin"],
    ["events", "Журнал", "clock", "admin"], ["settings", "Настройки", "settings", "admin"],
  ]],
];
const queueViews = new Set(["orders", "mine", "review", "rework", "archive"]);
const terminal = new Set(["ACCEPTED", "CLOSED", "CANCELLED"]);
const titles = Object.fromEntries(menu.flatMap(([, items]) => items.map(([key, label]) => [key, label])));
const state = {view: "orders", filter: "", category: "", selected: null, order: null, orders: [],
  directions: [], actor: null, sequence: 0, detailSequence: 0, expanded: new Set(), collapsed: new Set()};
const shell = q("#detail-shell");
const drawerViewport = matchMedia("(max-width: 1080px)");
function setInspector(open) {
  shell.classList.toggle("open", open);
  q("#queue").inert = open && drawerViewport.matches;
}
drawerViewport.addEventListener("change", () => setInspector(shell.classList.contains("open")));
const groups = q("#groups");
const detail = q("#detail");
const pane = q("#secondary");
const search = q("#search");
const isAdmin = () => state.actor.role === "admin";
const isMine = order => order.assignee_id === state.actor.id;
const count = status => state.orders.filter(order => order.status === status).length;

function navigation() {
  const counts = {orders: state.orders.filter(row => !terminal.has(row.status)).length,
    mine: state.orders.filter(isMine).length, review: count("IN_REVIEW"), rework: count("REWORK"),
    archive: isAdmin() ? count("ACCEPTED") : 0};
  const mark = key => state.view === key ? 'aria-current="page"' : "";
  q("#navigation").innerHTML = menu.map(([section, items]) => {
    const links = items.filter(([, , , role]) => !role || role === state.actor.role);
    if (!links.length) return "";
    return `<div class="nav-section">${section}</div>` + links.map(([key, label, glyph]) =>
      `<button class="nav-button" type="button" data-view="${key}" ${mark(key)} aria-label="${label}">
      ${icon(glyph)}<span class="nav-text">${label}</span>${counts[key] ? `<span class="count">${counts[key]}</span>` : ""}</button>`).join("");
  }).join("");

}
function inView() {
  const {view, orders} = state;
  if (view === "mine") return orders.filter(isMine);
  if (view === "review") return orders.filter(row => row.status === "IN_REVIEW");
  if (view === "rework") return orders.filter(row => row.status === "REWORK");
  return orders.filter(row => terminal.has(row.status) === (view === "archive"));
}
function filters() {
  const list = inView();
  q("#page-title").textContent = titles[state.view];
  const stats = state.view === "orders"
    ? `Доступно ${count("AVAILABLE")}  ·  В работе ${count("IN_PROGRESS")}  ·  На проверке ${count("IN_REVIEW")}`
    : `Заказов в разделе · ${list.length}`;
  if (q("#stats").textContent !== stats) q("#stats").textContent = stats;
  const chips = state.view === "review" || state.view === "rework" ? [] : ["", ...new Set(list.map(row => row.status))];
  if (isAdmin() && state.view === "archive") {
    const accepted = chips.indexOf("ACCEPTED");
    if (accepted > 0) chips.splice(accepted, 1);
    chips.splice(1, 0, "ACCEPTED");
  }
  if (state.filter && !chips.includes(state.filter)) chips.push(state.filter);
  q("#filters").innerHTML = chips.map(status => `<button type="button" data-filter="${status}" aria-pressed="${status === state.filter}">
    ${status === "ACCEPTED" && isAdmin() ? "К закрытию" : states[status] || "Все"}<span class="num">${list.filter(row => !status || row.status === status).length}</span></button>`).join("") +
    `<select id="category" aria-label="Направление"><option value="">Все направления</option>${state.directions.map(row =>
    `<option value="${row.id}" ${String(row.id) === state.category ? "selected" : ""}>${h(row.name)}</option>`).join("")}</select>`;
  q("#category").onchange = event => { state.category = event.target.value; filterQueue(); };
  q("#page-actions").innerHTML = state.view !== "orders" ? "" : isAdmin()
    ? button("Новый заказ", 'data-action="create"', "primary", "plus")
    : button(count("OFFERED") ? "Открыть предложение" : "Получить предложение", 'data-action="offer"', "primary", "bolt");
}
function row(order) {
  return `<button class="order-row" type="button" data-order="${order.id}" aria-current="${order.id === state.selected}"
            aria-label="Открыть заказ ${h(order.external_id)}. ${h(order.title)}. Заказчик ${h(order.client)}. ${order.assignee ? `Исполнитель ${h(order.assignee)}. ` : ""}${states[order.status]}. Вознаграждение ${money(order.reward)}">
    <span class="code">${h(order.external_id)}</span><span class="row-description"><span class="row-title" title="${h(order.title)}">${h(order.title)}</span>
    ${isAdmin() && order.assignee ? `<small class="row-assignee" title="${h(order.assignee)}">${h(order.assignee)}</small>` : ""}</span>
    <span class="row-client" title="${h(order.client)}">${h(order.client)}</span>
    <span class="row-money row-cost" data-caption="Стоимость">${money(order.cost)}</span>
    <span class="row-money reward" data-caption="Оплата">${money(order.reward)}</span>
    <span class="status ${order.status}">${states[order.status]}</span></button>`;
}
function renderList() {
  const searchTerms = search.value.toLocaleLowerCase("ru").trim().split(/\s+/).filter(Boolean);
  const list = inView().filter(order => {
    const text = `${order.external_id} ${order.title} ${order.client} ${order.direction} ${order.assignee || ""}`.toLocaleLowerCase("ru");
    return searchTerms.every(term => text.includes(term)) && (!state.filter || state.filter === order.status)
      && (!state.category || Number(state.category) === order.direction_id);
  });
  const buckets = new Map();
  for (const order of list) {
    const key = !state.filter && order.status === "AVAILABLE" && order.priority ? "priority" : order.status;
    if (!buckets.has(key)) buckets.set(key, []);
    buckets.get(key).push(order);
  }
  const sequence = ["priority", "OFFERED", "AVAILABLE", "IN_PROGRESS", "REWORK", "IN_REVIEW", "ACCEPTED", "CLOSED", "CANCELLED"];
  const columns = list.length ? `<div class="order-row order-columns"><span>Заказ</span><span>Название</span>
    <span class="row-client">Заказчик</span><span class="row-cost">Стоимость</span>
    <span>Вознаграждение</span><span>Статус</span></div>` : "";
  const sections = sequence.filter(key => buckets.has(key)).map(key => {
    const entries = buckets.get(key);
    const limit = state.expanded.has(key) || state.filter || searchTerms.length ? entries.length : 4;
    const label = {priority: "Приоритетные", AVAILABLE: "Доступные", OFFERED: "Предложения"}[key] || states[key];
    return `<details class="group ${key === "priority" ? "priority" : ""}" data-group="${key}" ${state.collapsed.has(key) ? "" : "open"}>
      <summary>${icon("angle")}${label}<small>${entries.length}</small></summary>
      ${entries.slice(0, limit).map(row).join("")}
      ${entries.length > limit ? button("Показать ещё " + (entries.length - limit), `data-more="${key}"`, "more") : ""}
    </details>`;
  }).join("");
  const filtered = state.filter || state.category || searchTerms.length;
  const hint = filtered ? "Измените запрос или снимите фильтры." : {
    orders: isAdmin() ? "Создайте заказ или загрузите книгу в «Импорт Excel»." : "Доступные заказы появятся после добавления в очередь.",
    mine: "Возьмите свободный заказ из общей очереди.",
    review: "Здесь появятся работы, отправленные на проверку.",
    rework: "Здесь появятся заказы, возвращённые с замечаниями.",
    archive: "Здесь хранятся принятые, закрытые и отменённые заказы.",
  }[state.view];
  groups.innerHTML = columns + (sections || empty("Подходящих заказов нет", hint));
  groups.querySelectorAll("details").forEach(node => node.ontoggle = () => {
    if (node.open) state.collapsed.delete(node.dataset.group);
    else state.collapsed.add(node.dataset.group);
  });
  return list;
}
function orderButtons(order) {
  const btn = (label, key, cls = "") => button(label, `data-action="${key}"`, cls);
  if (isAdmin()) {
    if (order.status === "IN_REVIEW") return btn("Проверить результат", "review", "primary");
    if (order.status === "ACCEPTED") return btn("Закрыть заказ", "close", "primary");
    if (order.status === "AVAILABLE") return btn("Редактировать", "edit", "primary") + btn("Отменить", "cancel", "danger");
    if (["IN_PROGRESS", "REWORK"].includes(order.status)) return btn("Отменить заказ", "cancel", "danger");
  } else {
    if (order.status === "OFFERED") return btn("Принять", "accept", "primary") + btn("Отказаться", "decline");
    if (order.status === "AVAILABLE") return btn("Взять в работу", "claim", "primary");
    if (isMine(order) && ["IN_PROGRESS", "REWORK"].includes(order.status)) {
      return btn("Отправить результат", "result", "primary") +
        (order.status === "IN_PROGRESS" ? btn("Отказаться от заказа", "release", "danger") : "");
    }
  }
  return "";
}
function renderDetail(order) {
  state.order = order;
  if (!order) { detail.innerHTML = empty("Выберите заказ, чтобы посмотреть детали"); return; }
  const actions = orderButtons(order);
  const submissions = order.submissions.map(sub => `<div class="submission"><small>${dateTime(sub.created_at)}</small>
    ${sub.comment ? `<p>${h(sub.comment)}</p>` : ""}
    ${sub.file_name ? `<a href="/api/orders/${order.id}/attachments/${sub.id}">${icon("clip")} ${h(sub.file_name)}</a>` : ""}
    ${sub.review ? `<p><b>${outcomes[sub.review.outcome] || h(sub.review.outcome)}</b> ${h(sub.review.reason)}</p>` : ""}</div>`).join("");
  const checks = order.requirements.split(/\r?\n/).filter(line => line.trim());
  const files = order.submissions.filter(sub => sub.file_name).length;
  detail.innerHTML = `<header><div class="detail-top"><span class="code">${h(order.external_id)}</span>
    ${order.priority ? `<span class="priority-icon" title="Приоритетный заказ">${icon("star")}</span>` : ""}
    <span class="status ${order.status}">${states[order.status]}</span></div>
    <h2>${h(order.title)}</h2></header>
    <div class="meta"><span>${h(order.client)}</span><span>${h(order.direction)}</span></div>
    ${order.assignee ? `<div class="meta"><span>Исполнитель</span><strong>${h(order.assignee)}</strong></div>` : ""}
    <div class="price-grid"><div class="price-tile"><small>Стоимость заказа</small><strong class="num">${money(order.cost)}</strong></div>
    <div class="price-tile reward"><small>Вознаграждение</small><strong class="num">${money(order.reward)}</strong></div></div>
    ${order.offer_until ? `<div class="timer">${icon("clock")} <span id="offer-timer" aria-label="Время до конца резерва"></span></div>` : ""}
    ${actions ? `<div class="footer">${actions}</div>` : ""}
    <div class="block"><h3>Описание</h3><p>${h(order.description || "Описание не добавлено")}</p></div>
    <div><h3>Требования</h3>${checks.length ? `<ul>${checks.map(line => `<li class="requirement">${h(line)}</li>`).join("")}</ul>` : "<p>Требования не добавлены</p>"}</div>
    <details ${["IN_REVIEW","REWORK"].includes(order.status) ? "open" : ""}><summary>Результаты и файлы ${files ? "(" + files + ")" : ""}</summary>
      ${submissions || "<p>Результатов пока нет</p>"}</details>
    <details><summary>История заказа</summary>${order.history.map(entry =>
      `<div class="submission"><small>${dateTime(entry.created_at)}</small><p>${events[entry.action] || h(entry.action)} ${h(entry.detail)}</p></div>`
    ).join("") || "<p>Нет доступных событий</p>"}</details>`;
  timer();
}
async function select(id, open = false) {
  state.selected = id;
  if (open) {
    setInspector(true);
    if (drawerViewport.matches && !q("#modal").open) q(".mobile-close", shell).focus();
  }
  groups.querySelectorAll("[data-order]").forEach(btn => btn.setAttribute("aria-current", String(Number(btn.dataset.order) === id)));
  const ticket = ++state.detailSequence;
  if (!id) { renderDetail(null); return; }
  state.order = null;
  detail.innerHTML = empty("Загружаем заказ…");
  try {
    const order = await api("/orders/" + id);
    if (ticket === state.detailSequence && queueViews.has(state.view)) renderDetail(order);
  } catch (error) {
    if (ticket === state.detailSequence) detail.innerHTML = empty(error.message);
  }
}
function filterQueue(preferred = state.selected, open = false, force = false) {
  const list = renderList();
  const id = list.some(row => row.id === preferred) ? preferred : (list[0]?.id ?? null);
  if (force || id !== state.selected || !state.order) return select(id, open && !!id);
}
async function reload(preferred = state.selected, open = false) {
  const ticket = ++state.sequence;
  const rows = await api("/orders");
  if (ticket !== state.sequence || !queueViews.has(state.view)) return;
  state.orders = rows;
  navigation();
  filters();
  await filterQueue(preferred, open, true);
}
function timer() {
  const node = q("#offer-timer");
  if (!node || !state.order?.offer_until) return;
  const seconds = Math.max(0, Math.ceil((Date.parse(state.order.offer_until) - Date.now()) / 1000));
  node.textContent = `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
  if (!seconds) {
    state.order.offer_until = null;
    detail.querySelectorAll("[data-action=accept],[data-action=decline]").forEach(node => { node.disabled = true; });
    notice("Предложение истекло");
    reload().catch(error => notice(error.message));
  }
}
async function show(view) {
  const marker = ++state.sequence;
  const isQueue = queueViews.has(view);
  state.view = view;
  state.filter = state.category = search.value = "";
  state.selected = null;
  setInspector(false);
  q("#crumb").textContent = titles[view];
  navigation();
  q("#queue").hidden = shell.hidden = q("#search-field").hidden = !isQueue;
  pane.hidden = isQueue;
  if (!isQueue) {
    await renderPage(pane, view, isAdmin(), () => marker === state.sequence);
    return;
  }
  q("#queue-error").hidden = true;
  filters();
  groups.innerHTML = '<p class="loading" role="status">Загружаем заказы…</p>';
  renderDetail(null);
  try {
    const directions = await api("/directions");
    if (marker !== state.sequence) return;
    state.directions = directions;
    await reload();
  } catch (error) {
    if (state.view !== view) return;
    const node = q("#queue-error");
    node.textContent = error.message;
    node.hidden = false;
  }
}

function edit(order) {
  const options = state.directions.filter(row => row.active).map(row =>
    `<option value="${row.id}" ${row.id === order?.direction_id ? "selected" : ""}>${h(row.name)}</option>`).join("");
  const price = (key, label) => input(key, label, ((order?.[key] || 0) / 100).toFixed(2),
    'type="number" min="0" max="1000000" step=".01" required');
  dialog(order ? "Редактировать заказ" : "Новый заказ",
    `<div class="form-grid">${input("external_id", "Внешний ID", order?.external_id, 'required maxlength="64"')}
    ${field("Направление", `<select name="direction_id" required>${options}</select>`)}</div>
    ${input("client", "Заказчик", order?.client, 'required maxlength="100"')}${input("title", "Название", order?.title, 'required maxlength="160"')}
    ${area("description", "Описание", order?.description, 'maxlength="10000"')}${area("requirements", "Требования", order?.requirements, 'maxlength="10000"')}
    <div class="form-grid">${price("cost", "Стоимость, USD")}${price("reward", "Вознаграждение, USD")}</div>
    ${input("priority", "Приоритет", order?.priority ?? 0, 'type="number" min="0" max="5" required')}`,
    "Сохранить", async form => {
      const data = Object.fromEntries(form);
      for (const key of ["cost", "reward"]) data[key] = Math.round(Number(data[key]) * 100);
      for (const key of ["direction_id", "priority"]) data[key] = Number(data[key]);
      const saved = await mutate(order ? "/orders/" + order.id : "/orders", data, order ? "PUT" : "POST");
      notice("Заказ сохранён");
      await reload(saved.id, true);
    });
}
async function action(key) {
  const order = state.order;
  const update = async (suffix, data, message) => {
    await mutate(`/orders/${order.id}/${suffix}`, data);
    notice(message);
    await reload(order.id);
  };
  if (key === "hide") { setInspector(false); q('.order-row[aria-current="true"]')?.focus(); }
  if (key === "create" || key === "edit") edit(key === "edit" ? order : null);
  if (key === "offer") {
    const {order: offer} = await mutate("/orders/offer");
    if (!offer) { notice("Других доступных заказов пока нет. Недавно отклонённые предложения временно исключены."); return; }
    state.filter = state.category = search.value = "";
    await reload(offer.id, true);
  }
  if (key === "claim") await update("claim", undefined, "Заказ закреплён за вами");
  if (key === "accept" || key === "decline") {
    await update("offer/" + (key === "accept"), undefined, key === "accept" ? "Заказ закреплён за вами" : "Заказ возвращён в очередь");
  }
  if (key === "result") {
    dialog("Отправить результат", area("comment", "Комментарий", "", 'maxlength="10000"') +
      field("Вложение · TXT, PDF или PNG до 5 МБ", '<input type="file" name="file" accept=".txt,.pdf,.png">'),
      "Отправить на проверку", async form => {
        if (!form.get("file").name) form.delete("file");
        await update("result", form, "Результат отправлен");
      });
  }
  if (key === "review") {
    dialog("Проверить результат", field("Решение",
      '<select name="outcome"><option value="full">Принять полностью</option><option value="partial">Принять частично</option><option value="rework">Вернуть на доработку</option><option value="rejected">Отклонить</option></select>') +
      area("reason", "Причина · обязательна для доработки, частичного принятия и отклонения", "", 'maxlength="2000"'),
      "Подтвердить решение", form => {
        const data = Object.fromEntries(form);
        const message = ["full", "partial"].includes(data.outcome)
          ? "Заказ принят. Закрытие доступно в «Архиве» → «К закрытию»"
          : "Решение сохранено";
        return update("review", data, message);
      });
  }
  if (key === "release" || key === "cancel") {
    const release = key === "release";
    const explanation = release
      ? "Назначение будет снято. Заказ вернётся в общую очередь без начисления."
      : "Заказ станет отменённым и исчезнет из рабочей очереди. Начисление по нему не создаётся.";
    dialog(release ? "Отказаться от заказа" : "Отменить заказ",
      `<p>${explanation}</p>` + area("reason", release ? "Причина отказа" : "Причина отмены", "", 'required maxlength="2000"'),
      release ? "Подтвердить отказ" : "Подтвердить отмену",
      form => update(key, Object.fromEntries(form), release ? "Заказ возвращён в общую очередь" : "Заказ отменён"));
  }
  if (key === "close") {
    dialog("Закрыть принятый заказ", "<p>Заказ получит статус «Закрыт». Начисление и выплаты сохранятся.</p>",
      "Подтвердить закрытие", () => update("close", undefined, "Заказ закрыт"));
  }
}
const navToggle = q("#nav-toggle");
const compactNav = matchMedia("(max-width: 760px)");
function setMenu(open, restoreFocus = false) {
  document.body.classList.toggle("rail-open", open);
  q("#content").inert = open;
  q("#search-field").inert = open;
  navToggle.setAttribute("aria-expanded", String(open));
  if (open) (q("#navigation [aria-current]") || q("#navigation button"))?.focus();
  else if (restoreFocus) navToggle.focus();
}
navToggle.onclick = () => setMenu(navToggle.getAttribute("aria-expanded") !== "true", true);
q("#nav-shade").onclick = () => setMenu(false, true);
compactNav.addEventListener("change", () => setMenu(false));

let actionInProgress = false;
let polling = false;
const shouldPoll = () => !document.hidden && queueViews.has(state.view) && !q("#modal").open
  && !actionInProgress;

async function pollQueue() {
  if (polling || !shouldPoll()) return;
  polling = true;
  const marker = state.sequence;
  try {
    const orders = await api("/orders");
    if (marker !== state.sequence || !shouldPoll() || JSON.stringify(orders) === JSON.stringify(state.orders)) return;
    const previous = state.orders.find(row => row.id === state.selected);
    const current = orders.find(row => row.id === state.selected);
    const focus = document.activeElement;
    const focusData = Object.entries(focus.dataset).find(([key]) => ["filter", "order", "view"].includes(key));
    const categoryFocused = focus.id === "category";
    state.orders = orders;
    navigation();
    filters();
    if (state.selected === null) {
      await filterQueue();
    } else {
      renderList();
      if (JSON.stringify(previous) !== JSON.stringify(current)) await select(state.selected);
    }
    if (!focus.isConnected && document.activeElement === document.body) {
      if (categoryFocused) q("#category")?.focus();
      else if (focusData) {
        const [name, value] = focusData;
        const selector = 'button[data-' + name + '="' + CSS.escape(value) + '"]';
        q(selector, name === "view" ? q("#navigation") : document)?.focus();
      }
    }
  } catch {
    // A temporary network error can wait until the next refresh.
  } finally {
    polling = false;
  }
}

document.addEventListener("click", async event => {
  const control = event.target.closest("button");
  if (!control || !state.actor) return;
  const {view, filter, order, action: key, more} = control.dataset;
  if (view) {
    setMenu(false);
    const focusTarget = queueViews.has(view) ? q("#queue") : q("#secondary");
    await show(view);
    if (!focusTarget.hidden && !q("#modal").open) q("h1", focusTarget)?.focus();
  }
  if (filter !== undefined) { state.filter = filter; filters(); await filterQueue(); }
  if (more) { state.expanded.add(more); renderList(); }
  if (order) await select(Number(order), true);
  if (key) {
    actionInProgress = true;
    control.disabled = true;
    try { await action(key); } catch (error) { notice(error.message); }
    finally {
      actionInProgress = false;
      if (control.isConnected) control.disabled = false;
    }
  }
});
search.addEventListener("input", () => { if (queueViews.has(state.view)) filterQueue(); });
document.addEventListener("keydown", event => {
  if (event.key === "/" && queueViews.has(state.view) && !q("#modal").open &&
    !["INPUT","SELECT","TEXTAREA"].includes(document.activeElement.tagName)) { event.preventDefault(); search.focus(); }
  if (event.key !== "Escape" || q("#modal").open) return;
  if (document.body.classList.contains("rail-open")) setMenu(false, true);
  else if (shell.classList.contains("open")) action("hide");
});
q("#logout").onclick = async () => {
  try { await mutate("/logout"); location.assign("/"); }
  catch (error) { notice(error.message); }
};
try {
  state.actor = await api("/me");
  csrf(state.actor.csrf);
  q("#account-name").textContent = state.actor.name;
  q("#account-name").title = state.actor.name;
  q("#account-role").textContent = isAdmin() ? "Администратор" : "Исполнитель";
  q("#avatar").textContent = state.actor.name.split(/\s+/).slice(0, 2).map(name => name[0]).join("");
  await show("orders");
  setInterval(timer, 1000);
  setInterval(pollQueue, 10000);
  document.addEventListener("visibilitychange", pollQueue);
} catch (error) {
  q("#queue-error").textContent = error.message;
  q("#queue-error").hidden = false;
}
