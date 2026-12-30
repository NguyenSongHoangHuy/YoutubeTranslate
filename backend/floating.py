"""Windows caption window. All Tk operations run on the same thread."""
import ctypes
import json
import os
from pathlib import Path
from queue import Empty
import sys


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
    root.configure(bg="#131519", padx=12, pady=6, cursor="fleur")
    user = ctypes.windll.user32
    left, top, width, height = [user.GetSystemMetrics(i) for i in range(76, 80)]
    save = Path(os.environ["LOCALAPPDATA"]) / "YouTubeTranslate" / "position.json"
    pos = None
    try:
        x, y = json.loads(save.read_text())
        pos = int(x), int(y)
    except (OSError, ValueError, TypeError):
        pass
    drag = timer = None
    labels = [tk.Label(root, bg="#131519", fg="#ddd", wraplength=min(850, int(root.winfo_screenwidth()*.8)),
                       font=("Segoe UI", 12), justify="center") for _ in range(3)]

    def place():
        root.update_idletasks()
        w, h = root.winfo_reqwidth(), root.winfo_reqheight()
        x, y = pos or ((root.winfo_screenwidth()-w)//2, int(root.winfo_screenheight()*.9)-h)
        x = max(left, min(x, left+width-w))
        y = max(top, min(y, top+height-h))
        root.geometry(f"+{x}+{y}")

    def schedule():
        nonlocal timer
        if timer:
            root.after_cancel(timer)
        timer = None if drag else root.after(8000, root.withdraw)

    def press(event):
        nonlocal drag
        drag = event.x_root-root.winfo_x(), event.y_root-root.winfo_y()
        schedule()

    def move(event):
        nonlocal pos
        if drag:
            pos = event.x_root-drag[0], event.y_root-drag[1]
            place()

    def release(event):
        nonlocal drag
        drag = None
        schedule()
        try:
            save.parent.mkdir(exist_ok=True)
            save.write_text(json.dumps(pos))
        except OSError:
            pass

    def reset(event):
        nonlocal pos, drag
        pos = drag = None
        place()
        schedule()

    root.bind("<ButtonPress-1>", press)
    root.bind("<B1-Motion>", move)
    root.bind("<ButtonRelease-1>", release)
    root.bind("<Double-Button-1>", reset)

    def poll():
        nonlocal drag
        try:
            while True:
                rows = messages.get_nowait()
                if not rows:
                    drag = None
                    root.withdraw()
                    continue
                for label in labels:
                    label.pack_forget()
                for i, row in enumerate(rows):
                    latest = i == len(rows)-1
                    labels[i].configure(text=row["text"], fg="white" if latest else "#ddd",
                                        font=("Segoe UI", 12, "bold" if latest else "normal"))
                    labels[i].pack()
                place()
                root.deiconify()
                schedule()
        except Empty:
            root.after(80, poll)

    poll()
    root.mainloop()
