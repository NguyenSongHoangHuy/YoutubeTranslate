const statusText = document.querySelector("#status");
const button = document.querySelector("#toggle");
const language = document.querySelector("#language");
const translate = document.querySelector("#translate");
translate.checked = localStorage.getItem("translate") !== "false";
translate.onchange = () => localStorage.setItem("translate", translate.checked);
language.value = localStorage.getItem("language") ?? "en";
language.onchange = () => {
  localStorage.setItem("language", language.value);
  translate.disabled = !language.value;
};
let running = false;
let starting = false;
let timer;
let revision = 0;

async function update(type) {
  clearTimeout(timer);
  const request = ++revision;
  if (type !== "GET_STATE") button.disabled = language.disabled = translate.disabled = true;
  if (type === "START" && language.value) statusText.textContent = "Đang khởi động Whisper…";
  try {
    const result = await chrome.runtime.sendMessage({ target: "background", type, translate: translate.checked, language: language.value });
    if (request !== revision) return;
    starting = Boolean(result.starting);
    if (starting) {
      statusText.textContent = "Đang khởi động Whisper…";
      timer = setTimeout(() => update("GET_STATE"), 300);
      return;
    }
    if (result.error) throw new Error(result.error);
    running = result.running;
    statusText.dataset.fatal = String(Boolean(result.fatal));
    statusText.dataset.active = String(Boolean(result.audible));
    if (running) {
      language.value = result.language || "";
      if (language.value) translate.checked = result.translate;
      const text = result.warning || (result.tabId !== tab.id ? "Đang thu âm ở tab khác" : result.audible ? "Đã thu được âm thanh"
        : result.heard ? "Đã thu được âm thanh · Hiện đang im lặng" : "Đang chờ âm thanh…");
      if (statusText.textContent !== text) statusText.textContent = text;
      timer = setTimeout(() => update("GET_STATE"), 500);
    } else {
      statusText.textContent = supportedTab ? "" : "Hãy mở YouTube hoặc Instagram.";
    }
  } catch (error) {
    if (request !== revision) return;
    statusText.dataset.active = "false";
    statusText.textContent = error.message;
  } finally {
    if (request === revision) {
      language.disabled = running || starting;
      translate.disabled = language.disabled || !language.value;
      button.disabled = starting || (!running && !supportedTab);
      button.dataset.running = String(running);
      button.textContent = running ? "Dừng thu âm" : "Bắt đầu thu âm";
    }
  }
}

let tab;
let supportedTab;
chrome.tabs.query({ active: true, currentWindow: true }).then(([active]) => {
  tab = active;
  supportedTab = /^https:\/\/(?:[\w-]+\.)*(?:youtube|instagram)\.com\//i.test(tab?.url);
  button.onclick = () => update(running ? "STOP" : "START");
  void update("GET_STATE");
});

const floating = document.querySelector("#floating");
chrome.storage.local.get("floating").then(saved => {
  floating.checked = Boolean(saved.floating);
  floating.disabled = false;
});
floating.onchange = () => chrome.storage.local.set({ floating: floating.checked });


