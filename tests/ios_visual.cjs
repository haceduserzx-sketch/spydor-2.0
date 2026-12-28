// Playwright запускается отдельно от unittest. Рендерятся реальные страницы Mini App и ZIP.
const {chromium,webkit}=require("playwright");
const {spawn}=require("node:child_process");
const {once}=require("node:events");
const {createInterface}=require("node:readline");
const assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),url=require("node:url");
const output=path.resolve(process.argv[2]);
fs.mkdirSync(output,{recursive:true});
const engine=process.argv[3]||"chromium";
const testWidths=[[376,768],[320,568],[375,667],[390,844],[393,852],[430,932]];
const avatar='<defs><linearGradient id="a" x1="0" x2="1" y2="1"><stop stop-color="#f8b13f"/><stop offset="1" stop-color="#de3da5"/></linearGradient></defs><rect width="100" height="100" fill="url(#a)"/><circle cx="50" cy="40" r="20" fill="#ffe5c0"/><circle cx="50" cy="101" r="36" fill="#fff1d2"/>';
const sticker='<defs><linearGradient id="f" x2=".3" y2="1"><stop stop-color="#ffbb51"/><stop offset="1" stop-color="#ef542d"/></linearGradient></defs><g stroke="#27162d" stroke-width="3" stroke-linejoin="round"><path fill="url(#f)" d="M22 96Q2 20 34 31L62 47Q80 41 102 47L143 17Q154 37 142 86Q169 107 136 135Q106 166 48 147Q0 128 22 96Z"/><path fill="#713747" d="M27 67Q16 21 51 51L32 62ZM117 52L139 30Q145 43 135 68Z"/><path fill="#fff1df" d="M10 105Q29 107 34 81C33 122 73 82 89 109C105 82 139 103 137 80Q143 96 161 97L151 108L158 109Q121 151 85 155Q36 145 9 114L21 113Z"/><path stroke-width="6" stroke-linecap="round" fill="none" d="M45 89Q52 72 67 83M107 80Q121 67 128 83"/><path fill="#281933" d="M78 104Q84 98 97 103L88 112Z"/><path fill="#ff6c7f" d="M71 114Q84 121 106 111Q91 141 71 114Z"/></g><path fill="#ffd25b" d="M11 4Q13 19 25 18Q14 21 12 35Q10 22 0 20Q11 19 11 4M109 15L114 25L122 27L113 30L109 39L106 30L96 27L105 24Z"/>';
const ship='<defs><linearGradient id="sea" x1="0" x2=".6" y1="0" y2="1"><stop stop-color="#945126"/><stop offset=".35" stop-color="#ffcf4d"/><stop offset=".61" stop-color="#ff853c"/><stop offset="1" stop-color="#961c15"/></linearGradient><radialGradient id="sun"><stop stop-color="#fbff9c"/><stop offset="1" stop-color="#ffff9b" stop-opacity="0"/></radialGradient></defs><rect width="290" height="224" fill="url(#sea)"/><circle fill="url(#sun)" cx="177" cy="110" r="162"/><g fill="#fff8b6"><circle cx="184" cy="118" r="53"/><path d="M0 113L129 109L30 116M290 88L211 93L290 98"/></g><g transform="rotate(-8,150,143)" fill="#111619"><path d="M43 149L248 152L277 144L248 183L80 183Z"/><path d="M95 158L102 34L104 156M162 169L169 -12L173 165M222 164L229 38L232 165"/><path d="M167 15Q113 50 117 82Q150 74 168 79ZM174 13L219 73L173 79ZM168 84Q103 92 94 143Q128 140 166 150ZM174 84Q210 90 223 142L173 149ZM103 59Q47 115 38 144L93 129ZM227 65L237 141L274 136L252 126ZM170 1Q141 12 123 0L130 12L168 17Z"/><path fill="none" stroke="#16171a" d="M24 153L103 51L169 0L229 42L271 145M54 144L169 2L244 148M25 146L259 158"/></g><path fill="#431520" d="M0 179Q45 143 84 182T176 175T290 147V224H0Z"/><path fill="#0d131b" d="M0 182Q60 165 93 204Q126 188 197 187L290 162V224H0Z"/><path fill="#f4311a" d="M0 197L48 188L64 195L45 193L17 206L71 204L13 218H0ZM272 190L220 206L251 202L223 215L290 208V177Z"/>';
async function assets(browser){
  const p=await browser.newPage();
  for(const [name,w,h,data] of [["avatar.jpg",100,100,avatar],["sticker.webp",170,170,sticker],["photo.jpg",290,224,ship]]){
    const base64=await p.evaluate(async ({w,h,data,name})=>{
      const img=new Image();
      img.src="data:image/svg+xml,"+encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="'+w*2+'" height="'+h*2+'" viewBox="0 0 '+w+' '+h+'">'+data+'</svg>');
      await img.decode();
      const c=document.createElement("canvas");c.width=w*2;c.height=h*2;c.getContext("2d").drawImage(img,0,0);
      return c.toDataURL(name.endsWith("jpg")?"image/jpeg":"image/webp",.96).split(",")[1];
    },{w,h,data,name});
    fs.writeFileSync(path.join(output,name),Buffer.from(base64,"base64"));
  }
  await p.close();
}
async function run(){
  const browser=engine==="webkit"?await webkit.launch():await chromium.launch({
    executablePath:process.env.SPYDOR_CHROME, args:["--disable-background-networking","--no-first-run","--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream"]
  });
  let server;
  try{
    await assets(browser);
    server=spawn(process.env.SPYDOR_PY||"python",["-B","-u","tests/ios_fixture.py",output],
      {env:{...process.env,PYTHONPATH:process.cwd(),PYTHONUTF8:"1"},stdio:["pipe","pipe","inherit"]});
    const lines=createInterface({input:server.stdout});
    const {origin,init}=JSON.parse(await Promise.race([once(lines,"line").then(a=>a[0]),once(server,"exit").then(()=>{throw Error("fixture exited");})]));
    for(const [width,height] of testWidths){
      if(process.env.SPYDOR_SIZE&&Number(process.env.SPYDOR_SIZE)!==width)continue;
      const key=engine+"-"+width;
      const positions={};
      const context=await browser.newContext({viewport:{width,height},screen:{width,height},isMobile:true,hasTouch:true,locale:"ru-RU",timezoneId:"UTC",deviceScaleFactor:2,ignoreHTTPSErrors:true,colorScheme:"dark"});
      const errors=[];
      const page=await context.newPage();
      page.setDefaultTimeout(7500);
      page.on("pageerror",e=>errors.push(String(e)));
      let auth=init.shift();
      const fixture=async name=>{
        const reply=once(lines,"line");
        server.stdin.write(name+"\n");
        return (await reply)[0];
      };
      await context.route("**/*",route=>{
        const current=route.request().url();
        if(current.startsWith("https://telegram.org/js/telegram-web-app.js"))return route.fulfill({
          contentType:"text/javascript",body:`
            window.invoiceCalls=0;
            const handlers=new Map();
            window.emitInsetChange=name=>{
              if(!handlers.has(name))throw Error("Нет подписки на "+name);
              for(const callback of handlers.get(name))callback();
            };
            window.Telegram={WebApp:{
              ready(){},isVersionAtLeast(){return true},
              onEvent(name,fn){
                if(!handlers.has(name))handlers.set(name,new Set());
                handlers.get(name).add(fn);
              },
              openInvoice(url,cb){window.testInvoice=url;window.invoiceCalls++;cb("paid")},
              initData:${JSON.stringify(auth)}
            }};`
        });
        if(current.startsWith(origin+"/")||current.startsWith("file:"))return route.continue();
        errors.push("external request");return route.abort();
      });
      const snap=async label=>{await page.waitForTimeout(300);await page.screenshot({path:path.join(output,key+"-"+label+".png")});};
      const check=async label=>{
        await page.evaluate(()=>Promise.all(document.getAnimations().filter(a=>a.playState==="running"&&Number.isFinite(a.effect?.getTiming().iterations)).map(a=>a.finished.catch(()=>{}))));
        const geometry=await page.evaluate(()=>{
          const boxes=[...document.querySelectorAll(".msg-row .bubble,.msg-row .naked, .chat-bar>*, #tools .composeLine,dialog[open],.tools")].map(e=>e.getBoundingClientRect()).filter(b=>b.height);
          return {width:innerWidth,over:document.documentElement.scrollWidth-innerWidth,off:boxes.filter(b=>b.left<-.5||b.right>innerWidth+.5).map(b=>[b.left,b.right]),
            wide:[...document.querySelectorAll("dialog[open],.bubble,aside,#feed")].filter(e=>e.offsetWidth&&e.scrollWidth-e.offsetWidth>6).map(e=>e.id||e.className)};
        });
        assert.equal(geometry.width,width);
        assert.equal(geometry.over,0);
        assert.deepEqual(geometry.off,[],label);
        assert.deepEqual(geometry.wide,[],label);
        assert.doesNotMatch(await page.locator("body").innerText(),/\b(undefined|NaN|null)\b/,label);
      };
      const checkDate=async selector=>{
        const d=await page.locator(selector).first().boundingBox();
        const first=await page.locator(".msg-row").first().boundingBox();
        const header=await page.locator(".chat-bar").boundingBox();
        assert.ok(d.y+d.height<=first.y&&d.y>=header.y+header.height,"date overlaps header or first message");
      };
      const sessionCookie=async()=>{
        const [cookie]=(await context.cookies(origin)).filter(c=>c.name==="__Host-spydor");
        assert.ok(cookie?.secure && cookie.httpOnly && cookie.sameSite==="Strict" && cookie.path==="/");
        assert.equal(await page.evaluate(()=>document.cookie.includes("__Host-spydor")),false);
      };
      try {
        await page.goto(origin+"/");
        await page.locator("#chats button").nth(1).waitFor();
        await sessionCookie();
        assert.equal(await page.locator("#accountSwitch").inputValue(),"106");
        await check("chats");
        await snap("list");
        if(width===375){
          await page.locator("#filter").fill("Команда");
          assert.equal(await page.locator("#chats button").count(),1);
          await page.locator("#betaMenu button").first().click();
          assert.equal(await page.locator("#chats button").count(),3);
          await page.locator("#globalSearch").click();
          await page.locator("#searchText").fill("привет");
          await page.locator("#sheet button").filter({hasText:"Искать"}).first().click();
          await page.locator("#sheet .hit").first().waitFor();
          assert.match(await page.locator("#sheet .hit mark").first().innerText(),/привет/i);
          await check("search");
          await snap("search");
          await page.locator(".sheetHead button").click();
        }
        await page.locator("#chats button").nth(1).click();
        await page.locator("#msg-6 img").waitFor();
        await page.locator("#msg-4 img").waitFor();
        await page.locator("#feed").evaluate(e=>e.scrollTop=0);
        await check("first");
        await snap("first");
        await checkDate(".day");
        assert.equal(await page.locator(".reply-main>span").innerText(),"Стикер 😏");
        if(width===376){
          // Координаты в CSS-пикселях по двум положениям переписки в IMG_6782 и IMG_6783.
          const compare=async (selector,y,h,tolerance=5)=>{
            const box=await page.locator(selector).boundingBox();
            positions[selector]=box;
            assert.ok(Math.abs(box.y-y)<tolerance && Math.abs(box.height-h)<tolerance,
              selector+" "+JSON.stringify(box));
          };
          await compare("#chatInfo",19,42);
          await compare("#msg-1",100,32);
          await compare("#msg-2",138,54);
          await compare("#msg-3",198,32);
          await compare("#msg-4 .naked",244,172);
          await compare("#msg-5",426,81);
          await compare("#msg-6 img",513,224);
          await compare(".composeBox",704,39);
        }
        await page.locator("#feed").evaluate(e=>e.scrollTop=e.scrollHeight);
        await snap("last");
        await check("last");
        if(width===376){
          const photo=await page.locator("#msg-6 img").boundingBox();
          const composer=await page.locator(".composeBox").boundingBox();
          const end=await page.locator("#msg-6").boundingBox();
          positions.last={photo,composer,end,header:await page.locator("#chatInfo").boundingBox()};
          assert.ok(Math.abs(photo.y-417)<5&&Math.abs(photo.width-290)<5);
          assert.ok(Math.abs(positions.last.header.y-10)<3);
          assert.ok(end.y+end.height<composer.y);
          await page.locator("#msg-6 .media-button").click();
          await page.locator("#sheet button").filter({hasText:"Действия с сообщением"}).click();
          await page.locator("#msg-6 input[type=checkbox]").check();
          await page.locator("#selection").waitFor();
          await page.locator("#msg-6 input[type=checkbox]").uncheck();
          await page.locator("#msg-6 .controls button").filter({hasText:"Ответить"}).click();
          await page.locator("#reply").click();
          await page.locator("#stickers").click();
          await page.locator("#emojiTray button").first().click();
          assert.equal(await page.locator("#text").inputValue(),"😀");
          await page.locator("#text").fill("");
          await page.locator("#text").focus();
        }
        await page.locator("#chatInfo").click();
        await page.locator("#query").fill("привет");
        await page.locator("#find").click();
        await page.locator("#returnLive").waitFor();
        assert.equal(await page.locator(".msg-row").count(),1);
        await page.locator("#returnLive").click();
        await page.locator("#msg-6").waitFor();
        if(width===393){
          // Установить исходную позицию после загрузки вложений, до изменения высоты.
          await page.locator("#msg-4 img").waitFor();
          await page.locator("#msg-6 img").waitFor();
          await page.locator("#feed").evaluate(e=>e.scrollTop=e.scrollHeight);
        }
        await page.locator("#text").fill("Тест поля ввода");
        await page.setViewportSize({width,height:Math.round(height*.57)});
        await page.waitForTimeout(240);
        await check("keyboard");
        const rect=await page.locator("#prepare").boundingBox();
        assert.ok(rect && rect.y+rect.height<=Math.round(height*.57)+1);
        await page.setViewportSize({width,height});
        await page.locator("#text").fill("");
        if(width===393){
          const insets=values=>page.evaluate(({safe,content})=>{
            const s=document.documentElement.style;
            for(const [prefix,sides] of [["safe",safe],["content-safe",content]]){
              if(!sides)continue;
              for(const side of ["top","bottom","left","right"]){
                const prop="--tg-"+prefix+"-area-inset-"+side;
                if(side in sides)s.setProperty(prop,sides[side]+"px");
                else s.removeProperty(prop);
              }
              window.emitInsetChange(prefix==="safe"?"safeAreaChanged":"contentSafeAreaChanged");
            }
          },values);
          await page.waitForFunction(h=>visualViewport.height===h&&!document.body.classList.contains("keyboard"),height);
          await insets({safe:{top:47,bottom:34},content:{top:38}});
          await check("safe areas");
          assert.ok((await page.locator("#chatInfo").boundingBox()).y>=85);
          const box=await page.locator(".composeBox").boundingBox();
          assert.ok(box.y+box.height<=height-34);
          await snap("safe");
          const end=await page.locator("#msg-6").boundingBox();
          const input=await page.locator(".composeBox").boundingBox();
          assert.ok(end.y+end.height<input.y,"safe area obscures the last message");
          const feed=page.locator("#feed");
          assert.ok(await feed.evaluate(e=>Math.abs(e.scrollHeight-e.scrollTop-e.clientHeight)<=1));
          // При чтении начала переписки события SDK не должны тянуть пользователя вниз.
          await feed.evaluate(e=>e.scrollTop=0);
          await page.waitForFunction(()=>!document.body.classList.contains("scrolled"));
          await insets({safe:{top:37,bottom:34}});
          await check("safe area while reading");
          assert.equal(await feed.evaluate(e=>e.scrollTop),0);
          await insets({safe:{left:48,right:48,bottom:34},content:{}});
          await page.setViewportSize({width:height,height:width});
          await snap("landscape");
          assert.ok((await page.locator("#back").boundingBox()).x>=48);
          assert.ok((await page.locator("#contextMenu").boundingBox()).x<height-88);
          await page.setViewportSize({width,height});
          await insets({safe:{},content:{}});
        }
        if(width===390&&engine==="chromium"){
          // Запись тестового трека Chrome. Ни микрофон компьютера, ни Telegram не используются.
          await page.locator("#mic").click();
          await page.locator("#stopVoice").waitFor();
          await page.waitForTimeout(1000);
          await page.locator("#stopVoice").click();
          await page.locator("#attachment").waitFor();
          assert.equal(await page.locator("#kind").inputValue(),"voice");
          await page.locator("#prepare").click();
          await page.locator("#confirm").waitFor();
          assert.match(await page.locator("#summary").innerText(),/VoiceNote/);
          await page.locator("#cancel").click();
          await page.locator("#clearFile").click();
        }
        await page.locator("#back").click();
        await page.locator("#storageButton").click();
        await page.locator("#sheet .priceRow").last().waitFor();
        await check("profile");
        const prices=await page.locator(".priceRow").allTextContents();
        assert.deepEqual(prices.map(item=>item.split(" · ")[0]),["30 дней","90 дней","365 дней","500 МБ"]);
        await snap("profile");
        if(width===375){
          await page.locator("#sheet").evaluate(e=>e.scrollTop=e.scrollHeight);
          await check("settings");
          await snap("settings");
          const toggle=page.locator("#sheet .preference").first();
          assert.equal(await toggle.getAttribute("aria-checked"),"true");
          await toggle.click();
          await page.locator('.preference[aria-checked="false"]').first().waitFor();
          await toggle.click();
          await page.locator('.preference[aria-checked="false"]').first().waitFor({state:"detached"});
          for(const name of ["light","dark"]){
            await page.locator(".themeRow select").selectOption(name);
            await page.locator(".themeRow button").click();
            await page.locator('body[data-theme="'+name+'"]').waitFor();
            await check(name);
          }
        }
        if(width===390){
          const action=label=>page.locator("#sheet button").filter({hasText:label}).first().click();
          await action("500 МБ");
          await action("Подтвердить тест");
          await page.locator("#sheet .historyLink").click();
          await page.locator("#sheet .paymentRow").first().click();
          await action("Вернуть 40 XTR");
          await action("Подтвердить возврат");
          await page.getByText("Возвращён",{exact:true}).first().waitFor();
          await snap("history");
          await action("К профилю");
          // Закрываем профиль до ответа /select. Поздний счёт не должен его переоткрыть.
          let allowQuote;
          const gate=new Promise(resolve=>{allowQuote=resolve;});
          const isQuote=request=>request.url()===origin+"/select" && request.postDataJSON().action==="quote";
          const hold=async route=>{
            if(isQuote(route.request()))await gate;
            return route.fallback();
          };
          await page.route("**/select",hold);
          const pending=page.waitForRequest(isQuote);
          await action("каждые 30 дней");
          await pending;
          await action("Закрыть");
          const result=page.waitForResponse(response=>isQuote(response.request()));
          allowQuote();
          const quote=await (await result).json();
          await page.unroute("**/select",hold);
          await page.waitForFunction(()=>!document.querySelector("#sheet").open && !document.querySelector("#sheet .priceRow"));
          // Открываем готовый заказ, закрываем и запрашиваем тот же самый повторно.
          for(let attempt=0;attempt<2;attempt++){
            await page.locator("#storageButton").click();
            const response=page.waitForResponse(r=>isQuote(r.request()));
            await action("каждые 30 дней");
            assert.equal((await (await response).json()).id,quote.id);
            await page.getByText("Проверка заказа",{exact:true}).waitFor();
            if(!attempt)await action("Закрыть");
          }
          await action("Подтвердить тест");
          await action("Отключить автопродление");
          await page.locator("#sheet button").filter({hasText:"Возобновить"}).waitFor();
          await action("Закрыть");
          await page.locator("#betaMenu button").filter({hasText:"Админ"}).click();
          await action("Настроить");
          await page.locator("#sheet input[type=number]").fill("125");
          await action("Применить");
          await page.locator("#sheet button").filter({hasText:"Настроить"}).first().waitFor();
          await action("Сверить платежи");
          await page.getByText("Сверка Stars",{exact:true}).waitFor();
          assert.match(await page.locator("#sheet").innerText(),/Расхождений · 0/);
          await action("Закрыть");
          assert.match((await page.locator("#quota").innerText()).replace(/\s/g,""),/1125МБ/);
        }
        await page.goto(url.pathToFileURL(path.join(output,"offline","part-00001.html")).href);
        await page.locator(".photo-link img").waitFor();
        await check("offline");
        await snap("offline");
        await checkDate(".date-sep");
        if(width===376){
          const offline={};
          for(const [selector,box] of Object.entries(positions)){
            if(!selector.startsWith("#msg-"))continue;
            const rect=await page.locator(selector).boundingBox();
            offline[selector]=rect;
            for(const axis of ["y","height"]){
              assert.ok(Math.abs(rect[axis]-box[axis])<3,selector+" offline "+JSON.stringify(rect));
            }
          }
          fs.writeFileSync(path.join(output,key+"-geometry.json"),JSON.stringify({positions,offline},null,2));
        }
        assert.equal(await page.locator(".reply-main>span").innerText(),"Стикер 😏");
        assert.equal(await page.locator("#prepare,#send,#compose").count(),0);
        assert.equal(await page.locator(".msg-row").count(),6);
        await page.locator(".icon-search").click();
        await page.locator("#search").fill("корабль");
        assert.equal(await page.locator(".msg-row:visible").count(),1);
        await page.locator(".search-bar .icon-btn").click();
        await page.locator(".icon-filter").click();
        await page.locator(".chip-media").click();
        assert.equal(await page.locator(".msg-row:visible").count(),2);
        await page.locator(".photo-link").click();
        await page.locator("#lbClose").click();
        await page.locator(".icon-filter").click();
        await page.locator(".chip-all").click();
        await page.locator('[for="themeToggle"]').click();
        assert.equal(await page.locator('[for="themeToggle"] svg:visible').count(),1);
        assert.equal(await page.locator("body").evaluate(b=>getComputedStyle(b).colorScheme),"light");
        if(width===430){
          auth=await fixture("switch");
          await page.goto(origin+"/");
          await page.locator("#chats button").first().waitFor();
          await sessionCookie();
          assert.match(await page.locator("#account").textContent(),/107$/);
          assert.equal(await page.locator("#accountSwitch,#developer").count(),0);
          assert.equal(await page.locator("#betaMenu button").filter({hasText:"Админ"}).count(),0);
          await snap("tester");
          await page.locator("#storageButton").click();
          const action=label=>page.locator("#sheet button").filter({hasText:label}).first().click();
          let polls=0,quotes=0;
          await page.route("**/select",route=>{
            const op=route.request().postDataJSON().action;
            if(op==="quote")quotes++;
            if(op==="payments"&&++polls===1){
              return route.fulfill({status:503,contentType:"application/json",body:'{"status":"error"}'});
            }
            return route.fallback();
          });
          await action("500 МБ");
          await action("Открыть тестовый счёт");
          await page.getByText("Проверяем платёж",{exact:true}).waitFor();
          assert.equal(await page.evaluate(()=>window.testInvoice),"https://t.me/$synthetic");
          assert.equal(await fixture("approve"),"1000000000");
          await page.getByText(/Повторяем проверку/).waitFor();
          assert.match(await page.locator("#quota").innerText(),/1 ГБ/);
          assert.equal(await fixture("settle"),"1500000000");
          assert.equal(await fixture("settle"),"1500000000");
          await page.locator("#sheet .vaultCard").waitFor();
          assert.ok(polls>=2);
          assert.equal(quotes,1);
          assert.equal(await page.evaluate(()=>window.invoiceCalls),1);
          assert.match((await page.locator("#quota").innerText()).replace(/\s/g,""),/1500МБ/);
          await snap("testdc");
          await action("История платежей");
          await page.locator(".paymentRow").first().waitFor();
          assert.equal(await page.locator(".paymentRow").count(),1);
          await page.locator(".paymentRow").first().click();
          await action("Сообщить администратору");
          await page.getByText("Обращение принято",{exact:true}).waitFor();
          await action("К операциям");
          await page.locator(".paymentRow").first().click();
          await action("Вернуть 40 XTR");
          await action("Подтвердить возврат");
          await page.getByText("Возвращён",{exact:true}).waitFor();
          assert.match(await page.locator("#quota").innerText(),/1 ГБ/);
          await action("К профилю");
          await action("Выйти из Mini App");
          await page.getByText(/Доступ завершён/).waitFor();
          assert.equal((await context.cookies(origin)).some(c=>c.name==="__Host-spydor"),false);
          assert.equal(await page.locator("#app,#chats,#sheet").count(),0);
        }
        assert.deepEqual(errors,[]);
        console.log(key,"OK");
      }catch(e){
        console.error(key,errors,await page.locator("body").innerText().then(s=>s.slice(0,320)));
        await snap("error");throw e;
      }finally{await context.close();}
    }
  }finally{
    server?.stdin.end();
    await browser.close();
  }
}
run().catch(e=>{console.error(e);process.exitCode=1;});
