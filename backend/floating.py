"""Windows caption window. All Tk operations run on the same thread."""
import ctypes
import json
import os
from pathlib import Path
from queue import Empty
import sys
import time


def run(messages):
    tcl = Path(sys.executable).parent / "tcl"
    if tcl.is_dir():
        os.environ["TCL_LIBRARY"] = str(tcl / "tcl8.6")
        os.environ["TK_LIBRARY"] = str(tcl / "tk8.6")
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.91)
    root.configure(bg="#131519", padx=8, pady=3, cursor="fleur")
    user = ctypes.windll.user32
    left, top, width, height = [user.GetSystemMetrics(i) for i in range(76, 80)]
    save = Path(os.environ["LOCALAPPDATA"]) / "YouTubeTranslate" / "position.json"
    default_width = min(840, int(root.winfo_screenwidth() * .6))
    base_width = default_width
    scale = 1.0
    pos = None
    try:
        state = json.loads(save.read_text())
        if isinstance(state, list):  # Positions saved before resizing was supported.
            state = {"pos": state}
        if state.get("pos"):
            x, y = state["pos"]
            pos = int(x), int(y)
        saved_width = int(state.get("width", default_width))
        # Older versions saved the default width even when only moving the window.
        old_default = min(1000, int(root.winfo_screenwidth() * .7))
        if saved_width != old_default or state.get("compact"):
            base_width = saved_width
    except (OSError, ValueError, TypeError, AttributeError):
        pass

    drag = timer = pending = fade = None
    labels = []
    for size in (10, 11, 12):
        label = tk.Label(root, bg="#131519", width=1, height=2 if size == 12 else 1, anchor="nw",
                         font=("Segoe UI", size, "bold" if size == 12 else "normal"),
                         justify="left", padx=0, pady=0, borderwidth=0)
        label.pack(fill="x")
        labels.append(label)
    tk.Frame(root, height=1, bg="#505258").pack(fill="x", pady=2)
    footer = tk.Frame(root, bg="#131519")
    footer.pack(fill="x")
    def footer_label(anchor, columns):
        return tk.Label(footer, bg="#131519", fg="#ffe096", height=1, width=columns,
                        anchor=anchor, font=("Segoe UI", 8))

    grip = footer_label("e", 2)
    grip.configure(text="\u25e2", cursor="sb_h_double_arrow", fg="#aaa")
    grip.pack(side="right")
    elapsed = footer_label("e", 10)
    elapsed.pack(side="right")
    original = footer_label("w", 1)
    original.pack(side="left", fill="x", expand=True)

    def set_scale(percent):
        nonlocal scale
        scale = percent / 100
        for label, size in zip(labels, (10, 11, 12)):
            weight = "bold" if size == 12 else "normal"
            label.configure(font=("Segoe UI", round(size * scale), weight))
        for label in (original, elapsed, grip):
            label.configure(font=("Segoe UI", round(8 * scale)))
        place()

    def place():
        frame_width = max(280, min(width, round(base_width * scale)))
        for label in labels:
            label.configure(wraplength=frame_width - 20)
        root.update_idletasks()
        h = root.winfo_reqheight()
        x, y = pos or ((root.winfo_screenwidth()-frame_width)//2, int(root.winfo_screenheight()*.9)-h)
        x = max(left, min(x, left+width-frame_width))
        y = max(top, min(y, top+height-h))
        root.geometry(f"{frame_width}x{h}+{x}+{y}")

    def persist():
        try:
            save.parent.mkdir(exist_ok=True)
            save.write_text(json.dumps({"pos": pos, "width": base_width, "compact": True}))
        except OSError:
            pass

    def schedule():
        nonlocal timer
        if timer:
            root.after_cancel(timer)
        timer = None if drag or pending else root.after(8000, root.withdraw)

    def press(event):
        nonlocal drag
        drag = event.x_root-root.winfo_x(), event.y_root-root.winfo_y(), event.widget is grip
        schedule()

    def move(event):
        nonlocal pos, base_width
        if not drag:
            return
        if drag[2]:
            pos = root.winfo_x(), root.winfo_y()
            pixels = max(280, min(left + width - pos[0], event.x_root - pos[0] + 14))
            base_width = round(pixels / scale)
        else:
            pos = event.x_root-drag[0], event.y_root-drag[1]
        place()

    def release(event):
        nonlocal drag
        if drag:
            drag = None
            schedule()
            persist()

    def reset(event):
        nonlocal pos, drag, base_width
        pos = drag = None
        base_width = default_width
        place()
        schedule()
        persist()

    root.bind("<ButtonPress-1>", press)
    root.bind("<B1-Motion>", move)
    root.bind("<ButtonRelease-1>", release)
    root.bind("<Double-Button-1>", reset)

    def brighten(step=0):
        nonlocal fade
        value = 120 + 27 * step
        labels[2].configure(fg=f"#{value:02x}{value:02x}{value:02x}")
        fade = root.after(30, brighten, step + 1) if step < 5 else None

    def render(rows):
        nonlocal pending, fade
        pending = next((r for r in rows if r.get("started")), None)
        done = [r for r in rows if not r.get("started")][-3:]
        for i, row in enumerate([{}] * (3 - len(done)) + done):
            label = labels[i]
            text = ("\u26a0 " if row.get("failed") else "") + row.get("text", "")
            if label.cget("text") == text:
                continue
            if i == 2 and fade:
                root.after_cancel(fade)
                fade = None
            color = "#ffc18a" if row.get("failed") else ("#b3b3b3", "#ddd", "#fff")[i]
            label.configure(text=text, fg=color)
            if i == 2 and text and not row.get("failed"):
                brighten()
        original.configure(text=" ".join(pending["text"].split()) if pending else "")
        if not pending:
            elapsed.configure(text="")

    # A separate top-level keeps the history visible when captions time out.
    panel = tk.Toplevel(root)
    panel.withdraw()
    panel.overrideredirect(True)
    panel.attributes("-topmost", True)
    panel.configure(bg="#161a21")
    panel.geometry(f"350x320+{max(0, root.winfo_screenwidth()-375)}+60")
    titlebar = tk.Frame(panel, bg="#232934")
    titlebar.pack(fill="x")
    header = tk.Label(titlebar, text="Tóm tắt  ·  Mỗi 3 phút", anchor="w", cursor="fleur",
                      padx=12, pady=8, bg="#232934", fg="white", font=("Segoe UI", 11, "bold"))
    header.pack(side="left", fill="x", expand=True)
    icon = tk.Toplevel(root)
    icon.withdraw()
    icon.overrideredirect(True)
    icon.attributes("-topmost", True)
    minimized = False

    def toggle_summary():
        nonlocal minimized
        minimized = not minimized
        if minimized:
            x = panel.winfo_rootx() + panel.winfo_width() - 42
            y = panel.winfo_rooty()
            icon.geometry(f"42x42+{x}+{y}")
            panel.withdraw()
            icon.deiconify()
        else:
            icon.withdraw()
            panel.deiconify()

    for parent, symbol in ((titlebar, "−"), (icon, "☰")):
        tk.Button(parent, text=symbol, command=toggle_summary, font=("Segoe UI Symbol", 15),
                  relief="flat", borderwidth=0, bg="#232934", fg="#bde5ff", cursor="hand2",
                  activebackground="#35445a", activeforeground="white", padx=9, pady=0
                  ).pack(side="right", fill="both", expand=parent is icon)
    scroll = tk.Scrollbar(panel)
    scroll.pack(side="right", fill="y")
    log = tk.Text(panel, wrap="word", state="disabled", bg="#161a21", fg="#f3f5f8",
                  padx=12, pady=8, font=("Segoe UI", 10), relief="flat", highlightthickness=0,
                  yscrollcommand=scroll.set)
    log.pack(fill="both", expand=True)
    scroll.configure(command=log.yview)
    log.tag_configure("stamp", foreground="#94d9ff", font=("Segoe UI", 9, "bold"), spacing3=4)
    summary_count = 0

    def move_panel(event):
        x = max(left, min(left+width-panel.winfo_width(), event.x_root-panel.offset[0]))
        y = max(top, min(top+height-panel.winfo_height(), event.y_root-panel.offset[1]))
        panel.geometry(f"+{x}+{y}")

    def press_panel(event):
        panel.offset = event.x, event.y

    header.bind("<ButtonPress-1>", press_panel)
    header.bind("<B1-Motion>", move_panel)

    def show_summaries(entries):
        nonlocal summary_count, minimized
        if entries is None:
            minimized = False
            icon.withdraw()
            panel.withdraw()
            summary_count = 0
            return
        log.configure(state="normal")
        if not summary_count or not entries:
            log.delete("1.0", "end")
            summary_count = 0
        if not entries:
            log.insert("1.0", "Đang thu lời thoại… Bản tóm tắt đầu tiên sẽ xuất hiện sau 3 phút.")
        at_top = log.yview()[0] == 0
        log.mark_set("reading", "@0,0")
        for entry in entries[summary_count:]:
            log.insert("1.0", entry["text"] + "\n\n", ())
            log.insert("1.0", entry["range"] + "\n", "stamp")
        summary_count = len(entries)
        log.configure(state="disabled")
        if not minimized:
            panel.deiconify()
        log.yview("1.0" if at_top else "reading")

    def poll():
        nonlocal drag, pending
        try:
            while True:
                rows = messages.get_nowait()
                if isinstance(rows, dict) and "summaries" in rows:
                    show_summaries(rows["summaries"])
                    continue
                if isinstance(rows, dict):
                    percent = rows.get("captionScale", 100)
                    if percent != round(scale * 100):
                        set_scale(percent)
                    root.attributes("-alpha", rows["captionOpacity"] / 100)
                    continue
                if not rows:
                    drag = pending = None
                    root.withdraw()
                    continue
                render(rows)
                if not root.winfo_viewable():
                    place()
                    root.deiconify()
                schedule()
        except Empty:
            if pending:
                seconds = max(0, time.time() - pending["started"] / 1000)
                elapsed.configure(text=f"{seconds:.1f} s")
            root.after(100, poll)

    poll()
    root.mainloop()
