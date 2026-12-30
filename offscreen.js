let socket;
let tabStream;
let audioContext;
let sourceNode;
let processorNode;
let activeTabId;
let isCapturing = false;
let backendReportedError = false;
let previousSample = null;
let resamplePosition = 0;

function notifyBackground(message) {
  void chrome.runtime.sendMessage({
    target: "background",
    ...message
  });
}

function setStatus(status) {
  notifyBackground({ type: "STATUS", status });
}

function resampleTo16k(input, inputRate) {
  const mono = new Float32Array(input.length);
  for (let index = 0; index < input.length; index += 1) {
    let sample = 0;
    for (let channel = 0; channel < input.numberOfChannels; channel += 1) {
      sample += input.getChannelData(channel)[index];
    }
    mono[index] = sample / input.numberOfChannels;
  }

  let combined = mono;
  if (previousSample !== null) {
    combined = new Float32Array(mono.length + 1);
    combined[0] = previousSample;
    combined.set(mono, 1);
  }
  const step = inputRate / 16000;
  const output = [];

  while (resamplePosition < combined.length - 1) {
    const lower = Math.floor(resamplePosition);
    const fraction = resamplePosition - lower;
    output.push(
      combined[lower] * (1 - fraction) +
      combined[lower + 1] * fraction
    );
    resamplePosition += step;
  }

  previousSample = combined[combined.length - 1];
  resamplePosition -= combined.length - 1;

  const pcm = new Int16Array(output.length);
  for (let index = 0; index < output.length; index += 1) {
    const sample = Math.max(-1, Math.min(1, output[index]));
    pcm[index] = sample < 0 ? sample * 32768 : sample * 32767;
  }
  return pcm;
}

async function stopCapture() {
  isCapturing = false;
  if (processorNode) {
    processorNode.onaudioprocess = null;
    processorNode.disconnect();
    processorNode = null;
  }
  if (sourceNode) {
    sourceNode.disconnect();
    sourceNode = null;
  }
  if (tabStream) {
    tabStream.getTracks().forEach((track) => track.stop());
    tabStream = null;
  }
  if (audioContext) {
    await audioContext.close();
    audioContext = null;
  }
  if (socket && socket.readyState === WebSocket.OPEN) {
    socket.send(JSON.stringify({ type: "stop" }));
  }
  socket = null;
  previousSample = null;
  resamplePosition = 0;
  setStatus("stopped");
}

async function startCapture(streamId, tabId) {
  if (isCapturing) {
    throw new Error("Đang có phiên thu âm hoạt động.");
  }

  activeTabId = tabId;
  backendReportedError = false;
  socket = new WebSocket("ws://127.0.0.1:8765/ws");
  try {
    await new Promise((resolve, reject) => {
      const timeout = setTimeout(() => {
        socket.close();
        reject(new Error("Backend không mở được kết nối WebSocket."));
      }, 8000);
      socket.addEventListener("open", () => {
        clearTimeout(timeout);
        resolve();
      }, { once: true });
      socket.addEventListener("error", () => {
        clearTimeout(timeout);
        reject(new Error("Không kết nối được backend WebSocket."));
      }, { once: true });
    });
  } catch (error) {
    socket = null;
    throw error;
  }

  try {
    tabStream = await navigator.mediaDevices.getUserMedia({
      audio: {
        mandatory: {
          chromeMediaSource: "tab",
          chromeMediaSourceId: streamId
        }
      },
      video: false
    });

    audioContext = new AudioContext();
    sourceNode = audioContext.createMediaStreamSource(tabStream);
    processorNode = audioContext.createScriptProcessor(4096, 2, 2);
    processorNode.onaudioprocess = (event) => {
      for (let channel = 0; channel < event.outputBuffer.numberOfChannels; channel += 1) {
        const inputChannel = Math.min(channel, event.inputBuffer.numberOfChannels - 1);
        event.outputBuffer.getChannelData(channel).set(
          event.inputBuffer.getChannelData(inputChannel)
        );
      }

      if (!isCapturing || socket?.readyState !== WebSocket.OPEN) {
        return;
      }

      const pcm = resampleTo16k(event.inputBuffer, audioContext.sampleRate);
      if (pcm.length > 0) {
        socket.send(pcm.buffer);
      }
    };

    sourceNode.connect(processorNode);
    processorNode.connect(audioContext.destination);
    await audioContext.resume();
    isCapturing = true;
    setStatus("running");

    socket.addEventListener("message", (event) => {
      let message;
      try {
        message = JSON.parse(event.data);
      } catch {
        notifyBackground({
          type: "ERROR",
          tabId: activeTabId,
          error: "Backend trả về dữ liệu không hợp lệ."
        });
        return;
      }

      if (message.type === "caption") {
        notifyBackground({
          type: "CAPTION",
          tabId: activeTabId,
          caption: message.caption
        });
      } else if (message.type === "error") {
        backendReportedError = true;
        notifyBackground({
          type: "ERROR",
          tabId: activeTabId,
          error: message.message
        });
      }
    });

    socket.addEventListener("close", () => {
      if (isCapturing) {
        void stopCapture();
        if (!backendReportedError) {
          notifyBackground({
            type: "ERROR",
            tabId: activeTabId,
            error: "Kết nối backend đã đóng."
          });
        }
      }
    });
  } catch (error) {
    await stopCapture();
    throw error;
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (sender.id !== chrome.runtime.id || message.target !== "offscreen") {
    return;
  }

  if (message.type === "START") {
    startCapture(message.streamId, message.tabId)
      .then(() => sendResponse({ ok: true }))
      .catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }

  if (message.type === "STOP") {
    stopCapture()
      .then(() => sendResponse({ ok: true }))
      .catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }

  if (message.type === "GET_STATE") {
    sendResponse({ isCapturing });
  }
});
