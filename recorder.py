"""Meeting Recorder - system tray app.

Records the microphone in fixed-length chunks (default 15 minutes) into a
session folder. When you stop, it asks whether to transcribe now or add the
meeting to a queue. Transcriptions run one at a time in the background; each
joins the chunks and produces one speaker-labeled transcript.

Run:  pythonw recorder.py            (tray app, no console)
      python recorder.py --list-devices
"""
import argparse
import datetime as dt
import json
import logging
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

import sounddevice as sd
import soundfile as sf
import pystray
from PIL import Image, ImageDraw

from common import APP_DIR, load_config, read_json, slugify, write_json

LOG_PATH = APP_DIR / "recorder.log"
logging.basicConfig(
    filename=LOG_PATH,
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("recorder")


# --------------------------------------------------------------------------- #
# Recording engine
# --------------------------------------------------------------------------- #
class Recorder:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.session_dir: Path | None = None
        self.stream: sd.InputStream | None = None
        self.q: queue.Queue = queue.Queue()
        self.writer_thread: threading.Thread | None = None
        self.recording = False
        self.paused = False
        self.sample_rate = 16000
        self.status_flags = 0

    # --- public ---------------------------------------------------------- #
    def start(self, title: str, expected_speakers: int | None) -> Path:
        if self.recording:
            raise RuntimeError("Already recording")
        device = self.cfg.get("input_device")
        info = sd.query_devices(device, "input")
        self.sample_rate = int(self.cfg.get("sample_rate") or info["default_samplerate"])

        now = dt.datetime.now()
        folder = f"{now:%Y-%m-%d_%H%M}_{slugify(title)}"
        self.session_dir = self.cfg["meetings_folder"] / folder
        (self.session_dir / "chunks").mkdir(parents=True, exist_ok=True)

        write_json(self.session_dir / "session.json", {
            "title": title,
            "started": now.isoformat(timespec="seconds"),
            "ended": None,
            "expected_speakers": expected_speakers,
            "input_device": info["name"],
            "sample_rate": self.sample_rate,
            "chunk_minutes": self.cfg["chunk_minutes"],
            "pauses": [],
            "status": "recording",
        })

        self.q = queue.Queue()
        self.paused = False
        self.recording = True
        self.writer_thread = threading.Thread(target=self._writer, daemon=True)
        self.writer_thread.start()

        self.stream = sd.InputStream(
            device=device,
            channels=1,
            samplerate=self.sample_rate,
            dtype="float32",
            callback=self._callback,
        )
        self.stream.start()
        log.info("Recording started: %s (%s @ %d Hz)", self.session_dir, info["name"], self.sample_rate)
        return self.session_dir

    def toggle_pause(self) -> bool:
        self.paused = not self.paused
        meta = read_json(self.session_dir / "session.json", {})
        stamp = dt.datetime.now().isoformat(timespec="seconds")
        if self.paused:
            meta.setdefault("pauses", []).append({"paused": stamp, "resumed": None})
        elif meta.get("pauses"):
            meta["pauses"][-1]["resumed"] = stamp
        write_json(self.session_dir / "session.json", meta)
        log.info("Paused" if self.paused else "Resumed")
        return self.paused

    def stop(self) -> Path:
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()
            self.stream = None
        self.recording = False
        self.q.put(None)  # sentinel: writer flushes and exits
        if self.writer_thread:
            self.writer_thread.join(timeout=30)
        meta = read_json(self.session_dir / "session.json", {})
        meta["ended"] = dt.datetime.now().isoformat(timespec="seconds")
        meta["status"] = "recorded"
        if self.status_flags:
            meta["audio_warnings"] = "input overflow occurred; small gaps possible"
        write_json(self.session_dir / "session.json", meta)
        log.info("Recording stopped: %s", self.session_dir)
        return self.session_dir

    # --- internals ------------------------------------------------------- #
    def _callback(self, indata, frames, time_info, status):
        if status:
            self.status_flags += 1
        if not self.paused:
            self.q.put(indata.copy())

    def _writer(self):
        chunk_frames = int(self.cfg["chunk_minutes"] * 60 * self.sample_rate)
        index, written, f = 0, 0, None
        try:
            while True:
                block = self.q.get()
                if block is None:
                    break
                while len(block):
                    if f is None:
                        index += 1
                        path = self.session_dir / "chunks" / f"chunk_{index:03d}.flac"
                        f = sf.SoundFile(path, "w", samplerate=self.sample_rate,
                                         channels=1, format="FLAC", subtype="PCM_16")
                        written = 0
                    room = chunk_frames - written
                    part, block = block[:room], block[room:]
                    f.write(part)
                    written += len(part)
                    if written >= chunk_frames:
                        f.close()  # a finished chunk is safe on disk
                        log.info("Chunk %d closed", index)
                        f = None
        except Exception:
            log.exception("Writer failed")
        finally:
            if f is not None:
                f.close()


# --------------------------------------------------------------------------- #
# Pop-up dialogs (run as a separate process - see dialogs.py)
# --------------------------------------------------------------------------- #
def run_dialog(name: str, opts: dict | None = None):
    try:
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # let the dialog take focus
    except Exception:
        pass
    try:
        r = subprocess.run(
            [sys.executable, str(APP_DIR / "dialogs.py"), name, json.dumps(opts or {})],
            capture_output=True, text=True, cwd=str(APP_DIR),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        lines = r.stdout.strip().splitlines()
        if r.returncode != 0:
            log.error("Dialog %s failed: %s", name, r.stderr[-2000:])
        return json.loads(lines[-1]) if lines else None
    except Exception:
        log.exception("Dialog %s failed", name)
        return None


# --------------------------------------------------------------------------- #
# Tray app
# --------------------------------------------------------------------------- #
def make_icon(color: str) -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((6, 6, 58, 58), fill=color, outline="white", width=3)
    return img


ICONS = {
    "idle": make_icon("#6b7280"),
    "recording": make_icon("#dc2626"),
    "paused": make_icon("#f59e0b"),
}

STATUS_TEXT = {
    "transcribed": "transcribed",
    "failed": "FAILED",
    "transcribing": "was transcribing",
    "queued": "queued",
    "recorded": "not transcribed",
    "recording": "incomplete",
}
MAX_LISTED = 15


def meeting_label(path: Path, status: str) -> str:
    meta = read_json(path / "session.json", {}) or {}
    title = meta.get("title") or path.name
    when = path.name[:15].replace("_", " ")             # "2026-12-11 1054"
    if len(when) == 15 and when[11:].isdigit():
        when = f"{when[:13]}:{when[13:]}"               # "2026-12-11 10:54"
    return f"{when}  {title}  ({status})"


def set_session_status(path: Path, status: str):
    meta = read_json(path / "session.json", {}) or {}
    meta["status"] = status
    write_json(path / "session.json", meta)


class TrayApp:
    def __init__(self):
        self.cfg = load_config()
        self.rec = Recorder(self.cfg)
        # transcription queue: one at a time, in order
        self.lock = threading.Condition()
        self.waiting: list[Path] = []
        self.current: Path | None = None
        self._dialog_open = False
        self._stop = threading.Event()
        self.icon = pystray.Icon("meeting-recorder", ICONS["idle"], "Meeting Recorder - idle",
                                 menu=self._menu())

    # --- menu --------------------------------------------------------------- #
    def _menu(self):
        M, I = pystray.Menu, pystray.MenuItem
        return M(
            I("Start recording...", self.on_start, default=True,
              visible=lambda _: not self.rec.recording),
            I(lambda _: "Resume" if self.rec.paused else "Pause (break)", self.on_pause,
              visible=lambda _: self.rec.recording),
            I("Stop recording", self.on_stop, visible=lambda _: self.rec.recording),
            M.SEPARATOR,
            I(lambda _: f"Transcription queue ({self._queue_count()})", M(self._queue_items)),
            I("Re-transcribe meeting", M(self._meeting_items)),
            M.SEPARATOR,
            I("Open meetings folder", self.on_open_folder),
            I("Quit", self.on_quit),
        )

    def _sessions(self):
        folder = self.cfg["meetings_folder"]
        if not folder.exists():
            return []
        return sorted((p for p in folder.iterdir() if (p / "chunks").is_dir()), reverse=True)

    def _status(self, path: Path) -> str:
        if self.current == path:
            return "transcribing now"
        if path in self.waiting:
            return "waiting"
        meta = read_json(path / "session.json", {}) or {}
        return STATUS_TEXT.get(meta.get("status", ""), meta.get("status", "?"))

    def _queued_on_disk(self):
        """Meetings set aside with 'Add to queue' that aren't already lined up."""
        out = []
        for p in self._sessions():
            if p == self.current or p in self.waiting:
                continue
            if (read_json(p / "session.json", {}) or {}).get("status") == "queued":
                out.append(p)
        return sorted(out)  # oldest first

    def _queue_count(self) -> int:
        return len(self._queued_on_disk()) + len(self.waiting) + (1 if self.current else 0)

    def _queue_items(self):
        I, M = pystray.MenuItem, pystray.Menu

        def action(path):
            return lambda icon, item: self.enqueue(path)

        items = []
        if self.current:
            items.append(I(f"Transcribing now: {meeting_label(self.current, 'in progress')}", None, enabled=False))
        for p in self.waiting:
            items.append(I(f"Up next: {meeting_label(p, 'waiting')}", None, enabled=False))
        queued = self._queued_on_disk()
        if items and queued:
            items.append(M.SEPARATOR)
        items += [I(meeting_label(p, "click to transcribe"), action(p)) for p in queued]
        if not items:
            items = [I("Queue is empty", None, enabled=False)]
        items += [M.SEPARATOR,
                  I("Transcribe all queued", self.on_transcribe_all, enabled=bool(queued))]
        return items

    def _meeting_items(self):
        I, M = pystray.MenuItem, pystray.Menu
        recording_now = self.rec.session_dir if self.rec.recording else None

        def action(path):
            return lambda icon, item: self.enqueue(path)

        sessions = [p for p in self._sessions() if p != recording_now][:MAX_LISTED]
        items = [I(meeting_label(p, self._status(p)), action(p)) for p in sessions]
        if not items:
            items = [I("No meetings yet", None, enabled=False)]
        items += [M.SEPARATOR, I("Browse for another meeting...", self.on_browse_meeting)]
        return items

    def _refresh(self):
        if self.rec.recording:
            state = "paused" if self.rec.paused else "recording"
        else:
            state = "idle"
        tip = f"Meeting Recorder - {state}"
        if self.current:
            tip += f" (transcribing, {len(self.waiting)} waiting)" if self.waiting else " (transcribing)"
        self.icon.icon = ICONS[state]
        self.icon.title = tip[:127]
        self.icon.update_menu()

    def notify(self, msg: str):
        try:
            self.icon.notify(msg, "Meeting Recorder")
        except Exception:
            pass

    def _in_background(self, fn):
        """Run dialog-driven handlers off the tray's event thread."""
        def wrapper(*_):
            if self._dialog_open:
                self.notify("Finish the open Meeting Recorder window first")
                return
            self._dialog_open = True

            def run():
                try:
                    fn()
                except Exception:
                    log.exception("Handler failed")
                finally:
                    self._dialog_open = False
                    self._refresh()
            threading.Thread(target=run, daemon=True).start()
        return wrapper

    # --- recording ------------------------------------------------------------ #
    def on_start(self, *_):
        if self.rec.recording:
            self.notify("Already recording - right-click the icon to pause or stop")
            return
        self._in_background(self._start_flow)()

    def _start_flow(self):
        details = run_dialog("start", {"default_speakers": self.cfg.get("default_max_speakers")})
        if not details or self.rec.recording:
            return
        try:
            self.rec.start(details["title"], details["speakers"])
        except Exception as e:
            log.exception("Could not start recording")
            self.notify(f"Could not start recording: {e}")
            return
        self._refresh()
        self.notify(f"Recording: {details['title']}")

    def on_pause(self, *_):
        paused = self.rec.toggle_pause()
        self._refresh()
        self.notify("Paused - nothing is being recorded" if paused else "Recording resumed")

    def on_stop(self, *_):
        if not self.rec.recording:
            return
        session = self.rec.stop()          # recording ends the moment you click
        set_session_status(session, "queued")  # safe default if the prompt is closed
        self._refresh()
        self._dialog_open = False          # the stop prompt takes priority over any other dialog
        self._in_background(lambda: self._after_stop_flow(session))()

    def _after_stop_flow(self, session: Path):
        title = (read_json(session / "session.json", {}) or {}).get("title", session.name)
        busy = None
        if self.current:
            busy = (read_json(self.current / "session.json", {}) or {}).get("title", self.current.name)
        choice = run_dialog("after_stop", {"title": title, "busy": busy}) or {"action": "queue"}
        if choice.get("action") == "now":
            self.enqueue(session)
        else:
            self.notify(f"Added to the transcription queue: {title}")

    # --- transcription queue ------------------------------------------------- #
    def enqueue(self, session: Path):
        if self.rec.recording and session == self.rec.session_dir:
            self.notify("That meeting is still recording")
            return
        with self.lock:
            if session == self.current or session in self.waiting:
                self.notify(f"Already lined up: {session.name}")
                return
            self.waiting.append(session)
            ahead = len(self.waiting) - 1 + (1 if self.current else 0)
            self.lock.notify()
        set_session_status(session, "queued")  # survives a restart if the app is closed first
        self._refresh()
        if ahead:
            self.notify(f"Will transcribe after {ahead} other meeting(s): {session.name}")
        else:
            self.notify("Transcribing in the background. You'll get a notice when it's done.")

    def on_transcribe_all(self, *_):
        for p in self._queued_on_disk():
            with self.lock:
                if p not in self.waiting and p != self.current:
                    self.waiting.append(p)
                    self.lock.notify()
        self._refresh()
        self.notify("Transcribing all queued meetings, one at a time")

    def _worker(self):
        script = APP_DIR / "transcribe_session.py"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        while not self._stop.is_set():
            with self.lock:
                while not self.waiting and not self._stop.is_set():
                    self.lock.wait(timeout=1)
                if self._stop.is_set():
                    return
                self.current = self.waiting.pop(0)
            session = self.current
            self._refresh()
            log.info("Transcribing %s", session)
            try:
                with open(session / "transcribe.log", "a", encoding="utf-8") as log_file:
                    proc = subprocess.Popen([sys.executable, str(script), str(session)],
                                            stdout=log_file, stderr=subprocess.STDOUT,
                                            cwd=str(APP_DIR), creationflags=flags)
                    code = proc.wait()
            except Exception:
                log.exception("Could not run transcriber")
                code = -1
            with self.lock:
                self.current = None
            self._refresh()
            if code == 0:
                self.notify(f"Transcript ready: {session.name}")
            else:
                self.notify(f"Transcription failed - see transcribe.log in {session.name}")

    # --- other menu items ----------------------------------------------------- #
    def on_browse_meeting(self, *_):
        self._in_background(self._browse_flow)()

    def _browse_flow(self):
        res = run_dialog("pick_folder", {"initial": str(self.cfg["meetings_folder"])})
        if not res or not res.get("path"):
            return
        path = Path(res["path"])
        if not (path / "chunks").is_dir():
            self.notify(f"{path.name} isn't a meeting folder (no chunks folder inside)")
            return
        self.enqueue(path)

    def on_open_folder(self, *_):
        folder = self.cfg["meetings_folder"]
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)  # Windows

    def on_quit(self, *_):
        if self.rec.recording:
            session = self.rec.stop()
            set_session_status(session, "queued")
        # Meetings still waiting stay marked "queued" on disk and reappear in the
        # queue next time. A transcription already running finishes on its own.
        self._stop.set()
        with self.lock:
            self.lock.notify_all()
        self.icon.stop()

    def _setup(self, icon):
        icon.visible = True
        threading.Thread(target=self._worker, daemon=True).start()
        while not self._stop.wait(30):   # keep menu statuses fresh
            try:
                self.icon.update_menu()
            except Exception:
                pass

    def run(self):
        self.icon.run(setup=self._setup)


def list_devices():
    print("Input devices (put the number in config.json as \"input_device\"):\n")
    default_in = sd.default.device[0]
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0:
            mark = "  <- default" if i == default_in else ""
            print(f"  {i:3d}  {d['name']}  ({sd.query_hostapis(d['hostapi'])['name']}){mark}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Meeting Recorder tray app")
    ap.add_argument("--list-devices", action="store_true", help="list microphones and exit")
    args = ap.parse_args()
    if args.list_devices:
        list_devices()
    else:
        TrayApp().run()
