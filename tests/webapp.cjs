const assert = require("node:assert/strict");
const download = require("../archive_pilot/web/download.js");
const file = {url: "https://127.0.0.1/d/example", file_name: "original.mp4"};
for (const accepted of [true, false]) {
  let message;
  const app = {
    isVersionAtLeast: v => v === "8.0",
    downloadFile(params, cb) {
      assert.deepEqual(params, file);
      cb(accepted);
    }
  };
  download(file, app, assert.fail, text => {message = text;});
  assert.match(message, accepted ? /Запрос принят/ : /отменена/);
}
for (const app of [undefined, {isVersionAtLeast: () => false, downloadFile: assert.fail}]) {
  let via;
  download(file, app, f => {via = f;}, () => {});
  assert.equal(via, file);
}
console.log("WebApp downloadFile and browser fallback OK");
