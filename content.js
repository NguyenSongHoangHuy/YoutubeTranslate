(() => {
  let overlay, timer, drag, position;
  let clock, width, grip, original, elapsed, slots;
  let opacity = 78, scale = 1;

  function styleFrame() {
    if (!overlay) return;
    overlay.style.setProperty("--caption-min", 10 * scale + "px");
    Object.assign(overlay.style, {
      width: width ? Math.max(280, width * scale) + "px" : `min(${60 * scale}vw, ${840 * scale}px)`,
      fontSize: `calc(clamp(13px, 1vw, 18px) * ${scale})`,
      background: "rgba(0,0,0," + opacity / 100 + ")",
      cursor: "grab",
      pointerEvents: "auto"
    });
    place();
  }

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

  chrome.storage.local.get(["captionPosition", "captionWidth", "captionOpacity", "captionScale"]).then(saved => {
    if (drag) return;
    position = saved.captionPosition;
    width = saved.captionWidth;
    scale = (saved.captionScale ?? 100) / 100;
    opacity = saved.captionOpacity ?? 78;
    styleFrame();
  });
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== "local") return;
    if (changes.captionOpacity) opacity = changes.captionOpacity.newValue ?? 78;
    if (changes.captionScale) scale = (changes.captionScale.newValue ?? 100) / 100;
    if (changes.captionOpacity || changes.captionScale) styleFrame();
  });

  function scheduleHide() {
    clearTimeout(timer);
    if (!drag && !overlay.fatal && !clock) timer = setTimeout(() => overlay.remove(), 8000);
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
      drag = { resize: event.target === grip, left: rect.left, id: event.pointerId, dx: event.clientX - rect.left, dy: event.clientY - rect.top };
      box.setPointerCapture(event.pointerId);
      box.style.cursor = drag.resize ? "ew-resize" : "grabbing";
    });
    box.addEventListener("pointermove", event => {
      if (drag?.id !== event.pointerId) return;
      if (drag.resize) {
        const pixels = Math.max(280, Math.min(event.clientX - drag.left, innerWidth - drag.left));
        width = pixels / scale;
        box.style.width = pixels + "px";
      }
      const bounds = box.style.position === "fixed"
        ? { left: 0, top: 0, width: innerWidth, height: innerHeight }
        : box.parentElement.getBoundingClientRect();
      const rect = box.getBoundingClientRect();
      const ratio = (value, space) => Math.max(0, Math.min(1, value / Math.max(1, space)));
      position = {
        x: ratio(drag.resize ? drag.left : event.clientX - bounds.left - drag.dx, bounds.width - rect.width),
        y: ratio(drag.resize ? rect.top : event.clientY - bounds.top - drag.dy, bounds.height - rect.height)
      };
      drag.moved = true;
      place();
    });
    box.addEventListener("lostpointercapture", event => {
      if (drag?.id !== event.pointerId || box !== overlay) return;
      if (drag.moved) void chrome.storage.local.set(drag.resize
        ? { captionPosition: position, captionWidth: width } : { captionPosition: position });
      drag = null;
      box.style.cursor = "grab";
      scheduleHide();
    });
    box.addEventListener("dblclick", event => {
      event.stopPropagation();
      width = position = null;
      void chrome.storage.local.remove(["captionPosition", "captionWidth"]);
      styleFrame();
      scheduleHide();
    });
  }

  function reset() {
    clearTimeout(timer);
    drag = null;
    overlay?.remove();
    clearInterval(clock);
    clock = undefined;
  }

  let panel, log, count = 0;
  function showSummaries(entries) {
    if (!entries) {
      panel?.remove();
      panel = log = null;
      count = 0;
      return;
    }
    if (!panel) {
      panel = document.createElement("div");
      Object.assign(panel.style, {
        position: "fixed", top: "7vh", right: "2vw", zIndex: "2147483646",
        width: "min(350px, 92vw)", height: "min(340px, 47vh)",
        maxWidth: "96vw", maxHeight: "90vh", minWidth: "min(230px, 90vw)", minHeight: "110px",
        resize: "both", overflow: "hidden", borderRadius: "12px",
        boxShadow: "0 4px 24px #0005", background: "rgba(18,21,27,.94)",
        textAlign: "left", font: "14px/1.5 Arial,sans-serif", color: "#f3f5f8",
        pointerEvents: "auto", direction: "ltr"
      });
      const root = panel.attachShadow({ mode: "closed" });
      const header = document.createElement("div");
      header.textContent = "Tóm tắt  ·  Mỗi 3 phút";
      header.style.cssText = "padding:11px 48px 11px 14px;font-weight:700;border-bottom:1px solid #ffffff30;cursor:move;user-select:none;touch-action:none";
      log = document.createElement("div");
      log.style.cssText = "overflow:auto;height:calc(100% - 44px);overscroll-behavior:contain;overflow-anchor:none;scrollbar-color:#626b79 transparent;user-select:text";
      log.tabIndex = 0;
      const toggle = document.createElement("button");
      toggle.type = "button";
      toggle.style.cssText = "position:absolute;top:3px;right:3px;visibility:visible;cursor:pointer;border:1px solid #ffffff30;color:#bde5ff;background:#232934;font:22px/1 Arial;padding:0";
      function collapse(hidden) {
        // Preserve the scroll layout while leaving only the toggle clickable.
        panel.style.visibility = hidden ? "hidden" : "visible";
        panel.style.resize = hidden ? "none" : "both";
        toggle.style.width = toggle.style.height = hidden ? "40px" : "36px";
        toggle.style.borderRadius = hidden ? "50%" : "9px";
        toggle.textContent = hidden ? "☰" : "−";
        toggle.title = hidden ? "Mở tóm tắt" : "Thu nhỏ tóm tắt";
        toggle.setAttribute("aria-label", toggle.title);
        toggle.setAttribute("aria-expanded", String(!hidden));
      }
      toggle.onclick = () => collapse(panel.style.visibility !== "hidden");
      collapse(false);
      root.append(header, toggle, log);
      for (const type of ["wheel","click","dblclick","mousedown","keydown"]) {
        panel.addEventListener(type, event => event.stopPropagation());
      }
      header.onpointerdown = event => {
        if (event.button !== 0) return;
        const rect = panel.getBoundingClientRect();
        header.setPointerCapture(event.pointerId);
        header.onpointermove = move => {
          const x = Math.min(innerWidth - rect.width, rect.left + move.clientX - event.clientX);
          const y = Math.min(innerHeight - rect.height, rect.top + move.clientY - event.clientY);
          panel.style.left = Math.max(0, x) / innerWidth * 100 + "vw";
          panel.style.top = Math.max(0, y) / innerHeight * 100 + "vh";
          panel.style.right = "auto";
        };
        header.onlostpointercapture = () => { header.onpointermove = null; };
      };
    }
    if (!panel.isConnected) (document.fullscreenElement || document.body).append(panel);
    if (!entries.length) {
      count = 0;
      const hint = document.createElement("div");
      hint.style.cssText = "padding:16px;color:#bdc6d4";
      hint.textContent = "Đang thu lời thoại… Bản tóm tắt đầu tiên sẽ xuất hiện sau 3 phút.";
      log.replaceChildren(hint);
      return;
    }
    if (!count) log.replaceChildren();
    const oldTop = log.scrollTop, oldHeight = log.scrollHeight;
    for (const entry of entries.slice(count)) {
      const item = document.createElement("div");
      item.style.cssText = "padding:12px 14px;border-bottom:1px solid #ffffff20;overflow-wrap:anywhere;white-space:pre-wrap";
      const stamp = document.createElement("div");
      stamp.style.cssText = "font:bold 12px/1.5 Arial;color:#94d9ff;margin-bottom:5px";
      stamp.textContent = entry.range;
      item.append(stamp, entry.text);
      log.prepend(item);
    }
    count = entries.length;
    if (oldTop > 1) log.scrollTop = oldTop + log.scrollHeight - oldHeight;
  }

  document.addEventListener("yt-navigate-start", reset);
  document.addEventListener("fullscreenchange", () => {
    if (panel) (document.fullscreenElement || document.body).append(panel);
    if (overlay?.isConnected) (document.fullscreenElement || document.body).append(overlay);
  });
  chrome.runtime.onMessage.addListener((message, sender, reply) => {
    if (message.type === "SUMMARIES") return showSummaries(message.summaries);
    if (message.type === "READY") {
      showSummaries(null);
      reset();
      reply(true);
      return;
    }
    if (message.type !== "CAPTION") return;
    const rows = message.rows || (message.text ? [message] : []);
    if (!rows.length) return reset();
    clearTimeout(timer);
    clearInterval(clock);
    clock = undefined;
    const parent = document.fullscreenElement || document.body;
    if (!overlay?.isConnected || overlay.parentElement !== parent) {
      overlay?.remove();
      drag = null;
      overlay = document.createElement("div");
      Object.assign(overlay.style, {
        position: "fixed", zIndex: "2147483647",
        userSelect: "none", touchAction: "none", maxWidth: "96vw", boxSizing: "border-box",
        color: "white", borderRadius: "8px", padding: "5px 12px",
        font: "400 1em/1.2 Arial,sans-serif",
        textAlign: "left", direction: "ltr", whiteSpace: "normal", overflowWrap: "anywhere"
      });
      slots = ["85%", "90%", "100%"].map((fontSize, i) => {
        const line = document.createElement("div");
        Object.assign(line.style, {
          fontSize, fontWeight: i === 2 ? "700" : "400", height: i === 2 ? "2.4em" : "1.2em",
          overflow: "hidden", display: "-webkit-box", webkitBoxOrient: "vertical",
          webkitLineClamp: i === 2 ? "2" : "1"
        });
        overlay.append(line);
        return line;
      });
      const footer = document.createElement("div");
      Object.assign(footer.style, {
        display: "grid", gridTemplateColumns: "minmax(0, 1fr) 7em",
        borderTop: "1px solid #ffffff40", paddingTop: "2px", marginTop: "2px",
        height: "1.2em", fontSize: "max(var(--caption-min), 65%)", color: "#ffe096"
      });
      original = document.createElement("span");
      elapsed = document.createElement("span");
      Object.assign(original.style, { overflow: "hidden", whiteSpace: "nowrap", textOverflow: "ellipsis" });
      Object.assign(elapsed.style, { textAlign: "right", fontVariantNumeric: "tabular-nums" });
      footer.append(original, elapsed);
      grip = document.createElement("div");
      Object.assign(grip.style, {
        position: "absolute", bottom: "2px", right: "2px", width: "14px", height: "14px",
        cursor: "ew-resize", background: "linear-gradient(135deg, transparent 60%, #ffffff70 60% 70%, transparent 70%)"
      });
      overlay.append(footer, grip);
      enableDrag(overlay);
      styleFrame();
      parent.append(overlay);
    }
    overlay.fatal = Boolean(rows[0].fatal);
    const waiting = rows.find(row => row.started);
    const done = rows.filter(row => !row.started).slice(-3);
    slots.forEach((line, i) => {
      const row = done[i + done.length - 3];
      const text = row ? (row.failed ? "\u26a0 " : "") + row.text : "";
      if (line.textContent === text) return;
      line.lang = row?.lang || "vi";
      line.title = line.textContent = text;
      line.style.color = row?.fatal ? "#ff5252" : row?.failed ? "#ffc18a" : ["#b3b3b3", "#ddd", "#fff"][i];
      if (i === 2 && text && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
        line.animate([{ opacity: 0.45 }, { opacity: 1 }], 150);
      }
    });
    original.lang = waiting?.lang || "";
    original.title = original.textContent = waiting?.text || "";
    elapsed.textContent = "";
    if (waiting) {
      const tick = () => {
        elapsed.textContent = (Math.max(0, Date.now() - waiting.started) / 1000).toFixed(1) + " s";
      };
      tick();
      clock = setInterval(tick, 100);
    }
    scheduleHide();
  });
  void chrome.runtime.sendMessage({ target: "background", type: "SUMMARY_READY" }).catch(() => {});
})();


