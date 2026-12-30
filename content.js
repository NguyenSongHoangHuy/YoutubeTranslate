(() => {
  let overlay, timer, drag, position;
  const history = [];

  function place() {
    if (!overlay) return;
    const x = position ? position.x * 100 : 50;
    const y = position ? position.y * 100 : 0;
    Object.assign(overlay.style, {
      left: x + "%", top: position ? y + "%" : "auto",
      bottom: position ? "auto" : "10%",
      transform: "translate(-" + x + "%, -" + y + "%)"
    });
  }

  chrome.storage.local.get("captionPosition").then(saved => {
    if (drag || position) return;
    position = saved.captionPosition;
    place();
  });

  function scheduleHide() {
    clearTimeout(timer);
    if (!drag && !overlay.fatal) timer = setTimeout(() => overlay.remove(), 8000);
  }

  function enableDrag(box) {
    box.title = "Kéo để di chuyển · Nhấp đúp để về vị trí mặc định";
    for (const type of ["mousedown", "mouseup", "click", "pointerup"]) {
      box.addEventListener(type, event => event.stopPropagation());
    }
    box.addEventListener("pointerdown", event => {
      if (event.button !== 0 || drag) return;
      event.stopPropagation();
      event.preventDefault();
      clearTimeout(timer);
      const rect = box.getBoundingClientRect();
      drag = { id: event.pointerId, dx: event.clientX - rect.left, dy: event.clientY - rect.top };
      box.setPointerCapture(event.pointerId);
      box.style.cursor = "grabbing";
    });
    box.addEventListener("pointermove", event => {
      if (drag?.id !== event.pointerId) return;
      const bounds = box.style.position === "fixed"
        ? { left: 0, top: 0, width: innerWidth, height: innerHeight }
        : box.parentElement.getBoundingClientRect();
      const rect = box.getBoundingClientRect();
      const ratio = (value, space) => Math.max(0, Math.min(1, value / Math.max(1, space)));
      position = {
        x: ratio(event.clientX - bounds.left - drag.dx, bounds.width - rect.width),
        y: ratio(event.clientY - bounds.top - drag.dy, bounds.height - rect.height)
      };
      drag.moved = true;
      place();
    });
    box.addEventListener("lostpointercapture", event => {
      if (drag?.id !== event.pointerId || box !== overlay) return;
      if (drag.moved) void chrome.storage.local.set({ captionPosition: position });
      drag = null;
      box.style.cursor = "grab";
      scheduleHide();
    });
    box.addEventListener("dblclick", event => {
      event.stopPropagation();
      position = null;
      void chrome.storage.local.remove("captionPosition");
      place();
      scheduleHide();
    });
  }

  function reset() {
    clearTimeout(timer);
    drag = null;
    overlay?.remove();
    history.length = 0;
  }

  document.addEventListener("yt-navigate-start", reset);
  document.addEventListener("fullscreenchange", () => {
    if (overlay?.isConnected) (document.fullscreenElement || document.body).append(overlay);
  });
  chrome.runtime.onMessage.addListener((message, sender, reply) => {
    if (message.type === "READY") {
      reset();
      reply(true);
      return;
    }
    if (message.type !== "CAPTION") return;
    if (!message.text) return reset();
    clearTimeout(timer);
    if (!message.notice) {
      history.push({ text: message.text, lang: message.lang });
      if (history.length > 3) history.shift();
    }
    const parent = document.fullscreenElement || document.body;
    if (!overlay?.isConnected || overlay.parentElement !== parent) {
      overlay?.remove();
      drag = null;
      overlay = document.createElement("div");
      Object.assign(overlay.style, {
        position: "fixed", zIndex: "2147483647",
        cursor: "grab", userSelect: "none", touchAction: "none", pointerEvents: "auto",
        width: "max-content", maxWidth: "82%", maxHeight: "100%", boxSizing: "border-box",
        color: "white", background: "rgba(0,0,0,.78)", borderRadius: "6px",
        padding: "5px 10px", font: "400 clamp(14px, 1.15vw, 22px)/1.35 Arial,sans-serif",
        textAlign: "center", overflowWrap: "anywhere"
      });
      enableDrag(overlay);
      place();
      parent.append(overlay);
    }
    overlay.fatal = Boolean(message.fatal);
    overlay.replaceChildren();
    const rows = message.notice ? [message] : history;
    rows.forEach(({ text, lang }, index) => {
      const line = document.createElement("div");
      line.lang = lang || "vi";
      line.textContent = text;
      if (message.fatal) line.style.color = "#ff5252";
      if (index === rows.length - 1) line.style.fontWeight = "600";
      else line.style.color = "#d4d4d4";
      overlay.append(line);
    });
    scheduleHide();
  });
})();


