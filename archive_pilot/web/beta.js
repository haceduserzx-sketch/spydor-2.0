"use strict";
// Подключается только закрытой точкой входа. Устойчивые данные и права хранятся на сервере.
window.SpydorBeta = (() => {
  const panel = document.createElement("dialog");
  panel.id="sheet";
  const style = document.createElement("style");
  style.textContent = [
    "body{padding:0;overscroll-behavior:none}main,section,aside{max-height:var(--tg-viewport-stable-height,100dvh)}",
    "header,aside{padding-top:max(12px,env(safe-area-inset-top),var(--tg-content-safe-area-inset-top,0px))}",
    "footer,aside,#sheet{padding-bottom:max(16px,env(safe-area-inset-bottom))}",
    "body[data-theme=light]{--bg:#e4f0f5;--panel:#fff;--fg:#15293e;--muted:#4f6578;--soft:#eff4f7;--out:#d5f6e1;--line:#cedee6;color-scheme:light}",
    "body[data-theme=dark]{--bg:#0d1a27;--panel:#182b3e;--fg:#e9f2fe;--muted:#adc4d9;--soft:#243c54;--out:#1c524d;--line:#29445d;color-scheme:dark}",
    "#sheet{max-height:85dvh;overflow:auto;width:min(510px,96vw)}#sheet>div{display:grid;gap:12px}",
    "#sheet label{display:grid;gap:5px;font-weight:550}#sheet input,#sheet select{width:100%}#sheet input[type=checkbox]{width:21px}",
    "#sheet .line{justify-content:space-between}#sheet pre{padding:12px;border-radius:12px;background:var(--soft);overflow-wrap:anywhere;white-space:pre-wrap}#sheet>div>*{min-width:0;overflow-wrap:anywhere}",
    ".betaTabs{display:flex;gap:6px;flex-wrap:wrap}.betaTabs button{flex:1}.betaTabs button,#sheet button{min-height:44px}",
    ".portrait{width:32px;height:32px;border-radius:50%;object-fit:cover}.preview{max-width:100%;max-height:44vh;border-radius:12px;display:block;margin:8px 0}",
    "article a,#sheet a{color:inherit;text-decoration:underline}article .spoiler{background:var(--fg);color:transparent}article .spoiler:active{color:var(--fg);background:var(--soft)}",
    "article blockquote{margin:4px;padding-left:9px;border-left:3px solid var(--accent)}article pre{white-space:pre-wrap}",
    "article .line button{padding:7px;min-height:36px}.warn{color:var(--fg);border:1px solid #d87845;padding:10px;border-radius:12px}",
    "button,input,textarea,select{touch-action:manipulation}h2{overflow-wrap:anywhere}",
    "@media(max-width:720px){input,textarea,select{font-size:16px}button{min-height:40px}#compose .line{display:flex}#file{width:120px}footer{max-height:40dvh;overflow:auto}#feed{min-height:100px}#sheet{margin:auto auto 0;border-radius:22px 22px 0 0;width:100vw}#header{max-height:37dvh;overflow:auto}}"
  ].join("\n");
  document.head.append(style);
  document.body.append(panel);
  const node=(tag,text,cls) => {
    const n=document.createElement(tag);
    if(text!=null)n.textContent=text;
    if(cls)n.className=cls;
    return n;
  };
  const error=node("p","","warn");
  error.hidden=true;
  const content=node("div");
  const controls=node("div",null,"line");
  const title=node("h2");
  const btn=(label,fn,cls) => {
    const b=node("button",label,cls);
    b.type="button";
    b.onclick=async()=>{
      if(b.disabled)return;
      error.hidden=true;
      b.disabled=true;
      try{await fn();}
      catch(e){
        const msg=e.message||"Не удалось выполнить действие";
        if(panel.open){error.textContent=msg;error.hidden=false;panel.scrollTop=0;}
        else report(msg);
      }finally{b.disabled=false;}
    };
    return b;
  };
  controls.append(title,btn("Закрыть",()=>panel.close()));
  panel.append(controls,error,content);
  let page=0,hidden=false;
  const sheet=(text,...children)=>{
    page++;
    title.textContent=text;
    error.hidden=true;
    content.replaceChildren(...children);
    if(!panel.open)panel.showModal();
    panel.scrollTop=0;
    return page;
  };
  const row=(...children)=>{const r=node("div",null,"line");r.append(...children);return r;};
  const field=(label,control)=>{const f=node("label",label);f.append(control);return f;};
  function input(type,value=""){
    const i=node("input");i.type=type;i.value=value;return i;
  }
  function select(options,value){
    const s=node("select");
    for(const [key,text] of Object.entries(options))s.add(new Option(text,key));
    if(value!=null)s.value=String(value);
    return s;
  }
  function link(file,text="Скачать"){
    const url=new URL(file.url);
    if(url.origin!==location.origin||!url.pathname.startsWith("/d/"))throw Error("Некорректный адрес");
    const a=node("a",text);a.href=url.href;a.download=file.file_name;return a;
  }
  function lock(){
    if(panel.open)panel.close();
    document.body.replaceChildren(node("p","Доступ завершён. Откройте приложение заново.","warn"));
    window.Telegram?.WebApp?.close?.();
    throw Error("Доступ завершён");
  }
  async function login(){
    const tg=window.Telegram?.WebApp;
    if(!tg?.initData)throw Error("Откройте приложение из тестового бота");
    const result=await fetch("/session",{method:"POST",redirect:"error",cache:"no-store",
      headers:{"Content-Type":"application/json"},body:JSON.stringify({initData:tg.initData})});
    if(!result.ok)throw Error("Не удалось подтвердить вход. Запустите Mini App заново.");
    tg.expand?.();
    setInterval(()=>{if(account)api("ping").catch(()=>{});},30000);
    document.addEventListener("visibilitychange",()=>{
      if(document.visibilityState==="visible"&&account)api("ping").catch(()=>{});
    });
  }
  function upload(file,ext){
    return new Promise((resolve,reject)=>{
      const x=new XMLHttpRequest();
      x.open("POST","/upload");
      x.setRequestHeader("X-Extension",/^[a-z0-9]{1,10}$/.test(ext)?ext:"bin");
      x.upload.onprogress=e=>{if(e.lengthComputable)report("Передано на сервер "+Math.round(100*e.loaded/e.total)+"%");};
      x.onload=()=>resolve({ok:x.status===200,json:()=>JSON.parse(x.responseText)});
      x.onerror=x.onabort=()=>reject(Error("Загрузка прервана до отправки"));
      x.send(file);
    });
  }
  const pretty=stamp=>stamp?new Date(stamp*1000).toLocaleString("ru"):"нет";
  const id=()=>crypto.randomUUID();
  async function profile(){
    const {state:s,prices,inbox,orders,used,limit,active,media_bytes,message_bytes,pending_media,disk,quota_blocked}=await api("profile");
    quota({...account.quota,used,limit,percent:Math.floor(100*used/limit),blocked:quota_blocked});
    const theme=select({system:"Системная",light:"Светлая",dark:"Тёмная"},s.theme);
    const setting=async(field,value)=>{await api("settings",{field,value});await profile();};
    const inviter=input("number");
    document.body.dataset.theme=s.theme;
    sheet("Профиль",node("b",account.name+" · "+account.owner),node("p","Архив "+mb(used)+" из "+mb(limit)),
      node("small","Записи "+mb(message_bytes)+" · оригиналы "+mb(media_bytes)+" · ожидают загрузки "+pending_media),
      node("small","Вне квоты на диске · ZIP "+mb(disk.zip_bytes)+" · временные файлы и кэш "+mb(disk.temporary_bytes)),
      btn("Выдача ZIP и подтверждение",deliveries,"primary"),
      node("p","Подписка "+(active?"до "+pretty(s.expires):"не активна")+". Скидка "+s.discount+"%."),
      node("small","В закрытой бете доступны все функции. Тестовые XTR не списываются."),
      row(field("Тема",theme),btn("Применить",()=>setting("theme",theme.value))),
      btn(s.notify?"Выключить уведомления":"Включить уведомления",()=>setting("notify",!s.notify)),
      btn("Уведомления · "+inbox.filter(n=>!n.seen).length,async()=>{
        sheet("Уведомления",...inbox.map(n=>node("p",pretty(n.stamp)+" · "+n.body)),btn("Прочитано",async()=>{await api("seen");await profile();}));
      }));
    if(account.admin)content.append(btn(s.payment_notice?"Отключить отчёты XTR":"Включить отчёты XTR",()=>setting("payment_notice",!s.payment_notice)));
    if(!s.trial)content.append(btn("Проба на 3 дня",async()=>{await api("trial");await profile();}));
    if(!s.referral)content.append(field("ID пригласившего участника",inviter),btn("Применить приглашение",async()=>{
      await api("refer",{inviter:Number(inviter.value)});await profile();
    }));
    content.append(node("h3","Тестовая покупка"));
    for(const [product,offer] of Object.entries(prices)){
      const name=offer.days?offer.days+" дней":mb(offer.volume);
      content.append(btn(name+" · "+offer.stars+" XTR",async()=>{
        const q=await api("quote",{product});
        sheet("Проверка заказа",node("p",name+" · "+q.stars+" XTR. Без списания."),
          btn("Подтвердить тест",async()=>{await api("checkout",{order:q.id,stars:q.stars,sandbox:true,currency:"XTR"});await profile();},"primary"),btn("Назад",profile));
      }));
    }
    for(const order of orders)content.append(node("small",pretty(order.created)+" · "+order.stars+" XTR · "+order.status));
    content.append(btn("Выйти из Mini App",async()=>{await api("logout");lock();}));
  }
  function help(){
    sheet("Справка",node("p","Закрытая бета Spydor использует Telegram API. Только согласованные тестовые чаты. Администратор может проверять сообщения и медиа, вход в диагностику фиксируется."),
      node("p","Выберите диалог. Кнопка «В архив» включает запись новых разрешённых сообщений. «Архив» показывает доступные записи. Для разовой выгрузки отметьте строки или задайте даты в меню чата."),
      node("p","Проверьте получателя перед отправкой. Если результат неизвестен, сверьтесь с Telegram. Не повторяйте отправку вслепую."),
      node("p","У временных материалов нет сохранения. Копии экспорта содержат тестовые данные. Ссылки действуют только в текущем сеансе."));
  }
  async function admin(){
    const stats=await api("members");
    const target=select(Object.fromEntries(stats.members.map(m=>[m.id,String(m.id)])),account.owner);
    sheet("Администрирование",node("p","Всего "+stats.members.length+" · подписки "+stats.active+" · заблокированы "+stats.blocked),
      field("Профиль",target),btn("Открыть профиль",()=>switchTo(Number(target.value))));
    const checks=[];
    for(const m of stats.members){
      const check=input("checkbox");checks.push([m.id,check]);
      content.append(row(check,node("b",m.id+" · "+(m.blocked?"заблокирован":mb(m.used)+" / "+mb(m.limit))),
        btn("Настроить",()=>{
          const op=select({space:"Добавить МБ",days:"Изменить срок в днях (+/−)",discount:"Скидка, %"});
          const amount=input("number"),comment=input("text");
          const manage=async(operation,value)=>{
            await api("manage",{op:operation,value,target:m.id,comment:comment.value,request:id()});await admin();
          };
          sheet("Профиль "+m.id,node("p","Подписка до "+pretty(m.expires)+" · скидка "+m.discount+"%"),
            op,field("Значение",amount),field("Комментарий",comment),
            btn("Применить",()=>{if(!amount.value)throw Error("Введите число");return manage(op.value,Number(amount.value));},"primary"));
          if(m.id!==account.actor)content.append(btn(m.blocked?"Вернуть доступ":"Отозвать доступ",()=>manage("block",!m.blocked)));
        })));
    }
    const group=select({selected:"Отмеченные",all:"Все",active:"С подпиской",expired:"Без подписки"});
    const note=node("textarea");note.maxLength=1000;
    content.append(field("Уведомление в приложении",note),group,btn("Разослать",async()=>{
      const result=await api("broadcast",{group:group.value,ids:checks.filter(v=>v[1].checked).map(v=>v[0]),message:note.value,request:id()});
      sheet("Уведомление",node("p","Получателей — "+result.delivered));
    }));
  }
  async function switchTo(target){
    await api("switch",{target});
    panel.close();
    chat=undefined;account=undefined;
    el("app").classList.remove("open");
    el("header").hidden=el("tools").hidden=el("feed").hidden=true;
    el("feed").replaceChildren();el("chats").replaceChildren();
    el("empty").hidden=false;
    el("filter").value=""; el("title").textContent="";
    clearDraft();selected.clear();resetTicket();report("");
    account=await api("list");
    ready();dialogs();quota(account.quota);
  }
  function ready(){
    el("account").textContent=(account.readonly?"Диагностика · ":"")+account.name+" · "+account.owner;
    document.getElementById("betaMenu")?.remove();
    const tabs=node("div",null,"betaTabs");tabs.id="betaMenu";
    if(!account.readonly)tabs.append(btn("Профиль",profile));
    tabs.append(btn("Справка",help),btn("Скрытые",()=>{hidden=!hidden;dialogs();}));
    if(account.admin)tabs.append(btn("Админ",admin));
    if(account.readonly)tabs.append(btn("Мой аккаунт",()=>switchTo(account.actor),"primary"));
    el("account").after(tabs);
    el("watch").hidden=account.readonly;
    if(!account.readonly)api("profile").then(info=>{
      document.body.dataset.theme=info.state.theme;
      if(info.inbox.some(n=>!n.seen))tabs.firstChild.textContent="Профиль •";
    }).catch(()=>{});
  }
  function opened(item){
    document.getElementById("contextMenu")?.remove();
    const menu=btn("•••",()=>chatMenu(item));
    menu.id="contextMenu"; menu.setAttribute("aria-label","Меню чата");
    if(!account.readonly)el("title").after(menu);
    const current=chat;
    api("avatar").then(data=>{
      if(current===chat&&data.url){
        const img=node("img",null,"portrait");img.src=data.url;img.alt="";
        el("title").prepend(img);
      }
    }).catch(()=>{});
    if(account.readonly)report("Диагностика · только чтение");
  }
  async function chatMenu(item){
    const title=input("text",item.title);title.maxLength=70;
    const change=async hide=>{await api("alias",{title:title.value,hidden:hide});account=await api("list");dialogs();panel.close();
      el("title").textContent=title.value||item.original;
      if(hide)el("app").classList.remove("open");};
    sheet("Диалог "+item.id,field("Локальное имя",title),row(btn("Сохранить",()=>change(false)),btn(item.hidden?"Показать":"Скрыть",()=>change(!item.hidden))),
      btn("Вернуть все имена и видимость",async()=>{await api("reset");account=await api("list");dialogs();panel.close();}),
      btn("Экспорт по датам или выбору",planner,"primary"),btn("Состояние и повтор выгрузки",job),
      btn("Снимок всего архива",()=>snapshot()),btn("Ранее выданные копии",copies),btn("Удалить записи этого чата",async()=>{
        const res=await api("forget");
        sheet("Удаление данных",node("p","Удалить записи и прекратить наблюдение для "+item.original+"? Это отдельный запрос удаления без выгрузки. Сообщения в Telegram останутся."),
          btn("Подтверждаю удаление",async()=>{quota(await api("forget",{confirm:res.challenge}));panel.close();await load();}));
      }));
  }
  async function deliveries(){
    const {items}=await api("deliveries");
    sheet("Выдача ZIP",node("p","Пока вы не подтвердите получение, копия останется на сервере. После подтверждения она удалится через 24 часа. Исходный архив сохраняется."));
    if(!items.length)content.append(node("p","Доступных ZIP нет."));
    for(const entry of items){
      content.append(btn(pretty(entry.created)+" · "+entry.name.slice(0,15)+" · "+mb(entry.size),async()=>{
        const {name,digest}=entry;
        const {file}=await api("redownload",{name});
        sheet("Получение ZIP",node("p",name),link(file,"Скачать ZIP"),node("pre",digest));
        if(entry.expires)content.append(node("p","Доступен до "+pretty(entry.expires)));
        else{
          const hash=input("text");
          content.append(node("p","Сохраните файл и вычислите SHA-256 скачанной копии. Если загрузка прервалась, скачайте ZIP заново."),
            field("SHA-256 полученного ZIP",hash),btn("Подтверждаю получение",async()=>{
              if(hash.value.trim().toLowerCase()!==digest)throw Error("Хеш не совпал. Проверьте скачанный файл.");
              const info=await api("receive",{name,digest});
              sheet("Получение подтверждено",node("p","Серверная копия доступна до "+pretty(info.expires)),btn("К списку ZIP",deliveries));
            },"primary"));
        }
        content.append(btn("Назад",deliveries));
      }),node("small",entry.expires?"До "+pretty(entry.expires):"Ожидает подтверждения"));
    }
  }
  async function copies(){
    const start=input("date"),end=input("date");
    const profileData=await api("profile");
    sheet("Копии архива",node("p","Даты очищенных сообщений в текущем чате. Повторно выдаётся весь снимок, включая другие тестовые диалоги владельца."),
      row(field("С",start),field("По",end)),btn("Поиск по датам",async()=>{
        const info=await api("archives",{start:start.value,end:end.value});
        sheet("Выданные периоды");
        for(const [name,entry] of Object.entries(info.copies)){
          content.append(node("p",entry.days.map(d=>d.date+" · "+d.messages).join(", ")));
          if(entry.available)content.append(btn("Получить "+name.slice(0,15),async()=>{
            const result=await api("copy",{name});
            content.append(link(result.file,"Скачать проверенный снимок"));
          }));else content.append(node("p",entry.offer));
        }
        for(const span of info.without_receipt)content.append(node("p","Нет квитанции за "+span.join(" — ")));
      }),node("small","Последние снимки. Для очистки подходит только текущий неизменённый снимок."));
    for(const entry of profileData.receipts){
      content.append(btn((entry.automatic?"Авто":"Ручной")+" · "+entry.name.slice(0,15)+" · "+mb(entry.size),()=>snapshot(entry.name)));
    }
  }
  async function snapshot(name){
    sheet("Архив",node("p","Собираем и проверяем снимок…"));
    const s=await api(name?"latest":"snapshot",{name});
    const digest=input("text");
    sheet("Проверенный снимок",link(s.file,"Скачать все чаты"),node("p","Сообщений — "+s.messages),
      node("pre",s.sha256),node("p","Не загружено вложений или комплектов — "+s.missing+". Сохраните файл и проверьте его SHA-256. Очистка удалит события и оригиналы профиля. ZIP удалится через 24 часа после первого подтверждения."),
      btn("Подтвердить без очистки",deliveries),
      field("SHA-256 скачанного снимка",digest),btn("Получил ZIP, очистить архив",async()=>{
        if(digest.value.trim().toLowerCase()!==s.sha256)throw Error("Хеш не совпал");
        const r=await api("clean",{name:s.name,digest:s.sha256});
        sheet("Результат",node("p","Удалено событий — "+r.events+". Физическое освобождение места "+(r.space_released?"подтверждено":"не подтверждено")));
        await load();
      }));
  }
  function planner(){
    const start=input("date"),end=input("date"),count=input("number",100),preview=input("checkbox");
    const format=select({both:"HTML + медиа",media:"Оригиналы",html:"HTML",txt:"TXT"},el("format").value);
    const filter=select({all:"Все материалы",text:"Текст",photo:"Фото и Live Photo",video:"Видео и кружки",audio:"Аудио и голосовые",file:"Документы",sticker:"Стикеры",animation:"GIF"});
    sheet("Параметры экспорта",node("p","Отмечено "+selected.size+". Если заданы обе даты, используется весь интервал UTC."),
      row(field("С",start),field("По",end)),format,filter,field("Сообщений в части, 1–150",count),
      row(preview,node("span","Добавить превью M4A и GIF")),
      btn("Рассчитать",async()=>{
        const plan=await api("plan",{ids:[...selected],start:start.value,end:end.value,filter:filter.value,format:format.value,page:Number(count.value),convert:preview.checked});
        const first=input("number",1),last=input("number",plan.parts);
        sheet("План выгрузки",node("p",plan.total+" сообщений · "+plan.parts+" частей · оценка "+mb(plan.estimate)),
          field("Первая часть",first),field("Последняя часть",last),
          btn(plan.boundary?"Выгрузить найденное":"Выгрузить",async()=>{await api("run",{first:Number(first.value),last:Number(last.value),accept_partial:plan.boundary});await job();},"primary"));
        if(plan.boundary)content.prepend(node("p","Telegram повторил границу истории. Полнота диапазона не подтверждена.","warn"));
      },"primary"));
  }
  async function job(){
    const tag=page;
    const state=await api("job");
    if(tag!==page)return;
    const current=sheet("Выгрузка",node("p",state.phase+" · "+(state.done||0)+" / "+(state.total||0)));
    if(state.running){
      const bar=node("progress");bar.max=state.total;bar.value=state.done;
      content.append(bar,btn("Остановить",async()=>{await api("stop");await job();}));
      setTimeout(()=>{if(panel.open&&page===current)job().catch(e=>report(e.message));},1200);
    }
    if(state.retry)content.append(btn("Собрать заново",async()=>{await api("retry");await job();}));
    if(state.file)content.append(link(state.file),node("p","Пропущено "+state.skipped+" · недоступно "+state.missing));
  }
  function message(article,r,body,box){
    if(account.readonly)box.remove();
    if(r.html){
      // HTML уже экранирован рендерером Spydor. В браузере сохраняем только форматирование.
      const doc=new DOMParser().parseFromString(r.html,"text/html");
      for(const tag of Array.from(doc.body.querySelectorAll("*"))){
        if(!["STRONG","EM","U","S","SPAN","BLOCKQUOTE","CODE","PRE","A","BR"].includes(tag.tagName)){
          tag.replaceWith(...tag.childNodes);continue;
        }
        const href=tag.getAttribute("href"),spoiler=tag.classList.contains("spoiler");
        for(const attr of [...tag.attributes])tag.removeAttribute(attr.name);
        if(spoiler)tag.className="spoiler";
        if(tag.tagName==="A"&&/^https?:\/\//i.test(href||"")){tag.href=href;tag.rel="noopener noreferrer";tag.target="_blank";}
      }
      body.replaceChildren(...doc.body.childNodes);
    }
    if(r.reply)article.prepend(node("small","↪ "+r.reply+" "));
    if(r.forward)article.prepend(node("small","От "+r.forward.name+" "));
    if(!r.out)article.prepend(node("small",String(r.sender)+" "));
    const badges=Object.entries(r.reactions||{}).map(([k,v])=>k+" "+v).join("  ");
    if(badges)article.append(node("p",badges));
    if(r.edited)article.append(node("small","Изменено "+pretty(r.edited)));
    const buttons=node("div",null,"line");article.append(buttons);
    const preview=async live=>{
      const data=await api("preview",{mid:r.id,live});
      const ext=data.file_name.split(".").pop();
      const type=["jpg","webp","gif"].includes(ext)?"img":["mp4","mov","webm"].includes(ext)?"video":["ogg","m4a","mp3"].includes(ext)?"audio":null;
      if(!type){article.append(link(data,"Открыть файл"));return;}
      const media=node(type,null,"preview");
      media.controls=true;media.playsInline=true;media.src=data.url;
      media.onplay=()=>{media.dataset.playing="yes";};
      media.onpause=()=>{delete media.dataset.playing;};
      article.append(media);
    };
    if(r.kind!=="messageText")buttons.append(btn("Открыть "+r.kind.slice(7),()=>preview(false)));
    if(r.live)buttons.append(btn("Live Photo",()=>preview(true)));
    if(!r.out)buttons.append(btn("Аватар",async()=>{
      const result=await api("avatar",{mid:r.id});
      if(!result.url)return report("Аватар недоступен");
      const image=node("img",null,"portrait");image.src=result.url;article.prepend(image);
    }));
    if(account.send&&!archived)buttons.append(btn("Реакция",()=>{
      const choice=select(Object.fromEntries(["👍","❤️","🔥","😂","👏","👎"].map(e=>[e,e])));
      const send=async remove=>{await api("react",{mid:r.id,emoji:choice.value,remove});panel.close();await load();};
      sheet("Реакция",choice,row(btn("Добавить",()=>send(false)),btn("Снять",()=>send(true))));
    }));
    if(account.admin)buttons.append(btn("Сверить",async()=>{
      const data=await api("diagnose",{mid:r.id});
      sheet("Диагностика "+r.id,node("b","Поля TDLib"),node("pre",JSON.stringify(data.source,null,2)),
        node("b","После обработки"),node("pre",JSON.stringify(data.processed,null,2)),
        node("b","HTML"),node("pre",data.rendered),node("b","На экране"),node("pre",body.innerText));
    }));
  }
  return {login,lock,ready,opened,message,upload,get showHidden(){return hidden;}};
})();
