import {api, area, button, dateTime, dialog, events, field, h, icon, input, money, mutate, notice, outcomes, q, table} from "./ui.js";

const headings = {ledger: "Начисления", payouts: "К выплате", reports: "Недельные отчёты", import: "Импорт Excel",
  team: "Команда", events: "Журнал", settings: "Настройки"};
const reportFields = ["full", "partial", "adjustment", "accrued", "paid", "due"];
const roleLabel = role => role === "admin" ? "Администратор" : "Исполнитель";
const head = (key, copy = "", actions = "") =>
  `<div class="heading"><div><h1 id="secondary-title" tabindex="-1">${headings[key]}</h1>${copy ? `<p>${copy}</p>` : ""}</div>
  <div class="actions">${actions}</div></div>`;
const errorMarkup = error => `<p class="error" role="alert">${h(error.message)}</p>`;
const totals = values => values.map(([label, amount, emphasis]) =>
  `<div class="price-tile${emphasis ? " reward" : ""}"><small>${label}</small><strong>${money(amount)}</strong></div>`
).join("");
const payDate = entry => entry.paid_at ? "Выплачено · " + dateTime(entry.paid_at) : "Ожидает расчёта";

function ledger(pane, entries, team, admin, refresh) {
  const paid = entries.reduce((sum, entry) => sum + entry.paid_amount, 0);
  const accrued = entries.reduce((sum, entry) => sum + entry.amount, 0);
  const metrics = [["Начислено с корректировками", accrued], ["Выплачено", paid], ["Баланс за всё время", accrued - paid, true]];
  pane.innerHTML = head("ledger", "История начислений, корректировок и выплат", admin
    ? button("К выплате", 'data-view="payouts"', "", "wallet") + button("Корректировка", 'id="adjust"', "primary", "plus") : "") +
    `<div class="ledger-totals">${totals(metrics)}</div>` + table([...(admin ? ["Исполнитель"] : []), "Операция", "Заказ", "Сумма", "Дата", "Расчёт"],
      entries.map(entry => [
        ...(admin ? [h(entry.name)] : []),
        `${outcomes[entry.kind]}${entry.reason ? `<br><small>${h(entry.reason)}</small>` : ""}`,
        entry.order_id ? "#" + entry.order_id : "—", `<span class="num">${money(entry.amount)}</span>`,
        dateTime(entry.created_at),
        entry.amount <= 0 ? "Учтено в остатке" : admin && !entry.payment_id
          ? button("Отметить выплату", `data-pay="${entry.id}"`) : payDate(entry),
      ]), "Начислений пока нет", {numeric: [admin ? 3 : 2]});
  if (!admin) return;
  q("#adjust", pane).onclick = () => {
    const select = team.filter(user => user.role === "executor").map(user =>
      `<option value="${user.id}">${h(user.name)}</option>`).join("");
    dialog("Добавить корректировку", field("Исполнитель", `<select name="user_id" required>${select}</select>`) +
      input("amount", "Сумма в USD со знаком", "", 'type="number" min="-1000000" max="1000000" step=".01" required') +
      area("reason", "Причина", "", 'required maxlength="2000"'), "Добавить", async form => {
        await mutate("/ledger/adjustments", {user_id: Number(form.get("user_id")),
          amount: Math.round(Number(form.get("amount")) * 100), reason: form.get("reason")});
        notice("Корректировка добавлена");
        await refresh();
      });
  };
  pane.querySelectorAll("[data-pay]").forEach(control => control.onclick = () => {
    const entry = entries.find(row => row.id === Number(control.dataset.pay));
    confirmPay(entry, refresh);
  });
}
function confirmPay(entry, refresh) {
  dialog("Зарегистрировать выплату",
    `<p>${h(entry.name)} · <strong>${money(entry.amount)}</strong></p><p class="muted">Отметка о проведённом расчёте</p>`,
    "Подтвердить выплату", async () => {
      await mutate("/ledger/" + entry.id + "/pay");
      notice("Выплата отмечена");
      await refresh();
    });
}

function payouts(pane, users, entries, current) {
  pane.innerHTML = head("payouts", "Расчёты по исполнителям в USD") +
    `<div class="payout-totals" id="payout-totals"></div>
     <p class="muted">К выплате суммируются положительные остатки по исполнителям.</p>
     <div class="actions payout-tools">${field("Поиск исполнителя", '<input id="payout-search" type="search" placeholder="Имя или логин">')}
     <label class="payout-history"><input type="checkbox" id="payout-history"> Оплаченные начисления</label></div>
     <div id="payout-list"></div>`;
  const search = q("#payout-search", pane);
  const history = q("#payout-history", pane);
  const list = q("#payout-list", pane);

  function render() {
    const expanded = new Set(Array.from(list.querySelectorAll("details[open]"), node => node.dataset.worker));
    const balances = new Map(users.filter(user => user.role === "executor").map(user => [
      user.id, {...user, full: 0, partial: 0, adjustment: 0, paid: 0, entries: []},
    ]));
    for (const entry of entries) {
      const worker = balances.get(entry.user_id);
      if (!worker) continue;
      worker.entries.push(entry);
      worker[entry.kind] += entry.amount;
      worker.paid += entry.paid_amount;
    }
    const workers = [...balances.values()];
    for (const worker of workers) {
      worker.accrued = worker.full + worker.partial + worker.adjustment;
      worker.due = worker.accrued - worker.paid;
    }
    const total = key => workers.reduce((sum, worker) => sum + (key === "due" ? Math.max(worker.due, 0) : worker[key]), 0);
    q("#payout-totals", pane).innerHTML = totals([
      ["Начислено с корректировками", total("accrued")], ["Выплачено", total("paid")],
      ["Остаток к выплате", total("due"), true],
    ]);
    const term = search.value.trim().toLocaleLowerCase("ru");
    const paidMode = history.checked;
    const matching = workers.filter(worker =>
      `${worker.name} ${worker.login}`.toLocaleLowerCase("ru").includes(term) && (paidMode ? worker.paid > 0 : worker.due > 0));
    list.innerHTML = matching.map(worker => {
      const selected = worker.entries.filter(entry => paidMode ? entry.payment_id : !entry.payment_id && entry.amount > 0);
      const pending = selected.reduce((sum, entry) => sum + entry.amount, 0);
      const eligible = selected.reduce((sum, entry) => sum + (entry.amount <= worker.due ? entry.amount : 0), 0);
      const initials = worker.name.trim().split(/\s+/).slice(0, 2).map(part => part[0]).join("").toUpperCase();
      return `<details class="section payout-worker" data-worker="${worker.id}" ${expanded.has(String(worker.id)) || matching.length === 1 ? "open" : ""}>
        <summary><span class="avatar" aria-hidden="true">${h(initials)}</span>
        <span class="payout-name"><strong>${h(worker.name)}</strong><small>${h(worker.login)}</small></span>
        <dl>${[["Полные", "full"], ["Частичные", "partial"], ["Корректировки", "adjustment"], ["Выплачено", "paid"], ["Остаток", "due"]].map(([label, key]) =>
          `<div><dt>${label}</dt><dd>${money(worker[key])}</dd></div>`).join("")}</dl>
        <span class="payout-expand">Детали ${icon("angle")}</span></summary>
        ${!paidMode && (pending !== worker.due || eligible !== worker.due) ? `<p class="muted">Сумма неоплаченных положительных записей ${money(pending)}. Доступны по отдельности ${money(eligible)}. Остаток с учётом корректировок ${money(worker.due)}. После каждой выплаты суммы пересчитываются.</p>` : ""}
        ${table(["Операция", "Заказ", "Сумма", paidMode ? "Дата выплаты" : "Действие"], selected.map(entry => [
          `${outcomes[entry.kind]}${entry.reason ? `<br><small>${h(entry.reason)}</small>` : ""}`,
          entry.order_id ? "#" + entry.order_id : "—", money(paidMode ? entry.paid_amount : entry.amount),
          paidMode ? dateTime(entry.paid_at) : entry.amount <= worker.due
            ? button("Зарегистрировать выплату", `data-pay="${entry.id}"`, "primary") : "Превышает остаток",
        ]), "Нет записей в выбранном списке", {numeric: [2]})}
      </details>`;
    }).join("") || `<p class="empty">${paidMode ? "Оплаченные начисления не найдены" : "Исполнители с положительным остатком не найдены"}</p>`;
  }

  search.oninput = history.onchange = render;
  list.onclick = event => {
    const control = event.target.closest("[data-pay]");
    if (!control) return;
    const entry = entries.find(row => row.id === Number(control.dataset.pay));
    confirmPay(entry, async () => {
      entries = await api("/ledger");
      if (current()) render();
    });
  };
  render();
}
function reporting(pane, current) {
  const local = new Date();
  const defaultDate = [local.getFullYear(), local.getMonth() + 1, local.getDate()]
    .map((value, index) => String(value).padStart(index ? 2 : 4, "0")).join("-");
  pane.innerHTML = head("reports", "Начисления, выплаты и изменение баланса по календарной неделе") +
    `<form id="report-form" class="actions report-tools">
      ${field("Отчётная неделя", `<input name="week" type="date" value="${defaultDate}" min="2000-01-01" max="2100-12-31" required>`)}
      <button type="submit">Сформировать</button><a class="button primary" id="download-pdf" hidden>Скачать PDF</a>
    </form><div id="report-result" aria-live="polite"></div>`;
  const form = q("#report-form", pane);
  const result = q("#report-result", pane);
  const download = q("#download-pdf", pane);
  let sequence = 0;
  form.onsubmit = async event => {
    event.preventDefault();
    const request = ++sequence;
    const date = new FormData(form).get("week");
    const params = new URLSearchParams({week: date});
    download.hidden = true;
    result.textContent = "Формируем отчёт…";
    try {
      const report = await api("/reports/weekly?" + params);
      if (request !== sequence || !current()) return;
      result.innerHTML = `<h2 class="report-period">${report.start} — ${report.end} <small>${h(report.timezone)}</small></h2>
        <p class="muted report-guide">Изменение баланса за неделю — начисления с корректировками минус выплаты за этот период. Выплата может относиться к работе прошлой недели.</p>
        <p class="muted table-scroll-hint">Прокрутите таблицу вправо, чтобы увидеть все суммы.</p>` +
        table(["Исполнитель", "Заказы", "Полная оплата", "Частичная оплата", "Корректировки", "Начислено", "Выплачено", "Изменение баланса за неделю"],
          [...report.rows, {name: "Итого", ...report.total}].map(row =>
          [h(row.name), row.count, ...reportFields.map(key => `<span class="num">${money(row[key])}</span>`)]),
          undefined, {numeric: [1, 2, 3, 4, 5, 6, 7], report: true});
      download.href = "/api/reports/weekly.pdf?" + params;
      download.hidden = false;
    } catch (error) {
      if (request === sequence && current()) result.innerHTML = errorMarkup(error);
    }
  };
  form.requestSubmit();
}
function importing(pane, current) {
  pane.innerHTML = head("import", "Загрузите книгу и проверьте строки перед сохранением. Имена листов должны совпадать с активными направлениями.") +
    `<form id="import-form" class="section import-form">
      ${field("Книга XLSX · до 4 МБ", '<input type="file" name="file" accept=".xlsx" required>')}
      <details><summary>Дополнительные настройки</summary>
        <p class="muted">Для стандартной книги оставьте поля пустыми. Чтобы заменить заголовок, укажите его как в первой строке Excel.</p>
        <div class="form-grid">${Object.entries({"external_id":"Внешний ID", client:"Заказчик", title:"Название", description:"Описание",
          requirements:"Требования", cost:"Стоимость", reward:"Вознаграждение", priority:"Приоритет"})
          .map(([key, label]) => input(key, label, "", `maxlength="100" data-column="${key}"`)).join("")}</div>
      </details>
      <div class="actions"><button class="primary" type="submit">Проверить книгу</button>
      <button id="commit-import" type="button" hidden>Сохранить заказы</button></div>
    </form><div id="import-result" aria-live="polite"></div>`;
  const form = q("#import-form", pane);
  const result = q("#import-result", pane);
  const save = q("#commit-import", pane);
  const preview = q("[type=submit]", form);
  let checked = null;
  form.oninput = () => { checked = null; save.hidden = true; };
  const run = async (commit) => {
    const data = commit ? checked : new FormData(form);
    if (!data) return;
    if (!commit) {
      const columns = {};
      for (const control of form.querySelectorAll("[data-column]")) {
        const key = control.dataset.column;
        if (control.value.trim()) columns[key] = control.value.trim();
        data.delete(key);
      }
      if (Object.keys(columns).length) data.set("columns", JSON.stringify(columns));
    }
    const fields = Array.from(form.elements);
    fields.forEach(control => { control.disabled = true; });
    try {
      result.textContent = commit ? "Сохраняем заказы…" : "Проверяем книгу…";
      const report = await mutate("/import?commit=" + commit, data);
      if (!current()) return;
      checked = !commit && !report.errors && report.new > 0 ? data : null;
      save.hidden = !checked;
      result.innerHTML = `<p class="section">${report.committed ? "Сохранено" : "Новых заказов"} ${report.new} · Дубликатов ${report.duplicates} · Ошибок ${report.errors}</p>` +
        (report.details.length ? table(["Лист", "Строка", "Ошибка"], report.details.map(item =>
          [h(item.sheet), item.row, h(item.message)])) : "") +
        (report.preview.length ? table(["Внешний ID", "Название", "Стоимость", "Вознаграждение"],
          report.preview.map(row => [h(row.external_id), h(row.title), money(row.cost), money(row.reward)]),
          undefined, {numeric: [2, 3]}) : "");
      if (report.committed) notice("Заказы сохранены");
    } catch (error) {
      if (current()) result.innerHTML = errorMarkup(error);
    } finally {
      fields.forEach(control => { control.disabled = false; });
    }
  };
  form.onsubmit = event => { event.preventDefault(); return run(false); };
  save.onclick = () => run(true);
}
function showTeam(pane, users, refresh) {
  pane.innerHTML = head("team", "Управление доступом и одноразовыми приглашениями",
    button("Пригласить", 'id="invite"', "primary", "plus")) +
    table(["Участник", "Логин", "Роль", "Доступ", ""], users.map(row => [
      h(row.name), `<span class="code">${h(row.login)}</span>`, roleLabel(row.role), row.active ? "Активен" : "Отключён",
      button("Настроить", `data-user="${row.id}"`),
    ]));
  q("#invite", pane).onclick = () => {
    dialog("Выдать приглашение", input("name", "Имя", "", 'required maxlength="100"') +
      field("Роль", '<select name="role"><option value="executor">Исполнитель</option><option value="admin">Администратор</option></select>') +
      input("hours", "Срок действия в часах", 24, 'type="number" min="1" max="168" required'), "Выдать", async form => {
        const data = Object.fromEntries(form);
        data.hours = Number(data.hours);
        const invite = await mutate("/invitations", data);
        const modal = q("#modal");
        modal.innerHTML = `<div class="dialog-head"><h2 id="dialog-title">Приглашение выдано</h2></div>
          <p>Действует до ${dateTime(invite.expires)}. Токен нужно ввести на странице <a href="/join">приёма приглашения</a>.</p>
          ${field("Одноразовый токен", `<input readonly value="${h(invite.token)}" aria-label="Одноразовый токен">`)}
          <div class="dialog-buttons">${button("Готово", "data-done", "primary")}</div>`;
        q("[data-done]", modal).onclick = () => modal.close();
        q("input", modal).select();
        return true;
      });
  };
  pane.querySelectorAll("[data-user]").forEach(control => control.onclick = () => {
    const user = users.find(row => row.id === Number(control.dataset.user));
    dialog("Настроить участника", input("name", "Имя", user.name, 'required maxlength="100"') +
      field("Доступ", `<select name="active"><option value="true" ${user.active ? "selected" : ""}>Активен</option>
        <option value="false" ${!user.active ? "selected" : ""}>Отключён</option></select>`) +
      "<p class='muted'>Отключение завершит сессии участника и снимет его резерв задания</p>", "Сохранить", async form => {
      await mutate("/team/" + user.id, {name: form.get("name"), role: user.role, active: form.get("active") === "true"}, "PUT");
      notice("Доступ обновлён");
      await refresh();
    });
  });
}
function settings(pane, directions, refresh) {
  pane.innerHTML = head("settings", "Направления для заказов и листов импорта",
    button("Новое направление", 'id="new-direction"', "primary", "plus")) +
    table(["Направление", "Состояние", ""], directions.map(row => [
      h(row.name), row.active ? "Активно" : "Отключено", button("Редактировать", `data-direction="${row.id}"`)
    ]), "Направлений пока нет");
  const edit = direction => dialog(direction ? "Редактировать направление" : "Новое направление",
    input("name", "Название", direction?.name, 'required maxlength="80"') +
    field("Состояние", `<select name="active"><option value="true">Активно</option>
      <option value="false" ${direction?.active === false ? "selected" : ""}>Отключено</option></select>`), "Сохранить", async form => {
    await mutate(direction ? "/directions/" + direction.id : "/directions",
      {name: form.get("name"), active: form.get("active") === "true"}, direction ? "PUT" : "POST");
    notice("Направление сохранено");
    await refresh();
  });
  q("#new-direction", pane).onclick = () => edit(null);
  pane.querySelectorAll("[data-direction]").forEach(node =>
    node.onclick = () => edit(directions.find(row => row.id === Number(node.dataset.direction))));
}
export async function renderPage(pane, view, admin, current) {
  pane.innerHTML = head(view) + '<p class="loading" role="status">Загружаем данные…</p>';
  const refresh = () => { if (current()) return renderPage(pane, view, admin, current); };
  try {
    if (view === "reports") return reporting(pane, current);
    if (view === "import") return importing(pane, current);
    if (view === "ledger" || view === "payouts") {
      const [rows, users] = await Promise.all([api("/ledger"), admin ? api("/team") : []]);
      if (current()) {
        if (view === "payouts" && admin) payouts(pane, users, rows, current);
        else ledger(pane, rows, users, admin, refresh);
      }
    } else if (view === "team") {
      const users = await api("/team");
      if (current()) showTeam(pane, users, refresh);
    } else if (view === "settings") {
      const rows = await api("/directions");
      if (current()) settings(pane, rows, refresh);
    } else if (view === "events") {
      const rows = await api("/events");
      if (current()) pane.innerHTML = head("events", "Последние события · до 250 записей") +
        table(["Дата", "Событие", "Участник", "Заказ", "Подробности"], rows.map(entry => [
          dateTime(entry.created_at), events[entry.action] || h(entry.action), h(entry.actor || "Система"),
          entry.order_id ? "#" + entry.order_id : "—", `<small>${h(entry.detail || "—")}</small>`,
        ]));
    }
  } catch (error) {
    if (current()) pane.innerHTML = head(view) + errorMarkup(error);
  }
}

