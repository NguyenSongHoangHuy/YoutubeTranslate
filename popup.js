const statusText = document.querySelector("#status");
const button = document.querySelector("#toggle");
const modelStatus = document.querySelector("#modelStatus");

const quota = document.querySelector("#quota");
const quotaBar = document.querySelector("#quotaBar");
const quotaPercent = document.querySelector("#quotaPercent");
let quotaTimer;

function renderQuota() {
  const stats = localStorage.getItem("debugMode") === "true" ? modelQuota.readStats() : null;
  document.querySelector("#translationStats").hidden = !stats;
  if (stats) {
    const format = (n, digits) => n == null ? "—" : n.toLocaleString("vi-VN", { maximumFractionDigits: digits });
    document.querySelector("#statLines").value = stats.lines;
    document.querySelector("#statCalls").value = stats.calls;
    document.querySelector("#statAverage").value = format(stats.average, 2);
    document.querySelector("#requestDetails").hidden = !stats.sizes;
    if (stats.sizes) {
      document.querySelector("#statSizes").value = stats.sizes.join(" / ");
      document.querySelector("#statInvalid").value = stats.errors[0];
      document.querySelector("#statLimited").value = stats.errors[1];
      document.querySelector("#statOther").value = stats.errors[2];
    }
    const label = stats.saved < 0 ? "Request tăng thêm" : "Request tiết kiệm";
    const value = stats.saved == null ? "—" : format(Math.abs(stats.saved), 1) + "%";
    document.querySelector("#savingLabel").textContent = label;
    document.querySelector("#statSaving").value = value;
  }
  // Normalize requests and Neurons separately before averaging.
  const items = modelQuota.read().filter(item => item.limit > 0 && !item.incomplete);
  quotaBar.hidden = !items.length;
  if (!items.length) {
    quotaPercent.value = "Chưa có dữ liệu";
    return;
  }
  const remaining = items.reduce((sum, item) =>
    sum + Math.max(0, Math.min(1, 1 - item.used / item.limit)), 0);
  const percent = Math.round(100 * remaining / items.length);
  quotaBar.value = percent;
  quotaBar.className = percent <= 10 ? "critical" : percent <= 25 ? "low" : "";
  quotaPercent.value = percent + "%";
}

quota.open = localStorage.getItem("quotaOpen") === "true";
function toggleQuota() {
  clearInterval(quotaTimer);
  localStorage.setItem("quotaOpen", quota.open);
  if (quota.open) {
    renderQuota();
    quotaTimer = setInterval(renderQuota, 1000);
  }
}
quota.querySelector("summary").addEventListener("click", event => {
  if (!event.shiftKey) return;
  event.preventDefault();
  const debug = localStorage.getItem("debugMode") !== "true";
  localStorage.setItem("debugMode", String(debug));
  quota.open = true;
  renderQuota();
});
quota.ontoggle = toggleQuota;
toggleQuota();

function showModel(status) {
  if (!status?.retryAt) {
    modelStatus.textContent = "";
    return;
  }
  const seconds = Math.ceil((status.retryAt - Date.now()) / 1000);
  const reason = status.code === 429 ? "Hết hạn mức" : "Tạm dừng dịch";
  modelStatus.textContent = seconds > 0
    ? reason + " · Thử lại sau " + seconds + " giây"
    : "";
}
const language = document.querySelector("#language");
const mode = document.querySelector("#mode");
const showOriginal = document.querySelector("#showOriginal");
const videoContext = document.querySelector("#videoContext");
const contextCount = document.querySelector("#contextCount");
videoContext.value = (localStorage.getItem("videoContext") || "").slice(0, videoContext.maxLength);
function updateCount() {
  contextCount.value = videoContext.value.length + "/" + videoContext.maxLength;
}
updateCount();
videoContext.oninput = () => {
  updateCount();
  localStorage.setItem("videoContext", videoContext.value);
};
showOriginal.checked = localStorage.getItem("showOriginal") === "true";
showOriginal.onchange = () => localStorage.setItem("showOriginal", showOriginal.checked);
mode.value = localStorage.getItem("mode") || "live";
if (!mode.value) mode.value = "live";
function syncMode() {
  const local = mode.value === "original";
  document.querySelector("#localNote").hidden = !local;
  document.querySelector("#translationContext").hidden = local;
  showOriginal.parentElement.style.display = local ? "none" : "block";
  showOriginal.disabled = mode.disabled || local || mode.value === "summary";
}
syncMode();
mode.onchange = () => {
  localStorage.setItem("mode", mode.value);
  syncMode();
};
language.value = localStorage.getItem("language") || "en";
if (!language.value) language.value = "en";
language.onchange = () => localStorage.setItem("language", language.value);
let running = false;
let starting = false;
let timer;
let revision = 0;

async function update(type) {
  clearTimeout(timer);
  const request = ++revision;
  if (type !== "GET_STATE") button.disabled = language.disabled = mode.disabled = showOriginal.disabled = true;
  if (type === "START") statusText.textContent = "Đang khởi động Whisper…";
  try {
    const result = await chrome.runtime.sendMessage({ target: "background", type, showOriginal: showOriginal.checked, mode: mode.value, language: language.value });
    if (request !== revision) return;
    starting = Boolean(result.starting);
    if (starting) {
      statusText.textContent = "Đang khởi động Whisper…";
      timer = setTimeout(() => update("GET_STATE"), 300);
      return;
    }
    if (result.error) throw new Error(result.error);
    running = result.running;
    showModel(running && result.translate ? result.modelStatus : null);
    statusText.dataset.fatal = String(Boolean(result.fatal));
    statusText.dataset.active = String(Boolean(result.audible));
    if (running) {
      language.value = result.language || "en";
      mode.value = result.mode;
      if (result.translate) showOriginal.checked = result.showOriginal;
      const text = result.warning || (result.tabId !== tab.id ? "Đang thu âm ở tab khác" : result.audible ? "Đã thu được âm thanh"
        : result.heard ? "Đã thu được âm thanh · Hiện đang im lặng" : "Đang chờ âm thanh…");
      if (statusText.textContent !== text) statusText.textContent = text;
      timer = setTimeout(() => update("GET_STATE"), 500);
    } else {
      statusText.textContent = supportedTab ? "" : "Hãy mở YouTube hoặc Instagram.";
    }
  } catch (error) {
    if (request !== revision) return;
    showModel(null);
    statusText.dataset.active = "false";
    statusText.textContent = error.message;
  } finally {
    if (request === revision) {
      language.disabled = running || starting;
      mode.disabled = language.disabled;
      syncMode();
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

const opacity = document.querySelector("#opacity");
const percent = document.querySelector("#percent");
const fontScale = document.querySelector("#fontScale");
const fontPercent = document.querySelector("#fontPercent");
chrome.storage.local.get({ captionOpacity: 78, captionScale: 100 }).then(saved => {
  fontScale.value = saved.captionScale;
  fontPercent.value = fontScale.value + "%";
  opacity.value = saved.captionOpacity;
  percent.value = opacity.value + "%";
});
fontScale.oninput = () => {
  fontPercent.value = fontScale.value + "%";
  void chrome.storage.local.set({ captionScale: Number(fontScale.value) });
};
opacity.oninput = () => {
  percent.value = opacity.value + "%";
  void chrome.storage.local.set({ captionOpacity: Number(opacity.value) });
};


