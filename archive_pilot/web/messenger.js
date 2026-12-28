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
  clearTimeout(clearNotice);
  if(message)clearNotice=setTimeout(()=>{if(el("notice"))el("notice").textContent="";},6500);
};
let clearNotice;
const mb = n => (n / 1000000).toLocaleString("ru", {maximumFractionDigits: 3}) + " МБ";
const capacity = n => n===1_000_000_000 ? "1 ГБ" : mb(n);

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
  el("quota").textContent = mb(q.used) + " из " + capacity(q.limit);
  el("bar").value = q.percent;
  el("usage").textContent = "Архив " + q.percent + "%" + (q.blocked ? " · лимит достигнут" : q.warning ? " · проверьте квоту" : "");
  el("watch").textContent = q.watch.includes(chat) ? "Остановить" : "В архив";
  el("watch").setAttribute("aria-label",q.watch.includes(chat) ? "Остановить запись в архив" : "В архив");
  el("watch").setAttribute("aria-pressed",String(q.watch.includes(chat)));
  document.querySelectorAll("#chats .recording").forEach(item => {
    item.hidden = !q.watch.includes(Number(item.dataset.chat));
  });
}
function initials(title){
  return title.trim().split(/\s+/).slice(0,2).map(s=>Array.from(s)[0]).join("").toUpperCase() || "?";
}
const selectedChat=()=>account?.dialogs.find(item=>item.id===chat);
function showIdentity(item){
  const name=document.createElement("span");
  name.textContent=item.title;
  el("title").replaceChildren(name);
  if(item.muted)el("title").insertAdjacentHTML("beforeend",'<svg aria-hidden="true" viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5V3.9L7.3 8H4v8h3.3l4.7 4.1V11M16.5 7.5q2.5 1.5 2 5M3 3l18 18"/></svg>');
  const portrait=document.createElement("span");
  portrait.className="initials";
  portrait.textContent=initials(item.title);
  el("contextMenu").replaceChildren(portrait);
  const unread=account.dialogs.reduce((sum,d)=>sum+(d.id!==chat&&!d.hidden?d.unread||0:0),0);
  el("unread").textContent=unread ? (unread>999?"999+":unread) : "";
  el("statusLine").textContent=item.status || ({group:"группа",channel:"канал"}[item.kind] || "личный чат");
}
function options(open){
  el("chatOptions").hidden=!open;
  el("chatInfo").setAttribute("aria-expanded",String(open));
}
el("chatInfo").onclick=()=>options(el("chatOptions").hidden);
el("contextMenu").onclick=()=>options(el("chatOptions").hidden);
const latest=()=>{
  const feed=el("feed");
  el("latest").hidden=newest && feed.scrollHeight-feed.scrollTop-feed.clientHeight<86;
};
let atEnd=true;
el("feed").addEventListener("scroll",()=>{
  const feed=el("feed");
  if(feed.offsetHeight)atEnd=nearEnd(feed);
  latest();
},{passive:true});
el("returnLive").onclick=run(async()=>{
  if(archived){archived=false;el("archive").setAttribute("aria-pressed","false");}
  query=el("query").value="";
  await load();
});
function nearEnd(feed) {return feed.scrollHeight-feed.scrollTop-feed.clientHeight<28;}
function resizeTools(){
  const feed=el("feed");
  if(!feed)return;
  const near=atEnd||nearEnd(feed);
  feed.style.setProperty("--tool-height",el("tools").offsetHeight+"px");
  if(near)feed.scrollTop=feed.scrollHeight;
  latest();
}
new ResizeObserver(resizeTools).observe(el("tools"));
let viewportWidth=0, fullHeight=0;
function resizeWindow(){
  const vp=window.visualViewport;
  if(!vp || Math.abs(vp.scale-1)>.02)return;
  const feed=el("feed");
  if(!feed)return;
  const near=atEnd||nearEnd(feed);
  document.documentElement.style.setProperty("--visible-height",vp.height+"px");
  document.documentElement.style.setProperty("--visible-top",vp.offsetTop+"px");
  if(viewportWidth!==innerWidth) {
    viewportWidth=innerWidth;
    fullHeight=vp.height;
  }
  fullHeight=Math.max(fullHeight,vp.height);
  const typing=document.activeElement?.matches("textarea,input:not([type=file])");
  document.body.classList.toggle("keyboard",vp.height<innerHeight-90 || (typing && vp.height<fullHeight-90));
  if(near)feed.scrollTop=feed.scrollHeight;
  latest();
}
window.visualViewport?.addEventListener("resize",resizeWindow);
window.visualViewport?.addEventListener("scroll",resizeWindow);
window.addEventListener("resize",resizeWindow);
el("text").addEventListener("focus",()=>{el("emojiTray").hidden=true;options(false);resizeWindow();});
el("text").addEventListener("blur",()=>requestAnimationFrame(resizeWindow));
resizeWindow();
function toggleMessage(row){
  const open=!row.classList.contains("active");
  document.querySelectorAll(".msg-row.active").forEach(other=>{
    other.classList.remove("active");
    other.firstElementChild.setAttribute("aria-expanded","false");
  });
  if(open){
    row.classList.add("active");
    row.firstElementChild.setAttribute("aria-expanded","true");
    row.lastElementChild.scrollIntoView({block:"nearest"});
  }
}
function showReply(bubble,r,byId){
  const target=byId.get(r.reply);
  const preview=document.createElement(target?"a":"div");
  preview.className="reply-preview";
  const main=document.createElement("span");main.className="reply-main";
  const name=document.createElement("b"),text=document.createElement("span");
  const peer=selectedChat();
  name.textContent=target?.out?"Вы":target && peer?.kind==="private"?peer.title:
    String(target?.sender||"Ответ на сообщение");
  text.textContent=target ? target.text || [mediaName(target.kind),target.sticker_emoji].filter(Boolean).join(" "):"№ "+r.reply+" · вне страницы";
  main.append(name,text);
  preview.append(main);
  if(target){
    preview.href="#msg-"+target.id;
    preview.onclick=e=>{
      e.preventDefault();
      const node=el("msg-"+target.id);
      if(!node)return;
      node.scrollIntoView({block:"center",behavior:smooth()});
      node.classList.add("flash");
      setTimeout(()=>node.classList.remove("flash"),1100);
    };
  }
  bubble.prepend(preview);
}
function smooth(){
  return matchMedia("(prefers-reduced-motion:reduce)").matches?"auto":"smooth";
}
const mediaName=kind=>({
  messagePhoto:"Фото",messageAnimation:"GIF",messageVideo:"Видео",messageVideoNote:"Кружок",
  messageAudio:"Аудио",messageVoiceNote:"Голосовое сообщение",messageDocument:"Документ",messageSticker:"Стикер"
}[kind]||"Сообщение");
function stampFor(r,sent){
  const stamp=document.createElement("span");stamp.className="meta";
  const time=document.createElement("time");
  time.dateTime=sent.toISOString();
  time.textContent=(r.edited?"изм. ":"")+sent.toLocaleTimeString("ru",{timeStyle:"short"});
  time.title=sent.toLocaleString("ru");
  stamp.append(time);
  if(r.out){
    const read=r.id<=(selectedChat()?.read_until||0);
    stamp.insertAdjacentHTML("beforeend",'<svg class="ticks" width="'+(read?17:11)+'" height="10" viewBox="0 0 '+(read?17:11)+' 10" aria-label="'+
      (read?"прочитано":"отправлено")+'" fill="none" stroke="currentColor" stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round"><path d="M1 5 4 8 10 1.5'+(read?' M6.8 5 9.8 8 16 1.5':'')+'"/></svg>');
  }
  return stamp;
}
function dateName(sent){
  const d=new Date();
  if(sent.toDateString()===d.toDateString())return "Сегодня";
  d.setDate(d.getDate()-1);
  if(sent.toDateString()===d.toDateString())return "Вчера";
  return sent.toLocaleDateString("ru",{day:"numeric",month:"long",year:sent.getFullYear()===new Date().getFullYear()?undefined:"numeric"});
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
    icon.textContent=initials(item.title);
    icon.style.setProperty("--avatar",["#1871be","#15806c","#8354ba","#ac4e77","#95601c"][Math.abs(item.id)%5]);
    if(item.id===account.owner){
      icon.style.setProperty("--avatar","#248de7");
      icon.innerHTML='<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="white" stroke-width="1.7" stroke-linejoin="round"><path d="M5 5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16l-7-5-7 5Z"/></svg>';
    }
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
    if(item.unread){const count=document.createElement("span");count.className="unread";count.textContent=item.unread;b.append(count);}
    b.setAttribute("aria-current", String(item.id === chat));
    b.onclick = run(async () => {
      const data = await api("open", {chat:item.id});
      chat = item.id;
      newest = true;
      archived = false;
      query = el("query").value = "";
      item.unread=0;
      showIdentity(item);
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
  stopRecording(false);
  el("emojiTray").hidden=true;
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
  const byId=new Map(data.rows.filter(r=>!r.restricted).map(r=>[r.id,r]));
  const item=selectedChat();
  options(false);
  el("returnLive").hidden=!(archived||query);
  el("returnLive").textContent=archived?"Архив · Вернуться в диалог":"Поиск «"+query+"» · Сбросить";
  beta?.startPage();
  let day;
  for (const r of data.rows) {
    const sent = new Date(r.date*1000);
    if (r.date && day !== sent.toDateString()) {
      day = sent.toDateString();
      const label = document.createElement("small");
      label.className = "day";
      label.textContent = dateName(sent);
      label.title=sent.toLocaleDateString("ru");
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
    row.id="msg-"+r.id;
    if(!r.retained) ids.push(r.id);
    row.className="msg-row "+(r.out?"out mine":"in");
    const bubble = document.createElement("div");
    bubble.className="bubble";
    bubble.tabIndex=0;
    bubble.setAttribute("aria-expanded","false");
    bubble.setAttribute("aria-label","Сообщение. Открыть действия");
    bubble.onclick=e=>{
      if(!e.target.closest("a,button,input,video,audio,.spoiler")&&!window.getSelection()?.toString())toggleMessage(row);
    };
    bubble.onkeydown=e=>{
      if(e.target===bubble && ["Enter"," "].includes(e.key)){e.preventDefault();toggleMessage(row);}
    };
    const body = document.createElement("div");
    body.className="text";
    body.textContent = (r.kind === "messageText" ? "" : mediaName(r.kind) + "\n") + r.text;
    const line = document.createElement("div");
    line.className = "controls";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.setAttribute("aria-label", "Выбрать " + r.id);
    box.onchange = () => {
      if (box.checked) selected.add(r.id); else selected.delete(r.id);
      row.classList.toggle("selecting",box.checked);resetTicket();
    };
    if(!r.retained&&!account.readonly){
      const label=document.createElement("label");
      label.append(box,"Выбрать");
      line.append(label);
    }
    if (account.send && !archived && !r.retained) {
      const b = document.createElement("button");
      b.textContent = "Ответить";
      b.onclick = () => {
        reply = r.id;
        el("reply").textContent = "↪ " + (r.text || mediaName(r.kind)).slice(0,45) + " ×";
        el("reply").hidden = false;
        row.classList.remove("active");
        el("text").focus();
      };
      line.append(b);
    }
    row.append(bubble,line);
    if(r.reply)showReply(bubble,r,byId);
    bubble.append(body);
    beta?.message(bubble,r,body,box,line,item);
    bubble.append(stampFor(r,sent));
  }
  if (!data.rows.length) feed.textContent = query ? "По запросу ничего не найдено" : archived ? "Нет доступных записей архива" : "Нет сообщений";
  atEnd=true;
  resizeTools();
  feed.scrollTop=feed.scrollHeight;
  latest();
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
  stopRecording(false);
  options(false);
  el("app").classList.remove("open");
  beta?.back();
};
el("archive").onclick = run(async () => {
  stopRecording(false);
  const result = await api("history", {archive:!archived});
  archived = !archived;
  newest = true;
  el("query").value = query = "";
  await render(result);
});
el("watch").onclick = run(async () => {
  const enabled = !account.quota.watch.includes(chat);
  quota(await api("watch",{enabled}));
  options(false);
  const retained=account.dialogs.find(item=>item.id===chat)?.retained_allowed;
  report(enabled ? (beta ? "Новые разрешённые сообщения будут добавляться в архив."+(retained?" Согласованные копии сохранятся после удаления в Telegram.":"") : "Запись включена для новых сообщений. Вне интерфейса запустите monitor.") : "Запись остановлена. Архив сохранён.");
});
el("refresh").onclick = run(() => load());
el("latest").onclick=run(async()=>{
  const feed=el("feed");
  if(!newest)await load();
  feed.scrollTo({top:feed.scrollHeight,behavior:smooth()});
});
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
  showSend();
}
el("file").onchange=updateAttachment;
if(beta)el("kind").add(new Option("Live Photo","live_photo"));
el("kind").onchange=()=>{
  el("clipPicker").hidden=el("kind").value!=="live_photo";
  if(el("clipPicker").hidden)el("clip").value="";
};
el("clearFile").onclick=()=>{el("file").value="";updateAttachment();};
el("text").oninput = () => {
  showSend();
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
  if (!feed || !chat || !newest || archived || query || working || confirmation || recording || selected.size ||
      document.querySelector("dialog[open], audio[data-playing], video[data-playing], .msg-row.active, #chatOptions:not([hidden]), #emojiTray:not([hidden])") ||
      document.visibilityState !== "visible" || !feed.offsetHeight || reply ||
      el("text").value || el("file").files.length || (el("notice").textContent && Date.now()-noticeAt < 30000) ||
      feed.scrollHeight - feed.scrollTop - feed.clientHeight > 20) return;
  run(() => load())();
}, 20000);

// Микрофон запускается только по нажатию. Запись проходит обычное подтверждение отправки.
let recording=null, recordEpoch=0;
function showSend(){
  const send=Boolean(el("text").value.trim()||el("file").files.length);
  el("prepare").hidden=!send;
  el("mic").hidden=send;
}
function stopRecording(keep){
  recordEpoch++;
  const current=recording;
  if(!current)return;
  recording=null;
  current.keep=keep;
  clearInterval(current.timer);
  if(current.recorder.state!=="inactive")current.recorder.stop();
  current.stream.getTracks().forEach(track=>track.stop());
  if(el("voiceState"))el("voiceState").hidden=true;
}
el("mic").onclick=async()=>{
  if(working||recording||!account.send||archived)return;
  const epoch=++recordEpoch;
  const owner=account.owner,cid=chat;
  let stream;
  try{
    el("mic").disabled=true;
    if(!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder)throw Error();
    stream=await navigator.mediaDevices.getUserMedia({audio:true});
    if(epoch!==recordEpoch||owner!==account?.owner||cid!==chat||archived||!el("app")?.classList.contains("open")){
      stream.getTracks().forEach(t=>t.stop());return;
    }
    const type=["audio/ogg;codecs=opus","audio/webm;codecs=opus","audio/mp4"].find(m=>MediaRecorder.isTypeSupported(m));
    if(!type)throw Error();
    const recorder=new MediaRecorder(stream,{mimeType:type,audioBitsPerSecond:64000});
    const state=recording={stream,recorder,keep:false,size:0};
    const chunks=[];
    recorder.ondataavailable=event=>{
      state.size+=event.data.size;
      if(state.size>12000000){
        if(recording===state)stopRecording(false);
        state.keep=false;report("Запись слишком большая.");
      }else if(event.data.size)chunks.push(event.data);
    };
    recorder.onerror=()=>{if(recording===state)stopRecording(false);report("Ошибка записи.");};
    recorder.onstop=()=>{
      if(recording===state)stopRecording(false);
      if(!state.keep||owner!==account?.owner||cid!==chat||!el("file")||epoch+1!==recordEpoch)return;
      if(!state.size)return report("Запись пуста. Попробуйте ещё раз.");
      try {
        const ext=type.includes("mp4")?"m4a":type.includes("ogg")?"ogg":"webm";
        const dt=new DataTransfer();
        dt.items.add(new File(chunks, "voice."+ext,{type}));
        el("file").files=dt.files;
        updateAttachment();
        el("kind").value="voice";
      }catch{report("WebView не может прикрепить запись. Используйте скрепку.");}
    };
    recorder.start(500);
    el("emojiTray").hidden=true;
    el("voiceState").hidden=false;
    el("elapsed").textContent="0:00";
    const start=Date.now();
    state.timer=setInterval(()=>{
      const seconds=Math.floor((Date.now()-start)/1000);
      if(seconds>=120){stopRecording(true);return;}
      el("elapsed").textContent=Math.floor(seconds/60)+":"+String(seconds%60).padStart(2,"0");
    },250);
  }catch{
    if(recording)stopRecording(false);
    stream?.getTracks().forEach(t=>t.stop());
    report("Микрофон недоступен. Разрешите запись или прикрепите аудио.");
  }finally{if(el("mic"))el("mic").disabled=false;}
};
el("dropVoice").onclick=()=>stopRecording(false);
el("stopVoice").onclick=()=>stopRecording(true);
window.addEventListener("pagehide",()=>stopRecording(false));
document.addEventListener("visibilitychange",()=>{if(document.hidden)stopRecording(false);});
el("stickers").onclick=()=>{
  const tray=el("emojiTray");
  if(!tray.childElementCount){
    for(const emoji of ["😀","🥰","🤝","😉","👍","❤️","😂","✨","🤔","🔥","😄","🌙"]){
      const b=document.createElement("button");b.textContent=emoji;
      b.onclick=()=>{
        const t=el("text");
        if(t.value.length+emoji.length>t.maxLength)return;
        t.setRangeText(emoji,t.selectionStart,t.selectionEnd,"end");
        t.dispatchEvent(new Event("input"));
      };
      tray.append(b);
    }
    const label=document.createElement("label");
    label.htmlFor="file";label.textContent="Прикрепить стикер";
    label.onclick=()=>tray.hidden=true;
    tray.append(label);
  }
  tray.hidden=!tray.hidden;
};
document.addEventListener("keydown",event=>{
  if(event.key!=="Escape"||document.querySelector("dialog[open]"))return;
  options(false);
  el("emojiTray").hidden=true;
  stopRecording(false);
  document.querySelectorAll(".msg-row.active").forEach(row=>row.classList.remove("active"));
});
