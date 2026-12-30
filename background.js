let host, floating = false, tabId, updated = 0;
let rows = [];
function page(message) {
  if (tabId) chrome.tabs.sendMessage(tabId, { type: "CAPTION", ...message }).catch(() => {});
}
function setFloating(value) {
  if (floating === value) return;
  floating = value;
  const recent = Date.now() - updated < 8000 ? rows : [];
  if (floating && host) {
    page({ text: "" });
    host.postMessage({ rows: recent });
  } else {
    host?.postMessage({ rows: [] });
    recent.forEach(page);
  }
}
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && changes.floating) setFloating(Boolean(changes.floating.newValue));
});
async function control(type, language, translate) {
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
    if (language) {
      try {
        await chrome.tabs.sendMessage(tab.id, { type: "READY" });
      } catch {
        throw new Error("Hãy tải lại trang video rồi thử lại.");
      }
      message.language = language;
      message.translate = translate;
    }
    message.streamId = await chrome.tabCapture.getMediaStreamId({ targetTabId: tab.id });
  }
  return chrome.runtime.sendMessage(message);
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || message.target !== "background") return;
  if (message.type === "CAPTION") {
    tabId = message.tabId;
    const item = { text: message.text, lang: message.lang, notice: message.notice, fatal: message.fatal };
    // The floating host may have already exited after the last retry.
    if (item.fatal) {
      rows = [];
      page(item);
      return;
    }
    if (!item.text) rows = [];
    else if (!item.notice) {
      rows = [...rows, item].slice(-3);
      updated = Date.now();
    }
    if (floating && host && item.text) host.postMessage({ rows: item.notice ? [item] : rows });
    else page(item);
    return;
  }
  control(message.type, message.language, message.translate).then(reply, error => reply({ error: error.message }));
  return true;
});


// Offscreen documents use runtime messaging. Keep one native host per capture.
chrome.runtime.onConnect.addListener(port => {
  if (port.name !== "whisper" || port.sender.url !== chrome.runtime.getURL("offscreen.html")) return;
  const native = chrome.runtime.connectNative("local.youtube_translate.whisper");
  host = native;
  rows = [];
  chrome.storage.local.get("floating").then(saved => {
    if (host === native) setFloating(Boolean(saved.floating));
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





