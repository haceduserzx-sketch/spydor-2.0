"use strict";
const el = id => document.getElementById(id);
const beta = window.SpydorBeta;
const token = beta ? "" : location.hash.slice(1);
history.replaceState(null, "", "/");
const headers = beta ? {} : { Authorization: "Bearer " + token };
let account, chat, archived = false, reply = null, downloadInfo, confirmation;
let cursor = 0, query = "", working = false, typingAt = 0, newest = true;
const selected = new Set();
let noticeAt = 0;
const report = message => { el("notice").textContent = message; noticeAt = Date.now(); };
const mb = n => (n / 1000000).toLocaleString("ru", {maximumFractionDigits: 3}) + " МБ";

async function api(action, data = {}) {
  const result = await fetch("/select", {method: "POST", cache: "no-store", redirect: "error",
    headers: {...headers, "Content-Type": "application/json"},
    body: JSON.stringify({action, chat, scope:account?.owner, ...data})});
  if (beta && result.status===401) beta.lock();
  if (!result.ok) throw Error("Запрос отклонён. Проверьте доступ, выбранный формат и срок сессии.");
  return result.json();
}
function run(fn) {
  return async () => {
    if (working) return;
    working = true;
    el("app").inert = true;
    report("");
    try { await fn(); }
    catch (error) { report(error.message || "Ошибка соединения"); }
    finally { working = false; el("app").inert = false; }
  };
}
function quota(q) {
  account.quota = q;
  el("quota").textContent = mb(q.used) + " из " + mb(q.limit);
  el("bar").value = q.percent;
  el("usage").textContent = "Архив " + q.percent + "%" + (q.blocked ? " · лимит достигнут" : q.warning ? " · проверьте квоту" : "");
  el("watch").textContent = q.watch.includes(chat) ? "Остановить запись" : "В архив";
}
function dialogs() {
  el("chats").replaceChildren();
  for (const item of account.dialogs) {
    if (item.hidden && !beta?.showHidden) continue;
    if (!item.title.toLowerCase().includes(el("filter").value.toLowerCase())) continue;
    const b = document.createElement("button");
    b.textContent = item.title + " · " + item.id;
    b.setAttribute("aria-current", String(item.id === chat));
    b.onclick = run(async () => {
      const data = await api("open", {chat:item.id});
      chat = item.id;
      newest = true;
      archived = false;
      query = el("query").value = "";
      el("title").textContent = item.title;
      clearDraft();
      el("app").classList.add("open");
      dialogs();
      await render(data);
      beta?.opened(item);
    });
    el("chats").append(b);
  }
}
function resetTicket() {
  downloadInfo = null;
  el("save").hidden = true;
  el("selection").hidden = !selected.size;
  el("export").textContent = "Подготовить (" + selected.size + ")";
}
function clearDraft() {
  el("text").value = el("file").value = "";
  el("kind").hidden = true;
  reply = null;
  el("reply").hidden = true;
}
async function render(data) {
  quota(data.quota);
  cursor = data.before;
  selected.clear();
  resetTicket();
  reply = null;
  el("reply").hidden = true;
  el("empty").hidden = true;
  el("header").hidden = el("tools").hidden = el("feed").hidden = false;
  el("compose").hidden = archived || !account.send;
  el("older").disabled = !cursor;
  el("query").hidden = el("find").hidden = archived;
  el("archive").textContent = archived ? "В диалог" : "Архив";
  const feed = el("feed");
  feed.replaceChildren();
  const ids = [];
  for (const r of data.rows) {
    const row = document.createElement("article");
    feed.append(row);
    if (r.restricted) {
      row.textContent = r.temporary ? "Исчезающее сообщение · сохранение недоступно" : "Материал недоступен";
      continue;
    }
    ids.push(r.id);
    if (r.out) row.className = "mine";
    const body = document.createElement("p");
    body.textContent = (r.reply ? "↪ " + r.reply + "\n" : "") +
      (r.kind === "messageText" ? "" : "📎 " + r.kind.slice(7) + "\n") + r.text;
    const line = document.createElement("div");
    line.className = "line";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.setAttribute("aria-label", "Выбрать " + r.id);
    box.onchange = () => { if (box.checked) selected.add(r.id); else selected.delete(r.id); resetTicket(); };
    const stamp = document.createElement("time");
    stamp.textContent = new Date(r.date*1000).toLocaleString("ru",{dateStyle:"short",timeStyle:"short"});
    line.append(box,stamp);
    if (account.send && !archived) {
      const b = document.createElement("button");
      b.textContent = "Ответить";
      b.onclick = () => {
        reply = r.id;
        el("reply").textContent = "↪ " + (r.text || r.kind).slice(0,45) + " ×";
        el("reply").hidden = false;
        el("text").focus();
      };
      line.append(b);
    }
    row.append(body,line);
    beta?.message(row,r,body,box);
  }
  if (!data.rows.length) feed.textContent = archived ? "Нет доступных записей архива" : "Нет сообщений";
  feed.scrollTop = feed.scrollHeight;
  if (!archived && !query && ids.length && document.visibilityState === "visible") {
    await api("read",{ids});
  }
}
async function load(before = 0) {
  const result = await api("history", {before, query, archive: archived});
  newest = before === 0;
  await render(result);
}
el("filter").oninput = dialogs;
el("back").onclick = () => el("app").classList.remove("open");
el("archive").onclick = run(async () => {
  const result = await api("history", {archive:!archived});
  archived = !archived;
  newest = true;
  el("query").value = query = "";
  await render(result);
});
el("watch").onclick = run(async () => {
  const enabled = !account.quota.watch.includes(chat);
  quota(await api("watch",{enabled}));
  report(enabled ? "Запись включена для новых сообщений. Вне интерфейса запустите monitor." : "Запись остановлена. Архив сохранён.");
});
el("refresh").onclick = el("latest").onclick = run(() => load());
el("older").onclick = run(() => load(cursor));
el("find").onclick = run(async () => { query = el("query").value.trim(); await load(); });
el("query").onkeydown = e => { if (e.key === "Enter") el("find").click(); };
el("reply").onclick = () => { reply = null; el("reply").hidden = true; };
el("format").onchange = resetTicket;
el("export").onclick = run(async () => {
  resetTicket();
  const result = await api("export",{ids:[...selected],format:el("format").value});
  const url = new URL(result.file.url);
  if (url.origin !== location.origin || !url.pathname.startsWith("/d/")) throw Error("Неверная ссылка");
  downloadInfo = result.file;
  el("save").hidden = false;
  report("Пропущено сообщений — " + result.skipped + ". Недоступно вложений — " + result.missing + ".");
});
el("save").onclick = () => download(downloadInfo,beta ? null : window.Telegram?.WebApp,file => {
  const a = document.createElement("a");
  a.href = file.url; a.download = file.file_name; a.click();
},report);
el("file").onchange = () => {
  el("kind").hidden = !el("file").files.length;
  el("kind").value = "document";
};
el("text").oninput = () => {
  if (Date.now() - typingAt > 4500 && el("text").value) {
    typingAt = Date.now();
    api("typing").catch(() => report("Не удалось передать статус набора"));
  }
};
el("prepare").onclick = run(async () => {
  await api("cancel");
  let upload;
  const file = el("file").files[0];
  if (file) {
    const ext = file.name.split(".").pop().toLowerCase();
    const res = beta ? await beta.upload(file,ext) : await fetch("/upload",{method:"POST",redirect:"error",body:file,
      headers:{...headers,"X-Extension":/^[a-z0-9]{1,10}$/.test(ext)?ext:"bin"}});
    if (!res.ok) throw Error("Файл не загружен. Предел стенда 500 МБ.");
    upload = (await res.json()).upload;
  }
  const d = await api("prepare",{upload,kind:el("kind").value,text:el("text").value,reply});
  confirmation = d.token;
  el("summary").textContent = (account.demo ? "Тест без отправки" : "От аккаунта " + account.owner) +
    "\nПолучатель — " + d.title + " (" + d.chat + ")" +
    (d.reply ? "\nОтвет на " + d.reply : "") +
    (file ? "\n" + file.name + " · " + mb(d.bytes) + " · " + d.type.slice(12) : "") +
    "\n\n" + d.text;
  el("confirm").showModal();
});
el("confirm").oncancel = event => { event.preventDefault(); el("cancel").click(); };
el("cancel").onclick = run(async () => {
  el("confirm").close(); confirmation = null;
  await api("cancel");
});
el("send").onclick = run(async () => {
  el("confirm").close();
  const ticket = confirmation;
  confirmation = null;
  let result;
  try { result = await api("confirm",{token:ticket}); }
  catch { result = {state:"unknown"}; }
  if (result.state === "unknown") {
    account.send = false;
    el("compose").hidden = true;
    report("Результат неизвестен. Сверьте диалог в Telegram перед новой отправкой.");
    return;
  }
  if (result.state !== "sent") { report("Сообщение не отправлено"); return; }
  clearDraft();
  query = el("query").value = "";
  await load();
  report(account.demo ? "Тест сохранён в памяти демо" : "Отправку подтвердил Telegram");
});
run(async () => {
  if (beta) await beta.login();
  account = await api("list");
  el("account").textContent = account.demo ? "Демо · без сети Telegram" : "Аккаунт " + account.owner;
  dialogs(); quota(account.quota);
  beta?.ready();
  window.Telegram?.WebApp?.ready?.();
})().then(() => { if (!account) el("account").textContent = "Сессия недоступна"; });

// Не сдвигать историю и не сбрасывать выбор при просмотре ранних сообщений.
setInterval(() => {
  const feed = el("feed");
  if (!chat || !newest || archived || query || working || confirmation || selected.size || document.querySelector("dialog[open], audio[data-playing], video[data-playing]") ||
      document.visibilityState !== "visible" || !feed.offsetHeight || reply ||
      el("text").value || el("file").files.length || (el("notice").textContent && Date.now()-noticeAt < 30000) ||
      feed.scrollHeight - feed.scrollTop - feed.clientHeight > 20) return;
  run(() => load())();
}, 20000);
