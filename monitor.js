let session;
let starting = false;

function measure(current) {
  const { analyser, samples } = current;
  analyser.getFloatTimeDomainData(samples);
  let sum = 0;
  for (const sample of samples) sum += sample * sample;
  const rms = Math.sqrt(sum / samples.length);
  // Show -60 to 0 dBFS on a 0 to 100 scale.
  current.level = Math.max(0, Math.min(100, Math.ceil((60 + 20 * Math.log10(rms)) * 100 / 60)));
  if (current.level > 0) current.lastSound = performance.now();
}

function state() {
  if (!session) return { running: false, starting };
  return {
    running: true,
    tabId: session.tabId, language: session.language, translate: session.translate, showOriginal: session.showOriginal, warning: session.warning, fatal: Boolean(session.fatal),
    mode: session.mode, modelStatus: session.modelStatus,
    level: session.level,
    audible: performance.now() - session.lastSound < 700,
    heard: Number.isFinite(session.lastSound)
  };
}

async function stop() {
  const current = session;
  session = null;
  if (!current) return;
  clearInterval(current.timer);
  clearTimeout(current.retryTimer);
  current.closed = true;
  if (current.summaries) publishSummaries(current, null);
  current.socket?.close();
  current.host?.disconnect();
  if (current.caption) void current.caption("");
  current.stream.getTracks().forEach(track => track.stop());
  await current.context.close();
}

function publishSummaries(current, summaries) {
  void chrome.runtime.sendMessage({
    target: "background", type: "SUMMARIES", tabId: current.tabId, summaries
  });
}

async function start({ streamId, tabId, language, mode, showOriginal }) {
  if (session || starting) throw new Error("Đã có phiên thu âm.");
  starting = true;
  let current;
  let stream;
  let context;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { mandatory: { chromeMediaSource: "tab", chromeMediaSourceId: streamId } },
      video: false
    });
    context = new AudioContext({ sampleRate: 16000 });
    const source = context.createMediaStreamSource(stream);
    const analyser = context.createAnalyser();
    analyser.fftSize = 4096;
    source.connect(context.destination);
    source.connect(analyser);
    await context.resume();
    const track = stream.getAudioTracks()[0];
    if (track?.readyState !== "live") throw new Error("Luồng âm thanh đã kết thúc.");
    current = {
      tabId, stream, context, analyser, samples: new Float32Array(analyser.fftSize),
      level: 0, lastSound: -Infinity
    };
    current.language = language;
    current.mode = mode;
    current.translate = mode === "live" || mode === "both";
    current.summaries = mode === "summary" || mode === "both" ? [] : null;
    current.local = !current.translate && !current.summaries;
    current.localId = 0;
    current.showOriginal = current.translate && Boolean(showOriginal);
    await connect(current, source);
    if (current.translate) {
      current.stats = { lines: 0, calls: 0 };
      modelQuota.saveStats(current.stats);
    }
    session = current;
    if (current.summaries) publishSummaries(current, current.summaries);
    current.timer = setInterval(() => measure(current), 80);
    track.onended = () => {
      if (session === current) void stop();
    };
  } catch (error) {
    current?.socket?.close();
    current?.host?.disconnect();
    stream?.getTracks().forEach(track => track.stop());
    await context?.close();
    throw error;
  } finally {
    starting = false;
  }
}

async function handle(message) {
  if (message.type === "START") await start(message);
  if (message.type === "STOP") await stop();
  return state();
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || message.target !== "monitor") return;
  handle(message).then(reply, error => reply({ error: error.message }));
  return true;
});
async function connect(current, source) {
  const { context, language, tabId } = current;
  await context.audioWorklet.addModule("pcm.js");
  const node = new AudioWorkletNode(context, "pcm", { numberOfOutputs: 0 });
  current.node = node;
  node.port.onmessage = event => {
    const socket = current.socket;
    if (socket?.readyState === WebSocket.OPEN && socket.bufferedAmount < 96000) socket.send(event.data);
  };
  source.connect(node);
  await openWhisper(current);
}

function sendTranslationContext(current) {
  if (current?.local || current?.socket?.readyState !== WebSocket.OPEN) return;
  current.socket.send(JSON.stringify({
    type: "context",
    video: (localStorage.getItem("videoContext") || "").slice(0, 500).trim()
  }));
}

// The popup and offscreen document share the extension's local storage.
window.addEventListener("storage", event => {
  if (event.key === "videoContext" || event.key === null) {
    sendTranslationContext(session);
  }
});

async function openWhisper(current) {
  const { language, tabId } = current;
  const host = current.host = chrome.runtime.connect({ name: "whisper" });
  const port = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("Whisper khởi động quá lâu.")), 60000);
    host.onMessage.addListener(message => {
      clearTimeout(timer);
      resolve(message.port);
    });
    host.onDisconnect.addListener(() => {
      clearTimeout(timer);
      reject(new Error("Không thể khởi động Whisper. Kiểm tra cài đặt Native Messaging."));
    });
  });
  if (current.closed || current.stream.getAudioTracks()[0].readyState !== "live") throw new Error("Tab đã đóng.");
  const query = "?" + new URLSearchParams({
    quota: current.local ? "0" : "1",
    vi: current.translate ? "1" : "0",
    original: current.showOriginal ? "1" : "0",
    summary: current.summaries ? "1" : "0"
  });
  const socket = new WebSocket("ws://127.0.0.1:" + port + "/listen/" + language + query);
  current.socket = socket;
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => socket.close(), 6000);
    socket.onopen = () => {
      clearTimeout(timer);
      sendTranslationContext(current);
      resolve();
    };
    socket.onclose = () => {
      clearTimeout(timer);
      reject(new Error("Không thể kết nối Whisper. Hãy thử lại."));
    };
  });
  current.caption = (text, notice = false, details = {}) => chrome.runtime.sendMessage({
    target: "background", type: "CAPTION", tabId, notice, text,
    fatal: Boolean(text && current.fatal),
    lang: current.translate && !details.started && !details.failed ? "vi" : language,
    ...details
  });
  socket.onmessage = event => {
    if (session !== current || current.socket !== socket) return;
    // Whisper sends plain text when translation and summary are off.
    if (current.local) {
      void current.caption(event.data, false, { id: ++current.localId });
      return;
    }
    const data = JSON.parse(event.data);
    if (current.stats && (data.usage || data.translatedCount)) modelQuota.saveStats(current.stats, data);
    if (data.models || data.usage) modelQuota.record(data);
    if (data.models) return;
    const { id, text, warning, original, started, modelStatus, summary, deferred } = data;
    if (summary && current.summaries) {
      const format = timestamp => new Date(timestamp).toLocaleTimeString("vi-VN", { hour12: false });
      current.summaries.push({ range: format(summary.start) + " – " + format(summary.end), text: summary.text });
      publishSummaries(current, current.summaries);
      return;
    }
    if (modelStatus) current.modelStatus = modelStatus;
    if (original) return void current.caption(original, false, { id, started });
    current.warning = warning;
    if (deferred) {
      if (current.showOriginal) void current.caption("", false, { id, deferred: true });
      return;
    }
    if (text) {
      void current.caption(text, false, { id, failed: Boolean(warning) })
        .catch(error => console.warn("Caption delivery failed", error.message));
    }
  };
  current.warning = "";
  current.connectedAt = Date.now();
  socket.onclose = event => {
    if (session !== current || current.socket !== socket) return;
    console.warn("Whisper socket closed", event.code);
    if (Date.now() - current.connectedAt > 30000) current.retries = 0;
    recover(current);
  };
}

function recover(current) {
  if (session !== current || current.closed) return;
  current.socket = null;
  current.modelStatus = null;
  current.host?.disconnect();
  const attempt = current.retries = (current.retries || 0) + 1;
  if (attempt > 5) {
    current.fatal = true;
    current.warning = "Có lỗi xảy ra, hãy khởi động lại";
    void current.caption(current.warning, true);
    return;
  }
  current.warning = "Đang kết nối lại Whisper (" + attempt + "/5)…";
  void current.caption(current.warning, true);
  current.retryTimer = setTimeout(async () => {
    if (session !== current) return;
    try {
      await openWhisper(current);
      if (session === current) void current.caption("Đã kết nối lại Whisper.", true);
    } catch (error) {
      console.warn("Whisper restart failed", error.message);
      recover(current);
    }
  }, 1000 * 2 ** (attempt - 1));
}

