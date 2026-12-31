let host, floating = false, tabId, updated = 0;
let rows = [], pending;
const frameSettings = { captionOpacity: 78, captionScale: 100 };
function visibleRows() {
  return pending ? [...rows, pending] : rows;
}
function page(message) {
  if (tabId) chrome.tabs.sendMessage(tabId, { type: "CAPTION", ...message }).catch(() => {});
}
// Only completed translations are paced. Live previews and summaries bypass this queue.
const translations = [];
let displayTimer, shownAt = 0, holdMs = 0;

function readingTime(text) {
  const words = text.match(/[\p{L}\p{N}]+/gu)?.length || 0;
  return words < 10 ? 2000 : words <= 20 ? 3000 : words <= 30 ? 4000 : 5000;
}

function clearCaptions() {
  clearTimeout(displayTimer);
  translations.length = 0;
  holdMs = 0;
  rows = [];
  pending = undefined;
  updated = 0;
}

function displayRows(items = visibleRows(), fatal = false) {
  if (floating && host && !fatal) host.postMessage({ rows: items });
  else page({ rows: items });
}

function advanceTranslations() {
  clearTimeout(displayTimer);
  if (!translations.length) return;
  const now = performance.now();
  // Shorten the current hold only when several completed captions are waiting.
  const duration = translations.length >= 5 ? Math.min(1000, holdMs)
    : translations.length >= 3 ? holdMs / 2 : holdMs;
  const remaining = shownAt + duration - now;
  if (remaining > 0) {
    displayTimer = setTimeout(advanceTranslations, Math.ceil(remaining));
    return;
  }
  const item = translations.shift();
  rows = [...rows, item].slice(-3);
  shownAt = now;
  holdMs = readingTime(item.text);
  updated = Date.now();
  displayRows();
  if (translations.length) advanceTranslations();
  return true;
}

let summaries = null;
function showSummaries() {
  const outside = floating && host;
  page({ type: "SUMMARIES", summaries: outside ? null : summaries });
  host?.postMessage({ summaries: outside ? summaries : null });
}
function setFloating(value) {
  if (floating === value) return;
  floating = value;
  showSummaries();
  const recent = pending || Date.now() - updated < 8000 ? visibleRows() : [];
  if (floating && host) {
    page({ text: "" });
    host.postMessage({ rows: recent });
  } else {
    host?.postMessage({ rows: [] });
    page({ rows: recent });
  }
}
chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== "local") return;
  if (changes.captionOpacity || changes.captionScale) {
    if (changes.captionScale) frameSettings.captionScale = changes.captionScale.newValue ?? 100;
    if (changes.captionOpacity) frameSettings.captionOpacity = changes.captionOpacity.newValue ?? 78;
    host?.postMessage({ settings: frameSettings });
  }
  if (changes.floating) setFloating(Boolean(changes.floating.newValue));
});
async function control(type, language, mode, showOriginal) {
  const contexts = await chrome.runtime.getContexts({
    contextTypes: ["OFFSCREEN_DOCUMENT"]
  });
  if (!contexts.length) {
    if (type !== "START") return { running: false };
    await chrome.offscreen.createDocument({
      url: "offscreen.html",
      reasons: ["USER_MEDIA"],
      justification: "Measure audio levels from the selected YouTube or Instagram tab."
    });
  }

  const message = { target: "monitor", type };
  if (type === "START") {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab?.url || !/^https:\/\/(?:[\w-]+\.)*(?:youtube|instagram)\.com\//i.test(tab.url)) {
      throw new Error("Hãy mở YouTube hoặc Instagram rồi nhấn lại biểu tượng tiện ích.");
    }
    message.tabId = tab.id;
    try {
      await chrome.tabs.sendMessage(tab.id, { type: "READY" });
    } catch {
      throw new Error("H\u00e3y t\u1ea3i l\u1ea1i trang video r\u1ed3i th\u1eed l\u1ea1i.");
    }
    message.language = language || "en";
    message.mode = mode || "live";
    message.showOriginal = showOriginal;
    message.streamId = await chrome.tabCapture.getMediaStreamId({ targetTabId: tab.id });
  }
  return chrome.runtime.sendMessage(message);
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || message.target !== "background") return;
  if (message.type === "SUMMARIES") {
    tabId = message.tabId;
    summaries = message.summaries;
    showSummaries();
    return;
  }
  if (message.type === "SUMMARY_READY") {
    if (sender.tab?.id === tabId && summaries && !floating) page({ type: "SUMMARIES", summaries });
    return;
  }
  if (message.type === "CAPTION") {
    tabId = message.tabId;
    const { id, text, lang, started, failed, notice, fatal } = message;
    const item = { id, text, lang, started, failed, notice, fatal };
    if (message.deferred) {
      if (pending?.id !== id) return;
      pending = undefined;
    } else if (!text || notice || fatal) {
      clearCaptions();
      displayRows(text ? [item] : [], fatal);
      return;
    } else if (started) {
      pending = item;
      updated = Date.now();
    } else {
      const clearPreview = pending?.id === id;
      if (clearPreview) pending = undefined;
      translations.push(item);
      const displayed = advanceTranslations();
      if (displayed || !clearPreview) return;
    }
    displayRows();
    return;
  }
  control(message.type, message.language, message.mode, message.showOriginal).then(reply, error => reply({ error: error.message }));
  return true;
});


// Offscreen documents use runtime messaging. Keep one native host per capture.
chrome.runtime.onConnect.addListener(port => {
  if (port.name !== "whisper" || port.sender.url !== chrome.runtime.getURL("offscreen.html")) return;
  const native = chrome.runtime.connectNative("local.youtube_translate.whisper");
  host = native;
  clearCaptions();
  chrome.storage.local.get({ floating: false, ...frameSettings }).then(saved => {
    if (host !== native) return;
    frameSettings.captionOpacity = saved.captionOpacity;
    frameSettings.captionScale = saved.captionScale;
    native.postMessage({ settings: frameSettings });
    setFloating(Boolean(saved.floating));
    if (summaries) showSummaries();
  });
  native.onMessage.addListener(message => {
    if (message.overlayError) {
      setFloating(false);
      void chrome.storage.local.set({ floating: false });
      page({ text: "Không mở được phụ đề nổi. Đã chuyển về trang video.", notice: true });
    } else port.postMessage(message);
  });
  native.onDisconnect.addListener(() => {
    if (host === native) host = null;
    if (chrome.runtime.lastError) console.warn(chrome.runtime.lastError.message);
    port.disconnect();
  });
  port.onDisconnect.addListener(() => {
    if (host === native) host = null;
    native.disconnect();
  });
});





