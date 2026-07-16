#!/usr/bin/env python3
"""Mokuro — macOS drag & drop manga OCR for Yomitan.

Drop manga volume folders (or .zip/.cbz) and this runs `mokuro` on them,
producing the .mokuro files (and optional legacy HTML) you read with
selectable text + Yomitan. All dropped volumes go through a single mokuro
invocation, so the OCR model only loads once — much faster than one call
per folder.
"""

import importlib.util
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import tkinter as tk
import zipfile
from tkinter import ttk
from pathlib import Path


# ── Theme (shared look with the rest of the toolset) ───────────────────────────

BG        = "#161618"   # window background
CARD      = "#242428"   # panels / tree background
CARD_HI   = "#2f2f35"   # hover / headers
BORDER    = "#3a3a42"
FG        = "#ececf1"
DIM       = "#8e8e93"
OK_CLR    = "#30d158"
ERR_CLR   = "#ff453a"
WARN_CLR  = "#ffd60a"
ACCENT    = "#8b5cf6"   # purple
ACCENT_HI = "#7445f5"
FONT      = "Helvetica Neue"
MONO      = "Menlo"

IMG_EXT     = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp",
               ".tiff", ".tif", ".jp2", ".avif"}
ARCHIVE_EXT = {".zip", ".cbz"}
READER_URL  = "https://reader.mokuro.app"


def is_manga_target(p: Path) -> bool:
    """A volume folder, or a zip/cbz archive."""
    if not p.exists():
        return False
    if p.is_dir():
        return True
    return p.suffix.lower() in ARCHIVE_EXT


def count_images(folder: Path) -> tuple[int, int]:
    """Return (direct image count, subfolders containing images).

    Lets us hint when a dropped folder is really a *parent* of volumes.
    """
    direct, vol_subdirs = 0, 0
    try:
        for child in folder.iterdir():
            if child.is_file() and child.suffix.lower() in IMG_EXT:
                direct += 1
            elif child.is_dir():
                if any(g.suffix.lower() in IMG_EXT
                       for g in child.iterdir() if g.is_file()):
                    vol_subdirs += 1
    except OSError:
        pass
    return direct, vol_subdirs


# ── Target Python: the python.org 3.13 framework (has torch). ──────────────────
# Falls back to whatever is running us. The .app launcher already points here.
def _target_python() -> str:
    candidates = [
        "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3",
        "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3",
        "/Library/Frameworks/Python.framework/Versions/3.11/bin/python3",
    ]
    for c in candidates:
        if Path(c).exists():
            return c
    return sys.executable


PY = _target_python()


def _is_apple_silicon() -> bool:
    """True on Apple-Silicon hardware — even when THIS process is running as
    x86_64 under Rosetta. `platform.machine()`/`uname -m` report the running
    arch (x86_64 under Rosetta), so we must ask the hardware via sysctl.
    """
    if platform.machine() == "arm64":
        return True
    try:
        r = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"],
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() == "1"
    except Exception:  # noqa: BLE001
        return False


def _ensure_arm64():
    """Re-exec this process as arm64 if it started as x86_64 on AS hardware.

    macOS may launch the .app under x86_64 (Rosetta context); the universal2
    framework Python would then run x86_64 and fail to load the arm64-built
    numpy/cv2/torch. This guarantees the whole app — and every subprocess it
    spawns — runs arm64, regardless of how it was launched. Must run before any
    arch-sensitive C-extension import.
    """
    if platform.machine() == "arm64" or not _is_apple_silicon():
        return
    os.execv("/usr/bin/arch", ["/usr/bin/arch", "-arm64", sys.executable] + sys.argv)


def _arch_prefix() -> list[str]:
    """Force arm64 for spawned subprocesses (pip, mokuro). Absolute path: a
    .app launched by macOS has a minimal PATH that may not include /usr/bin.
    """
    return ["/usr/bin/arch", "-arm64"] if _is_apple_silicon() else []


def _mokuro_installed() -> bool:
    """Fast, in-process check.

    The GUI itself runs under the target interpreter (the launcher execs PY),
    so mokuro's site-packages are the ones we'd import — no subprocess, no
    PATH/arch fragility, instant. Falls back to the console script on disk.
    """
    try:
        if importlib.util.find_spec("mokuro") is not None:
            return True
    except (ImportError, ValueError):
        pass
    return Path(PY).with_name("mokuro").exists()


def _mokuro_cmd() -> list[str] | None:
    """How to invoke mokuro for the target interpreter (module form, arm64)."""
    if not _mokuro_installed():
        return None
    return _arch_prefix() + [PY, "-m", "mokuro"]


def mokuro_file_for(volume: Path) -> Path:
    """Where mokuro writes the .mokuro for a volume: next to it, named after
    the folder (full name) or, for an archive, its stem."""
    name = volume.stem if volume.suffix.lower() in ARCHIVE_EXT else volume.name
    return volume.parent / f"{name}.mokuro"


def is_processed(volume: Path) -> bool:
    return mokuro_file_for(volume).exists()


def subvolumes(parent: Path) -> list[Path]:
    """Immediate subfolders that contain images (parent-mode volumes)."""
    out = []
    try:
        for child in sorted(parent.iterdir()):
            if child.is_dir() and any(
                    g.suffix.lower() in IMG_EXT for g in child.iterdir() if g.is_file()):
                out.append(child)
    except OSError:
        pass
    return out


def _hf_model_cached(repo: str = "kha-white/manga-ocr-base") -> bool:
    """True if the manga-ocr model is already in the HF cache, so we can run
    fully offline. Avoids the online 'is there a newer revision?' HEAD check,
    which hangs/504s during a Hugging Face outage (and slows every run)."""
    if os.environ.get("HF_HUB_CACHE"):
        base = Path(os.environ["HF_HUB_CACHE"])
    elif os.environ.get("HF_HOME"):
        base = Path(os.environ["HF_HOME"]) / "hub"
    else:
        base = Path.home() / ".cache/huggingface/hub"
    snaps = base / ("models--" + repo.replace("/", "--")) / "snapshots"
    if not snaps.exists():
        return False
    return any(snaps.glob("*/model.safetensors")) or any(snaps.glob("*/pytorch_model.bin"))


def _missing_pip() -> list[str]:
    """pip packages the app needs but that aren't importable yet."""
    missing = []
    if not _mokuro_installed():
        missing.append("mokuro")
    for mod, pkg in (("tkinterdnd2", "tkinterdnd2"), ("PIL", "Pillow")):
        try:
            if importlib.util.find_spec(mod) is None:
                missing.append(pkg)
        except (ImportError, ValueError):
            missing.append(pkg)
    return missing


# ── First-run setup (mokuro pulls in manga-ocr, torch is already present) ──────

class SetupWindow:
    def __init__(self, missing: list[str]):
        self.missing = missing
        self.root = tk.Tk()
        self.root.title("Mokuro — Setup")
        self.root.geometry("520x440")
        self.root.resizable(False, False)
        self.root.configure(bg=BG)
        self._build()

    def _build(self):
        tk.Label(self.root, text="Welcome to Mokuro",
                 font=(FONT, 17, "bold"), bg=BG, fg=FG).pack(pady=(26, 4))
        heavy = "mokuro" in self.missing
        tk.Label(self.root,
                 text=("A few packages need to be installed before first use."
                       + ("\nThis downloads the OCR engine (a few hundred MB) once."
                          if heavy else "")),
                 font=(FONT, 12), bg=BG, fg=DIM, justify="center").pack(pady=(0, 14))

        for pkg in self.missing:
            row = tk.Frame(self.root, bg=CARD, pady=6)
            row.pack(fill="x", padx=26, pady=3)
            tk.Label(row, text=f"  🐍  {pkg}", font=(FONT, 12),
                     bg=CARD, fg=FG, anchor="w").pack(side="left", padx=8)
            tk.Label(row, text=f"pip install {pkg}  ", font=(MONO, 11),
                     bg=CARD, fg=DIM, anchor="e").pack(side="right")

        self.log = tk.Text(self.root, height=9, bg=CARD, fg=FG,
                           font=(MONO, 10), relief="flat",
                           state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True, padx=26, pady=(12, 0))

        bar = tk.Frame(self.root, bg=BG)
        bar.pack(fill="x", padx=26, pady=12)
        self.status = tk.Label(bar, text="", font=(FONT, 11),
                               bg=BG, fg=DIM, anchor="w")
        self.status.pack(side="left", expand=True, fill="x")
        self.btn = tk.Button(bar, text="Install", font=(FONT, 13, "bold"),
                             bg=ACCENT, fg="white", relief="flat",
                             padx=18, pady=8, cursor="hand2",
                             command=self._install)
        self.btn.pack(side="right")

    def _append(self, text: str):
        self.root.after(0, lambda: (
            self.log.configure(state="normal"),
            self.log.insert("end", text),
            self.log.see("end"),
            self.log.configure(state="disabled")))

    def _set(self, msg: str, color: str = DIM):
        self.root.after(0, lambda: self.status.configure(text=msg, fg=color))

    def _install(self):
        self.btn.configure(state="disabled", text="Installing …")
        threading.Thread(target=self._run, daemon=True).start()

    def _torch_pin(self) -> list[str]:
        """Pin to the already-installed torch so pip doesn't churn-upgrade it
        (and so torchvision resolves to the matching version)."""
        try:
            r = subprocess.run(
                _arch_prefix() + [PY, "-c", "import torch;print(torch.__version__)"],
                capture_output=True, text=True, timeout=30)
            ver = r.stdout.strip().split("+")[0]
            if r.returncode == 0 and ver:
                return [f"torch=={ver}"]
        except Exception:  # noqa: BLE001
            pass
        return []

    def _run(self):
        env = {**os.environ,
               "PATH": "/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", "")}
        # Pin torch only when installing mokuro (keeps the working torch).
        pin = self._torch_pin() if "mokuro" in self.missing else []
        cmd = (_arch_prefix() + [PY, "-m", "pip", "install", "--upgrade"]
               + self.missing + pin)
        self._set("Installing … (this can take several minutes)", DIM)
        self._append("▶ " + " ".join(cmd) + "\n\n")
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1, env=env)
        for line in proc.stdout:
            self._append(line)
        proc.wait()

        if proc.returncode == 0 and not _missing_pip():
            self._set("✓ Installed — launching Mokuro …", OK_CLR)
            self._append("\n✓ Done.\n")
            self.root.after(1200, self._restart)
        else:
            self._set("Install failed — see the log above", ERR_CLR)
            self.root.after(0, lambda: self.btn.configure(state="normal", text="Retry"))

    def _restart(self):
        self.root.destroy()
        os.execv(sys.executable, [sys.executable] + sys.argv)

    def run(self):
        self.root.mainloop()


def run_setup_if_needed():
    missing = _missing_pip()
    if missing:
        SetupWindow(missing).run()


# ── Main app imports (safe after setup) ────────────────────────────────────────

from tkinter import filedialog  # noqa: E402

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except ImportError:
    HAS_DND = False


# ── Drop zone ──────────────────────────────────────────────────────────────────

class DropZone(tk.Canvas):
    def __init__(self, master, command, **kw):
        super().__init__(master, bg=BG, highlightthickness=0,
                         height=78, cursor="hand2", **kw)
        self._command = command
        self._active = False
        self.bind("<Configure>", lambda e: self._redraw())
        self.bind("<Button-1>", lambda e: self._command())
        self.bind("<Enter>", lambda e: self.set_active(True))
        self.bind("<Leave>", lambda e: self.set_active(False))

    def set_active(self, on: bool):
        self._active = on
        self._redraw()

    def _redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10:
            return
        color = ACCENT if self._active else BORDER
        fill  = CARD_HI if self._active else CARD
        self.create_rectangle(3, 3, w - 3, h - 3, outline=color,
                              dash=(5, 4), width=1.5, fill=fill)
        self.create_text(w / 2, h / 2 - 9,
                         text="Drop manga volume folders here — or click to browse",
                         font=(FONT, 13), fill=FG if self._active else DIM)
        self.create_text(w / 2, h / 2 + 13,
                         text="folder per volume  ·  .zip  ·  .cbz",
                         font=(FONT, 10), fill=DIM)


# ── App ─────────────────────────────────────────────────────────────────────────

class App:
    def __init__(self):
        self.root = TkinterDnD.Tk() if HAS_DND else tk.Tk()
        self.root.title("Mokuro")
        self.root.geometry("790x680")
        self.root.minsize(660, 540)
        self.root.configure(bg=BG)

        self._queue: dict[Path, str] = {}        # path → tree iid
        self._results: dict[Path, Path] = {}     # path → .mokuro file
        self._plan: dict[Path, tuple] = {}       # path → (vols, to_run, skipped)
        self._running = False
        self._stop = False
        self._proc: subprocess.Popen | None = None
        self._proc_lock = threading.Lock()

        # options
        self.opt_parent = tk.BooleanVar(value=False)
        self.opt_html   = tk.BooleanVar(value=True)   # keep legacy local HTML
        self.opt_cpu    = tk.BooleanVar(value=False)
        self.opt_recache = tk.BooleanVar(value=False)
        self.opt_skip   = tk.BooleanVar(value=False)  # skip already-processed

        self._apply_styles()
        self._build()

        if HAS_DND:
            self.root.drop_target_register(DND_FILES)
            self.root.dnd_bind("<<Drop>>", self._on_drop)
            self.root.dnd_bind("<<DragEnter>>", lambda e: self.zone.set_active(True))
            self.root.dnd_bind("<<DragLeave>>", lambda e: self.zone.set_active(False))

        try:
            self.root.createcommand("::tk::mac::OpenDocument", self._open_document)
        except Exception:
            pass

        if len(sys.argv) > 1:
            targets = [Path(p) for p in sys.argv[1:] if is_manga_target(Path(p))]
            if targets:
                self.root.after(200, lambda: self._add(targets))

    # ── Styles ──────────────────────────────────────────────────────────────

    def _apply_styles(self):
        s = ttk.Style(self.root)
        s.theme_use("default")
        s.configure("T.Treeview", background=CARD, foreground=FG,
                     fieldbackground=CARD, borderwidth=0, rowheight=26,
                     font=(FONT, 12))
        s.configure("T.Treeview.Heading", background=CARD_HI, foreground=DIM,
                     relief="flat", font=(FONT, 11))
        s.map("T.Treeview.Heading",
              background=[("active", CARD_HI), ("pressed", CARD_HI)],
              foreground=[("active", DIM), ("pressed", DIM)])
        s.map("T.Treeview", background=[("selected", ACCENT)],
              foreground=[("selected", "white")])
        s.configure("Primary.TButton", background=ACCENT, foreground="white",
                     font=(FONT, 13, "bold"), relief="flat", padding=(20, 9))
        s.map("Primary.TButton",
              background=[("active", ACCENT_HI), ("disabled", CARD_HI)],
              foreground=[("disabled", DIM)])
        s.configure("Secondary.TButton", background=CARD_HI, foreground=FG,
                     font=(FONT, 12), relief="flat", padding=(14, 9))
        s.map("Secondary.TButton",
              background=[("active", "#3d3d45"), ("disabled", "#26262a")],
              foreground=[("disabled", DIM)])
        s.configure("Dark.Vertical.TScrollbar", background=CARD_HI,
                     troughcolor=CARD, borderwidth=0, arrowsize=0, relief="flat")
        s.map("Dark.Vertical.TScrollbar", background=[("active", BORDER)])
        s.configure("Acc.Horizontal.TProgressbar", background=ACCENT,
                     troughcolor=CARD, borderwidth=0, thickness=4)

    # ── Layout ────────────────────────────────────────────────────────────────

    def _build(self):
        header = tk.Frame(self.root, bg=BG)
        header.pack(fill="x", padx=18, pady=(14, 4))
        self._logo = self._load_logo(46)
        if self._logo:
            tk.Label(header, image=self._logo, bg=BG).pack(side="left")
        titles = tk.Frame(header, bg=BG)
        titles.pack(side="left", padx=(10, 0))
        tk.Label(titles, text="Mokuro", font=(FONT, 17, "bold"),
                 bg=BG, fg=FG, anchor="w").pack(fill="x")
        tk.Label(titles, text="OCR manga → .mokuro files for Yomitan",
                 font=(FONT, 10), bg=BG, fg=DIM, anchor="w").pack(fill="x")

        self.zone = DropZone(self.root, command=self._browse)
        self.zone.pack(fill="x", padx=14, pady=(6, 6))

        # Options
        opts = tk.Frame(self.root, bg=BG)
        opts.pack(fill="x", padx=16, pady=(0, 4))
        self._checkbox(opts, "Parent mode (each subfolder = a volume)",
                       self.opt_parent, command=self._on_parent_toggle)
        self._checkbox(opts, "Skip already-processed volumes",
                       self.opt_skip, command=self._on_parent_toggle)
        opts2 = tk.Frame(self.root, bg=BG)
        opts2.pack(fill="x", padx=16, pady=(0, 6))
        self._checkbox(opts2, "Also generate legacy HTML", self.opt_html)
        self._checkbox(opts2, "Force CPU", self.opt_cpu)
        self._checkbox(opts2, "Re-run OCR (ignore cache)", self.opt_recache)

        # Tree of queued volumes
        frame = tk.Frame(self.root, bg=BG)
        frame.pack(fill="both", expand=True, padx=14)
        self.tree = ttk.Treeview(frame, style="T.Treeview",
                                 columns=("right",), show="tree headings",
                                 selectmode="none")
        self.tree.heading("#0", text="Volume", anchor="w")
        self.tree.heading("right", text="", anchor="e")
        self.tree.column("#0", stretch=True, minwidth=200)
        self.tree.column("right", width=170, anchor="e", stretch=False)
        self.tree.tag_configure("ok", foreground=OK_CLR)
        self.tree.tag_configure("err", foreground=ERR_CLR)
        self.tree.tag_configure("dim", foreground=DIM)
        self.tree.tag_configure("warn", foreground="#ffd60a")
        self.tree.bind("<Double-1>", self._on_double_click)
        for seq in ("<Button-2>", "<Button-3>", "<Control-Button-1>"):
            self.tree.bind(seq, self._on_context)
        sb = ttk.Scrollbar(frame, orient="vertical",
                           style="Dark.Vertical.TScrollbar", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)

        # Live log
        self.log = tk.Text(self.root, height=7, bg=CARD, fg=DIM,
                           font=(MONO, 10), relief="flat", state="disabled",
                           wrap="char", padx=8, pady=6)
        self.log.pack(fill="x", padx=14, pady=(8, 0))

        self.progress = ttk.Progressbar(self.root, mode="determinate",
                                        maximum=100,
                                        style="Acc.Horizontal.TProgressbar")

        bar = tk.Frame(self.root, bg=BG)
        bar.pack(fill="x", padx=14, pady=10)
        self.status_lbl = tk.Label(bar, text=self._initial_status(),
                                   font=(FONT, 11), bg=BG, fg=DIM,
                                   anchor="w", wraplength=180)
        self.status_lbl.pack(side="left", fill="x", expand=True)
        # Packed right-to-left → visual order: Reader Reveal ExportCBZ Clear Stop Run
        self.run_btn = ttk.Button(bar, text="Run OCR", style="Primary.TButton",
                                  state="disabled", command=self._run_ocr)
        self.run_btn.pack(side="right")
        self.stop_btn = ttk.Button(bar, text="Stop", style="Secondary.TButton",
                                   state="disabled", command=self._stop_ocr)
        self.stop_btn.pack(side="right", padx=(6, 0))
        self.clear_btn = ttk.Button(bar, text="Clear", style="Secondary.TButton",
                                    state="disabled", command=self._clear)
        self.clear_btn.pack(side="right", padx=(6, 0))
        self.export_btn = ttk.Button(bar, text="Export cbz", style="Secondary.TButton",
                                     state="disabled", command=self._export_cbz)
        self.export_btn.pack(side="right", padx=(6, 0))
        self.reveal_btn = ttk.Button(bar, text="Reveal", style="Secondary.TButton",
                                     state="disabled", command=self._reveal_all)
        self.reveal_btn.pack(side="right", padx=(6, 0))
        self.reader_btn = ttk.Button(bar, text="Reader", style="Secondary.TButton",
                                     state="disabled", command=self._open_reader)
        self.reader_btn.pack(side="right", padx=(6, 0))

    def _checkbox(self, parent, text, var, command=None):
        cb = tk.Checkbutton(parent, text=text, variable=var,
                            font=(FONT, 11), bg=BG, fg=FG, anchor="w",
                            activebackground=BG, activeforeground=FG,
                            selectcolor=CARD, highlightthickness=0,
                            relief="flat", cursor="hand2",
                            command=command or self._refresh_buttons)
        cb.pack(side="left", padx=(0, 16))
        return cb

    def _on_parent_toggle(self):
        self._reeval_rows()
        self._refresh_buttons()

    def _initial_status(self):
        return "Ready" if _mokuro_installed() else "⚠️  mokuro not installed"

    def _load_logo(self, size: int):
        logo_path = Path(__file__).parent / "logo.png"
        if not logo_path.exists():
            return None
        try:
            from PIL import Image, ImageTk
            img = Image.open(str(logo_path)).convert("RGBA").resize(
                (size, size), Image.LANCZOS)
            return ImageTk.PhotoImage(img)
        except Exception:
            return None

    # ── Finder open / drop / browse ───────────────────────────────────────────

    def _open_document(self, *args):
        targets = [Path(p) for p in args if is_manga_target(Path(p))]
        if targets:
            self.root.lift()
            self.root.focus_force()
            self._add(targets)

    def _on_drop(self, event):
        self.zone.set_active(False)
        paths = [Path(f.strip("{}")) for f in self.root.tk.splitlist(event.data)]
        targets = [p for p in paths if is_manga_target(p)]
        if targets:
            self._add(targets)

    def _browse(self):
        d = filedialog.askdirectory(title="Select a manga volume (or parent) folder")
        if d:
            self._add([Path(d)])

    # ── Queue ───────────────────────────────────────────────────────────────

    def _row_meta(self, path: Path) -> tuple[str, str, str]:
        """(icon, detail, tag) for a queued path, given current options."""
        if not path.is_dir():
            return "🗜", "archive", "dim"
        direct, subvols = count_images(path)
        if self.opt_parent.get():
            detail = f"{subvols} volume{'s'*(subvols!=1)}"
            return "📚", detail, ("dim" if subvols else "warn")
        if direct:
            return "📖", f"{direct} page{'s'*(direct!=1)}", "dim"
        if subvols:
            return "📚", f"{subvols} subfolders — enable Parent mode?", "warn"
        return "📖", "no images found", "warn"

    def _add(self, paths: list[Path]):
        new = [p for p in paths if p not in self._queue]
        for path in new:
            icon, detail, tag = self._row_meta(path)
            iid = self.tree.insert("", "end", text=f"{icon}  {path.name}",
                                   values=(detail,), tags=(tag,))
            self._queue[path] = iid
        self._refresh_buttons()

    def _reeval_rows(self):
        """Re-render queued rows after an option (e.g. Parent mode) changes."""
        if self._running:
            return
        for path, iid in self._queue.items():
            icon, detail, tag = self._row_meta(path)
            self.tree.item(iid, text=f"{icon}  {path.name}",
                           values=(detail,), tags=(tag,))

    def _clear(self):
        self._queue.clear()
        self._results.clear()
        self._plan.clear()
        self.tree.delete(*self.tree.get_children())
        self._clear_log()
        self._set_status("Ready", DIM)
        self._refresh_buttons()

    def _remove(self, path: Path):
        iid = self._queue.pop(path, None)
        self._results.pop(path, None)
        if iid:
            self.tree.delete(iid)
        self._refresh_buttons()

    def _on_context(self, event):
        if self._running:
            return
        iid = self.tree.identify_row(event.y)
        if not iid or self.tree.parent(iid):
            return
        path = next((p for p, i in self._queue.items() if i == iid), None)
        if path is None:
            return
        menu = tk.Menu(self.root, tearoff=0)
        if path in self._results:
            menu.add_command(label="Reveal .mokuro in Finder",
                             command=lambda: self._reveal_one(path))
            menu.add_command(label="Open in reader.mokuro.app",
                             command=self._open_reader)
            menu.add_separator()
        menu.add_command(label="Export as cbz",
                         command=lambda: self._start_export([path]))
        menu.add_command(label=f"Remove “{path.name}”",
                         command=lambda: self._remove(path))
        menu.tk_popup(event.x_root, event.y_root)

    # ── Run ───────────────────────────────────────────────────────────────────

    def _build_flags(self) -> list[str]:
        # Explicit =True/=False form: with `fire`, a bare boolean flag placed
        # right before a positional path can swallow that path as its value.
        flags = ["--disable_confirmation=True"]
        if not self.opt_html.get():
            flags.append("--legacy_html=False")   # current mokuro flag name
        if self.opt_cpu.get():
            flags.append("--force_cpu=True")
        if self.opt_recache.get():
            flags.append("--no_cache=True")
        return flags

    def _target_volumes(self, path: Path, parent_mode: bool) -> list[Path]:
        """The actual volume(s) a dropped item expands to."""
        if parent_mode and path.is_dir():
            subs = subvolumes(path)
            return subs or [path]
        return [path]

    def _run_ocr(self):
        if self._running or not self._queue:
            return
        base = _mokuro_cmd()
        if base is None:
            self._set_status("⚠️  mokuro not found — reopen to install", ERR_CLR)
            return

        parent_mode = self.opt_parent.get()
        skip = self.opt_skip.get() and not self.opt_recache.get()

        # Plan each dropped item, and collect the flat set of volumes to run.
        # Everything runs in ONE mokuro call so the OCR model loads only once.
        self._plan.clear()
        self._results.clear()
        to_run_all: list[Path] = []
        seen: set[Path] = set()
        for path in self._queue:
            vols = self._target_volumes(path, parent_mode)
            if skip:
                to_run = [v for v in vols if not is_processed(v)]
                skipped = [v for v in vols if is_processed(v)]
            else:
                to_run, skipped = vols, []
            self._plan[path] = (vols, to_run, skipped)
            for v in to_run:
                if v not in seen:
                    seen.add(v)
                    to_run_all.append(v)

        if not to_run_all:
            for path, iid in self._queue.items():
                self._mark_skipped_row(path, iid)
            self._set_status("All volumes already processed — nothing to do", OK_CLR)
            self._refresh_buttons()
            return

        self._running = True
        self._stop = False
        self._clear_log()
        self.progress.configure(value=0)
        self.progress.pack(fill="x", padx=14, pady=(6, 0))
        for path, iid in self._queue.items():
            _, to_run, _ = self._plan[path]
            if to_run:
                self.tree.item(iid, values=("queued …",), tags=("dim",))
            else:
                self._mark_skipped_row(path, iid)

        flags = self._build_flags()
        started = time.time()
        self._refresh_buttons()
        threading.Thread(target=self._worker,
                         args=(base, flags, to_run_all, started),
                         daemon=True).start()

    def _worker(self, base, flags, vols, started):
        env = {**os.environ,
               "PATH": "/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", ""),
               "PYTHONUNBUFFERED": "1"}
        cached = _hf_model_cached()
        if cached:
            # Model already downloaded → run offline so a Hugging Face outage
            # (504s on the revision check) can't block a local OCR run.
            env["HF_HUB_OFFLINE"] = "1"
            env["TRANSFORMERS_OFFLINE"] = "1"
        # Paths first, then =-form flags, so fire never mis-parses a path.
        cmd = base + [str(v) for v in vols] + flags
        self._set_status(
            "Running mokuro (offline — cached model) …" if cached
            else "Running mokuro …  (first run downloads the model)", DIM)
        if cached:
            self._log("• using cached OCR model (offline)\n")
        self._log(f"$ {' '.join(cmd)}\n")
        rc = 1
        try:
            rc = self._stream(cmd, env)
        except Exception as e:  # noqa: BLE001
            self._log(f"\n✗ {e}\n")
        self.root.after(0, lambda: self._finish(started, rc))

    _PCT = re.compile(rb"(\d+)%")

    def _stream(self, cmd, env) -> int:
        # start_new_session so Stop can kill the whole arch→python→… group.
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, bufsize=0, env=env,
                                start_new_session=True)
        with self._proc_lock:
            self._proc = proc
        buf = bytearray()
        try:
            while True:
                ch = proc.stdout.read(1)
                if not ch:
                    break
                if ch in (b"\n", b"\r"):
                    line = buf.decode("utf-8", "replace")
                    newline = ch == b"\n"
                    m = self._PCT.search(buf)
                    if m:
                        self._set_progress(int(m.group(1)))
                    if newline and line.strip():
                        self._log(line + "\n")
                    elif not newline and line.strip():
                        self._set_status(line.strip()[:90], DIM)
                    buf.clear()
                else:
                    buf += ch
        finally:
            proc.wait()
            with self._proc_lock:
                self._proc = None
        return proc.returncode

    def _stop_ocr(self):
        if not self._running:
            return
        self._stop = True
        self.stop_btn.configure(state="disabled")
        self._set_status("■ Stopping …", WARN_CLR)
        with self._proc_lock:
            proc = self._proc
        if proc and proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                pass
            self.root.after(2500, lambda: self._hard_kill(proc))

    def _hard_kill(self, proc):
        try:
            if proc.poll() is None:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    def _finish(self, started, rc):
        self.progress.stop()
        self.progress.pack_forget()
        self._running = False
        stopped = self._stop
        self._stop = False

        ok = run_total = 0
        for path, iid in self._queue.items():
            vols, to_run, skipped = self._plan.get(path, ([path], [path], []))
            if not to_run:
                self._mark_skipped_row(path, iid)
                continue
            run_total += 1
            produced = [mokuro_file_for(v) for v in vols if is_processed(v)]
            if produced:
                self._results[path] = produced[0]
            if all(is_processed(v) for v in to_run):
                ok += 1
                self.tree.item(iid, values=(self._success_label(vols, skipped),),
                               tags=("ok",))
            else:
                mark = "■  stopped" if stopped else "✗  failed — see log"
                self.tree.item(iid, values=(mark,),
                               tags=("warn" if stopped else "err",))

        if stopped:
            self._set_status(f"■  Stopped  ·  {ok}/{run_total} done", WARN_CLR)
        elif ok == run_total and rc == 0:
            self._set_status(f"✓  {ok} done", OK_CLR)
        elif ok:
            self._set_status(f"✓ {ok}/{run_total} done  ·  check log", ERR_CLR)
        else:
            self._set_status("✗  nothing produced — see log", ERR_CLR)
        self._refresh_buttons()

    def _success_label(self, vols: list[Path], skipped: list[Path]) -> str:
        if len(vols) == 1:
            return f"✓  {mokuro_file_for(vols[0]).name}"
        done = sum(1 for v in vols if is_processed(v))
        s = f"✓  {done}/{len(vols)} volumes"
        if skipped:
            s += f"  ({len(skipped)} skipped)"
        return s

    def _mark_skipped_row(self, path: Path, iid: str):
        vols, _, _ = self._plan.get(path, ([path], [], []))
        done = [mokuro_file_for(v) for v in vols if is_processed(v)]
        if done:
            self._results[path] = done[0]
        self.tree.item(iid, values=("⤼  already processed",), tags=("dim",))

    # ── Reveal ────────────────────────────────────────────────────────────────

    def _reveal_all(self):
        seen = set()
        for f in self._results.values():
            d = f.parent
            if d.exists() and d not in seen:
                seen.add(d)
                subprocess.Popen(["open", str(d)])

    def _reveal_one(self, path: Path):
        f = self._results.get(path)
        if f and f.exists():
            subprocess.Popen(["open", "-R", str(f)])

    def _open_reader(self):
        subprocess.Popen(["open", READER_URL])
        self._set_status("Opened reader.mokuro.app — drag your .mokuro file in", DIM)

    # ── Export cbz ──────────────────────────────────────────────────────────

    def _volume_images(self, v: Path) -> list[Path]:
        """Sorted image files in a volume, excluding the OCR cache + junk."""
        try:
            imgs = [p for p in v.rglob("*")
                    if p.is_file() and p.suffix.lower() in IMG_EXT
                    and "_ocr" not in p.parts and not p.name.startswith(".")]
        except OSError:
            return []
        return sorted(imgs, key=lambda p: str(p).lower())

    def _export_cbz(self):
        self._start_export(list(self._queue))

    def _start_export(self, paths):
        """Bundle each volume into <parent>/CBZ/<name>.cbz — images + its
        .mokuro. Originals are left untouched (you get both)."""
        if self._running or not paths:
            return
        parent_mode = self.opt_parent.get()
        vols, seen = [], set()
        for path in paths:
            for v in self._target_volumes(path, parent_mode):
                if v.is_dir() and v not in seen:
                    seen.add(v)
                    vols.append(v)
        jobs = [(v, self._volume_images(v)) for v in vols]
        jobs = [(v, imgs) for v, imgs in jobs if imgs]
        if not jobs:
            self._set_status("No image volumes to export", ERR_CLR)
            return

        self._running = True
        self._stop = False
        self._clear_log()
        self.progress.configure(value=0)
        self.progress.pack(fill="x", padx=14, pady=(6, 0))
        self._refresh_buttons()
        threading.Thread(target=self._export_worker, args=(jobs,), daemon=True).start()

    def _export_worker(self, jobs):
        total = sum(len(imgs) for _, imgs in jobs) or 1
        done = 0
        made, out_dirs = [], set()
        for v, imgs in jobs:
            if self._stop:
                break
            out_dir = v.parent / "CBZ"
            out_dir.mkdir(exist_ok=True)
            out = out_dir / f"{v.name}.cbz"
            part = out_dir / f"{v.name}.cbz.part"
            mok = mokuro_file_for(v)
            note = "" if mok.exists() else "  (no .mokuro — images only)"
            self._set_status(f"Exporting {v.name}.cbz …", DIM)
            self._log(f"→ CBZ/{v.name}.cbz  ({len(imgs)} pages){note}\n")
            try:
                with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED) as z:
                    if mok.exists():
                        z.write(mok, mok.name)
                    for img in imgs:
                        if self._stop:
                            break
                        z.write(img, f"{v.name}/{img.relative_to(v)}")
                        done += 1
                        self._set_progress(int(done * 100 / total))
                if self._stop:
                    part.unlink(missing_ok=True)
                    break
                part.replace(out)
                made.append(out)
                out_dirs.add(out_dir)
            except Exception as e:  # noqa: BLE001
                self._log(f"  ✗ {e}\n")
                part.unlink(missing_ok=True)
        self.root.after(0, lambda: self._finish_export(made, out_dirs, self._stop))

    def _finish_export(self, made, out_dirs, stopped):
        self.progress.stop()
        self.progress.pack_forget()
        self._running = False
        self._stop = False
        n = len(made)
        if stopped:
            self._set_status(f"■  Stopped  ·  {n} cbz written", WARN_CLR)
        elif n:
            self._set_status(f"✓  {n} cbz exported → CBZ/", OK_CLR)
        else:
            self._set_status("✗  nothing exported — see log", ERR_CLR)
        for d in out_dirs:
            subprocess.Popen(["open", str(d)])
        self._refresh_buttons()

    def _on_double_click(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid or self.tree.parent(iid):
            return
        for path, row in self._queue.items():
            if row == iid and path in self._results:
                f = self._results[path]
                if f.exists():
                    subprocess.Popen(["open", "-R", str(f)])

    # ── Helpers ─────────────────────────────────────────────────────────────

    def _refresh_buttons(self):
        n = len(self._queue)
        ready = _mokuro_installed()
        self.run_btn.configure(
            text=f"Run OCR  ({n})" if n > 1 else "Run OCR",
            state="normal" if (n and ready and not self._running) else "disabled")
        self.stop_btn.configure(state="normal" if self._running else "disabled")
        self.clear_btn.configure(
            state="normal" if (n and not self._running) else "disabled")
        self.export_btn.configure(
            state="normal" if (n and not self._running) else "disabled")
        has_results = bool(self._results)
        self.reveal_btn.configure(state="normal" if has_results else "disabled")
        self.reader_btn.configure(state="normal" if has_results else "disabled")

    def _set_status(self, msg: str, color: str = DIM):
        self.root.after(0, lambda: self.status_lbl.configure(text=msg, fg=color))

    def _set_progress(self, pct: int):
        self.root.after(0, lambda: self.progress.configure(value=pct))

    def _log(self, text: str):
        self.root.after(0, lambda: (
            self.log.configure(state="normal"),
            self.log.insert("end", text),
            self.log.see("end"),
            self.log.configure(state="disabled")))

    def _clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    _ensure_arm64()           # re-exec arm64 first, before any heavy import
    run_setup_if_needed()
    App().run()
