# PhotoArchive (ФотоАрхив)

Track **Everyday**, case "Archive Space — PhotoArchive". Claude Code Build Day Astana, 2 December 2026.

> Full Russian version with more detail: [README_RU.md](README_RU.md).

A local, offline tool that prepares photo documents for archival storage:
load a collection → technical quality check → duplicates → selection → rename by template →
XLSX/CSV register → statistics.

**Demo video:** [demo.mp4](demo.mp4) — under 90 seconds, English captions, no voice-over. The screen is recorded
automatically from the real interface on the organisers' collection; every number in the captions comes from that run.

![Step 2. Analysis](docs/img/en-02-analysis.jpg)

![Step 3. Duplicates](docs/img/en-03-duplicates.jpg)

![Step 4. Selection](docs/img/en-04-selection.jpg)

Screenshots are taken on the built-in demo set (images drawn by code), English interface.

## Who it is for and what changes

**User:** an archivist at the Archive of the President of the Republic of Kazakhstan who prepares digital photos
for storage. No technical training is needed: everything happens in a browser window, step by step.

**Problem:** today the collection is reviewed by hand — every photo is opened, sharpness and exposure are judged by
eye, duplicates are found from memory, files are renamed one by one and a spreadsheet is kept manually.

| Task | By hand | In PhotoArchive |
|---|---|---|
| Find broken files | open each one | a separate list with a reason per file |
| Judge sharpness and exposure | by eye, one by one | a category and a plain-language reason for every photo |
| Find exact copies under different names | practically impossible | groups by SHA-256 checksum |
| Find look-alike photos | from memory | groups shown side by side, with a suggested best copy |
| Rename by template | file by file | in one batch, with a preview and name-clash protection |
| Build the register | manually in Excel | one button, XLSX and CSV |

On the organisers' test collection (150 files) processing takes 2–9 seconds on a laptop. The program found
11 files that cannot be opened, 57 photos with signs of defects, 2 exact-duplicate groups and 60 look-alike groups.
Decisions stay with the human: the program never deletes or excludes anything on its own.

## Run

You need **Python 3.11 or newer** (checked on 3.11–3.15). Internet is needed only to install the libraries;
the program itself never connects to the network. All commands run inside the `Everyday` folder.

**Windows** (cmd or PowerShell):

```
cd Everyday
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python run.py
```

If `py` is not found, use `python -m venv .venv` for the first line.

**macOS and Linux:**

```
cd Everyday
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python run.py
```

The browser opens `http://127.0.0.1:8000` by itself (if port 8000 is busy, the next free one is used and printed).
Stop with `Ctrl+C`. If pinned versions do not install on your Python (for example 3.10), use
`requirements-loose.txt` instead.

**Interface language:** buttons `РУС / ҚАЗ / EN` in the top-right corner. With a non-Russian browser the interface
starts in English automatically.

## Check the main scenario in 5 minutes

1. Start the program and press **"Try the demo set (27 photos)"** on the Upload step. It draws 27 test images with
   code (sharp, blurred, dark, overexposed, with glare, truncated, duplicates, broken files) and processes them.
   Expected: "Loaded: 27 files. Processed successfully: 24. Failed to process: 3".
2. **Analysis:** 14 with no remarks, 3 need review, 7 with signs of defects, 3 errors. `blur_strong.jpg` — heavy
   blur, `dark_room.jpg` — very dark, `obryv_DSC_0001.jpg` — the bottom of the frame has no image,
   `Photo_001_blik.jpg` — glare. The three broken files are listed with reasons.
3. **Duplicates:** one exact-copy group (`IMG_1025.jpg` and `KOPIYA_bez_nazvaniya.jpg`) and four look-alike groups.
   Press "Compare large", then "Keep this one" — or "Accept recommendations in all such groups".
4. **Selection:** press "★ Select all with no remarks (except excluded duplicates)". Copies excluded on the previous
   step stay excluded. Try "Undo last action". In the large view keys `1` / `2` / `0` select, exclude and reset;
   "Show defect zones" highlights overexposure, crushed shadows and the truncated part of the frame.
5. **Renaming:** keep the template `F708_OP1_D25_{n:03}`, press "Show new names", tick the confirmation and press
   "Copy with new names". Copies appear in `Everyday/output/<date_time>/renamed/`; `really_png.jpg` gets `.png`
   because the extension follows the actual format. Running it again with the same template is refused with a reason:
   existing files are never overwritten.
6. **Register and statistics:** press "Build the register". `reestr_….xlsx` and `reestr_….csv` can be downloaded and
   already sit in the results folder. The register itself is in Russian — it is the document handed over to the archive.

Automated check: `.venv/bin/python -m pytest` (Windows: `.venv\Scripts\python -m pytest`) — 40 tests. They run the
same scenario, including real HTTP requests to the server, and verify that the source folder did not change by a byte.

Your own collection works the same way: paste the folder path on the Upload step or pick the folder in the browser.

## Requirements coverage (sections of the brief)

| Brief item | Status | Where |
|---|---|---|
| 4.1 Batch upload from a folder, file count, progress | done; two ways: folder path or folder picked in the browser | Step 1 |
| 4.1 Format, size, resolution, original names, preview | done; format is detected by content, previews work for TIFF, 16-bit and CMYK | Steps 2–4 |
| 4.1 Unreadable files, processing continues on error | done, with a reason per file | Step 2, "Processing error" tile |
| 4.2 Six defect signs, three categories, reason per photo | done; plus glare and truncated-image detection | Step 2 |
| 4.2 Advisory nature of the result | stated on the page, in the large view and in the register | Step 2 |
| 4.3 Exact duplicates, grouping, side-by-side comparison, user picks the copy | done (SHA-256); nothing is deleted automatically | Step 3 |
| 4.4 View, select, exclude, undo, filter, final selection | done; quick select, keyboard keys, search by name | Step 4 |
| 4.5 Template, start number, numbering, real extension, preview, clash protection, confirmation | done; template can be built from Fonds / Inventory / File fields | Step 5 |
| 4.6 Register XLSX and CSV | done: all 12 columns of the brief plus SHA-256, camera, path, event; batch details fill authors and date where the file has none | Step 6 |
| 4.7 Statistics | done | Step 6 |
| 6.1 Look-alike photos | done: 64-bit dHash plus a region match for copies with glare or truncation | Step 3 |
| 6.2 Best-copy recommendation | done, as a hint | Step 3 |
| 6.3 Metadata: date, author, camera | done (EXIF, IPTC fallback) | large view, register |
| 6.4 Categorisation by content | not done | — |
| 6.5 AI-generated description | not done. The brief allows it with a local model or with the user's explicit consent to send photos to a service; we chose a fully offline tool that the jury can run without keys or accounts | — |
| 6.6 SHA-256 checksums | done | large view, register |
| 6.7 Adjustable thresholds | done, with "Recalculate" | Step 2 |
| 6.8 Kazakh and Russian interface | done, plus English | top-right switch |

## How the quality check works

Each photo is converted to 8-bit RGB (EXIF rotation applied), shrunk to 1024 px on the long side and turned to
greyscale. Metrics are computed on that copy with numpy only (no OpenCV). Each metric has a "warning" threshold
(category "Needs further review") and a "defect" threshold (category "Shows signs of technical defects").

| Metric | Meaning | Warning | Defect |
|---|---|---|---|
| Mean brightness, 0–255 | dark photo | below 80 | below 66 |
| Share of pixels darker than 16 | mostly black frame | above 0.40 | above 0.65 |
| Mean brightness, 0–255 | too bright | above 190 | above 215 |
| Share of pixels brighter than 240 | overexposure | above 0.35 | above 0.50 |
| Sharpness (variance of the Laplacian) | blur | below 60 | below 20 |
| Brightness spread | near-uniform image | below 22 | below 9 |
| Share of pixels on edges | no visible detail | below 0.020 | below 0.004 |
| Share of the frame under a bright blurred spot | glare | above 0.015 | above 0.03 |
| Share of the frame at the bottom filled with flat grey | truncated image | above 0.02 | above 0.05 |

Thresholds can be changed in the interface (Step 2, "Check thresholds") and in `app/config.py`. They were calibrated
on the organisers' collection — see the log below.

## Information security

- **No network calls.** No AI services, external APIs or CDNs; fonts are system fonts, the page and scripts live in
  `web/`. The server listens on `127.0.0.1` only. A test checks that the page has no external addresses.
- **Originals are never changed.** Source files are opened read-only. Tests compare checksums and modification
  times of the whole source folder before and after the full cycle.
- **Results go to a separate folder** `Everyday/output/<date_time>/`; nothing is overwritten: copies are created in
  "only if the file does not exist" mode and every register is a new file.
- **Duplicates are never deleted or excluded automatically.** Exclusion is a mark in the session database.

## How Claude Code was used

All code was written in Claude Code during the hackathon. The important part is that Claude Code checked its own
output on real data and fixed what it found. Everything is logged in [`docs/claude-code-log.md`](docs/claude-code-log.md)
(in Russian: what was done → how it was checked → what turned out wrong → what was fixed). Three examples:

1. **Truncated photos that open without an error (entry 5).** Claude Code built contact sheets of borderline photos
   from the organisers' collection, looked at them itself and noticed that ten files have a flat grey bottom half.
   The image library opens them without an error, and the first version rated some of them "no remarks". A new
   metric and reason were added; later a test on synthetic data caught a false alarm on white PNG margins and the
   rule was narrowed to grey fill only.
2. **Look-alike photos (entry 6).** Checking all pairs showed that one dHash threshold is not enough: true pairs
   with glare are mixed with different photos. A region match was added; its first version merged two different
   truncated photos because of the identical grey fill — found on the same data and fixed. 51 groups became 60.
3. **Glare (entry 9).** Claude Code labelled 19 glare photos by hand, wrote a detector and tried 288 parameter sets
   against those labels: 16 of 19 found, no false alarms on the other 120 photos; the three misses are listed below.

### How the work was organised (the human side)

- **One brief, then short iterations.** I gave Claude Code the brief, hard constraints (offline, read-only sources,
  no stubs) and a step order. It worked step by step: code → tests → commit → push after every step.
- **Rules in `CLAUDE.md`.** The brief's constraints live in the repository as project rules, so every later change
  is checked against them.
- **Verification on real data, multimodally.** Claude Code downloaded the organisers' collection, verified file
  sizes against Google Drive, and reviewed contact sheets of photos with its own vision before changing thresholds.
- **Live browser checks.** After each interface change it drove the real page in a built-in browser, took
  screenshots and looked at them; README screenshots come from those runs.
- **Parallel subagents.** One subagent built the demo-video pipeline (Playwright recording + Remotion editing) while
  the main session fixed the product; another, with no context, cloned the repository and followed this README
  literally as a jury member would.
- **Independent reviews.** `/code-review` on the frozen code (8 findings, 7 fixed), an external audit by another
  model (every claim verified against the code before acting), and an automated Windows/Linux run on GitHub Actions
  that caught an install bug nobody would have seen on macOS.
- **My part.** I chose the track and case, set priorities, reviewed the interface and the video, asked for the
  redesign, the English version and the shorter video, and decided what to cut.

## Technologies and third-party components

| Component | Version | Purpose | Licence |
|---|---|---|---|
| Python | 3.11+ | language, `sqlite3`, `hashlib`, `pathlib` | PSF |
| FastAPI | 0.165.0 | web server | MIT |
| Uvicorn | 0.55.0 | server runner | BSD-3-Clause |
| Starlette, Pydantic | installed with FastAPI | FastAPI foundation | BSD-3-Clause, MIT |
| Pillow | 13.0.0 | reading JPEG, PNG, TIFF, previews, EXIF | MIT-CMU |
| NumPy | 2.4.6 | metrics and hashes | BSD-3-Clause |
| openpyxl | 3.1.5 | XLSX writing | MIT |
| python-multipart | 0.0.34 | receiving files from the browser | Apache-2.0 |
| pytest | 9.2.0 | tests | MIT |

The interface is one page of plain HTML, CSS and JavaScript — no build step, no libraries. There are no templates,
third-party code, models or datasets in the project. The organisers' collection is not in the repository; the demo
set is generated by `tools/make_samples.py`. The demo video was assembled outside the repository with Playwright and
Remotion; its music and sound effects are synthesised by code.

## Known limitations

- The quality verdict is advisory and based on technical signs only; it does not judge archival value.
- Thresholds were calibrated on one collection of 150 archival photos and may need tuning on another.
- Glare is not always found: 16 of 19 on the organisers' collection.
- Look-alikes are found when the frame matches. Rotated copies and shots of one scene from different angles are not grouped.
- A JPEG damaged in the middle so that the decoder neither fails nor paints grey fill is treated as fine.
- Windows (Python 3.11 and 3.13) and Linux (Python 3.12) were checked automatically on GitHub Actions: install by
  this README, tests, `run.py` and the full cycle through the server. The last fully green run is commit `f9b350f`.
  After the review fixes one test of 40 failed on Windows — the test itself picked the wrong session folder; it was
  fixed, but could not be re-run on Windows because the organisation's GitHub Actions limit ran out. On macOS and
  Linux all 40 tests pass. The interface was not opened by hand in a browser on Windows.
- The "Choose folder…" button needs `tkinter`; if the installed Python lacks it, the program says so — paste the
  path or pick the folder in the browser.
- The Kazakh translation was made by Claude Code from the Kazakh version of the brief and has not been proofread by
  a native speaker. The register file and rare input-error messages stay in Russian.
- Very large collections (tens of thousands of files) were not tested.

## Structure

```
Everyday/
  run.py                 start: server on 127.0.0.1 and the browser
  requirements.txt       pinned versions; requirements-loose.txt — unpinned
  app/                   api, analysis, duplicates, pipeline, rename, registry, storage, config, cli
  web/                   index.html, app.js, styles.css, lang.js, kz.js, en.js, chevron.svg
  tests/                 pytest: core, server, samples
  tools/make_samples.py  demo-set generator
  docs/                  decisions.md, claude-code-log.md, demo-video.md, img/
  demo.mp4               demo video
  README_RU.md           full Russian README
```
