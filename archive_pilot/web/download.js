"use strict";

function download(file, app, browser, report) {
  if (app?.isVersionAtLeast?.("8.0") && typeof app.downloadFile === "function") {
    app.downloadFile(file, accepted => report(accepted
      ? "Запрос принят. Проверьте файл в загрузках устройства."
      : "Загрузка отменена. Её можно повторить."));
    return;
  }
  browser(file);
  report("Проверьте загрузки браузера. До истечения ссылки можно повторить попытку.");
}

async function init() {
  const token = location.hash.slice(1);
  history.replaceState(null, "", "/");
  const get = id => document.getElementById(id);
  const choices = get("choices"), prepare = get("prepare"), save = get("save");
  const report = text => { get("status").textContent = text; };
  let file, busy = false;
  const selected = () => [...choices.querySelectorAll("input:checked")].map(i => Number(i.value));
  function reset() {
    save.hidden = true;
    file = null;
    prepare.disabled = busy || !selected().length;
    report("");
  }
  async function request(body) {
    const r = await fetch("/select", {
      method: "POST", cache: "no-store", redirect: "error",
      headers: {Authorization: "Bearer " + token, "Content-Type": "application/json"},
      body: JSON.stringify(body)
    });
    if (!r.ok) throw new Error();
    return r.json();
  }
  function browser(params) {
    const link = document.createElement("a");
    link.href = params.url;
    link.download = params.file_name;
    link.click();
  }
  choices.onchange = get("format").onchange = reset;
  prepare.onclick = async () => {
    const ids = selected();
    busy = true;
    reset();
    choices.inert = get("format").disabled = true;
    report("Проверяем разрешения и собираем файлы…");
    try {
      const result = await request({ids, format: get("format").value});
      const url = new URL(result.file.url);
      if (url.protocol !== "https:" || url.origin !== location.origin || !url.pathname.startsWith("/d/")) throw new Error();
      file = result.file;
      save.hidden = false;
      report("Пропущено сообщений — " + result.skipped + ". Недоступно вложений — " +
        result.missing + ". Ссылка действует до 10 минут в пределах этой сессии.");
    } catch {
      report("Выдача не готова. Проверьте выбор, доступ к файлам и срок сессии.");
    } finally {
      busy = choices.inert = get("format").disabled = false;
      prepare.disabled = !selected().length;
    }
  };
  save.onclick = () => {
    try { download(file, window.Telegram?.WebApp, browser, report); }
    catch { report("Загрузка не началась. Повторите попытку или подготовьте файл заново."); }
  };
  try {
    const {ids} = await request({action: "list"});
    for (const id of ids) {
      const row = document.createElement("label");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.value = String(id);
      row.append(box, "Сообщение " + id);
      choices.append(row);
    }
    window.Telegram?.WebApp?.ready?.();
  } catch { report("Сессия недоступна. Откройте полную ссылку из терминала."); }
}

if (typeof document !== "undefined" && document.getElementById("choices")) init();
if (typeof module !== "undefined") module.exports = download;
