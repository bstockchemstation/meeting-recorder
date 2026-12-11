# Meeting Recorder

A local, private meeting recorder for in-person meetings. It runs in the Windows
system tray, records the microphone in 15-minute pieces, and when you stop it,
produces **one speaker-labeled transcript for the whole meeting**. Nothing leaves
your computer.

## One-time setup (about 15 minutes, mostly downloads)

1. **Run `Setup.bat`** (double-click). It installs Python 3.12 if needed, then
   installs everything into a `.venv` folder here. If it says Python was just
   installed, close the window and run `Setup.bat` again.
   - To have the recorder start automatically at login, run it from a command
     prompt instead: `Setup.bat -AddToStartup`
2. **Get a free Hugging Face token** (needed once, so the speaker-labeling model can download):
   1. Create an account at https://huggingface.co/join
   2. Open https://huggingface.co/pyannote/speaker-diarization-community-1, then
      fill in and accept the model's user conditions
   3. Create a **Read** token at https://huggingface.co/settings/tokens
   4. Paste it into `config.json` as `"hf_token": "hf_..."` (or set a Windows
      environment variable `HF_TOKEN` instead, which keeps it out of the file)
3. **Pick the microphone.** Setup prints a numbered list of microphones. If the
   one marked `<- default` isn't your conference mic, put its number in
   `config.json` as `"input_device": 3` (for example).
   (If you cloned this from GitHub, first copy `config.example.json` to `config.json`.)
4. **Do a 1-minute test.** Start the recorder, record yourself talking for a
   minute, stop it. The first run downloads the AI models (~2 GB), so it takes
   longer than later runs.

## Day to day

1. Double-click **`Start Meeting Recorder.bat`**. A grey dot appears in the system tray
   (it may be in the `^` overflow, so drag it onto the taskbar to keep it visible).
2. Click the dot (or right-click it and choose **Start recording...**). The cursor is already in
   the title box: type a title, optionally a rough headcount, press Enter. The dot turns **red**.
   While recording, **right-click** the dot for the menu. Clicking it again does not start a second recording.
3. **Pause (break)** turns the dot amber and records nothing until you click **Resume**.
4. **Stop recording** saves the audio immediately and asks:
   - **Transcribe now** (or Enter): transcribes in the background at low priority. If another meeting
     is already transcribing, this one waits its turn.
   - **Add to queue** (or Escape, or closing the window): nothing runs yet.
   A Windows notice appears when each transcript is ready. You can start a new recording at any time,
   including while something is transcribing.
5. **Transcription queue** (right-click menu) shows what's transcribing now, what's up next, and the meetings
   you queued. Click a queued meeting to transcribe it, or **Transcribe all queued**. Meetings are always
   transcribed one at a time, in order. Queued meetings stay queued if you quit the app or restart the computer.

Each meeting gets its own folder in `Documents\Meetings`:

```
2026-12-11_0930_Ops-Planning\
  chunks\chunk_001.flac ...   the audio, in 15-minute pieces
  session.json                title, times, status (recording / queued / transcribing / transcribed / failed)
  transcript.md               the speaker-labeled transcript  <- hand this to your agents
  transcript.json             the same data with exact timings
  speakers.json               fill in real names here
  embeddings.json             voice fingerprints (for future automatic name matching)
  transcribe.log              progress and errors
```

## Putting names on speakers

The transcript labels people `Speaker 1`, `Speaker 2`... in the order they first
spoke. `speakers.json` lists each one with a few things they said, so you can tell
who is who. Fill in the `name` fields:

```json
"Speaker 1": { "name": "Bill", "examples": ["[00:00:01] Okay let's get started..."] },
"Speaker 2": { "name": "Joe",  "examples": ["[00:00:10] I looked at them..."] }
```

Then rebuild the transcript (takes a second, no AI involved):

```
.venv\Scripts\python transcribe_session.py "%USERPROFILE%\Documents\Meetings\2026-12-11_0930_Ops-Planning" --rerender
```

Blank names stay as `Speaker N`. The transcript's front matter says
`speaker_names_confirmed: true` once any name is filled in, so agents can tell.

## Other uses

- **Transcribe any audio file** (a phone recording, for example):
  `.venv\Scripts\python transcribe_session.py "C:\path\to\file.wav" --speakers 6`
  WAV, FLAC, MP3 and OGG work as-is. M4A/MP4 need ffmpeg (`winget install Gyan.FFmpeg`).
- **Redo a meeting** with a different speaker count or model:
  `... transcribe_session.py <meeting folder> --speakers 10 --model large-v3`
- **Tray menu: Re-transcribe meeting** lists your 15 most recent meetings with their status (transcribed, queued, FAILED, not transcribed, incomplete). Pick one to add it to the transcription line; **Browse for another meeting...** opens older ones. A re-run starts speaker numbering fresh, so any names you'd entered are kept in `speakers.previous.json` to copy back.

## Speed and settings (`config.json`)

| Setting | Default | Notes |
|---|---|---|
| `whisper_model` | `large-v3-turbo` | Best balance. On a laptop with no NVIDIA card, a 1-hour meeting takes very roughly 20-40 min. For faster, slightly less accurate results use `medium.en` or `small.en`. |
| `chunk_minutes` | `15` | Size of each audio piece on disk. Only limits what a crash could lose; speaker labels are always worked out over the whole meeting. |
| `default_max_speakers` | `null` | Used when you leave the speaker count blank at start. |
| `language` | `en` | Set `null` to auto-detect. |
| `meetings_folder` | `~/Documents/Meetings` | Where meeting folders go. |

## Tips for good speaker labels

- Use a USB conference mic or speakerphone in the **middle of the table**, not the laptop mic.
- Give a rough headcount at start. It's used as a ceiling with a little headroom, not an exact count.
- Labels are least reliable where people talk over each other, and for people who
  only say a word or two.

## Troubleshooting

- **Tray app stuck or won't quit:** double-click `Stop Meeting Recorder.bat`, then start it again. It also stops a transcription in progress; that meeting can be re-run from **Re-transcribe meeting**.

- **No tray icon:** run `.venv\Scripts\python recorder.py` from a command prompt to see errors; also see `recorder.log`.
- **Transcription failed:** open `transcribe.log` in the meeting folder. The most common cause
  is a missing token or not having accepted the model conditions on Hugging Face (step 2).
- **Corporate network blocks downloads:** setup and the first transcription need
  access to pypi.org, download.pytorch.org and huggingface.co. After that it runs offline.
