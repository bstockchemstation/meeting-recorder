"""Shared helpers: config loading and session folder layout."""
import json
import os
import re
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "config.json"

DEFAULTS = {
    "meetings_folder": "~/Documents/Meetings",
    "chunk_minutes": 15,
    "input_device": None,
    "sample_rate": None,
    "hf_token": "",
    "whisper_model": "large-v3-turbo",
    "language": "en",
    "batch_size": None,
    "default_max_speakers": None,
}


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    # Environment variable wins over the file so the token can stay out of it.
    cfg["hf_token"] = os.environ.get("HF_TOKEN") or cfg.get("hf_token") or ""
    cfg["meetings_folder"] = Path(os.path.expanduser(cfg["meetings_folder"]))
    return cfg


def slugify(text: str, max_len: int = 50) -> str:
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE).strip()
    text = re.sub(r"[\s]+", "-", text)
    return text[:max_len].strip("-") or "Meeting"


def read_json(path: Path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)
