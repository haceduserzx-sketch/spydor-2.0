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
const report = message => {
  const notice = el("notice");
  if (!notice) return;
  notice.textContent = message;
  const side = el("sideNotice");
  if (side) side.textContent = message;
  noticeAt = Date.now();
};
const mb = n => (n / 1000000).toLocaleString("ru", {maximumFractionDigits: 3}) + " МБ";

async function api(action, data = {}) {
  const owner = account?.owner;
  const result = await fetch("/select", {method: "POST", cache: "no-store", redirect: "error",
    headers: {...headers, "Content-Type": "application/json"},
    body: JSON.stringify({action, chat, scope:owner, account_id:beta ? owner : undefined, ...data})});
  if (beta && result.status===401) beta.lock();
  const value = await result.json().catch(() => null);
  if (owner !== account?.owner) throw Error("Аккаунт изменился. Откройте данные заново.");
  if (!result.ok || !value || ["error","todo"].includes(value.status)) {
    const message = value?.message || "Запрос отклонён. Проверьте доступ, формат и срок сессии.";
    const error = Error((value?.status === "todo" ? "TODO · " : "") + message);
    error.code = value?.error;
    throw error;
  }
  return value;
}
function run(fn) {
  return async () => {
    if (working) return;
    working = true;
    el("app").inert = true;
    report("");
    try { await fn(); }
    catch (error) { report(error.message || "Ошибка соединения"); }
    finally { working = false; if(el("app")) el("app").inert = false; }
  };
}
function quota(q) {
  account.quota = q;
  el("quota").textContent = mb(q.used) + " из " + mb(q.limit);
  el("bar").value = q.percent;
  el("usage").textContent = "Архив " + q.percent + "%" + (q.blocked ? " · лимит достигнут" : q.warning ? " · проверьте квоту" : "");
  el("watch").textContent = q.watch.includes(chat) ? "Остановить" : "В архив";
  el("watch").setAttribute("aria-label",q.watch.includes(chat) ? "Остановить запись в архив" : "В архив");
  el("watch").setAttribute("aria-pressed",String(q.watch.includes(chat)));
  document.querySelectorAll("#chats .recording").forEach(item => {
    item.hidden = !q.watch.includes(Number(item.dataset.chat));
  });
}
function dialogs() {
  el("chats").replaceChildren();
  const filter = el("filter").value.trim().toLocaleLowerCase();
  for (const item of account.dialogs) {
    if (item.hidden && !beta?.showHidden) continue;
    if (![item.title,item.original,item.id].some(value=>String(value??"").toLocaleLowerCase().includes(filter))) continue;
    const b = document.createElement("button");
    const icon = document.createElement("span");
    icon.className = "initials";
    icon.setAttribute("aria-hidden","true");
    icon.textContent = item.title.trim().split(/\s+/).slice(0,2).map(s=>Array.from(s)[0]).join("").toUpperCase();
    icon.style.background = ["#1871be","#15806c","#8354ba","#ac4e77","#95601c"][Math.abs(item.id)%5];
    const info = document.createElement("span");
    info.className = "chatInfo";
    const label = document.createElement("strong");
    label.textContent = item.title;
    const subtitle = document.createElement("small");
    const kind = {private:"Диалог",group:"Группа",channel:"Канал"}[item.kind] || "Чат";
    subtitle.textContent = (item.hidden?"Скрыт · ":"") + kind + " · " + item.id;
    info.append(label,subtitle);
    const mark = document.createElement("span");
    mark.className = "recording"; mark.dataset.chat = item.id;
    mark.hidden = !account.quota.watch.includes(item.id);
    mark.textContent = "● Архив";
    b.append(icon,info,mark);
    b.setAttribute("aria-current", String(item.id === chat));
    b.onclick = run(async () => {
      const data = await api("open", {chat:item.id});
      chat = item.id;
      newest = true;
      archived = false;
      query = el("query").value = "";
      const title=document.createElement("span");
      title.textContent=item.title;
      el("title").replaceChildren(title);
      clearDraft();
      el("app").classList.add("open");
      dialogs();
      await render(data);
      beta?.opened(item);
    });
    el("chats").append(b);
  }
  if (!el("chats").childElementCount) el("chats").textContent = filter ? "Чаты не найдены" : "Нет доступных чатов";
}
function resetTicket() {
  downloadInfo = null;
  el("save").hidden = true;
  el("selection").hidden = !selected.size;
  el("export").textContent = "Подготовить (" + selected.size + ")";
}
function clearDraft() {
  el("text").value = el("file").value = "";
  el("text").style.height = "";
  updateAttachment();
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
  el("query").hidden = el("find").hidden = archived && !beta;
  el("query").placeholder = archived ? "Поиск в архиве" : "Поиск в чате";
  el("archive").textContent = archived ? "В диалог" : "Архив";
  el("archive").setAttribute("aria-pressed",String(archived));
  const feed = el("feed");
  feed.replaceChildren();
  const ids = [];
  let day;
  for (const r of data.rows) {
    const sent = new Date(r.date*1000);
    if (r.date && day !== sent.toDateString()) {
      day = sent.toDateString();
      const label = document.createElement("small");
      label.className = "day";
      label.textContent = sent.toLocaleDateString("ru",{day:"numeric",month:"long",year:"numeric"});
      feed.append(label);
    }
    const row = document.createElement("article");
    feed.append(row);
    if (r.restricted) {
      row.textContent = r.message || (r.temporary ? "Исчезающее сообщение · сохранение недоступно" : "Материал недоступен");
      row.className="restricted";
      continue;
    }
    row.dataset.mid=r.id;
    if(!r.retained) ids.push(r.id);
    if (r.out) row.className = "mine";
    const body = document.createElement("p");
    body.textContent = (r.reply ? "↪ " + r.reply + "\n" : "") +
      (r.kind === "messageText" ? "" : "📎 " + r.kind.slice(7) + "\n") + r.text;
    const line = document.createElement("div");
    line.className = "line meta";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.setAttribute("aria-label", "Выбрать " + r.id);
    box.onchange = () => { if (box.checked) selected.add(r.id); else selected.delete(r.id); resetTicket(); };
    const stamp = document.createElement("time");
    stamp.textContent = sent.toLocaleTimeString("ru",{timeStyle:"short"});
    stamp.title = sent.toLocaleString("ru");
    line.append(box,stamp);
    if (account.send && !archived && !r.retained) {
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
  if (!data.rows.length) feed.textContent = query ? "По запросу ничего не найдено" : archived ? "Нет доступных записей архива" : "Нет сообщений";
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
el("back").onclick = () => {
  el("app").classList.remove("open");
  beta?.back();
};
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
  const retained=account.dialogs.find(item=>item.id===chat)?.retained_allowed;
  report(enabled ? (beta ? "Новые разрешённые сообщения будут добавляться в архив."+(retained?" Согласованные копии сохранятся после удаления в Telegram.":"") : "Запись включена для новых сообщений. Вне интерфейса запустите monitor.") : "Запись остановлена. Архив сохранён.");
});
el("refresh").onclick = el("latest").onclick = run(() => load());
el("older").onclick = run(() => load(cursor));
el("find").onclick = run(async () => {
  const value = el("query").value.trim();
  const result = await api("history", {query:value,archive:archived});
  newest=true; query=value;
  await render(result);
});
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
function updateAttachment() {
  el("clip").value="";
  el("clipPicker").hidden=true;
  const file=el("file").files[0];
  const ext=file?.name.split(".").pop().toLowerCase();
  el("kind").hidden = el("attachment").hidden = !file;
  el("chosen").textContent = file ? file.name+" · "+mb(file.size) : "";
  el("kind").value = {jpg:"photo",jpeg:"photo",png:"photo",mp4:"video",gif:"animation",ogg:"voice",oga:"voice",opus:"voice",mp3:"audio",m4a:"audio",flac:"audio",tgs:"sticker"}[ext] || "document";
  el("text").placeholder = file ? "Подпись к вложению" : "Сообщение";
}
el("file").onchange=updateAttachment;
if(beta)el("kind").add(new Option("Live Photo","live_photo"));
el("kind").onchange=()=>{
  el("clipPicker").hidden=el("kind").value!=="live_photo";
  if(el("clipPicker").hidden)el("clip").value="";
};
el("clearFile").onclick=()=>{el("file").value="";updateAttachment();};
el("text").oninput = () => {
  el("text").style.height="auto";
  el("text").style.height=el("text").scrollHeight+"px";
  if (Date.now() - typingAt > 4500 && el("text").value) {
    typingAt = Date.now();
    api("typing").catch(() => report("Не удалось передать статус набора"));
  }
};
el("prepare").onclick = run(async () => {
  const file = el("file").files[0];
  const text = el("text").value;
  const kind = el("kind").value;
  const clip=kind==="live_photo"?el("clip").files[0]:null;
  if(kind==="live_photo"&&(!file||!clip))throw Error("Для Live Photo выберите фотографию и видео.");
  if((file?.size||0)+(clip?.size||0)>500000000)throw Error("Вложение превышает 500 МБ.");
  if (!file && !text.trim()) throw Error("Введите сообщение или прикрепите файл.");
  if (file && text.length>1024) throw Error("Подпись ограничена 1024 символами.");
  if (file && ["round","sticker"].includes(kind) && text) throw Error("Уберите подпись для кружка или стикера.");
  await api("cancel");
  let upload,live_upload;
  if (file) {
    const ext = file.name.split(".").pop().toLowerCase();
    const res = beta ? await beta.upload(file,ext) : await fetch("/upload",{method:"POST",redirect:"error",body:file,
      headers:{...headers,"X-Extension":/^[a-z0-9]{1,10}$/.test(ext)?ext:"bin"}});
    if (!res.ok) throw Error(res.message || "Файл не загружен. Проверьте соединение и размер файла до 500 МБ.");
    upload = (await res.json()).upload;
    if(clip){
      try{
        const second=await beta.upload(clip,clip.name.split(".").pop().toLowerCase(),upload);
        if(!second.ok)throw Error(second.message||"Не удалось загрузить видео Live Photo.");
        live_upload=(await second.json()).upload;
      }catch(error){await api("cancel").catch(()=>{});throw error;}
    }
  }
  const d = await api("prepare",{upload,live_upload,kind,text,reply});
  confirmation = d.token;
  el("summary").textContent = (account.demo ? "Тест без отправки" : "От аккаунта " + account.owner) +
    "\nПолучатель — " + d.title + " (" + d.chat + ")" +
    (d.reply ? "\nОтвет на " + d.reply : "") +
    (file ? "\n" + file.name + (clip?" + "+clip.name:"") + " · " + mb(d.bytes) + " · " + (clip?"Live Photo":d.type.slice(12)) : "") +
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
})().then(() => { if (!account && el("account")) el("account").textContent = el("notice").textContent || "Сессия недоступна"; });

// Не сдвигать историю и не сбрасывать выбор при просмотре ранних сообщений.
setInterval(() => {
  const feed = el("feed");
  if (!feed || !chat || !newest || archived || query || working || confirmation || selected.size || document.querySelector("dialog[open], audio[data-playing], video[data-playing]") ||
      document.visibilityState !== "visible" || !feed.offsetHeight || reply ||
      el("text").value || el("file").files.length || (el("notice").textContent && Date.now()-noticeAt < 30000) ||
      feed.scrollHeight - feed.scrollTop - feed.clientHeight > 20) return;
  run(() => load())();
}, 20000);
