#!/usr/bin/env python3
# Project Launcher — offline-first Windows desktop launcher
# Standard library only: Python 3.10+ (Tkinter included with official Python installer).
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
import urllib.error
import zipfile
from datetime import datetime
from pathlib import Path
from tkinter import Tk, Toplevel, StringVar, BooleanVar, filedialog, messagebox
from tkinter import ttk
import tkinter as tk

APP_NAME = "PROJECT LAUNCHER"
APP_VERSION = "0.1.0"
GITHUB_API = "https://api.github.com"
USER_AGENT = f"ProjectLauncher/{APP_VERSION}"
EXCLUDE_DIRS = {".git", ".venv", "venv", "__pycache__", "node_modules", ".pytest_cache", ".mypy_cache", "dist", "build", "temp", "tmp"}
EXCLUDE_FILES = {"Thumbs.db", ".DS_Store", "desktop.ini"}

# Local data lives outside the program folder, so portable/frozen builds remain writable.
DATA_HOME = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "ProjectLauncher"
PROJECTS_HOME = DATA_HOME / "Projects"
RELEASES_HOME = DATA_HOME / "Releases"
DOWNLOADS_HOME = DATA_HOME / "Downloads"
CONFIG_PATH = DATA_HOME / "launcher_config.json"

COLORS = {
    "bg": "#0b0a10", "panel": "#15121b", "panel2": "#1d1722", "panel3": "#241b27",
    "border": "#45303a", "red": "#a7474b", "red2": "#cf6660", "gold": "#d7b178",
    "gold2": "#f0d39a", "purple": "#8765aa", "text": "#eee6dc", "muted": "#a79aa0",
    "green": "#80b48b", "blue": "#8eaac8", "danger": "#d47a76"
}


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def slugify(value: str) -> str:
    value = re.sub(r"[^A-Za-zА-Яа-я0-9._-]+", "_", value.strip())
    return value.strip("._-") or "Project"


def load_config() -> dict:
    DATA_HOME.mkdir(parents=True, exist_ok=True)
    PROJECTS_HOME.mkdir(parents=True, exist_ok=True)
    RELEASES_HOME.mkdir(parents=True, exist_ok=True)
    DOWNLOADS_HOME.mkdir(parents=True, exist_ok=True)
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("projects", [])
                data.setdefault("launcher_repo", "")
                data.setdefault("library_path", str(PROJECTS_HOME))
                return data
        except Exception:
            pass
    return {"projects": [], "launcher_repo": "", "library_path": str(PROJECTS_HOME)}


def save_config(config: dict) -> None:
    DATA_HOME.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")


def find_launch_target(folder: Path) -> str:
    """Find a likely runnable target, prioritizing Windows executables."""
    if not folder.exists() or not folder.is_dir():
        return ""
    priority = ["AbyssArchitect.exe", "*.exe", "Launcher.exe", "Game.exe", "index.html", "main.py", "run.bat", "start.bat"]
    for pattern in priority:
        matches = sorted(folder.glob(pattern))
        if matches:
            return str(matches[0])
    # Look only a few levels deep; avoid walking huge caches and node_modules.
    for root, dirs, files in os.walk(folder):
        depth = len(Path(root).relative_to(folder).parts)
        dirs[:] = [d for d in dirs if d.lower() not in EXCLUDE_DIRS]
        if depth > 3:
            dirs[:] = []
            continue
        for wanted in ("AbyssArchitect.exe", "Launcher.exe", "Game.exe"):
            if wanted in files:
                return str(Path(root) / wanted)
        for name in sorted(files):
            low = name.lower()
            if low.endswith(".exe"):
                return str(Path(root) / name)
    for root, dirs, files in os.walk(folder):
        depth = len(Path(root).relative_to(folder).parts)
        dirs[:] = [d for d in dirs if d.lower() not in EXCLUDE_DIRS]
        if depth > 2:
            dirs[:] = []
            continue
        if "index.html" in files:
            return str(Path(root) / "index.html")
        if "main.py" in files:
            return str(Path(root) / "main.py")
    return ""


def safe_extract_zip(zip_path: Path, destination: Path) -> None:
    """Extract ZIP without permitting absolute paths or traversal."""
    destination.mkdir(parents=True, exist_ok=True)
    base = destination.resolve()
    with zipfile.ZipFile(zip_path) as archive:
        for member in archive.infolist():
            name = member.filename.replace("\\", "/")
            if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
                continue
            target = (destination / name).resolve()
            try:
                target.relative_to(base)
            except ValueError:
                continue
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)


def walk_project_files(root: Path):
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS and not d.startswith(".")]
        for name in files:
            if name in EXCLUDE_FILES or name.endswith((".pyc", ".pyo", ".tmp", ".log")):
                continue
            path = Path(current) / name
            yield path


def make_release_zip(project: dict, version: str, out_path: Path) -> tuple[int, int]:
    root = Path(project["path"]).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Папка проекта не найдена: {root}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    files = list(walk_project_files(root))
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as zf:
        for file in files:
            zf.write(file, file.relative_to(root).as_posix())
        manifest = {
            "name": project["name"], "version": version, "created_at": now_text(),
            "launch_target": Path(project.get("launch_target", "")).name,
            "project_launcher_format": 1
        }
        zf.writestr("PROJECT_LAUNCHER_RELEASE.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return len(files), out_path.stat().st_size


def parse_github_repo(value: str) -> tuple[str, str] | None:
    value = value.strip().rstrip("/")
    if not value:
        return None
    m = re.search(r"github\.com[/:]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$", value)
    if m:
        return m.group(1), m.group(2)
    m = re.fullmatch(r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", value)
    return (m.group(1), m.group(2)) if m else None


def github_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=12) as response:
        return json.loads(response.read().decode("utf-8"))


def download_url(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/octet-stream"})
    with urllib.request.urlopen(req, timeout=30) as response, open(target, "wb") as out:
        shutil.copyfileobj(response, out)


class ProjectLauncher:
    def __init__(self, root: Tk):
        self.root = root
        self.config = load_config()
        self.projects = self.config["projects"]
        self.selected_id = self.projects[0]["id"] if self.projects else None
        self.status_var = StringVar(value="ОФЛАЙН · ЛОКАЛЬНАЯ БИБЛИОТЕКА")
        self.search_var = StringVar()
        self.root.title(f"{APP_NAME}  ·  v{APP_VERSION}")
        self.root.geometry("1240x790")
        self.root.minsize(1000, 670)
        self.root.configure(bg=COLORS["bg"])
        self.root.option_add("*Font", "{Segoe UI} 10")
        self._style()
        self._build_shell()
        self.render()

    def _style(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Treeview", background=COLORS["panel"], foreground=COLORS["text"], fieldbackground=COLORS["panel"], rowheight=30, borderwidth=0)
        style.configure("Treeview.Heading", background=COLORS["panel2"], foreground=COLORS["gold2"], relief="flat")
        style.map("Treeview", background=[("selected", COLORS["red"])], foreground=[("selected", "#ffffff")])
        style.configure("TEntry", fieldbackground=COLORS["panel2"], foreground=COLORS["text"], insertcolor=COLORS["text"], bordercolor=COLORS["border"], padding=8)
        style.configure("TCombobox", fieldbackground=COLORS["panel2"], background=COLORS["panel2"], foreground=COLORS["text"], padding=6)

    def _build_shell(self):
        header = tk.Frame(self.root, bg="#100d15", height=64, highlightbackground=COLORS["border"], highlightthickness=1)
        header.pack(fill="x")
        header.pack_propagate(False)
        logo = tk.Canvas(header, width=45, height=45, bg="#100d15", highlightthickness=0)
        logo.pack(side="left", padx=(18, 10), pady=8)
        logo.create_polygon(22, 2, 39, 14, 34, 37, 22, 43, 10, 37, 5, 14, fill="#241827", outline=COLORS["gold"], width=2)
        logo.create_text(22, 23, text="A", fill=COLORS["gold2"], font=("Georgia", 19, "bold"))
        title_box = tk.Frame(header, bg="#100d15")
        title_box.pack(side="left", pady=8)
        tk.Label(title_box, text="PROJECT LAUNCHER", bg="#100d15", fg=COLORS["gold2"], font=("Georgia", 15, "bold")).pack(anchor="w")
        tk.Label(title_box, text="ВАША БИБЛИОТЕКА ИГР И ПРОЕКТОВ", bg="#100d15", fg=COLORS["muted"], font=("Segoe UI", 8, "bold")).pack(anchor="w")
        self.status_chip = tk.Label(header, textvariable=self.status_var, bg="#211821", fg=COLORS["gold"], padx=13, pady=7, font=("Segoe UI", 9, "bold"))
        self.status_chip.pack(side="right", padx=22, pady=15)

        body = tk.Frame(self.root, bg=COLORS["bg"])
        body.pack(fill="both", expand=True)
        self.sidebar = tk.Frame(body, bg="#100d15", width=240, highlightbackground=COLORS["border"], highlightthickness=1)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        tk.Label(self.sidebar, text="РАЗДЕЛЫ", bg="#100d15", fg=COLORS["muted"], font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=18, pady=(20, 10))
        self.nav_buttons = {}
        for key, label in [("home", "◈   Мои проекты"), ("releases", "▣   Релизы и версии"), ("github", "⌘   GitHub"), ("settings", "⚙   Настройки")]:
            btn = tk.Button(self.sidebar, text=label, anchor="w", relief="flat", bd=0, padx=16, pady=12,
                            bg="#100d15", fg=COLORS["text"], activebackground=COLORS["panel3"], activeforeground=COLORS["gold2"],
                            font=("Segoe UI", 10, "bold"), command=lambda k=key: self.navigate(k))
            btn.pack(fill="x", padx=9, pady=2)
            self.nav_buttons[key] = btn
        tk.Frame(self.sidebar, bg=COLORS["border"], height=1).pack(fill="x", padx=18, pady=16)
        tk.Label(self.sidebar, text="БЫСТРЫЕ ДЕЙСТВИЯ", bg="#100d15", fg=COLORS["muted"], font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=18, pady=(0, 8))
        self._side_button("＋  Добавить папку", self.add_folder)
        self._side_button("⇩  Импортировать ZIP", self.import_zip)
        self._side_button("▤  Скачать релиз ZIP", self.install_local_release)
        tk.Frame(self.sidebar, bg=COLORS["border"], height=1).pack(fill="x", padx=18, pady=16)
        tk.Label(self.sidebar, text="OFFLINE FIRST", bg="#100d15", fg=COLORS["green"], font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=18)
        tk.Label(self.sidebar, text="Локальные проекты доступны\nбез подключения к сети.", justify="left", bg="#100d15", fg=COLORS["muted"], font=("Segoe UI", 8)).pack(anchor="w", padx=18, pady=(6, 0))

        self.content = tk.Frame(body, bg=COLORS["bg"])
        self.content.pack(side="left", fill="both", expand=True, padx=20, pady=18)
        self.page = "home"

        footer = tk.Frame(self.root, bg="#100d15", height=28)
        footer.pack(fill="x", side="bottom")
        footer.pack_propagate(False)
        tk.Label(footer, text=f"PROJECT LAUNCHER  v{APP_VERSION}", bg="#100d15", fg=COLORS["muted"], font=("Segoe UI", 8)).pack(side="left", padx=16, pady=5)
        tk.Label(footer, text="Локальная библиотека  ·  GitHub-функции требуют интернета", bg="#100d15", fg=COLORS["muted"], font=("Segoe UI", 8)).pack(side="right", padx=16, pady=5)

    def _side_button(self, text, command):
        tk.Button(self.sidebar, text=text, anchor="w", relief="flat", bd=0, padx=16, pady=9,
                  bg="#17121b", fg=COLORS["text"], activebackground=COLORS["panel3"], activeforeground=COLORS["gold2"],
                  command=command).pack(fill="x", padx=12, pady=2)

    def navigate(self, page: str):
        self.page = page
        self.render()

    def save(self):
        self.config["projects"] = self.projects
        save_config(self.config)

    def selected_project(self):
        for p in self.projects:
            if p.get("id") == self.selected_id:
                return p
        return None

    def _clear(self):
        for child in self.content.winfo_children():
            child.destroy()

    def _label(self, parent, text, size=10, color=None, bold=False, font=None, **kwargs):
        return tk.Label(parent, text=text, bg=kwargs.pop("bg", COLORS["bg"]), fg=color or COLORS["text"],
                        font=font or ("Segoe UI", size, "bold" if bold else "normal"), **kwargs)

    def _button(self, parent, text, command, style="normal", width=None):
        cfg = {
            "primary": (COLORS["red"], "#ffffff", COLORS["red2"]),
            "gold": ("#73542f", "#fff0d1", "#8d6b42"),
            "normal": (COLORS["panel3"], COLORS["text"], "#392b3e"),
            "danger": ("#51292d", "#f5d9d5", "#71383d"),
        }[style]
        b = tk.Button(parent, text=text, command=command, bg=cfg[0], fg=cfg[1], activebackground=cfg[2], activeforeground="#ffffff",
                      relief="flat", bd=0, padx=15, pady=10, cursor="hand2", font=("Segoe UI", 9, "bold"), width=width)
        return b

    def render(self):
        self._clear()
        for key, btn in self.nav_buttons.items():
            btn.configure(bg=COLORS["panel3"] if key == self.page else "#100d15", fg=COLORS["gold2"] if key == self.page else COLORS["text"])
        if self.page == "home": self.render_home()
        elif self.page == "releases": self.render_releases()
        elif self.page == "github": self.render_github()
        else: self.render_settings()

    def render_home(self):
        top = tk.Frame(self.content, bg=COLORS["bg"])
        top.pack(fill="x")
        self._label(top, "МОИ ПРОЕКТЫ", 20, COLORS["gold2"], True, font=("Georgia", 20, "bold")).pack(side="left")
        self._button(top, "＋  Новый проект", self.add_folder, "primary").pack(side="right")

        hero = tk.Frame(self.content, bg="#211722", highlightbackground=COLORS["border"], highlightthickness=1)
        hero.pack(fill="x", pady=(16, 16))
        hero_inner = tk.Frame(hero, bg="#211722")
        hero_inner.pack(fill="x", padx=22, pady=18)
        self._label(hero_inner, "ВАША ИГРОВАЯ КОЛЛЕКЦИЯ", 8, COLORS["gold"], True, bg="#211722").pack(anchor="w")
        self._label(hero_inner, "Игры, сборки и релизы — в одном месте", 16, COLORS["text"], True, font=("Georgia", 16, "bold"), bg="#211722").pack(anchor="w", pady=(5, 3))
        self._label(hero_inner, "Добавляйте готовые папки, запускайте EXE, храните версии и готовьте архивы для публикации.", 9, COLORS["muted"], bg="#211722").pack(anchor="w")

        split = tk.Frame(self.content, bg=COLORS["bg"])
        split.pack(fill="both", expand=True)
        left = tk.Frame(split, bg=COLORS["bg"])
        left.pack(side="left", fill="both", expand=True)
        right = tk.Frame(split, bg=COLORS["bg"], width=315)
        right.pack(side="right", fill="y", padx=(14, 0))
        right.pack_propagate(False)

        toolbar = tk.Frame(left, bg=COLORS["bg"])
        toolbar.pack(fill="x", pady=(0, 8))
        self._label(toolbar, f"УСТАНОВЛЕНО: {len(self.projects)}", 9, COLORS["muted"], True).pack(side="left")
        search = ttk.Entry(toolbar, textvariable=self.search_var, width=25)
        search.pack(side="right")
        search.bind("<KeyRelease>", lambda _e: self.render_project_list())
        self.list_box = tk.Frame(left, bg=COLORS["bg"])
        self.list_box.pack(fill="both", expand=True)
        self.render_project_list()

        detail = tk.Frame(right, bg=COLORS["panel"], highlightbackground=COLORS["border"], highlightthickness=1)
        detail.pack(fill="x")
        self.detail_box = detail
        self.render_project_detail()

        quick = tk.Frame(right, bg=COLORS["bg"])
        quick.pack(fill="x", pady=(12, 0))
        self._label(quick, "БЫСТРЫЙ СТАРТ", 9, COLORS["gold"], True).pack(anchor="w", pady=(0, 8))
        self._button(quick, "Импортировать папку с компьютера", self.add_folder).pack(fill="x", pady=3)
        self._button(quick, "Установить игру из ZIP-архива", self.import_zip).pack(fill="x", pady=3)
        self._button(quick, "Собрать ZIP последней версии", self.build_release, "gold").pack(fill="x", pady=3)

    def render_project_list(self):
        if not hasattr(self, "list_box") or not self.list_box.winfo_exists(): return
        for child in self.list_box.winfo_children(): child.destroy()
        term = self.search_var.get().strip().lower()
        filtered = [p for p in self.projects if term in p.get("name", "").lower()]
        if not filtered:
            empty = tk.Frame(self.list_box, bg=COLORS["panel"], highlightbackground=COLORS["border"], highlightthickness=1)
            empty.pack(fill="x", pady=3)
            self._label(empty, "Здесь пока пусто", 13, COLORS["text"], True, bg=COLORS["panel"]).pack(anchor="w", padx=18, pady=(16, 4))
            self._label(empty, "Добавьте готовую папку игры или импортируйте ZIP-релиз.", 9, COLORS["muted"], bg=COLORS["panel"]).pack(anchor="w", padx=18, pady=(0, 16))
            return
        for p in filtered:
            active = p.get("id") == self.selected_id
            card = tk.Frame(self.list_box, bg=COLORS["panel2"] if active else COLORS["panel"], highlightbackground=COLORS["gold"] if active else COLORS["border"], highlightthickness=1)
            card.pack(fill="x", pady=4)
            card.bind("<Button-1>", lambda _e, pid=p["id"]: self.select_project(pid))
            icon = tk.Canvas(card, width=48, height=48, bg=COLORS["panel2"] if active else COLORS["panel"], highlightthickness=0)
            icon.pack(side="left", padx=12, pady=10)
            icon.create_rectangle(4, 4, 44, 44, fill="#2c1b2e", outline=COLORS["gold"], width=1)
            icon.create_text(24, 24, text=p.get("name", "P")[:1].upper(), fill=COLORS["gold2"], font=("Georgia", 19, "bold"))
            info = tk.Frame(card, bg=COLORS["panel2"] if active else COLORS["panel"])
            info.pack(side="left", fill="both", expand=True, pady=10)
            self._label(info, p.get("name", "Без названия"), 11, COLORS["text"], True, bg=info["bg"]).pack(anchor="w")
            exists = Path(p.get("path", "")).exists()
            self._label(info, ("● ГОТОВ К ЗАПУСКУ" if exists and p.get("launch_target") and Path(p["launch_target"]).exists() else "● ПАПКА ДОБАВЛЕНА") , 8, COLORS["green"] if exists else COLORS["danger"], True, bg=info["bg"]).pack(anchor="w", pady=(3, 0))
            self._label(info, f"Версия: {p.get('version','не указана')}", 8, COLORS["muted"], bg=info["bg"]).pack(anchor="w", pady=(2, 0))
            if active:
                self._label(card, "▸", 16, COLORS["gold2"], True, bg=card["bg"]).pack(side="right", padx=14)
            for widget in (info, icon): widget.bind("<Button-1>", lambda _e, pid=p["id"]: self.select_project(pid))

    def render_project_detail(self):
        box = self.detail_box
        for child in box.winfo_children(): child.destroy()
        p = self.selected_project()
        self._label(box, "ВЫБРАННЫЙ ПРОЕКТ", 8, COLORS["gold"], True, bg=COLORS["panel"]).pack(anchor="w", padx=16, pady=(16, 10))
        if not p:
            self._label(box, "Проект не выбран", 12, COLORS["text"], True, bg=COLORS["panel"]).pack(anchor="w", padx=16, pady=(4, 16))
            return
        self._label(box, p.get("name", "Проект"), 16, COLORS["gold2"], True, font=("Georgia", 16, "bold"), bg=COLORS["panel"], wraplength=260, justify="left").pack(anchor="w", padx=16)
        self._label(box, f"Версия  {p.get('version','—')}", 9, COLORS["muted"], bg=COLORS["panel"]).pack(anchor="w", padx=16, pady=(5, 12))
        status = "ПАПКА НАЙДЕНА" if Path(p.get("path", "")).exists() else "ПУТЬ НЕ НАЙДЕН"
        self._label(box, status, 8, COLORS["green"] if status == "ПАПКА НАЙДЕНА" else COLORS["danger"], True, bg=COLORS["panel"]).pack(anchor="w", padx=16)
        path = tk.Label(box, text=p.get("path", ""), bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI", 8), wraplength=270, justify="left")
        path.pack(anchor="w", padx=16, pady=(6, 14))
        self._button(box, "▶  ЗАПУСТИТЬ", self.launch_selected, "primary").pack(fill="x", padx=16, pady=4)
        self._button(box, "Открыть папку проекта", self.open_project_folder).pack(fill="x", padx=16, pady=4)
        self._button(box, "Создать архив релиза", self.build_release, "gold").pack(fill="x", padx=16, pady=(4, 14))
        tk.Frame(box, bg=COLORS["border"], height=1).pack(fill="x", padx=16)
        row = tk.Frame(box, bg=COLORS["panel"])
        row.pack(fill="x", padx=16, pady=12)
        self._button(row, "Изменить", self.edit_selected).pack(side="left", fill="x", expand=True, padx=(0, 4))
        self._button(row, "Удалить", self.remove_selected, "danger").pack(side="left", fill="x", expand=True, padx=(4, 0))

    def select_project(self, pid: str):
        self.selected_id = pid
        self.render()

    def _add_project(self, name: str, folder: Path, repo_url: str = "", version: str = ""):
        folder = folder.resolve()
        launch = find_launch_target(folder)
        for p in self.projects:
            if Path(p.get("path", "")).resolve() == folder:
                self.selected_id = p["id"]
                p["launch_target"] = launch
                p["repo_url"] = repo_url or p.get("repo_url", "")
                p["version"] = version or p.get("version", "")
                self.save(); self.render(); return
        p = {"id": f"p{int(datetime.now().timestamp()*1000)}", "name": name, "path": str(folder),
             "launch_target": launch, "repo_url": repo_url, "version": version or "не указана",
             "added_at": now_text(), "releases": []}
        self.projects.append(p)
        self.selected_id = p["id"]
        self.save(); self.render()

    def add_folder(self):
        selected = filedialog.askdirectory(title="Выберите папку готовой игры или проекта")
        if not selected: return
        folder = Path(selected)
        suggested = folder.name
        name = self.ask_text("Добавить проект", "Название проекта:", suggested)
        if not name: return
        self._add_project(name, folder)
        messagebox.showinfo("Проект добавлен", f"{name} добавлен в библиотеку.\nНайденный запуск: {Path(find_launch_target(folder)).name if find_launch_target(folder) else 'не найден'}")

    def import_zip(self):
        chosen = filedialog.askopenfilename(title="Импорт готового релиза", filetypes=[("ZIP архив", "*.zip")])
        if not chosen: return
        zip_path = Path(chosen)
        default_name = zip_path.stem
        name = self.ask_text("Импорт проекта", "Как назвать проект в лаунчере?", default_name)
        if not name: return
        folder = Path(self.config.get("library_path", str(PROJECTS_HOME))) / slugify(name)
        if folder.exists():
            if not messagebox.askyesno("Папка уже существует", f"{folder}\n\nРаспаковать поверх существующей папки? Файлы с одинаковыми именами будут заменены."):
                return
        self.set_status("РАСПАКОВКА ZIP…")
        try:
            safe_extract_zip(zip_path, folder)
            # If archive has one top-level directory, point to it instead of wrapper folder.
            dirs = [x for x in folder.iterdir() if x.is_dir()]
            files = [x for x in folder.iterdir() if x.is_file()]
            actual = dirs[0] if len(dirs) == 1 and not files else folder
            manifest = actual / "PROJECT_LAUNCHER_RELEASE.json"
            version = "не указана"
            if manifest.exists():
                try: version = json.loads(manifest.read_text(encoding="utf-8")).get("version", version)
                except Exception: pass
            self._add_project(name, actual, version=version)
            self.set_status("ИМПОРТ ЗАВЕРШЁН")
            messagebox.showinfo("Готово", f"{name} импортирован.\nПапка: {actual}\nЗапуск: {Path(find_launch_target(actual)).name if find_launch_target(actual) else 'не найден'}")
        except Exception as e:
            self.set_status("ОШИБКА ИМПОРТА")
            messagebox.showerror("Не удалось импортировать ZIP", str(e))

    def install_local_release(self):
        chosen = filedialog.askopenfilename(title="Выберите архив готового релиза", filetypes=[("ZIP архив", "*.zip")])
        if chosen: self.import_selected_release(Path(chosen))

    def import_selected_release(self, zip_path: Path):
        name = self.ask_text("Установить релиз", "Название проекта:", zip_path.stem)
        if not name: return
        folder = Path(self.config.get("library_path", str(PROJECTS_HOME))) / slugify(name)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            safe_extract_zip(zip_path, folder)
            dirs = [x for x in folder.iterdir() if x.is_dir()]
            files = [x for x in folder.iterdir() if x.is_file()]
            actual = dirs[0] if len(dirs) == 1 and not files else folder
            self._add_project(name, actual)
            messagebox.showinfo("Релиз установлен", f"Проект установлен в:\n{actual}")
        except Exception as e: messagebox.showerror("Ошибка установки", str(e))

    def ask_text(self, title: str, prompt: str, initial: str = "") -> str | None:
        win = Toplevel(self.root); win.title(title); win.configure(bg=COLORS["panel"]); win.resizable(False, False); win.transient(self.root); win.grab_set()
        tk.Label(win, text=prompt, bg=COLORS["panel"], fg=COLORS["text"], font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=18, pady=(16, 8))
        var = StringVar(value=initial)
        ent = ttk.Entry(win, textvariable=var, width=50); ent.pack(padx=18); ent.focus_set(); ent.selection_range(0, "end")
        result = {"value": None}
        def done(): result["value"] = var.get().strip(); win.destroy()
        btns = tk.Frame(win, bg=COLORS["panel"]); btns.pack(fill="x", padx=18, pady=16)
        self._button(btns, "Отмена", win.destroy).pack(side="right", padx=(6, 0))
        self._button(btns, "Готово", done, "primary").pack(side="right")
        ent.bind("<Return>", lambda _e: done())
        self.root.wait_window(win)
        return result["value"]

    def launch_selected(self):
        p = self.selected_project()
        if not p: return messagebox.showwarning("Нет проекта", "Сначала выберите проект.")
        target = Path(p.get("launch_target", ""))
        if not target.exists():
            target_text = find_launch_target(Path(p.get("path", "")))
            if target_text:
                p["launch_target"] = target_text; self.save(); target = Path(target_text)
        if not target.exists():
            return messagebox.showerror("Запуск не найден", "В папке не обнаружен EXE, HTML или сценарий запуска. Измените путь проекта или выберите папку заново.")
        try:
            ext = target.suffix.lower()
            if ext == ".exe": subprocess.Popen([str(target)], cwd=str(target.parent))
            elif ext in (".html", ".htm"): os.startfile(str(target))
            elif ext == ".bat": subprocess.Popen(["cmd", "/c", "start", "", str(target)], cwd=str(target.parent), shell=True)
            elif ext == ".py": subprocess.Popen([sys.executable, str(target)], cwd=str(target.parent))
            else: os.startfile(str(target))
            self.set_status("ПРОЕКТ ЗАПУЩЕН")
        except Exception as e: messagebox.showerror("Ошибка запуска", str(e))

    def open_project_folder(self):
        p = self.selected_project()
        if not p: return
        folder = Path(p["path"])
        if folder.exists(): os.startfile(str(folder))
        else: messagebox.showerror("Папка не найдена", str(folder))

    def edit_selected(self):
        p = self.selected_project()
        if not p: return
        name = self.ask_text("Изменить проект", "Название:", p.get("name", ""))
        if not name: return
        folder = filedialog.askdirectory(title="Папка проекта", initialdir=p.get("path", str(PROJECTS_HOME)))
        if not folder: return
        repo = self.ask_text("GitHub", "Ссылка на репозиторий (можно оставить пустой):", p.get("repo_url", ""))
        p["name"] = name; p["path"] = str(Path(folder).resolve()); p["launch_target"] = find_launch_target(Path(folder)); p["repo_url"] = repo or ""
        self.save(); self.render()

    def remove_selected(self):
        p = self.selected_project()
        if not p: return
        if not messagebox.askyesno("Убрать из лаунчера", f"Убрать «{p['name']}» из списка?\n\nФайлы на диске останутся нетронутыми."):
            return
        self.projects = [x for x in self.projects if x.get("id") != p.get("id")]
        self.selected_id = self.projects[0]["id"] if self.projects else None
        self.save(); self.render()

    def build_release(self):
        p = self.selected_project()
        if not p: return messagebox.showwarning("Нет проекта", "Сначала добавьте или выберите проект.")
        version = self.ask_text("Собрать релиз", "Номер версии:", p.get("version", "1.0.0"))
        if not version: return
        out = RELEASES_HOME / slugify(p["name"]) / f"{slugify(p['name'])}_{slugify(version)}.zip"
        try:
            self.set_status("СОЗДАНИЕ АРХИВА…")
            count, size = make_release_zip(p, version, out)
            p["version"] = version
            p.setdefault("releases", []).append({"version": version, "path": str(out), "created_at": now_text(), "size": size})
            self.save(); self.set_status("РЕЛИЗ СОЗДАН")
            self.render()
            if messagebox.askyesno("Релиз готов", f"Создан архив версии {version}.\nФайлов: {count}\nРазмер: {size/1024/1024:.1f} МБ\n\nОткрыть папку релизов?"):
                os.startfile(str(out.parent))
        except Exception as e:
            self.set_status("ОШИБКА СБОРКИ")
            messagebox.showerror("Не удалось собрать релиз", str(e))

    def render_releases(self):
        self._label(self.content, "РЕЛИЗЫ И ВЕРСИИ", 20, COLORS["gold2"], True, font=("Georgia", 20, "bold")).pack(anchor="w")
        self._label(self.content, "Локальные ZIP-архивы. Их можно перенести на другой компьютер или загрузить в GitHub Releases, когда появится интернет.", 9, COLORS["muted"]).pack(anchor="w", pady=(6, 16))
        table = ttk.Treeview(self.content, columns=("project", "version", "created", "size", "path"), show="headings", height=16)
        for col, title, width in [("project", "ПРОЕКТ", 190), ("version", "ВЕРСИЯ", 90), ("created", "СОЗДАН", 140), ("size", "РАЗМЕР", 100), ("path", "ФАЙЛ", 450)]:
            table.heading(col, text=title); table.column(col, width=width, anchor="w")
        table.pack(fill="both", expand=True)
        for p in self.projects:
            for rel in p.get("releases", []):
                path = Path(rel.get("path", ""))
                size = path.stat().st_size if path.exists() else rel.get("size", 0)
                table.insert("", "end", values=(p.get("name"), rel.get("version"), rel.get("created_at"), f"{size/1024/1024:.1f} МБ", str(path)))
        row = tk.Frame(self.content, bg=COLORS["bg"]); row.pack(fill="x", pady=12)
        self._button(row, "Открыть папку релизов", lambda: os.startfile(str(RELEASES_HOME))).pack(side="left", padx=(0, 8))
        self._button(row, "Импортировать ZIP-релиз", self.install_local_release, "primary").pack(side="left")

    def render_github(self):
        self._label(self.content, "GITHUB · СИНХРОНИЗАЦИЯ", 20, COLORS["gold2"], True, font=("Georgia", 20, "bold")).pack(anchor="w")
        self._label(self.content, "Подключение подготовлено, но операции публикации и скачивания требуют интернета и Git for Windows.", 9, COLORS["muted"], wraplength=850).pack(anchor="w", pady=(6, 18))
        p = self.selected_project()
        box = tk.Frame(self.content, bg=COLORS["panel"], highlightbackground=COLORS["border"], highlightthickness=1)
        box.pack(fill="x", pady=5)
        self._label(box, "РЕПОЗИТОРИЙ ВЫБРАННОГО ПРОЕКТА", 8, COLORS["gold"], True, bg=COLORS["panel"]).pack(anchor="w", padx=18, pady=(16, 7))
        self.repo_var = StringVar(value=(p.get("repo_url", "") if p else ""))
        ttk.Entry(box, textvariable=self.repo_var).pack(fill="x", padx=18, pady=(0, 10))
        self._label(box, "Пример: https://github.com/Orange-Fooox/Architect-of-the-Abyss", 8, COLORS["muted"], bg=COLORS["panel"]).pack(anchor="w", padx=18, pady=(0, 15))
        actions = tk.Frame(box, bg=COLORS["panel"]); actions.pack(fill="x", padx=18, pady=(0, 18))
        self._button(actions, "Сохранить ссылку", self.save_repo_url, "gold").pack(side="left", padx=(0, 7))
        self._button(actions, "Скачать последнюю версию", self.download_latest_release, "primary").pack(side="left", padx=7)
        self._button(actions, "Клонировать / обновить", self.clone_or_pull).pack(side="left", padx=7)
        self._button(actions, "Отправить изменения", self.push_selected).pack(side="left", padx=7)
        self._label(self.content, "ОБНОВЛЕНИЕ САМОГО ЛАУНЧЕРА", 10, COLORS["gold"], True).pack(anchor="w", pady=(24, 8))
        self.launcher_repo_var = StringVar(value=self.config.get("launcher_repo", ""))
        ttk.Entry(self.content, textvariable=self.launcher_repo_var).pack(fill="x")
        row2 = tk.Frame(self.content, bg=COLORS["bg"]); row2.pack(fill="x", pady=10)
        self._button(row2, "Сохранить репозиторий лаунчера", self.save_launcher_repo, "gold").pack(side="left")
        self._button(row2, "Проверить обновление лаунчера", self.update_launcher).pack(side="left", padx=8)
        self._label(self.content, "Важно: GitHub не хранит обычные файлы больше 100 МБ в Git. Для крупных EXE нужен Git LFS или отдельный ZIP-ассет в GitHub Releases.", 9, COLORS["muted"], wraplength=850, justify="left").pack(anchor="w", pady=(16, 0))

    def render_settings(self):
        self._label(self.content, "НАСТРОЙКИ", 20, COLORS["gold2"], True, font=("Georgia", 20, "bold")).pack(anchor="w")
        self._label(self.content, "Где лаунчер хранит проекты, релизы и локальные настройки.", 9, COLORS["muted"]).pack(anchor="w", pady=(6, 18))
        frame = tk.Frame(self.content, bg=COLORS["panel"], highlightbackground=COLORS["border"], highlightthickness=1)
        frame.pack(fill="x")
        self._label(frame, "ПАПКА БИБЛИОТЕКИ", 8, COLORS["gold"], True, bg=COLORS["panel"]).pack(anchor="w", padx=18, pady=(16, 7))
        self.library_var = StringVar(value=self.config.get("library_path", str(PROJECTS_HOME)))
        ttk.Entry(frame, textvariable=self.library_var).pack(fill="x", padx=18)
        row = tk.Frame(frame, bg=COLORS["panel"]); row.pack(fill="x", padx=18, pady=12)
        self._button(row, "Выбрать папку", self.choose_library).pack(side="left")
        self._button(row, "Сохранить", self.save_library, "gold").pack(side="left", padx=8)
        self._label(frame, f"Файл настроек: {CONFIG_PATH}", 8, COLORS["muted"], bg=COLORS["panel"]).pack(anchor="w", padx=18, pady=(5, 17))
        self._button(self.content, "Открыть папку данных лаунчера", lambda: os.startfile(str(DATA_HOME))).pack(anchor="w", pady=14)

    def set_status(self, text: str):
        self.status_var.set(text)
        self.status_chip.update_idletasks()

    def save_repo_url(self):
        p = self.selected_project()
        if not p: return messagebox.showwarning("Выберите проект", "Сначала выберите проект во вкладке «Мои проекты».")
        repo = self.repo_var.get().strip()
        if repo and not parse_github_repo(repo): return messagebox.showerror("Некорректная ссылка", "Введите github.com/владелец/репозиторий или владелец/репозиторий.")
        p["repo_url"] = repo; self.save(); messagebox.showinfo("Сохранено", "Ссылка на репозиторий сохранена локально.")

    def save_launcher_repo(self):
        repo = self.launcher_repo_var.get().strip()
        if repo and not parse_github_repo(repo): return messagebox.showerror("Некорректная ссылка", "Введите github.com/владелец/репозиторий или владелец/репозиторий.")
        self.config["launcher_repo"] = repo; self.save(); messagebox.showinfo("Сохранено", "Репозиторий лаунчера сохранён.")

    def _git(self, args: list[str], cwd: Path | None = None, timeout=120):
        git = shutil.which("git")
        if not git: raise RuntimeError("Git for Windows не найден. Установите Git: https://git-scm.com/download/win")
        proc = subprocess.run([git] + args, cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
        if proc.returncode != 0: raise RuntimeError((proc.stderr or proc.stdout or "Команда Git завершилась с ошибкой").strip())
        return proc.stdout.strip()

    def _network_guard(self):
        try:
            req = urllib.request.Request("https://api.github.com", headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=5): return True
        except Exception:
            return False

    def download_latest_release(self):
        p = self.selected_project()
        if not p: return messagebox.showwarning("Выберите проект", "Сначала выберите проект.")
        info = parse_github_repo(p.get("repo_url", ""))
        if not info: return messagebox.showwarning("Нет репозитория", "Сохраните ссылку на GitHub-репозиторий проекта.")
        owner, repo = info
        self.set_status("ПРОВЕРКА GITHUB…")
        def work():
            try:
                data = github_json(f"{GITHUB_API}/repos/{owner}/{repo}/releases/latest")
                assets = data.get("assets", [])
                candidates = [a for a in assets if a.get("name", "").lower().endswith(".zip")]
                if not candidates: raise RuntimeError("В последнем GitHub Release нет ZIP-архива. Добавьте ZIP как Release asset.")
                asset = candidates[0]
                target = DOWNLOADS_HOME / asset["name"]
                download_url(asset["browser_download_url"], target)
                self.root.after(0, lambda: self._finish_remote_download(target, p, data.get("tag_name", "latest")))
            except Exception as e: self.root.after(0, lambda err=e: self._remote_error(err))
        threading.Thread(target=work, daemon=True).start()

    def _finish_remote_download(self, target: Path, project: dict, version: str):
        self.set_status("РЕЛИЗ СКАЧАН")
        if messagebox.askyesno("Релиз скачан", f"{target.name}\n\nУстановить как новую локальную версию проекта?"):
            folder = Path(self.config.get("library_path", str(PROJECTS_HOME))) / f"{slugify(project['name'])}_{slugify(version)}"
            try:
                safe_extract_zip(target, folder)
                launch = find_launch_target(folder)
                self._add_project(f"{project['name']} · {version}", folder, project.get("repo_url", ""), version)
                self.set_status("РЕЛИЗ УСТАНОВЛЕН")
                messagebox.showinfo("Установлено", f"Папка: {folder}\nЗапуск: {Path(launch).name if launch else 'не найден'}")
            except Exception as e: messagebox.showerror("Ошибка установки", str(e))

    def _remote_error(self, error):
        self.set_status("ОФЛАЙН / ОШИБКА СЕТИ")
        messagebox.showerror("GitHub недоступен", f"Не удалось получить релиз. Проверьте интернет, ссылку и доступ к репозиторию.\n\n{error}")

    def clone_or_pull(self):
        p = self.selected_project()
        if not p: return messagebox.showwarning("Выберите проект", "Сначала выберите проект.")
        repo = p.get("repo_url", "").strip()
        if not parse_github_repo(repo): return messagebox.showwarning("Нет ссылки", "Сохраните ссылку GitHub для проекта.")
        current = Path(p.get("path", ""))
        self.set_status("СИНХРОНИЗАЦИЯ…")
        def work():
            try:
                if (current / ".git").is_dir():
                    output = self._git(["pull", "--ff-only"], current)
                    result = f"Репозиторий обновлён.\n{output}"
                else:
                    parent = Path(self.config.get("library_path", str(PROJECTS_HOME)))
                    parent.mkdir(parents=True, exist_ok=True)
                    output = self._git(["clone", repo, str(parent / slugify(p["name"]))], None, 300)
                    folder = parent / slugify(p["name"])
                    p["path"] = str(folder); p["launch_target"] = find_launch_target(folder)
                    result = f"Репозиторий клонирован.\n{output}"
                self.root.after(0, lambda: (self.save(), self.set_status("СИНХРОНИЗАЦИЯ ЗАВЕРШЕНА"), self.render(), messagebox.showinfo("GitHub", result)))
            except Exception as e: self.root.after(0, lambda err=e: self._remote_error(err))
        threading.Thread(target=work, daemon=True).start()

    def push_selected(self):
        p = self.selected_project()
        if not p: return messagebox.showwarning("Выберите проект", "Сначала выберите проект.")
        folder = Path(p.get("path", ""))
        if not folder.is_dir(): return messagebox.showerror("Папка не найдена", str(folder))
        repo_url = p.get("repo_url", "").strip()
        if not parse_github_repo(repo_url): return messagebox.showwarning("Нет ссылки", "Сохраните ссылку на созданный GitHub-репозиторий.")
        if not messagebox.askyesno("Отправить на GitHub", "Будут отправлены текущие файлы проекта.\nУбедитесь, что в папке нет паролей, ключей и личных данных.\n\nПродолжить?"):
            return
        self.set_status("ПОДГОТОВКА PUSH…")
        def work():
            try:
                if not (folder / ".git").is_dir(): self._git(["init", "-b", "main"], folder)
                remotes = self._git(["remote"], folder).splitlines()
                if "origin" in remotes: self._git(["remote", "set-url", "origin", repo_url], folder)
                else: self._git(["remote", "add", "origin", repo_url], folder)
                big = [f for f in walk_project_files(folder) if f.stat().st_size > 95 * 1024 * 1024]
                if big:
                    if not shutil.which("git-lfs"):
                        raise RuntimeError("В проекте есть файлы больше 95 МБ (например EXE). GitHub ограничивает обычные Git-файлы 100 МБ. Установите Git LFS и повторите отправку.\n\nКрупные файлы:\n" + "\n".join(str(x.name) for x in big[:8]))
                    self._git(["lfs", "install"], folder)
                    for f in big: self._git(["lfs", "track", f.relative_to(folder).as_posix()], folder)
                self._git(["add", "-A"], folder)
                status = self._git(["status", "--porcelain"], folder)
                if status: self._git(["-c", "user.name=Project Launcher", "-c", "user.email=launcher@local.invalid", "commit", "-m", f"Update {p['name']} {p.get('version','')}"] , folder)
                self._git(["push", "-u", "origin", "main"], folder, 300)
                self.root.after(0, lambda: (self.set_status("ОТПРАВЛЕНО НА GITHUB"), messagebox.showinfo("Готово", "Изменения отправлены на GitHub.")))
            except Exception as e: self.root.after(0, lambda err=e: self._remote_error(err))
        threading.Thread(target=work, daemon=True).start()

    def update_launcher(self):
        info = parse_github_repo(self.config.get("launcher_repo", ""))
        if not info: return messagebox.showwarning("Репозиторий не задан", "Сначала укажите отдельный GitHub-репозиторий лаунчера и сохраните его.")
        owner, repo = info
        self.set_status("ПОИСК ОБНОВЛЕНИЯ…")
        def work():
            try:
                data = github_json(f"{GITHUB_API}/repos/{owner}/{repo}/releases/latest")
                asset = next((a for a in data.get("assets", []) if a.get("name", "").lower() in ("projectlauncher-windows.zip", "project-launcher-windows.zip")), None)
                if not asset: raise RuntimeError("В последнем релизе нет ProjectLauncher-Windows.zip. Соберите Windows-пакет и добавьте его как Release asset.")
                target = DOWNLOADS_HOME / asset["name"]
                download_url(asset["browser_download_url"], target)
                stage = DATA_HOME / "launcher_update_stage"
                if stage.exists(): shutil.rmtree(stage)
                safe_extract_zip(target, stage)
                if os.name == "nt":
                    self._prepare_windows_self_update(stage)
                else:
                    raise RuntimeError("Автоматическая замена файлов поддерживается в Windows. Архив обновления скачан: " + str(target))
                self.root.after(0, lambda: (self.set_status("ОБНОВЛЕНИЕ ГОТОВО"), messagebox.showinfo("Обновление лаунчера", "Обновление подготовлено. Лаунчер закроется и перезапустится.")))
            except Exception as e: self.root.after(0, lambda err=e: self._remote_error(err))
        threading.Thread(target=work, daemon=True).start()

    def _prepare_windows_self_update(self, stage: Path):
        app_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
        bat = DATA_HOME / "apply_launcher_update.bat"
        bat.write_text("@echo off\r\n" +
          "timeout /t 2 /nobreak >nul\r\n" +
          f'robocopy "{stage}" "{app_dir}" /E /NFL /NDL /NJH /NJS /NC /NS >nul\r\n' +
          f'cd /d "{app_dir}"\r\n' +
          'if exist "ProjectLauncher.exe" start "" "ProjectLauncher.exe"\r\n' +
          'if not exist "ProjectLauncher.exe" start "" "run_launcher.bat"\r\n' +
          f'rmdir /s /q "{stage}"\r\n', encoding="utf-8")
        subprocess.Popen(["cmd", "/c", "start", "", str(bat)], cwd=str(app_dir), shell=True)
        self.root.after(700, self.root.destroy)

    def choose_library(self):
        selected = filedialog.askdirectory(title="Выберите корневую папку библиотеки")
        if selected: self.library_var.set(selected)

    def save_library(self):
        path = Path(self.library_var.get()).expanduser()
        path.mkdir(parents=True, exist_ok=True)
        self.config["library_path"] = str(path.resolve()); self.save()
        messagebox.showinfo("Сохранено", f"Библиотека проектов: {path}")

    def save_launcher_config(self):
        self.save()


def main():
    root = Tk()
    app = ProjectLauncher(root)
    root.mainloop()


if __name__ == "__main__":
    main()
