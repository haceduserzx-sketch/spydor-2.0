/* Вертикальная палитра привязана к экрану, как в iOS. Один расчёт на кадр. */
(() => {
  const view = document.querySelector("#feed") || document.querySelector("#chatBody");
  if (!view) return;
  const local = view.id === "feed";
  const scroller = local ? view : window;
  const palette = [[166,78,209],[145,72,232],[109,79,240],[54,104,251]];
  const incoming = [[49,31,49],[43,34,54],[33,36,55],[28,39,55]];
  let scheduled = false, idle;
  function tone(scale, t) {
    const n = Math.min(2,Math.floor(t));
    return "rgb("+scale[n].map((c,k)=>Math.round(c+(scale[n+1][k]-c)*(t-n))).join(",")+")";
  }
  function paint() {
    scheduled = false;
    document.body.classList.toggle("scrolled",(local?view.scrollTop:scrollY)>12);
    const rect = local ? view.getBoundingClientRect() : {top:0,height:innerHeight};
    const nodes = [...view.querySelectorAll(".msg-row,.day,.date-sep")].map(node=>[node,node.getBoundingClientRect()]);
    const position = y=>Math.max(0,Math.min(3,((y-rect.top)/Math.max(1,rect.height)-.13)*4.1));
    let lastSeparator;
    const first = nodes.find(([node,box])=>box.height&&!node.classList.contains("msg-row"));
    const top = first ? rect.top + parseFloat(getComputedStyle(first[0]).top) : 60;
    for(const [node,box] of nodes) {
      if(!box.height || box.bottom < rect.top-50 || box.top > rect.top+rect.height+50) continue;
      if (!node.classList.contains("msg-row")) {
        node.classList.toggle("pinned",box.top<=top+1);
        if(box.top <= top+1) {
          if(lastSeparator) lastSeparator.style.visibility="hidden";
          lastSeparator=node;
        }
        node.style.visibility="visible";
        continue;
      }
      const t = position(box.bottom);
      const out=node.classList.contains("out");
      if(out)node.style.setProperty("--outgoing-start",tone(palette,position(box.top)));
      node.style.setProperty(out?"--outgoing":"--incoming",tone(out?palette:incoming,t));
    }
  }
  function refresh(){
    if(!scheduled){scheduled=true;requestAnimationFrame(paint);}
  }
  scroller.addEventListener("scroll",()=>{
    document.body.classList.add("moving");
    clearTimeout(idle);
    idle=setTimeout(()=>document.body.classList.remove("moving"),1600);
    refresh();
  },{passive:true});
  window.addEventListener("resize",refresh);
  view.addEventListener("load",refresh,true);
  view.addEventListener("loadedmetadata",refresh,true);
  new MutationObserver(refresh).observe(view,{childList:true,subtree:true});
  view.addEventListener("click",event=>{
    const spoiler=event.target.closest(".spoiler");
    if(spoiler){event.preventDefault();spoiler.classList.toggle("revealed");}
  });
  const dates = view.querySelectorAll(".date-sep");
  const today=new Date().toISOString().slice(0,10).replaceAll("-","_");
  const yesterday=new Date(Date.now()-86400000).toISOString().slice(0,10).replaceAll("-","_");
  for (const date of dates) {
    if(date.id==="date_"+today || date.id==="date_"+yesterday) {
      date.title=date.textContent;
      date.firstElementChild.textContent=date.id==="date_"+today ? "Сегодня" : "Вчера";
    }
  }
  refresh();
})();
