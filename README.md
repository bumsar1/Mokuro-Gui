# Mokuro GUI

A drag-and-drop macOS front-end for [mokuro](https://github.com/kha-white/mokuro),
which OCRs Japanese manga so you can hover the text with
[Yomitan](https://github.com/yomidevs/yomitan).

No terminal — drop your manga volume folders, click **Run OCR**, and get
`.mokuro` files (and optional legacy HTML) next to each volume, ready to read at
[reader.mokuro.app](https://reader.mokuro.app).

![Mokuro screenshot](screenshot.png)

## Why use it

- **Drag & drop** whole volumes or a parent library — no command line.
- **Faster batching:** every dropped volume goes through a *single* `mokuro`
  invocation, so the ~400 MB OCR model loads only once (vs. once per volume).
- **Skip already-processed volumes** when re-running a library.
- **Export to `.cbz`** — bundle each volume (images + its `.mokuro`) into a
  standalone comic archive for e-readers, without touching the originals.
- **Stop** a run mid-way; **Open in reader.mokuro.app**; reveal results in Finder.
- Forces **arm64** end-to-end so the Apple-Silicon PyTorch stack actually loads.

## Requirements

- Apple Silicon Mac (arm64), macOS 12+.
- **python.org Python 3.13** installed
  (`/Library/Frameworks/Python.framework/Versions/3.13`). PyTorch ships arm64
  wheels for it; the system/Homebrew Python 3.14 is not yet supported by torch.

Everything else (mokuro, manga-ocr, torch, the GUI libs) is installed for you on
first launch.

## Install

```bash
./build_app.sh
```

Builds `Mokuro.app`. Double-click it (or drag it to `/Applications`). The
**first launch** shows a Setup window that `pip install`s anything missing —
mokuro plus the GUI libraries (`tkinterdnd2`, `Pillow`) — into Python 3.13. One
click, a few minutes (it downloads the OCR engine once). It pins your existing
`torch` so it won't be churn-upgraded.

## Use

1. Open the app.
2. Drag manga **volume folders** (or `.zip` / `.cbz`) onto the window.
3. Pick options, then **Run OCR**.
4. **Open reader** (or right-click a row → *Open in reader.mokuro.app*), drag the
   `.mokuro` + its image folder into the page, and read with Yomitan.
   Double-click a finished row to reveal its `.mokuro` in Finder.

### Options

| Option | Effect |
|---|---|
| **Parent mode** | The dropped folder is a *parent*; each subfolder is one volume. |
| **Skip already-processed volumes** | Volumes that already have a `.mokuro` are skipped. Ignored when *Re-run OCR* is on. |
| **Also generate legacy HTML** | Also writes a self-contained `.html` reader (default on). Off → `.mokuro` only (`--legacy_html=False`). |
| **Force CPU** | Pass `--force_cpu`. Slower, avoids GPU/MPS issues. |
| **Re-run OCR (ignore cache)** | Re-OCR everything (`--no_cache`). |

### Buttons

- **Run OCR** — process the queue (skipped/processed rows are marked).
- **Stop** — terminate the running OCR or export.
- **Export cbz** — see below.
- **Clear** — empty the queue.
- **Reveal** — open the output folder(s) in Finder.
- **Reader** — open reader.mokuro.app in your browser.

## Export to .cbz (for e-readers)

**Export cbz** bundles each queued volume into `<parent>/CBZ/<name>.cbz`,
containing the volume's images (in page order) plus its `.mokuro`:

```
Vol 04.cbz
├── Vol 04/001.jpg …   (sorted)
└── Vol 04.mokuro
```

Your original folders and `.mokuro` files are left untouched — you get both.
The right-click menu on a row also has *Export as cbz* for a single volume.

Notes:
- **Kindle can't open `.cbz` directly** — convert with
  [Kindle Comic Converter](https://github.com/ciromattia/kcc) (to
  `.azw3`/`.epub`), or use a `.cbz`-capable reader such as KOReader.
- Kindle shows only the **images**; the bundled `.mokuro` (text hover with
  Yomitan) is used by mokuro-compatible readers, not by Kindle.

## How architecture is handled

On Apple Silicon the universal2 framework Python must run as **arm64**, or the
arm64-built numpy/torch fail with `incompatible architecture`. macOS sometimes
launches apps as x86_64 (Rosetta context), so the app forces arm64 three ways:
the launcher checks the *hardware* (`hw.optional.arm64`) and execs
`/usr/bin/arch -arm64`; the Python self-re-execs arm64 on startup; and every
spawned `mokuro`/`pip` call is arch-prefixed.

## Files

- `mokuro_app.py` — the app
- `make_logo.py` — regenerates `logo.png`
- `make_screenshot.py` — regenerates `screenshot.png`
- `build_app.sh` — builds `Mokuro.app`

## License

MIT — see [LICENSE](LICENSE).
