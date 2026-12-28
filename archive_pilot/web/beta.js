"use strict";
// Подключается только закрытой точкой входа. Устойчивые данные и права хранятся на сервере.
window.SpydorBeta = (() => {
  const panel = document.createElement("dialog");
  panel.id="sheet";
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
  title.tabIndex=-1;
  title.autofocus=true;
  panel.setAttribute("aria-labelledby","sheetTitle");
  const btn=(label,fn,cls) => {
    const b=node("button",label,cls);
    b.type="button";
    b.onclick=async()=>{
      if(b.disabled)return;
      const current=page;
      error.hidden=true;
      b.disabled=true;
      try{await fn();}
      catch(e){
        if(current!==page||!b.isConnected)return;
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
  // Поздний ответ не должен открывать закрытый лист или заменять другой экран.
  const sameSheet=()=>{
    const current=page,shown=panel.open;
    return ()=>current===page && panel.open===shown;
  };
  async function billingAction(op,data,next,refresh=false){
    const current=sameSheet();
    await api(op,data);
    if(refresh)await refreshQuota();
    if(current())return next();
  }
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
    title.focus({preventScroll:true});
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
    stopRecording(false);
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
    resizeWindow();
    tg.onEvent?.("viewportChanged",resizeWindow);
    tg.onEvent?.("safeAreaChanged",resizeWindow);
    tg.onEvent?.("contentSafeAreaChanged",resizeWindow);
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
  const paymentNames={month:"30 дней",quarter:"90 дней",year:"365 дней",admin:"Начисление",storage:"Хранилище"};
  const paymentStates={pending:"Ожидает оплаты",paid:"Оплачен",cancelled:"Отменён",expired:"Истёк",refunded:"Возвращён",granted:"Начислено"};
  const productName=order=>order.volume?mb(order.volume):paymentNames[order.product];
  function historyLink(target){
    return btn("История платежей",()=>payments(target),"historyLink");
  }
  async function payments(target,before){
    const current=sameSheet();
    const args=target?{target}:{};
    const data=await api("payments",{...args,before});
    if(!current())return;
    sheet("История платежей",node("small",(target?"Профиль "+target+" · ":"")+
      (data.provider==="local"?"Локальные тестовые Stars":"Telegram Stars · тестовая сеть")));
    if(!data.items.length)content.append(node("p","Платежей пока нет."));
    const group=node("div",null,"grouped");
    for(const entry of data.items){
      const name=entry.product==="admin"?"Начисление · ":"";
      const label=entry.intent==="auto"?"Автопродление · ":entry.intent==="renewal"?"Продление · ":name;
      const button=btn("",()=>receipt(entry,args,()=>payments(target,before)),"paymentRow");
      const info=node("span");
      info.append(node("b",label+productName(entry)),node("small",entry.created?pretty(entry.created):"Дата не сохранена"));
      const price=node("span");
      price.append(node("b",entry.stars?entry.stars+" ★":"Бонус"),node("small",paymentStates[entry.status]||entry.status));
      button.dataset.state=entry.status;
      button.append(info,price);group.append(button);
    }
    content.append(group);
    if(data.next)content.append(btn("Более ранние",()=>payments(target,data.next)));
    if(before)content.append(btn("К последним",()=>payments(target)));
    content.append(btn(target?"К управлению":"К профилю",target?admin:profile));
  }
  async function receipt(entry,args,backToHistory){
    sheet(productName(entry),node("p",paymentStates[entry.status]+" · "+entry.stars+" XTR"),
      node("small","Заказ "+entry.id),node("small",entry.created?"Создан "+pretty(entry.created):"Старое начисление без даты"));
    if(entry.paid)content.append(node("p","Начисление · "+pretty(entry.paid)));
    if(entry.refunded)content.append(node("p","Возврат · "+pretty(entry.refunded)));
    if(entry.ends)content.append(node("small","Период с "+pretty(entry.starts)+" до "+pretty(entry.ends)));
    if(entry.status==="pending"){
      if(entry.awaiting_receipt)content.append(node("small","Ждём подтверждения Telegram. Не оплачивайте повторно."));
      content.append(btn("Проверить статус",backToHistory));
      if(!args.target&&!entry.awaiting_receipt)content.append(btn("Отменить заказ",()=>
        billingAction("cancel_order",{order:entry.id},backToHistory)));
    }
    if(entry.status==="paid"){
      if(!args.target&&entry.id===entry.series&&entry.renew)content.append(btn("Отключить автопродление",()=>
        billingAction("auto_renew",{order:entry.id,enabled:false},backToHistory)));
      if(!entry.starts&&entry.days)content.append(node("small","У прежнего счёта нет точных границ периода. Автовозврат недоступен."));
      else content.append(btn("Вернуть "+entry.stars+" XTR",()=>{
        sheet("Возврат звёзд",node("b",productName(entry)+" · "+entry.stars+" XTR"),
          node("p",entry.volume?"Пакет будет снят. Если места не хватит, запись приостановится. Данные останутся.":
            "Неиспользованный срок этого заказа будет вычтен. Остальные начисления сохранятся."),
          node("small",(entry.series?"Автопродление этой подписки выключится. ":"")+"Возврат проводится только в тестовом режиме."),
          btn("Подтвердить возврат",()=>billingAction("refund",{...args,order:entry.id,confirm:true},
            backToHistory,!args.target||args.target===account.owner),"primary"),btn("Назад",backToHistory));
      },"danger"));
    }
    if(!args.target&&!account.admin&&entry.stars){
      content.append(btn("Сообщить администратору",async()=>{
        const current=sameSheet();
        await api("payment_support",{order:entry.id});
        if(!current())return;
        sheet("Обращение принято",node("p","Администратору переданы номера профиля и заказа. Проверьте раздел уведомлений в профиле."),
          btn("К операциям",backToHistory));
      }));
    }
    content.append(btn("К операциям",backToHistory));
  }
  async function refreshQuota(){
    const data=await api("profile");
    quota({...account.quota,used:data.used,limit:data.limit,percent:Math.floor(100*data.used/data.limit),blocked:data.quota_blocked});
    return data;
  }
  async function payTelegram(q){
    const current=sameSheet();
    const tg=window.Telegram?.WebApp;
    if(!tg?.openInvoice||!tg.isVersionAtLeast?.("6.1"))throw Error("Для оплаты откройте приложение в тестовом клиенте Telegram.");
    const result=await new Promise(resolve=>tg.openInvoice(q.url,resolve));
    if(!current())return;
    if(result==="cancelled"||result==="failed"){
      await api("cancel_order",{order:q.id}).catch(()=>{});
      if(current())return payments();
      return;
    }
    const waiting="Ожидаем подтверждения тестового Bot API.";
    const status=node("p",waiting);
    status.setAttribute("role","status");
    const here=sheet("Проверяем платёж",status,historyLink());
    for(let n=0;n<12&&here===page&&panel.open;n++){
      await new Promise(resolve=>setTimeout(resolve,900));
      if(here!==page||!panel.open)return;
      try{
        const data=await api("payments");
        if(here!==page||!panel.open)return;
        const entry=data.items.find(r=>r.id===q.id);
        if(entry?.status==="paid"){
          await profile();
          return;
        }
        if(entry&&entry.status!=="pending"){
          await payments();
          return;
        }
        status.textContent=waiting;
      }catch{
        // Запрашиваем только состояние. Повторно открывать счёт здесь нельзя.
        if(here!==page||!panel.open)return;
        status.textContent="Не удалось обновить статус. Повторяем проверку. Не оплачивайте заказ повторно.";
      }
    }
    if(here===page&&panel.open)status.textContent="Статус платежа пока неизвестен. Проверьте историю позже. Не оплачивайте заказ повторно.";
  }
  async function purchase(product,recurring=false){
    const current=sameSheet();
    const q=await api("quote",{product,recurring});
    if(!current())return;
    const remote=q.provider==="telegram_test";
    const caption=q.recurring?"Каждые 30 дней до отмены":q.volume?"Дополнительный объём для этого профиля":"Однократная оплата срока";
    sheet("Проверка заказа",node("b",productName(q)+" · "+q.stars+" XTR","total"),
      node("p",caption),node("small","Профиль "+account.owner+" · счёт до "+pretty(q.valid_until)),
      node("small",remote?"Telegram Stars · только тестовая сеть":"Тестовый расчёт без списания настоящих звёзд."),
      btn(remote?"Открыть тестовый счёт":"Подтвердить тест",async()=>{
        if(remote)return payTelegram(q);
        return billingAction("checkout",{order:q.id,stars:q.stars,sandbox:true,currency:"XTR"},profile,true);
      },"primary"),btn("Назад",()=>billingAction("cancel_order",{order:q.id},profile)));
  }
  async function profile(){
    const current=sameSheet();
    const {state:s,prices,inbox,used,limit,active,media_bytes,message_bytes,pending_media,disk,quota_blocked,
      provider,recurring_stars,renewal}=await refreshQuota();
    if(!current())return;
    const theme=select({system:"Системная",light:"Светлая",dark:"Тёмная"},s.theme);
    function setting(field,label){
      const control=btn(label,async()=>{
        const value=!s[field];
        await api("settings",{field,value});
        s[field]=value;
        control.setAttribute("aria-checked",String(value));
      },"preference");
      control.setAttribute("role","switch");
      control.setAttribute("aria-checked",String(Boolean(s[field])));
      return control;
    }
    const inviter=input("number");
    appearance(s.theme);
    const meter=node("div",null,"vaultCard");
    const bar=node("progress");bar.max=limit;bar.value=used;bar.setAttribute("aria-label","Использовано места");
    meter.append(node("small",account.name+" · "+account.owner),node("b",mb(used)+" из "+capacity(limit)),bar,
      node("span","Сообщения "+mb(message_bytes)+" · медиа "+mb(media_bytes)));
    sheet("Профиль",meter);
    if(pending_media||quota_blocked)content.append(node("small",(quota_blocked?"Квота заполнена. ":"")+"Ожидают загрузки · "+pending_media,"warn"));
    content.append(node("small","Вне квоты · ZIP "+mb(disk.zip_bytes)+" · файлы и кэш "+mb(disk.temporary_bytes)),
      btn("Выдача ZIP и подтверждение",deliveries),node("h3",active?"Продлить подписку":"Подписка"),
      node("small",(active?"До "+pretty(s.expires):"Нет активной подписки")+(s.discount?" · скидка "+s.discount+"%":"")),
      node("small",provider==="telegram_test"?"Тестовая сеть Telegram":"Тестовые Stars · реальных списаний нет"));
    const offers=node("div",null,"grouped");
    for(const [product,offer] of Object.entries(prices)){
      const opt=btn("",()=>purchase(product),"priceRow");
      opt.append(node("span",productName({...offer,product})+" · "+offer.stars+" XTR"),node("span",offer.volume?"Добавить":"Выбрать"));
      offers.append(opt);
    }
    content.append(offers);
    if(renewal){
      const date=renewal.due*1000>Date.now()?"Следующее продление · "+pretty(renewal.due):"Ожидаем подтверждения продления";
      content.append(node("small",renewal.renew?date+" · "+renewal.stars+" XTR":
        "Автопродление отключено. Оплаченный срок сохранён."),
        btn(renewal.renew?"Отключить автопродление":"Возобновить · "+renewal.stars+" XTR каждые 30 дней",async()=>{
          return billingAction("auto_renew",{order:renewal.id,enabled:!renewal.renew},profile);
        }));
    }else content.append(btn("Подключить за "+recurring_stars+" XTR каждые 30 дней",()=>purchase("month",true),"primary"));
    const palette=row(field("Тема",theme),btn("Применить",async()=>{
      const value=theme.value;
      await api("settings",{field:"theme",value});
      appearance(value);
    }));
    palette.classList.add("themeRow");
    const notifications=node("div",null,"grouped");
    notifications.append(setting("notify","Уведомления"));
    if(account.admin)notifications.append(setting("payment_notice","Отчёты об оплате Stars"));
    notifications.append(
      btn("Уведомления · "+inbox.filter(n=>!n.seen).length,async()=>{
        sheet("Уведомления",...inbox.map(n=>node("p",pretty(n.stamp)+" · "+n.body)),btn("Прочитано",async()=>{
          await api("seen");el("personalTab")?.classList.remove("unseen");await profile();
        }));
      },"inboxLink"));
    content.append(historyLink(),node("h3","Настройки"),palette,notifications);
    if(!s.trial)content.append(btn("Проба на 3 дня",async()=>{await api("trial");await profile();}));
    if(!s.referral)content.append(field("ID пригласившего участника",inviter),btn("Применить приглашение",async()=>{
      await api("refer",{inviter:Number(inviter.value)});await profile();
    }));
    content.append(btn("Выйти из Mini App",async()=>{await api("logout");lock();},"danger"));
  }
  function help(){
    sheet("Справка",node("p","Spydor использует Telegram API. Доступны только согласованные диалоги. В режиме разработчика администратор может сверять сообщения и медиа. Просмотры фиксируются."),
      node("p","Нажмите на имя в шапке для поиска, на аватар для меню, на сообщение для выбора или ответа. Кнопка «В архив» включает запись новых разрешённых сообщений. «Архив» показывает доступные записи. Для разовой выгрузки отметьте строки или задайте даты в меню чата."),
      node("p","Поиск по сообщениям работает в Telegram и в архиве. Сохранённые редакции доступны через «Версии». Для загрузки по ссылке откройте нужный канал или группу и выберите «Медиа по ссылке» в меню чата."),
      node("p","Проверьте получателя перед отправкой. Если результат неизвестен, сверьтесь с Telegram. Не повторяйте отправку вслепую."),
      node("p","В профиле доступны разовые тарифы и подписка каждые 30 дней. В «Истории платежей» можно сверить заказ, выключить продление или подтвердить возврат. Для обращения к администратору достаточно номера заказа. Здесь используются только тестовые Stars."),
      node("p","У временных материалов нет сохранения. Копии экспорта содержат тестовые данные. Ссылки действуют только в текущем сеансе."));
  }
  async function admin(){
    const current=sameSheet();
    const stats=await api("members");
    if(!current())return;
    const target=select(Object.fromEntries(stats.members.map(m=>[m.id,String(m.id)])),account.owner);
    sheet("Администрирование",node("p","Всего "+stats.members.length+" · подписки "+stats.active+" · заблокированы "+stats.blocked));
    if(developer())content.append(field("Профиль",target),btn("Открыть профиль",()=>switchTo(Number(target.value))));
    if(account.readonly){
      content.append(node("p","Для управления участниками вернитесь в свой аккаунт."),btn("Мой аккаунт",()=>switchTo(account.actor)));
      return;
    }
    content.append(btn("Сверить платежи",async()=>{
      const current=sameSheet();
      const state=await api("reconcile_payments");
      if(!current())return;
      sheet("Сверка Stars",node("small",(state.provider==="local"?"Локальный журнал":"Тестовая сеть Telegram")+" · "+pretty(state.at)),
        node("p","Совпадений · "+state.matched),
        node("p","Расхождений · "+state.differences+" · без заказа в журнале · "+state.unknown),
        ...state.orders.map(key=>node("small","Заказ "+key)),
        node("small","Сверка не меняет квоты и сроки. При расхождениях проверьте историю соответствующего профиля."),
        btn("К управлению",admin));
    }));
    const checks=[];
    for(const m of stats.members){
      const check=input("checkbox");checks.push([m.id,check]);
      content.append(row(check,node("b",m.id+" · "+(m.blocked?"заблокирован":mb(m.used)+" / "+mb(m.limit))),
        btn("Настроить",()=>{
          const op=select({space:"Добавить МБ",days:"Изменить срок в днях (+/−)",discount:"Скидка, %"});
          const amount=input("number"),comment=input("text");
          const requests=new Map();
          const manage=async(operation,value)=>{
            const key=JSON.stringify([operation,value,comment.value]);
            if(!requests.has(key))requests.set(key,id());
            return billingAction("manage",{op:operation,value,target:m.id,comment:comment.value,request:requests.get(key)},
              admin,m.id===account.owner);
          };
          sheet("Профиль "+m.id,node("p","Подписка до "+pretty(m.expires)+" · скидка "+m.discount+"%"),
            op,field("Значение",amount),field("Комментарий",comment),historyLink(m.id),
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
  const light=matchMedia("(prefers-color-scheme:light)");
  let chosenTheme="dark";
  function appearance(value){
    chosenTheme=value;
    const resolved=value==="system"?(light.matches?"light":"dark"):value;
    document.body.dataset.theme=resolved;
    const app=window.Telegram?.WebApp;
    const color=resolved==="dark"?"#000000":"#e8ecf1";
    if(app?.isVersionAtLeast?.("6.9"))app.setHeaderColor?.(color);
    if(app?.isVersionAtLeast?.("7.10"))app.setBottomBarColor?.(color);
  }
  light.addEventListener("change",()=>appearance(chosenTheme));
  function ready(){
    el("account").textContent=(account.readonly?"Диагностика · ":"")+account.name+" · "+account.owner;
    el("account").classList.toggle("inspecting",account.readonly);
    document.getElementById("betaMenu")?.remove();
    el("globalSearch")?.remove();
    const tabs=node("div",null,"betaTabs glass");tabs.id="betaMenu";
    tabs.setAttribute("role","navigation");
    tabs.setAttribute("aria-label","Разделы Spydor");
    function tab(label,fn,path){
      const b=btn("",fn);
      b.insertAdjacentHTML("afterbegin",'<svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="'+path+'"/></svg>');
      b.append(node("span",label));
      tabs.append(b);
      return b;
    }
    const chats=tab("Чаты",()=>{
      hidden=false;
      el("filter").value="";
      dialogs();
      shade();
      document.querySelector("aside").scrollTo({top:0,behavior:smooth()});
    },"M11 3a9 8 0 0 0-7.5 12.4L2 20l5-1.6A9 8 0 1 0 11 3ZM14 20q1.5.4 3.6-.3L22 21l-1.2-3.6q2-3.1.6-5.8");
    const toggle=account.readonly?null:tab("Скрытые",()=>{
      hidden=!hidden;shade();dialogs();
    },"M2 5.5Q2 4 3.5 4H9l2.4 2.5H21q1 0 1 1V18a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2ZM2 9h20M10 13.5h4");
    function shade(){
      chats.setAttribute("aria-pressed",String(!hidden));
      toggle?.setAttribute("aria-pressed",String(hidden));
      if(toggle)toggle.lastElementChild.textContent=hidden?"Скрыть снова":"Скрытые";
    }
    shade();
    if(account.admin)tab("Админ",admin,"M12 2c2 2 5 3.4 8.5 3.6v5.3c0 5.4-3.8 9.1-8.5 11.1C7.3 20 3.5 16.3 3.5 10.9V5.6C7 5.4 10 4 12 2ZM8.7 12l2.2 2.3 4.8-5.2");
    tab("Справка",help,"M12 2a10 10 0 1 0 .01 0ZM8.8 9a3.3 3.3 0 1 1 5 2.8c-1.2.7-1.8 1.1-1.8 2.2M12 17.4v.1");
    const personal=tab(account.readonly?"Вернуться":"Профиль",account.readonly?()=>switchTo(account.actor):profile,
      "M12 2.5a4.5 4.5 0 1 0 .01 0ZM4 20.5c-1.6-.4-.8-3.5 1-5.1 3.1-3 10.9-3 14 0 1.8 1.6 2.6 4.7 1 5.1-3.6.7-12.4.7-16 0Z");
    personal.id="personalTab";
    if(account.readonly)personal.setAttribute("aria-label","Мой аккаунт");
    const find=btn("Сообщения",globalSearch);
    find.id="globalSearch";
    find.setAttribute("aria-label","Поиск по сообщениям");
    find.title="Поиск по сообщениям";
    find.insertAdjacentHTML("afterbegin",'<svg aria-hidden="true" viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20.5 20.5 16 16M17.5 10.25a7.25 7.25 0 1 1-14.5 0 7.25 7.25 0 0 1 14.5 0Z"/></svg>');
    el("filter").closest("label").after(find);
    document.querySelector("aside").append(tabs);
    el("storageButton")?.remove();
    if(!account.readonly){
      const storage=btn("Управлять",profile);
      storage.id="storageButton";
      document.querySelector(".space").append(storage);
    }
    if(!el("sideNotice")){
      const notice=node("p");notice.id="sideNotice";notice.setAttribute("role","status");el("chatSearch").before(notice);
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
      el("account").after(chooser);
    }
    back();
    el("watch").hidden=account.readonly;
    if(!account.readonly)api("profile").then(info=>{
      appearance(info.state.theme);
      if(info.inbox.some(n=>!n.seen))personal.classList.add("unseen");
    }).catch(()=>{});
  }
  function opened(item){
    back();
    el("contextMenu").onclick=()=>account.readonly?options(el("chatOptions").hidden):chatMenu(item);
    el("contextMenu").setAttribute("aria-label",account.readonly?"Поиск в чате":"Меню чата");
    const current=chat,owner=account.owner;
    api("avatar").then(data=>{
      if(owner!==account?.owner||current!==chat)return;
      if(data.presence)el("statusLine").textContent=data.presence;
      if(!data.url)return;
      const img=node("img",null,"portrait");img.alt="";
      img.onload=()=>{if(owner===account?.owner&&current===chat)el("contextMenu")?.replaceChildren(img);};
      img.src=data.url;
    }).catch(()=>{});
    const policy=item.retained_allowed?"Для этого чата согласовано хранение разрешённых копий после удаления в Telegram.":"";
    if(account.readonly || policy)report((account.readonly?"Диагностика · "+owner+" · только чтение. ":"")+policy);
  }
  async function chatMenu(item){
    const title=input("text",item.title);title.maxLength=70;
    const change=async hide=>{await api("alias",{title:title.value,hidden:hide});account=await api("list");dialogs();panel.close();
      item.title=title.value||item.original;item.hidden=hide;
      showIdentity(item);
      if(hide)el("app").classList.remove("open");};
    sheet("Диалог "+item.id,node("small",item.retained_allowed?"Согласованные копии остаются в архиве после удаления в Telegram.":"После удаления в Telegram содержимое в архиве недоступно."),btn("Поиск и управление архивом",()=>{panel.close();options(true);el("query").focus();}),field("Локальное имя",title),row(btn("Сохранить",()=>change(false)),btn(item.hidden?"Показать":"Скрыть",()=>change(!item.hidden))),
      btn("Показать все чаты, сохранить имена",async()=>{await api("unhide_all");account=await api("list");dialogs();panel.close();}),
      btn("Вернуть все имена и видимость",async()=>{await api("reset");account=await api("list");dialogs();panel.close();showIdentity(selectedChat());}),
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
        const heading=node("div",null,"hitTitle");
        heading.append(node("b",hit.title),node("small",pretty(hit.date)));
        const snippet=node("span");
        const text=hit.text||mediaLabel(hit.kind);
        const start=text.toLocaleLowerCase().indexOf(params.query.toLocaleLowerCase());
        if(start<0)snippet.textContent=text;
        else {
          const end=start+params.query.length;
          snippet.append((start>62?"…":"")+text.slice(Math.max(0,start-62),start),
            node("mark",text.slice(start,end)),text.slice(end));
        }
        card.append(heading,snippet);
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
  let observer, mediaQueue=Promise.resolve();
  const inlineRequests=new WeakMap();
  function startPage(){
    observer?.disconnect();
    observer=new IntersectionObserver(entries=>{
      for(const entry of entries){
        if(!entry.isIntersecting)continue;
        const holder=entry.target;
        observer.unobserve(holder);
        const load=inlineRequests.get(holder);
        if(load)mediaQueue=mediaQueue.then(load).catch(()=>{});
      }
    },{root:el("feed"),rootMargin:"80px 0px"});
  }
  function inlineView(bubble,body,r,preview){
    const type=r.kind;
    const sticker=type==="messageSticker", round=type==="messageVideoNote";
    const voice=type==="messageVoiceNote" || type==="messageAudio";
    const simple=(round || sticker) && !r.text && !r.reply;
    if(simple)bubble.className="naked";
    const name=mediaLabel(type);
    const button=btn(name,async()=>{
      if(r.local)await material("local_media",{mid:r.id});else await preview(false);
      if(!bubble.isConnected||!panel.open)return;
      content.append(btn("Действия с сообщением",()=>{
        panel.close();
        const row=bubble.parentElement;
        if(row && !row.classList.contains("active"))toggleMessage(row);
      }));
    },"media-button");
    button.setAttribute("aria-label","Открыть · "+name);
    const canPlay=type!=="messageDocument";
    const layout=sticker?"sticker-wrap":round?"round-wrap":voice?"voice-native":canPlay?"media-wrap":"file-row";
    button.classList.add(layout);
    button.oncontextmenu=e=>{
      e.preventDefault();
      toggleMessage(bubble.parentElement);
    };
    if(type==="messageDocument"&&r.size)button.append(node("small"," · "+mb(r.size)));
    body.before(button);
    if(!canPlay || !(r.size>0 && r.size<=4000000))return;
    const owner=account.owner,cid=chat;
    const current=()=>button.isConnected && chat===cid && account?.owner===owner && el("app")?.classList.contains("open");
    inlineRequests.set(button,async()=>{
      if(!current())return;
      const data=r.local?await api("local_media",{mid:r.id,preview:true}):await api("preview",{mid:r.id,inline:true});
      if(!current())return;
      const media=mediaView(data.preview||data.file||data,type);
      if(media.tagName==="P")return;
      const feed=el("feed");
      media.classList.remove("preview");
      const replace=()=>{
        if(!current())return;
        const near=atEnd||nearEnd(feed);
        button.classList.add("loaded");
        if(media.controls){
          const container=node("div",null,layout);
          container.append(media);
          button.replaceWith(container);
          media.onplay=()=>media.dataset.playing="true";
          media.onpause=media.onended=()=>delete media.dataset.playing;
        }else button.replaceChildren(media);
        if(near)feed.scrollTop=feed.scrollHeight;
        latest();
      };
      if(sticker || type==="messageAnimation"){
        if(media.tagName==="VIDEO"){
          media.controls=false;media.muted=true;media.loop=true;
          media.autoplay=!matchMedia("(prefers-reduced-motion:reduce)").matches;
        }
      }
      if(media.tagName==="IMG"){
        if(media.complete&&media.naturalWidth)replace();
        else media.addEventListener("load",replace,{once:true});
      }else if(voice)replace();
      else if(media.readyState)replace();
      else media.addEventListener("loadedmetadata",replace,{once:true});
    });
    observer.observe(button);
  }
  function message(article,r,body,box,line,item){
    displayText(body,r);
    if(r.forward)article.prepend(node("small","От "+r.forward.name+" ","fwd"));
    if(!r.out&&item?.kind==="group")article.prepend(node("b",String(r.sender),"sender"));
    if(r.retained)article.prepend(node("small",retainedLabel,"saved"));
    const badges=node("div",null,"reactions");
    for(const [key,count] of Object.entries(r.reactions||{}))badges.append(node("span",key+" "+count,"reaction-badge"));
    if(badges.childElementCount)article.append(badges);
    const buttons=node("div",null,"actions");line.append(buttons);
    const preview=async live=>{
      const file=await api("preview",{mid:r.id,live});
      sheet(live?"Видео Live Photo":mediaLabel(r.kind),mediaView(file,live?"messageVideo":r.kind));
      if(!account.readonly)content.append(link(file,"Скачать этот файл"));
    };
    if(r.kind!=="messageText"){
      if(r.local||!r.retained)inlineView(article,body,r,preview);
      if(!r.retained)buttons.append(btn(mediaLabel(r.kind),()=>preview(false),"asset"));
      if(r.live&&!r.retained)buttons.append(btn("Live Photo",()=>preview(true)));
      if(r.local)buttons.append(btn("Из архива · "+mediaLabel(r.kind),()=>material("local_media",{mid:r.id}),"asset"));
      if(r.live_local)buttons.append(btn("Видео из архива",()=>material("local_media",{mid:r.id,live:true})));
      if(r.retained&&!r.local)body.before(node("small","Оригинал не сохранён"));
    }
    if(!body.childNodes.length)body.remove();
    if(r.edited || r.versions>1 || archived || r.retained)buttons.append(btn("Версии",()=>inspect(chat,r.id)));
    if(!r.out&&!r.retained&&r.sender>0)buttons.append(btn("Аватар",async()=>{
      const result=await api("avatar",{mid:r.id});
      if(!result.url)return report("Аватар недоступен");
      const image=node("img",null,"portrait preview");image.src=result.url;image.alt="Аватар";
      sheet("Аватар",image);
    }));
    if(account.send&&!archived&&!r.retained)buttons.append(btn("Реакция",()=>reactions(r.id)));
    if(developer()&&!r.retained)buttons.append(btn("Сверить",async()=>{
      const data=await api("diagnose",{mid:r.id});
      sheet("Диагностика "+r.id,node("small","Аккаунт "+account.owner+" · чат "+chat));
      comparison(data,body);
    }));
  }
  return {login,lock,ready,opened,message,startPage,upload,back,get showHidden(){return hidden;}};
})();
