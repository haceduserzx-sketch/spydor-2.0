(() => {
  const get=id=>document.getElementById(id);
  const input=get("search"), search=get("searchToggle"), filter=get("filterToggle");
  const rows=[...document.querySelectorAll(".msg-row")];
  const jump=document.querySelector(".jump-end");
  function visible(){
    jump.hidden=scrollY+innerHeight>=document.documentElement.scrollHeight-4;
  }
  window.addEventListener("scroll",visible,{passive:true});
  window.addEventListener("resize",visible);
  window.addEventListener("load",visible);
  document.addEventListener("load",visible,true);
  function apply(){
    const q=input.value.trim().toLocaleLowerCase();
    const tab=document.querySelector("input[name=tab]:checked").id.slice(4);
    let count=0;
    const dates=new Set();
    for(const row of rows){
      const matches=!q || (row.dataset.search||row.textContent).toLocaleLowerCase().includes(q);
      row.toggleAttribute("data-hide-search",!matches);
      if(!matches || !(tab==="all" || row.dataset.cat===tab || (tab==="deleted"&&row.dataset.del==="1")))continue;
      dates.add([...row.classList].find(name=>name.startsWith("date-")).slice(5));
      count++;
    }
    get("searchCount").textContent=q?String(count):"";
    get("emptySearch").hidden=count>0;
    for(const date of document.querySelectorAll(".date-sep"))date.hidden=!dates.has(date.id.slice(5));
    visible();
    window.dispatchEvent(new Event("resize"));
  }
  input.addEventListener("input",apply);
  input.addEventListener("keydown",event=>{if(event.key==="Enter"){apply();input.blur();}});
  search.addEventListener("change",()=>{
    if(search.checked){
      filter.checked=false;
      input.focus();
    }else{
      input.value="";
      apply();
    }
  });
  document.querySelectorAll("input[name=tab]").forEach(radio=>{
    radio.addEventListener("change",apply);
  });
  document.querySelectorAll(".filter-pop label").forEach(label=>{
    label.addEventListener("click",()=>filter.checked=false);
  });
  const lb=get("lightbox"), image=get("lb-img");
  function close(){
    lb.classList.remove("open");
    image.removeAttribute("src");
  }
  document.querySelectorAll(".photo-link").forEach(link=>{
    link.addEventListener("click",event=>{
      event.preventDefault();
      image.src=link.querySelector("img").getAttribute("src");
      lb.classList.add("open");
      get("lbClose").focus({preventScroll:true});
    });
  });
  get("lbClose").onclick=close;
  lb.onclick=e=>{if(e.target===lb)close();};
  document.addEventListener("keydown",event=>{
    if(event.key!=="Escape")return;
    if(lb.classList.contains("open"))close();
    else if(search.checked)search.click();
    else filter.checked=false;
  });
  visible();
})();
