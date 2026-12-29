# ClipCraft Studio

![ClipCraft Studio product identity](clipcraft-studio.png)

**Long videos. Short stories.**

A local-first, Python-powered workspace for extracting short, captioned highlights from authorized long-form video. No subscription, cloud account, upload integration, or API key is required.

## Quick start (Windows)

1. Extract the ZIP into a normal folder. Do not launch the app from inside the ZIP.
2. Use your existing Python installation, or install Python 3.12 (64-bit is recommended for native ML dependencies).
3. Install FFmpeg and FFprobe and ensure both commands are on PATH. Alternatively, put `ffmpeg.exe` and `ffprobe.exe` next to `app.py`. FFmpeg must include libass and libx264.
4. Open the extracted folder in File Explorer. Click its address bar, type `cmd`, and press Enter.
5. Install dependencies once:
   ```bat
   py -m pip install -r requirements.txt
   ```
6. Launch:
   ```bat
   py app.py
   ```
   Your browser opens at **http://127.0.0.1:8765/**. Keep the terminal open. If the browser does not open automatically, enter that address manually. Press Ctrl+C in the terminal to stop.
   
   `SETUP.bat` and `START.bat` are equivalent shortcuts. Inspect downloaded scripts before running them; do not disable Windows security.

If your existing Python version cannot install a native package, install Python 3.12 and use `py -3.12 -m pip install -r requirements.txt` and `py -3.12 app.py`. The first speech/translation model download requires internet and extra disk space. Later local-file jobs use the cached models.

## Workflow

- Choose an authorized local video or HTTPS URL and confirm permission to edit it.
- Choose English captions or Turkish captions (English-speaking sources only), a duration range, and 1, 3, 5, or 10 requested clips.
- Select **Original**, **Dynamic**, **Editorial**, or **Modern**. Template cards show real example renders, not the currently selected source.
- Use **Advanced options** to prioritize a topic, change analysis mode, enable face-aware framing, or remove long subtitle-free pauses.
- Click **Find clips**. ClipCraft analyzes speech, scores complete-sentence candidates, checks sampled visual quality, and selects distinct highlights. It may return fewer clips than requested (or none) rather than invent a highlight.
- Select a highlight, then **Render preview** to create a 540×960 playback file. Use **Edit clip** to revise its title, description, captions, framing, and template. Changes invalidate the previous render. Caption timing stays synchronized; this editor supports text edits only.
- Choose the clips to export. **Export** produces a ZIP containing 1080×1920 MP4s, SRT caption files, and JSON metadata with source attribution, selected time ranges, quality checks and an integrity hash. No video is uploaded or published.
- **Projects** restores previous local projects. **Settings** includes font, accent, brand credit and optional image logo, default scan mode, and dependency status.

## Analysis and limits

Fast mode analyzes short videos in full and samples up to three 60-second windows of longer videos (beginning, middle and end). Full mode scans the entire speech track in overlapping chunks. Full mode is slower. There is no fixed upper duration cap; disk space and compute are practical limits. Local browser imports are capped at 10 GB per file.

Whisper analyzes English speech locally using CPU INT8. The optional English-to-Turkish caption model uses local CTranslate2 and SentencePiece after an initial download. Non-English source speech is not supported in this release. Transcription and translation can make mistakes; review every exported clip.

Highlight scores are transparent heuristics based on sentence completeness, speech confidence/coverage, topic keywords, and sampled visual characteristics. They are not measures of potential virality or human-level story understanding. Face-aware reframing samples dominant face geometry with OpenCV; when detection is unreliable, it falls back to a static crop. It is not active-speaker identification. Pause cleanup is based on gaps in the caption timings, not a full audio editor; review the result. Original may preserve the complete source frame with padding, whereas Dynamic uses a full-screen crop.

URL support uses yt-dlp for accessible, authorized sources. This does not bypass access restrictions, DRM or publisher permissions. Some services need a supported JavaScript runtime (such as Node.js or Deno); some links will fail. Use your own original or explicitly authorized content. Do not assume attribution or private upload creates permission. There is no publishing feature.

## Storage and architecture

```
app.py          Local HTTP server, project state and job orchestration
engine.py       Whisper, FFmpeg, source acquisition, scoring, captions and templates
web/            English HTML/CSS/JavaScript interface and sample artwork
tests/          Offline unit and synthetic-fixture workflow tests
workspace/      Generated on first run; source files, project data and exports
models/         Optional translation model cache
```

The server listens on loopback only and checks a per-launch token for API calls. No user account, OAuth client secret or API keys are included. The source file is copied into the workspace, so disk use grows with each project and export. To free disk space, stop the app and back up/delete unneeded project folders. Treat workspace contents as private. For GitHub, only commit source files and sample artwork, not your videos, cached models, or credentials.

The program does not send your local media to a remote editing or AI API. URL downloads and first-run model installation use internet access.

## Tests

```bat
py -m unittest discover -s tests -v
```

The offline test suite uses a synthetic moving test pattern and generated pink-noise audio together with a deterministic timed-word fixture instead of downloading speech models. It exercises the HTTP API, highlight selection, editing, FFmpeg rendering and export. JavaScript syntax and Python compilation can be checked separately. Real-world speech model quality, browser playback across operating systems and Windows hardware performance require additional device testing. This release is not a signed installer.

## Dependencies

- Python 3.12 recommended
- FFmpeg / FFprobe (libass, libx264)
- faster-whisper, NumPy, yt-dlp, CTranslate2, SentencePiece, OpenCV

Review each dependency's license before redistribution. No third-party model binaries or FFmpeg executables are bundled. A project license has not yet been selected.

## Permission to use

The project owner permits use of ClipCraft Studio. Permissions to modify or redistribute it are not specified.
