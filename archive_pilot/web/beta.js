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
    "article a,#sheet a{color:inherit;text-decoration:underline}.spoiler{background:var(--fg);color:transparent}.spoiler:active{color:var(--fg);background:var(--soft)}",
    "article blockquote{margin:4px;padding-left:9px;border-left:3px solid var(--accent)}article pre{white-space:pre-wrap}",
    "article .line button{padding:7px;min-height:36px}.warn{color:var(--fg);border:1px solid #d87845;padding:10px;border-radius:12px}",
    "button,input,textarea,select{touch-action:manipulation}h2{overflow-wrap:anywhere}",
    "#sideNotice:empty{display:none}#sideNotice{font-size:13px;color:var(--ink)}",
    "#sheet{padding-top:0;overscroll-behavior:contain}#sheet>.sheetHead{position:sticky;top:0;background:var(--panel);padding:11px 0;display:flex;z-index:2;flex-wrap:nowrap}",
    "#sheet>.sheetHead h2{flex:1}#sheet>.sheetHead button{color:var(--ink);background:transparent}",
    "#sheet a{display:block;color:var(--ink);padding:10px 0}#sheet .rich a{display:inline;padding:0}",
    "#sheet .primary{background:var(--accent);color:white}#sheet .hit{text-align:left;display:grid;gap:4px;padding:13px;overflow-wrap:anywhere}",
    "#sheet .hit span{font-weight:400;white-space:pre-wrap;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:4;overflow:hidden}",
    "#sheet .preview{margin:auto}#sheet audio{width:100%}#sheet .round{aspect-ratio:1;border-radius:50%;object-fit:cover}",
    ".rich{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--soft);border-radius:14px;padding:14px}",
    ".restricted{font-size:13px;color:var(--muted)}article .badge{display:inline-block;font-size:13px;padding:4px 9px;border-radius:15px;background:var(--active);margin:3px 4px 0 0}",
    "article .sender{font-size:13px;color:var(--ink);display:block;margin-bottom:3px}article .actions{gap:4px;margin-top:3px}",
    "article .actions button{color:var(--ink)}article button.asset{background:var(--soft);padding:10px;border-radius:10px}",
    "#accountSwitch{width:100%}#developer{display:grid;gap:5px;font-size:13px;color:var(--muted)}#developer select{color:var(--fg)}",
    ".betaTabs{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))}.betaTabs button{font-size:14px}.betaTabs #globalSearch{grid-column:1/-1;color:var(--ink);background:var(--active)}",
    "#sheet .emojiGrid{display:grid;grid-template-columns:repeat(5,1fr);gap:7px}#sheet .emojiGrid button{font-size:22px;padding:6px}#sheet .emojiGrid button[aria-pressed=true]{background:var(--active);outline:2px solid var(--ink)}",
    "@media(max-width:720px){input,textarea,select{font-size:16px}button{min-height:40px}footer{max-height:38%;overflow:auto}#feed{min-height:64px}#sheet{max-width:100vw;max-height:min(90dvh,var(--visible-height,90dvh));margin:auto auto 0;border-radius:22px 22px 0 0;width:100vw}#header{max-height:39%;overflow:auto}}"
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
  controls.classList.add("sheetHead");
  const title=node("h2");
  title.id="sheetTitle";
  panel.setAttribute("aria-labelledby","sheetTitle");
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
  const tgBack=()=>window.Telegram?.WebApp?.BackButton;
  const back=()=>{
    if(panel.open || el("app")?.classList.contains("open")) tgBack()?.show?.();
    else tgBack()?.hide?.();
  };
  panel.addEventListener("close",()=>{
    if(panel.open)return;
    page++;
    content.replaceChildren();
    back();
  });
  const sheet=(text,...children)=>{
    page++;
    title.textContent=text;
    error.hidden=true;
    content.replaceChildren(...children);
    if(!panel.open)panel.showModal();
    back();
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
    tgBack()?.onClick?.(()=>{
      if(panel.open)panel.close();
      else if(el("confirm")?.open)el("cancel").click();
      else if(!working)el("back")?.click();
    });
    const fit=()=>{
      const current=window.visualViewport;
      if(current && current.scale===1)document.documentElement.style.setProperty("--visible-height",current.height+"px");
    };
    fit();
    window.visualViewport?.addEventListener("resize",fit);
    setInterval(()=>{if(account)api("ping").catch(()=>{});},30000);
    document.addEventListener("visibilitychange",()=>{
      if(document.visibilityState==="visible"&&account)api("ping").catch(()=>{});
    });
  }
  function upload(file,ext,primary){
    return new Promise((resolve,reject)=>{
      const x=new XMLHttpRequest();
      x.open("POST","/upload");
      if(primary)x.setRequestHeader("X-Live-Upload",primary);
      x.setRequestHeader("X-Extension",/^[a-z0-9]{1,10}$/.test(ext)?ext:"bin");
      x.upload.onprogress=e=>{if(e.lengthComputable)report("Передано на сервер "+Math.round(100*e.loaded/e.total)+"%");};
      x.onload=()=>{
        let body;
        try{body=JSON.parse(x.responseText);}catch{body=null;}
        resolve({ok:x.status===200&&Boolean(body),message:body?.message,json:()=>body});
      };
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
      node("small","Действует закрытый доступ. Тестовые XTR не списываются."),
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
    sheet("Справка",node("p","Spydor использует Telegram API. Доступны только согласованные диалоги. В режиме разработчика администратор может сверять сообщения и медиа. Просмотры фиксируются."),
      node("p","Выберите диалог. Кнопка «В архив» включает запись новых разрешённых сообщений. «Архив» показывает доступные записи. Для разовой выгрузки отметьте строки или задайте даты в меню чата."),
      node("p","Поиск по сообщениям работает в Telegram и в архиве. Сохранённые редакции доступны через «Версии». Для загрузки по ссылке откройте нужный канал или группу и выберите «Медиа по ссылке» в меню •••."),
      node("p","Проверьте получателя перед отправкой. Если результат неизвестен, сверьтесь с Telegram. Не повторяйте отправку вслепую."),
      node("p","У временных материалов нет сохранения. Копии экспорта содержат тестовые данные. Ссылки действуют только в текущем сеансе."));
  }
  async function admin(){
    const stats=await api("members");
    const target=select(Object.fromEntries(stats.members.map(m=>[m.id,String(m.id)])),account.owner);
    sheet("Администрирование",node("p","Всего "+stats.members.length+" · подписки "+stats.active+" · заблокированы "+stats.blocked));
    if(developer())content.append(field("Профиль",target),btn("Открыть профиль",()=>switchTo(Number(target.value))));
    if(account.readonly){
      content.append(node("p","Для управления участниками вернитесь в свой аккаунт."),btn("Мой аккаунт",()=>switchTo(account.actor)));
      return;
    }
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
  const developer=()=>account?.admin && account.developer_mode===true;
  async function switchTo(target){
    if(!developer())throw Error("Режим разработчика выключен.");
    if(target===account.owner){panel.close();return;}
    await api("switch",{target,account_id:target});
    panel.close();
    content.replaceChildren();
    chat=undefined;account=undefined;
    hidden=false;archived=false;newest=true;query="";cursor=0;typingAt=0;
    el("app").classList.remove("open");
    el("account").textContent="Переключение…";
    el("betaMenu")?.remove();el("developer")?.remove();
    el("quota").textContent="";el("bar").value=0;
    el("header").hidden=el("tools").hidden=el("feed").hidden=true;
    el("feed").replaceChildren();el("chats").replaceChildren();
    el("empty").hidden=false;
    el("filter").value=el("query").value=""; el("title").textContent="";
    clearDraft();selected.clear();resetTicket();report("");
    try {
      account=await api("list");
      if(account.owner!==target)lock();
      ready();dialogs();quota(account.quota);
    }catch{lock();}
  }
  function ready(){
    el("account").textContent=(account.readonly?"Диагностика · ":"")+account.name+" · "+account.owner;
    document.getElementById("betaMenu")?.remove();
    const tabs=node("div",null,"betaTabs");tabs.id="betaMenu";
    if(!account.readonly)tabs.append(btn("Профиль",profile));
    const toggle=btn("Скрытые",()=>{hidden=!hidden;toggle.textContent=hidden?"Скрыть снова":"Скрытые";dialogs();});
    tabs.append(btn("Справка",help));
    if(!account.readonly)tabs.append(toggle);
    if(account.admin)tabs.append(btn("Админ",admin));
    if(account.readonly)tabs.append(btn("Мой аккаунт",()=>switchTo(account.actor),"primary"));
    const find=btn("Поиск по сообщениям",globalSearch);
    find.id="globalSearch";
    tabs.append(find);
    el("account").after(tabs);
    if(!el("sideNotice")){
      const notice=node("p");notice.id="sideNotice";notice.setAttribute("role","status");el("filter").before(notice);
    }
    if(account.unavailable?.length)report(account.unavailable.map(entry=>entry.chat+" · "+entry.message).join(" "));
    if(developer()){
      const selectBox=select(Object.fromEntries(account.accounts.map(a=>[a.account_id,(a.name||"Telegram")+" · "+a.account_id])),account.owner);
      selectBox.id="accountSwitch";
      selectBox.onchange=run(async()=>{
        try{await switchTo(Number(selectBox.value));}
        finally{if(account)selectBox.value=String(account.owner);}
      });
      const chooser=field("Активный аккаунт · разработчик",selectBox);
      chooser.id="developer";
      tabs.before(chooser);
    }
    back();
    el("watch").hidden=account.readonly;
    if(!account.readonly)api("profile").then(info=>{
      document.body.dataset.theme=info.state.theme;
      if(info.inbox.some(n=>!n.seen))tabs.firstChild.textContent="Профиль •";
    }).catch(()=>{});
  }
  function opened(item){
    back();
    document.getElementById("contextMenu")?.remove();
    const menu=btn("•••",()=>chatMenu(item));
    menu.id="contextMenu"; menu.setAttribute("aria-label","Меню чата");
    if(!account.readonly)el("title").after(menu);
    const current=chat,owner=account.owner;
    api("avatar").then(data=>{
      if(owner===account?.owner&&current===chat&&data.url){
        const img=node("img",null,"portrait");img.src=data.url;img.alt="";
        el("title").prepend(img);
      }
    }).catch(()=>{});
    const policy=item.retained_allowed?"Для этого чата согласовано хранение разрешённых копий после удаления в Telegram.":"";
    if(account.readonly || policy)report((account.readonly?"Диагностика · "+owner+" · только чтение. ":"")+policy);
  }
  async function chatMenu(item){
    const title=input("text",item.title);title.maxLength=70;
    const change=async hide=>{await api("alias",{title:title.value,hidden:hide});account=await api("list");dialogs();panel.close();
      item.title=title.value||item.original;item.hidden=hide;
      el("title").replaceChildren(node("span",item.title));
      if(hide)el("app").classList.remove("open");};
    sheet("Диалог "+item.id,node("small",item.retained_allowed?"Согласованные копии остаются в архиве после удаления в Telegram.":"После удаления в Telegram содержимое в архиве недоступно."),field("Локальное имя",title),row(btn("Сохранить",()=>change(false)),btn(item.hidden?"Показать":"Скрыть",()=>change(!item.hidden))),
      btn("Показать все чаты, сохранить имена",async()=>{await api("unhide_all");account=await api("list");dialogs();panel.close();}),
      btn("Вернуть все имена и видимость",async()=>{await api("reset");account=await api("list");dialogs();panel.close();el("title").textContent=item.original;}),
      btn("Экспорт по датам или выбору",planner,"primary"),btn("Состояние и повтор выгрузки",job),
      Object.assign(btn("Медиа по ссылке",linkedMedia),{id:"linkMedia"}),btn("Выдача ZIP и подтверждение",deliveries),
      btn("Снимок всего архива",()=>snapshot()),btn("Ранее выданные копии",copies),btn("Удалить записи этого чата",async()=>{
        const res=await api("forget");
        sheet("Удаление данных",node("p","Удалить записи и прекратить наблюдение для "+item.original+"? Это отдельный запрос удаления без выгрузки. Сообщения в Telegram останутся."),
          btn("Подтверждаю удаление",async()=>{quota(await api("forget",{confirm:res.challenge}));account=await api("list");dialogs();panel.close();await load();}));
      }),btn("Сбросить весь активный архив",async()=>{
        const res=await api("forget_all");
        sheet("Удаление архива",node("p","Все локальные записи, вложения, настройки чатов и наблюдение аккаунта "+account.owner+" будут удалены без выгрузки. Сообщения Telegram и готовые ZIP останутся.","warn"),
          btn("Сохранить данные",()=>panel.close()),btn("Удалить весь активный архив",async()=>{
            quota(await api("forget_all",{confirm:res.challenge}));
            account=await api("list");dialogs();panel.close();el("title").textContent=item.original;await load();
          }));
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
        const first=input("number",1),last=input("number",plan.parts),range=input("text");
        range.placeholder="2–5, 2-, -5 или все";
        range.oninput=()=>{first.disabled=last.disabled=Boolean(range.value.trim());};
        sheet("План выгрузки",node("p",plan.total+" сообщений · "+plan.parts+" частей · оценка "+mb(plan.estimate)),
          node("small","Части по числу сообщений и весу около 45 МБ. Крупных одиночных сообщений — "+plan.oversized+". Выбранные части войдут в один ZIP."),
          row(field("Первая часть",first),field("Последняя часть",last)),field("Или диапазон",range),
          btn(plan.boundary?"Выгрузить найденное":"Выгрузить",async()=>{await api("run",{first:Number(first.value),last:Number(last.value),part_range:range.value.trim(),accept_partial:plan.boundary});await job();},"primary"));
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
  const mediaNames={
    messageText:"Сообщение",messagePhoto:"Фото",messageVideo:"Видео",messageVideoNote:"Кружок",
    messageVoiceNote:"Голосовое",messageAudio:"Аудио",messageDocument:"Документ",
    messageAnimation:"GIF",messageSticker:"Стикер"
  };
  const mediaLabel=kind=>mediaNames[kind]||"Вложение";
  const retainedLabel="Удалено в Telegram · архивная копия";
  function displayText(body,r){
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
    else body.textContent=r.text||"";
    return body;
  }
  function globalSearch(){
    const box=input("search");box.id="searchText";box.maxLength=200;
    box.placeholder="Текст сообщения или подпись";
    const source=select({telegram:"Telegram",archive:"Архив"});
    source.id="searchSource";
    const all=input("checkbox");
    all.id="allAccounts";
    const submit=btn("Искать",async()=>{
      const term=box.value.trim();
      if(!term)throw Error("Введите текст запроса.");
      await results({query:term,source:source.value,all:developer()&&all.checked});
    },"primary");
    box.onkeydown=e=>{if(e.key==="Enter")submit.click();};
    sheet("Поиск по сообщениям",field("Запрос",box),field("Искать в",source));
    if(developer())content.append(row(all,node("span","Все согласованные аккаунты")));
    content.append(node("small","Активный аккаунт · "+account.owner),submit);
    box.focus();
  }
  async function results(params,offset=0){
    const id=page;
    const data=await api("search_all",{...params,offset});
    if(!panel.open || id!==page)return;
    const surface=params.source==="archive"?"Архив":"Telegram";
    sheet("Результаты",node("b",surface+" · «"+params.query+"»"),btn("Изменить запрос",globalSearch));
    if(!data.groups.length)content.append(node("p","Нет результатов."));
    for(const group of data.groups){
      content.append(node("h3",(group.name||"Аккаунт")+" · "+group.account_id));
      if(group.status==="unavailable"){
        content.append(node("p","Сессия недоступна."));
        continue;
      }
      if(group.status==="partial")content.append(node("small","Показана только доступная часть результатов."));
      if(!group.hits.length)content.append(node("small","Нет совпадений."));
      for(const hit of group.hits){
        const change=group.account_id!==account.owner;
        const card=btn("",async()=>{
          if(change)await switchTo(group.account_id);
          await inspect(hit.chat,hit.mid,0,()=>results(params,0));
        },"hit");
        card.append(node("b",hit.title+" · "+pretty(hit.date)),node("span",hit.text||mediaLabel(hit.kind)));
        if(hit.retained)card.append(node("small",retainedLabel));
        if(change)card.append(node("small","Открыть в аккаунте "+group.account_id+" →"));
        content.append(card);
        if(developer()&&hit.comparison){
          const audit=node("details");
          const shown=displayText(node("div",null,"rich"),hit);
          audit.append(node("summary","Сверить отображение"),shown);
          content.append(audit);
          comparison(hit.comparison,shown,audit);
        }
      }
    }
    if(data.more)content.append(btn("Следующие результаты",()=>results(params,data.next)));
    if(offset)content.append(btn("В начало",()=>results(params)));
  }
  function comparison(data,shown,parent=content){
    parent.append(node("b","Поля TDLib"),node("pre",JSON.stringify(data.source,null,2)),
      node("b","После обработки"),node("pre",JSON.stringify(data.processed,null,2)),
      node("b","HTML"),node("pre",data.rendered),node("b","На экране"),node("pre",shown.innerText));
  }
  async function inspect(cid,mid,offset=0,returnTo=null){
    const data=await api("inspect",{chat:cid,mid,offset});
    const card=displayText(node("div",null,"rich"),data.current);
    sheet("История редактирования",node("small","Аккаунт "+account.owner+" · чат "+cid+" · № "+mid));
    if(returnTo)content.append(btn("К результатам",returnTo));
    if(data.status==="changed")content.append(node("p","Источник изменился с момента сохранения.","warn"));
    content.append(node("b",data.retained?retainedLabel:"Текущая версия"),node("small",mediaLabel(data.current.kind)+" · "+pretty(data.current.date)),card);
    if(data.local)content.append(btn("Открыть из архива",()=>material("local_media",{chat:cid,mid})));
    if(data.live_local)content.append(btn("Видео Live Photo из архива",()=>material("local_media",{chat:cid,mid,live:true})));
    if(!data.versions.length)content.append(node("p","Ранее сохранённых редакций нет."));
    for(const version of data.versions){
      content.append(node("small",pretty(version.date)+" · "+mediaLabel(version.kind)),displayText(node("div",null,"rich"),version));
    }
    if(data.more)content.append(btn("Ещё версии",()=>inspect(cid,mid,data.next,returnTo)));
    if(offset)content.append(btn("В начало истории",()=>inspect(cid,mid,0,returnTo)));
    if(developer()&&!data.retained&&data.comparison)comparison(data.comparison,card);
  }
  function linkedMedia(){
    const value=input("url");
    value.placeholder="https://t.me/c/…/…";value.maxLength=2048;
    value.autocomplete="off";value.spellcheck=false;value.id="mediaUrl";
    sheet("Медиа по ссылке",node("p","Вставьте ссылку на сообщение из открытого чата. Доступ проверит активная сессия "+account.owner+"."),
      field("Ссылка Telegram",value),node("small","Временный кэш ограничен свободным объёмом профиля. Защищённые и исчезающие файлы недоступны."),
      btn("Проверить и загрузить",()=>material("link_media",{url:value.value.trim()}),"primary"));
  }
  function mediaView(file,kind){
    const url=link(file).href;
    const ext=file.file_name.split(".").pop().toLowerCase();
    const type=["jpg","jpeg","png","webp","gif"].includes(ext)?"img":
      ["mp4","mov","webm"].includes(ext)?"video":
      ["ogg","oga","opus","flac","aac","wav","m4a","mp3"].includes(ext)?"audio":null;
    if(!type)return node("p","Для этого формата нет встроенного просмотра.");
    const media=node(type,null,"preview");
    if(kind==="messageVideoNote")media.classList.add("round");
    if(type==="img")media.alt=mediaLabel(kind);
    else {media.controls=true;media.playsInline=true;media.preload="metadata";}
    media.onerror=()=>media.replaceWith(node("p","Не удалось воспроизвести. Проверьте формат и срок ссылки.","warn"));
    media.src=url;
    return media;
  }
  async function material(action,params){
    const tag=page;
    const data=await api(action,{...params,preview:true});
    if(tag!==page)return;
    const label=params.live?"Видео Live Photo":mediaLabel(data.kind);
    sheet(label,node("small",(data.source==="archive"?"Оригинал в архиве":"Временный кэш")+" · "+mb(data.size)),
      mediaView(data.preview||data.file,params.live?"messageVideo":data.kind));
    if(!account.readonly)content.append(link(data.file,"Скачать оригинал"));
    if(data.live_available&&!params.live)content.append(btn("Видео Live Photo",()=>material(action,{...params,live:true})));
    content.append(node("small","Ссылка действует "+Math.floor(data.expires_in/60)+" мин. SHA-256"),node("pre",data.sha256));
    if(action==="link_media")content.append(btn("Другая ссылка",linkedMedia));
  }
  function reactions(mid){
    let chosen="👍";
    const grid=node("div",null,"emojiGrid");
    for(const emoji of ["👍","❤️","🔥","😂","👏","👎","💯","😍","🤔","😢","🎉","🤩","🤝","🙏"]){
      const option=btn(emoji,()=>{
        chosen=emoji;
        for(const target of grid.children)target.setAttribute("aria-pressed",String(target===option));
      });
      option.setAttribute("aria-pressed",String(emoji===chosen));
      grid.append(option);
    }
    const send=async remove=>{await api("react",{mid,emoji:chosen,remove});panel.close();await load();};
    sheet("Реакция",grid,row(btn("Добавить",()=>send(false),"primary"),btn("Снять",()=>send(true))));
  }
  function message(article,r,body,box){
    if(account.readonly||r.retained)box.remove();
    displayText(body,r);
    if(!body.childNodes.length)body.remove();
    if(r.reply)article.prepend(node("small","↪ "+r.reply+" "));
    if(r.forward)article.prepend(node("small","От "+r.forward.name+" "));
    if(!r.out)article.prepend(node("b",String(r.sender),"sender"));
    if(r.retained)article.prepend(node("small",retainedLabel));
    for(const [key,count] of Object.entries(r.reactions||{}))article.append(node("span",key+" "+count,"badge"));
    if(r.edited)article.append(node("small","Изменено "+pretty(r.edited)));
    const buttons=node("div",null,"line actions");article.append(buttons);
    const preview=async live=>{
      const file=await api("preview",{mid:r.id,live});
      sheet(live?"Видео Live Photo":mediaLabel(r.kind),mediaView(file,live?"messageVideo":r.kind));
      if(!account.readonly)content.append(link(file,"Скачать этот файл"));
    };
    if(r.kind!=="messageText"){
      if(!r.retained)buttons.append(btn(mediaLabel(r.kind),()=>preview(false),"asset"));
      if(r.live&&!r.retained)buttons.append(btn("Live Photo",()=>preview(true)));
      if(r.local)buttons.append(btn("Из архива · "+mediaLabel(r.kind),()=>material("local_media",{mid:r.id}),"asset"));
      if(r.live_local)buttons.append(btn("Видео из архива",()=>material("local_media",{mid:r.id,live:true})));
      if(r.retained&&!r.local)buttons.append(node("small","Оригинал не сохранён"));
    }
    if(r.edited || r.versions>1 || archived || r.retained)buttons.append(btn("Версии",()=>inspect(chat,r.id)));
    if(!r.out&&!r.retained&&r.sender>0)buttons.append(btn("Аватар",async()=>{
      const result=await api("avatar",{mid:r.id});
      if(!result.url)return report("Аватар недоступен");
      const image=node("img",null,"portrait");image.src=result.url;article.prepend(image);
    }));
    if(account.send&&!archived&&!r.retained)buttons.append(btn("Реакция",()=>reactions(r.id)));
    if(developer()&&!r.retained)buttons.append(btn("Сверить",async()=>{
      const data=await api("diagnose",{mid:r.id});
      sheet("Диагностика "+r.id,node("small","Аккаунт "+account.owner+" · чат "+chat));
      comparison(data,body);
    }));
  }
  return {login,lock,ready,opened,message,upload,back,get showHidden(){return hidden;}};
})();
