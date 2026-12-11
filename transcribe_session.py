"""Transcribe a recorded meeting with speaker labels (WhisperX + pyannote).

Usage:
  python transcribe_session.py <session folder>            # normal run (recorder calls this)
  python transcribe_session.py <session folder> --speakers 8
  python transcribe_session.py <audio file .wav/.flac/.mp3/.m4a>
  python transcribe_session.py <session folder> --rerender  # re-apply names from speakers.json, no re-transcription

Outputs written into the session folder:
  transcript.md    readable, speaker-labeled transcript with YAML front matter (for people and agents)
  transcript.json  full segment data (start/end seconds, speaker id, text)
  speakers.json    edit this to give speakers real names, then run with --rerender
  embeddings.json  voice fingerprints per speaker (for future name matching across meetings)
"""
import os
from pathlib import Path

# --- Privacy: set before any AI library is imported ------------------------ #
# pyannote.audio 4 sends anonymous usage metrics (model name, audio length,
# speaker-count settings) to otel.pyannote.ai by default. Turn that off.
os.environ["PYANNOTE_METRICS_ENABLED"] = "false"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["DO_NOT_TRACK"] = "1"
# After the first successful run every model is cached on this computer, so stop
# contacting huggingface.co at all (it otherwise checks for model updates each run).
MODELS_READY = Path(__file__).resolve().parent / ".models_ready"
if MODELS_READY.exists():
    os.environ["HF_HUB_OFFLINE"] = "1"

import argparse
import datetime as dt
import logging
import sys
import time
import warnings

warnings.filterwarnings("ignore", message=".*torchcodec.*")
warnings.filterwarnings("ignore", category=UserWarning, module="pyannote")

from common import load_config, read_json, write_json  # noqa: E402

SAMPLE_RATE = 16000
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stdout)
log = logging.getLogger("transcribe")


# --------------------------------------------------------------------------- #
# Audio loading: join all chunks into one 16 kHz mono array
# --------------------------------------------------------------------------- #
def load_session_audio(paths: list[Path]):
    import numpy as np
    import soundfile as sf
    import torch
    import torchaudio.functional as AF

    parts = []
    for p in paths:
        try:
            data, sr = sf.read(str(p), dtype="float32", always_2d=True)
        except Exception:
            # Formats soundfile can't read (m4a, mp4...) need ffmpeg on PATH.
            try:
                import whisperx
                parts.append(whisperx.load_audio(str(p)))
            except Exception as e:
                log.warning("Skipping unreadable audio %s: %s", p.name, e)
            continue
        mono = data.mean(axis=1)
        if sr != SAMPLE_RATE:
            mono = AF.resample(torch.from_numpy(mono), sr, SAMPLE_RATE).numpy()
        parts.append(mono.astype(np.float32))
        log.info("Loaded %s (%.1f min)", p.name, len(mono) / SAMPLE_RATE / 60)
    if not parts:
        raise SystemExit("No audio found.")
    return np.concatenate(parts)


# --------------------------------------------------------------------------- #
# Formatting
# --------------------------------------------------------------------------- #
def hms(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def default_speaker_map(segments) -> dict:
    """SPEAKER_03 -> 'Speaker 1' etc., numbered by first time they speak."""
    order = []
    for seg in segments:
        spk = seg.get("speaker")
        if spk and spk not in order:
            order.append(spk)
    return {spk: f"Speaker {i + 1}" for i, spk in enumerate(order)}


def render_markdown(session_dir: Path, data: dict, names: dict) -> str:
    meta = data["meta"]
    segs = data["segments"]

    def name(spk):
        label = data["default_names"].get(spk, "Unknown speaker")
        entry = names.get(label, "")
        given = entry.get("name", "") if isinstance(entry, dict) else entry
        return (given or "").strip() or label

    # talk time per speaker
    talk = {}
    for s in segs:
        n = name(s.get("speaker"))
        talk[n] = talk.get(n, 0.0) + (s["end"] - s["start"])

    # merge consecutive segments from the same speaker into one turn
    turns = []
    for s in segs:
        n = name(s.get("speaker"))
        text = s["text"].strip()
        if not text:
            continue
        if turns and turns[-1]["speaker"] == n and s["start"] - turns[-1]["end"] < 3.0:
            turns[-1]["text"] += " " + text
            turns[-1]["end"] = s["end"]
        else:
            turns.append({"speaker": n, "start": s["start"], "end": s["end"], "text": text})

    fm = [
        "---",
        f"title: \"{meta['title']}\"",
        f"date: {meta['date']}",
        f"start_time: \"{meta['start_time']}\"",
        f"duration: \"{hms(meta['duration_sec'])}\"",
        "speakers:",
    ]
    for n, secs in sorted(talk.items(), key=lambda kv: -kv[1]):
        fm.append(f"  - name: \"{n}\"")
        fm.append(f"    talk_time: \"{hms(secs)}\"")
    fm += [
        f"speaker_names_confirmed: {str(any(name(k) != v for k, v in data['default_names'].items())).lower()}",
        f"source: meeting-recorder ({meta['model']}, {meta['device']})",
        f"session_folder: \"{session_dir.name}\"",
        "---",
        "",
        f"# {meta['title']}",
        "",
        f"Recorded {meta['date']} starting {meta['start_time']}, {hms(meta['duration_sec'])} of audio. "
        "Timestamps are time into the recording (breaks taken with Pause are not counted). "
        "Speaker labels are automatic and may be wrong where people talk over each other.",
        "",
    ]
    body = [f"**{t['speaker']}** [{hms(t['start'])}]: {t['text']}\n" for t in turns]
    return "\n".join(fm) + "\n" + "\n".join(body)


def write_outputs(session_dir: Path, data: dict):
    speakers_path = session_dir / "speakers.json"
    names = read_json(speakers_path, None)
    if names is None:
        # One entry per speaker with a sample of what they said, to make naming easy.
        names = {}
        for spk, label in data["default_names"].items():
            lines = [s for s in data["segments"] if s.get("speaker") == spk and len(s["text"].split()) >= 6]
            lines.sort(key=lambda s: -(s["end"] - s["start"]))
            samples = [f"[{hms(s['start'])}] {s['text'][:140]}" for s in sorted(lines[:3], key=lambda s: s["start"])]
            names[label] = {"name": "", "examples": samples}
        write_json(speakers_path, names)
    md = render_markdown(session_dir, data, names)
    (session_dir / "transcript.md").write_text(md, encoding="utf-8")


# --------------------------------------------------------------------------- #
# Main pipeline
# --------------------------------------------------------------------------- #
def transcribe(target: Path, args, cfg: dict):
    import torch
    import whisperx
    from whisperx.diarize import DiarizationPipeline

    # Session folder or a single audio file
    if target.is_dir():
        session_dir = target
        audio_files = sorted((session_dir / "chunks").glob("chunk_*.*"))
        meta_in = read_json(session_dir / "session.json", {})
    else:
        session_dir = target.with_suffix("")
        session_dir.mkdir(exist_ok=True)
        audio_files = [target]
        started = dt.datetime.fromtimestamp(target.stat().st_mtime)
        meta_in = {"title": target.stem, "started": started.isoformat(timespec="seconds")}
        write_json(session_dir / "session.json", {**meta_in, "status": "recorded", "source_file": str(target)})

    def set_status(status, **extra):
        m = read_json(session_dir / "session.json", {})
        m.update(status=status, **extra)
        write_json(session_dir / "session.json", m)

    if not cfg["hf_token"]:
        set_status("failed", error="No Hugging Face token set (config.json hf_token or HF_TOKEN).")
        raise SystemExit("No Hugging Face token. Put it in config.json as hf_token, or set HF_TOKEN.")

    set_status("transcribing")
    t0 = time.time()
    try:
        audio = load_session_audio(audio_files)
        duration = len(audio) / SAMPLE_RATE
        log.info("Total audio: %s", hms(duration))

        cuda = torch.cuda.is_available()
        device = "cuda" if cuda else "cpu"
        compute_type = "float16" if cuda else "int8"
        batch_size = cfg.get("batch_size") or (16 if cuda else 4)
        model_name = args.model or cfg["whisper_model"]
        log.info("Device: %s, model: %s", device, model_name)

        # 1. Transcribe
        model = whisperx.load_model(model_name, device, compute_type=compute_type,
                                    language=cfg.get("language") or None,
                                    threads=max(1, (os.cpu_count() or 4) - 1))
        result = model.transcribe(audio, batch_size=batch_size)
        language = result.get("language", cfg.get("language") or "en")
        del model
        log.info("Transcribed (%d segments) in %.0fs", len(result["segments"]), time.time() - t0)

        # 2. Word-level alignment (sharper speaker boundaries)
        align_model, align_meta = whisperx.load_align_model(language_code=language, device=device)
        result = whisperx.align(result["segments"], align_model, align_meta, audio, device,
                                return_char_alignments=False)
        del align_model
        log.info("Aligned in %.0fs total", time.time() - t0)

        # 3. Speaker diarization on the WHOLE session (consistent labels across chunks)
        expected = args.speakers or meta_in.get("expected_speakers") or cfg.get("default_max_speakers")
        diarizer = DiarizationPipeline(token=cfg["hf_token"], device=device)
        diarize_df, embeddings = diarizer(
            audio,
            min_speakers=args.min_speakers,
            max_speakers=(expected + 2) if expected else None,  # leave headroom for guests
            return_embeddings=True,
        )
        result = whisperx.assign_word_speakers(diarize_df, result)
        log.info("Diarized in %.0fs total", time.time() - t0)
    except Exception as e:
        msg = str(e)
        if os.environ.get("HF_HUB_OFFLINE") == "1" and ("offline" in msg.lower() or "LocalEntryNotFound" in type(e).__name__):
            msg += " | A model is missing from the local cache. Delete .models_ready in the app folder and run again."
        set_status("failed", error=msg)
        raise

    started = dt.datetime.fromisoformat(meta_in.get("started")) if meta_in.get("started") else dt.datetime.now()
    segments = [
        {"start": round(s["start"], 2), "end": round(s["end"], 2),
         "speaker": s.get("speaker"), "text": s.get("text", "").strip()}
        for s in result["segments"]
    ]
    data = {
        "meta": {
            "title": meta_in.get("title", session_dir.name),
            "date": started.date().isoformat(),
            "start_time": started.strftime("%H:%M"),
            "duration_sec": round(duration, 1),
            "language": language,
            "model": model_name,
            "device": device,
            "processing_sec": round(time.time() - t0),
        },
        "default_names": default_speaker_map(segments),
        "segments": segments,
    }
    write_json(session_dir / "transcript.json", data)
    if embeddings:
        write_json(session_dir / "embeddings.json", embeddings)
    # Speaker numbering can change on a re-run, so old names would be misapplied.
    old_names = session_dir / "speakers.json"
    if old_names.exists():
        os.replace(old_names, session_dir / "speakers.previous.json")
        log.info("Previous speaker names saved as speakers.previous.json")
    write_outputs(session_dir, data)
    set_status("transcribed", processing_sec=data["meta"]["processing_sec"])
    if not MODELS_READY.exists() and (language == "en" or not cfg.get("language")):
        MODELS_READY.write_text("All models downloaded; transcription now runs fully offline.\n"
                                "Delete this file to let it download models again (e.g. after changing whisper_model).\n")
        log.info("Models cached - future runs will not contact huggingface.co")
    log.info("Done in %s. Transcript: %s", hms(time.time() - t0), session_dir / "transcript.md")


def main():
    ap = argparse.ArgumentParser(description="Speaker-labeled transcript for a recorded meeting")
    ap.add_argument("target", type=Path, help="session folder or an audio file")
    ap.add_argument("--speakers", type=int, help="roughly how many people spoke")
    ap.add_argument("--min-speakers", type=int, default=None)
    ap.add_argument("--model", help="Whisper model, e.g. large-v3-turbo, medium.en, small.en")
    ap.add_argument("--rerender", action="store_true",
                    help="rebuild transcript.md from transcript.json + speakers.json (fast, no AI)")
    args = ap.parse_args()
    cfg = load_config()
    target = args.target.expanduser().resolve()

    if args.rerender:
        data = read_json(target / "transcript.json")
        if not data:
            raise SystemExit(f"No transcript.json in {target}")
        write_outputs(target, data)
        print(f"Updated {target / 'transcript.md'}")
        return
    transcribe(target, args, cfg)


if __name__ == "__main__":
    main()
