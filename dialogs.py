"""Small pop-up windows for the tray app.

Each dialog runs as its own short-lived process (the tray app starts it and
reads one line of JSON from stdout). Windows dialogs misbehave when opened from
inside the tray icon's event handler, and a separate process can never leave a
stuck window behind in the tray app.

  python dialogs.py start '{"default_speakers": null}'
  python dialogs.py after_stop '{"title": "Ops Planning", "busy": "Weekly sync"}'
  python dialogs.py pick_folder '{"initial": "C:/Users/me/Documents/Meetings"}'
"""
import json
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog


def bring_to_front(root: tk.Tk, widget=None):
    """Windows only gives keyboard focus to the foreground window, so push it there."""
    root.attributes("-topmost", True)
    root.lift()
    root.update_idletasks()
    try:
        import ctypes
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        ctypes.windll.user32.SetForegroundWindow(hwnd)
    except Exception:
        pass
    root.focus_force()
    if widget is not None:
        widget.focus_force()


def center(root: tk.Tk):
    root.update_idletasks()
    w, h = root.winfo_width(), root.winfo_height()
    root.geometry(f"+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 3}")


def start_dialog(opts: dict):
    result = {}
    root = tk.Tk()
    root.title("Start meeting recording")
    root.resizable(False, False)

    tk.Label(root, text="Meeting title").grid(row=0, column=0, sticky="w", padx=12, pady=(12, 2))
    title_var = tk.StringVar(value="Meeting")
    title = tk.Entry(root, textvariable=title_var, width=42)
    title.grid(row=1, column=0, columnspan=2, padx=12)

    tk.Label(root, text="Roughly how many people will speak? (optional)").grid(
        row=2, column=0, sticky="w", padx=12, pady=(10, 2))
    default = opts.get("default_speakers")
    spk_var = tk.StringVar(value=str(default) if default else "")
    tk.Entry(root, textvariable=spk_var, width=6).grid(row=3, column=0, sticky="w", padx=12)

    def ok(_=None):
        result["title"] = title_var.get().strip() or "Meeting"
        txt = spk_var.get().strip()
        result["speakers"] = int(txt) if txt.isdigit() and int(txt) > 0 else None
        root.destroy()

    btns = tk.Frame(root)
    btns.grid(row=4, column=0, columnspan=2, pady=12, padx=12, sticky="e")
    tk.Button(btns, text="Start recording", command=ok, width=14).pack(side="left", padx=4)
    tk.Button(btns, text="Cancel", command=root.destroy, width=8).pack(side="left")
    root.bind("<Return>", ok)
    root.bind("<Escape>", lambda _: root.destroy())

    center(root)

    def focus_title():
        bring_to_front(root, title)
        title.select_range(0, "end")
        title.icursor("end")

    root.after(50, focus_title)
    root.after(300, lambda: root.attributes("-topmost", False))
    root.mainloop()
    return result or None


def after_stop_dialog(opts: dict):
    """Ask whether to transcribe now or add the meeting to the queue."""
    choice = {"action": "queue"}  # closing the window = queue it (nothing is lost)
    root = tk.Tk()
    root.title("Meeting saved")
    root.resizable(False, False)

    msg = f"\u201c{opts.get('title', 'Meeting')}\u201d is saved.\n\nTranscribe it now, or add it to the queue for later?"
    if opts.get("busy"):
        msg += f"\n\n(\u201c{opts['busy']}\u201d is transcribing now; this one would start after it.)"
    tk.Label(root, text=msg, justify="left", wraplength=360).pack(padx=16, pady=(14, 8), anchor="w")

    def pick(action):
        choice["action"] = action
        root.destroy()

    btns = tk.Frame(root)
    btns.pack(padx=16, pady=(4, 14), anchor="e")
    now = tk.Button(btns, text="Transcribe now", width=15, command=lambda: pick("now"))
    now.pack(side="left", padx=4)
    tk.Button(btns, text="Add to queue", width=13, command=lambda: pick("queue")).pack(side="left")
    root.bind("<Return>", lambda _: pick("now"))
    root.bind("<Escape>", lambda _: pick("queue"))

    center(root)
    root.after(50, lambda: bring_to_front(root, now))
    root.after(300, lambda: root.attributes("-topmost", False))
    root.mainloop()
    return choice


def pick_folder_dialog(opts: dict):
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    root.update()
    initial = opts.get("initial")
    try:
        chosen = filedialog.askdirectory(
            parent=root, title="Choose a meeting folder to re-transcribe",
            initialdir=initial if initial and Path(initial).exists() else None, mustexist=True)
    finally:
        root.destroy()
    return {"path": chosen} if chosen else None


DIALOGS = {"start": start_dialog, "after_stop": after_stop_dialog, "pick_folder": pick_folder_dialog}

if __name__ == "__main__":
    name = sys.argv[1]
    opts = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    print(json.dumps(DIALOGS[name](opts)))
