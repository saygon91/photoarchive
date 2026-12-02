# Saygon.dev — Claude Code Build Day Astana

Team repository for Claude Code Build Day Astana, 2 December 2026.
Each project lives in a folder named after its track and has its own README.

## Projects

| Track | Folder | Project | What it does |
|---|---|---|---|
| Everyday | [Everyday/](Everyday/) | PhotoArchive (case "Archive Space") | An offline tool that prepares photo documents for archival storage: technical quality check, duplicates, selection, renaming by template, XLSX/CSV register |

- English README: [Everyday/README.md](Everyday/README.md)
- Русская версия: [Everyday/README_RU.md](Everyday/README_RU.md)
- Demo video (English captions): [Everyday/demo.mp4](Everyday/demo.mp4)

## Quick start

Python 3.11 or newer. Details, Windows commands and a 5-minute check are in the project README.

```
cd Everyday
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python run.py
```

The program uses no API keys and never connects to the network: the jury runs it without any accounts.
