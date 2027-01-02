#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GIMEL installer (gimel-setup.exe) and its uninstaller (uninstall.exe).

It is a single program, with nothing of GIMEL itself: built with the program inside (payload.zip) it installs; built
without it, it uninstalls. Both ask for administrator rights when starting (it is in their manifest, set by
tools/build.py).

    gimel-setup.exe                     wizard: the licence, then folder, shortcuts and start with Windows
    gimel-setup.exe /S                  asks nothing: installs, or updates whatever there is where it is
    gimel-setup.exe /S /ARRANCAR        ...and opens GIMEL at the end (this is what updating uses)
    gimel-setup.exe /D=C:\\Radio\\GIMEL   in that folder (with /S or without it)
    uninstall.exe [/S]

With /S nothing is shown: what happens is left in %TEMP%\\gimel-setup.log and in the exit code (0 fine, 1 error, 2
GIMEL was still open and nothing was touched).

Installing means: waiting for GIMEL to be closed, unpacking the new version in a separate folder and, only if it came
out whole, swapping it for the previous one; if anything fails halfway, the previous one stays in place. Whatever the
installer did not put there (the data folder, above all) is not touched, neither when updating nor when uninstalling.
"""

import ctypes
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import winreg
import zipfile

NAME = "GIMEL"
EXE = "GIMEL.exe"
PRODUCER = "GIMEL Producer"       # the other program: its .exe and its shortcut
UNINSTALLER = "uninstall.exe"
PLAYLIST = "instalado.json"              # what the installer put in the folder, to know what to remove
HIVE = winreg.HKEY_LOCAL_MACHINE
KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\GIMEL"
# what Windows opens at logon, for any user (and not elevated)
STARTUP = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run"
PORTS = (48951, 48953)                # the ones held by GIMEL (main.py) and its other programs, if they are open
EXT, KIND = ".gpa", "GIMEL.Programa"  # pre-recorded programs are opened with GIMEL Producer
WAIT = 60.0                           # with /S, how long to wait for GIMEL to close
WITHOUT_WINDOW = 0x08000000


def here() -> str:
    """Where the files that come with the installer are (inside the .exe, or next to the .py)."""
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def payload() -> str:
    return os.path.join(here(), "payload.zip")


def version() -> str:
    """The GIMEL version this installer carries."""
    try:
        with open(os.path.join(here(), "version.txt"), "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def licence() -> str:
    """The text of the licence (GNU GPL v3) that comes with the installer."""
    try:
        with open(os.path.join(here(), "LICENSE"), "r", encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


# ---------------------------------------------------------------- language

EN = {
    "Install": "Install",
    "Refresh": "Update",
    "Cancel": "Cancel",
    "Close": "Close",
    "Browse…": "Browse…",
    "Instalación de %s": "%s setup",
    "Se va a instalar GIMEL %s.": "GIMEL %s will be installed.",
    "Se va a actualizar GIMEL %s a la versión %s.": "GIMEL %s will be updated to version %s.",
    "Folder": "Folder",
    "Acceso directo en el escritorio": "Desktop shortcut",
    "Abrir GIMEL al iniciar Windows": "Start GIMEL when Windows starts",
    "Next": "Next",
    "Atrás": "Back",
    "GIMEL es software libre: puedes usarlo, estudiarlo, compartirlo y mejorarlo con las condiciones de la licencia GNU GPL, versión 3.":
        "GIMEL is free software: you can use, study, share and improve it under the terms of the "
        "GNU GPL, version 3.",
    "Abrir GIMEL al terminar": "Open GIMEL when finished",
    "Carpeta en la que instalar GIMEL": "Folder to install GIMEL in",
    "GIMEL o GIMEL Locuciones están abiertos. Ciérralos para seguir.":
        "GIMEL or GIMEL Locuciones are open. Close them to continue.",
    "Programa de GIMEL": "GIMEL programme",
    "Esperando a que GIMEL se cierre…": "Waiting for GIMEL to close…",
    "Copiando ficheros…": "Copying files…",
    "GIMEL %s está instalado.": "GIMEL %s is installed.",
    "No se ha podido instalar: %s": "Could not install: %s",
    "Hace falta permiso de administrador.": "Administrator permission is required.",
    "Este instalador no lleva el programa dentro.": "This installer does not contain the program.",
    "¿Desinstalar GIMEL de este equipo?\n\nLa configuración y el registro de emisión no se borran.":
        "Uninstall GIMEL from this computer?\n\nThe configuration and the broadcast log are not deleted.",
    "GIMEL se ha desinstalado.": "GIMEL has been uninstalled.",
    "No se ha podido desinstalar: %s": "Could not uninstall: %s",
    "GIMEL no está instalado.": "GIMEL is not installed.",
}


def _spanish() -> bool:
    try:
        return ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x0A
    except Exception:
        return True


SPANISH = _spanish()


def tr(text: str) -> str:
    return text if SPANISH else EN.get(text, text)


# ---------------------------------------------------------------- the machine

def register(text: str) -> None:
    """To the installer log (%TEMP%\\gimel-setup.log): with /S it is the only thing left."""
    line = "%s  %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), text)
    print(line)
    try:
        with open(os.path.join(tempfile.gettempdir(), "gimel-setup.log"), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def message(text: str, question: bool = False, bad: bool = False) -> bool:
    """A Windows message box. With question=True it returns whether they said yes."""
    style = (0x24 if question else 0x10 if bad else 0x40) | 0x10000
    return ctypes.windll.user32.MessageBoxW(None, text, NAME, style) in (1, 6)


def _folder_common(csidl: int) -> str:
    b = ctypes.create_unicode_buffer(520)
    ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, b)
    return b.value


def menu_folder() -> str:
    """The Start menu of all users."""
    return _folder_common(0x17)


def desktop_folder() -> str:
    """The desktop of all users."""
    return _folder_common(0x19)


def default_folder() -> str:
    return os.path.join(os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles")
                        or r"C:\Program Files", NAME)


def installation() -> dict:
    """
    What the registry says about the current installation: folder and version. Empty if there is
    none.
    """
    try:
        with winreg.OpenKey(HIVE, KEY) as k:
            return {"folder": winreg.QueryValueEx(k, "InstallLocation")[0],
                    "version": winreg.QueryValueEx(k, "DisplayVersion")[0]}
    except OSError:
        return {}


def is_open(folder: str = "") -> bool:
    """Whether any GIMEL program is running: it holds its port, or its .exe cannot be opened."""
    for port in PORTS:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return True
        finally:
            s.close()
    for n in (EXE, PRODUCER + ".exe"):
        exe = os.path.join(folder, n) if folder else ""
        if exe and os.path.exists(exe):
            try:
                with open(exe, "r+b"):
                    pass
            except OSError:
                return True
    return False


def wait_for_close(folder: str, seconds: float) -> bool:
    limit = time.monotonic() + seconds
    while is_open(folder):
        if time.monotonic() >= limit:
            return False
        time.sleep(0.5)
    return True


def launch(folder: str) -> None:
    """
    Open GIMEL as the session user, not as administrator: the installer is elevated, and anything it launched
    directly would be too. It asks Explorer, which is not.
    """
    subprocess.Popen(["explorer.exe", os.path.join(folder, EXE)])


def delete(path: str) -> None:
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    elif os.path.lexists(path):
        os.remove(path)


def make_shortcut(lnk: str, exe: str) -> None:
    """
    A .lnk, made by Windows itself (WScript.Shell). Paths travel in the environment: no quoting
    trouble.
    """
    order = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:GIMEL_LNK); "
             "$s.TargetPath = $env:GIMEL_EXE; $s.WorkingDirectory = $env:GIMEL_DIR; "
             "$s.IconLocation = $env:GIMEL_EXE + ',0'; $s.Save()")
    environ = dict(os.environ, GIMEL_LNK=lnk, GIMEL_EXE=exe, GIMEL_DIR=os.path.dirname(exe))
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", order], env=environ,
                   check=True, capture_output=True, timeout=90, creationflags=WITHOUT_WINDOW)


def record(target: str, size_kb: int) -> None:
    """The entry in "Apps & features" (and where /S gets the folder from when updating)."""
    exe, remove = os.path.join(target, EXE), os.path.join(target, UNINSTALLER)
    with winreg.CreateKeyEx(HIVE, KEY, 0, winreg.KEY_WRITE) as k:
        for name, value in (("DisplayName", NAME), ("DisplayVersion", version()),
                            ("DisplayIcon", exe), ("InstallLocation", target),
                            ("UninstallString", '"%s"' % remove),
                            ("QuietUninstallString", '"%s" /S' % remove),
                            ("InstallDate", time.strftime("%Y%m%d")),
                            ("EstimatedSize", size_kb), ("NoModify", 1), ("NoRepair", 1)):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD if isinstance(value, int) else winreg.REG_SZ, value)


def associate(target: str, show_if: bool) -> None:
    """Let a .gpa open with GIMEL Producer when double-clicked."""
    classes = "SOFTWARE\\Classes\\"
    if show_if:
        exe = os.path.join(target, PRODUCER + ".exe")
        for key, value in ((EXT, KIND), (KIND, tr("Programa de GIMEL")), (KIND + "\\DefaultIcon", '"%s",0' % exe),
                           (KIND + "\\shell\\open\\command", '"%s" "%%1"' % exe)):
            with winreg.CreateKeyEx(HIVE, classes + key, 0, winreg.KEY_WRITE) as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, value)
    else:
        for key in (EXT, KIND + "\\DefaultIcon", KIND + "\\shell\\open\\command", KIND + "\\shell\\open",
                    KIND + "\\shell", KIND):
            try:
                winreg.DeleteKey(HIVE, classes + key)
            except OSError:
                pass
    try:
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
    except Exception:
        pass


def runs_at_startup() -> bool:
    """Whether GIMEL is set to open at Windows logon."""
    try:
        with winreg.OpenKey(HIVE, STARTUP) as k:
            winreg.QueryValueEx(k, NAME)
        return True
    except OSError:
        return False


def set_startup(target: str, show_if: bool) -> None:
    with winreg.CreateKeyEx(HIVE, STARTUP, 0, winreg.KEY_WRITE) as k:
        if show_if:
            winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, '"%s"' % os.path.join(target, EXE))
        else:
            try:
                winreg.DeleteValue(k, NAME)
            except OSError:
                pass


# ---------------------------------------------------------------- installing and uninstalling

def install(target: str, desktop=True, startup=False, progress=None) -> None:
    """
    Put in `target` the program the installer carries. `desktop` (the shortcut) and `startup` (opening with
    Windows): True sets it, False removes it and None leaves it as it is, which is what updating needs.
    `progress` receives 0 to 1 as it copies.
    """
    target = os.path.abspath(target)
    new, old_one = os.path.join(target, "_new"), os.path.join(target, "_old_one")
    os.makedirs(target, exist_ok=True)
    for d in (new, old_one):                              # leftovers of an installation that stopped halfway
        delete(d)
    size = 0
    with zipfile.ZipFile(payload()) as z:
        inputs = z.infolist()
        total = sum(e.file_size for e in inputs) or 1
        for e in inputs:
            z.extract(e, new)
            size += e.file_size
            if progress is not None:
                progress(size / total)

    # it is complete: the old one is set aside and the new one takes its place
    names = sorted(os.listdir(new))
    os.makedirs(old_one)
    try:
        for n in names:
            if os.path.lexists(os.path.join(target, n)):
                os.replace(os.path.join(target, n), os.path.join(old_one, n))
            os.replace(os.path.join(new, n), os.path.join(target, n))
    except OSError:
        for n in names:                                 # it could not be done: the old one, back in its place
            if os.path.lexists(os.path.join(old_one, n)):
                delete(os.path.join(target, n))
                os.replace(os.path.join(old_one, n), os.path.join(target, n))
        delete(old_one)
        delete(new)
        raise
    delete(old_one)
    delete(new)
    with open(os.path.join(target, PLAYLIST), "w", encoding="utf-8") as fh:
        json.dump({"version": version(), "files": names}, fh)

    exe = os.path.join(target, EXE)
    make_shortcut(os.path.join(menu_folder(), NAME + ".lnk"), exe)
    make_shortcut(os.path.join(menu_folder(), PRODUCER + ".lnk"), os.path.join(target, PRODUCER + ".exe"))
    associate(target, True)
    lnk = os.path.join(desktop_folder(), NAME + ".lnk")
    if desktop or (desktop is None and os.path.exists(lnk)):
        make_shortcut(lnk, exe)
    elif desktop is False:
        delete(lnk)
    if startup is None:
        startup = runs_at_startup()                       # as it was, but pointing to this folder
    set_startup(target, bool(startup))
    record(target, size // 1024)


def uninstall(target: str) -> None:
    """Remove what the installer put there. Whatever else is in the folder (the data) stays."""
    target = os.path.abspath(target)
    for folder in (menu_folder(), desktop_folder()):
        delete(os.path.join(folder, NAME + ".lnk"))
        delete(os.path.join(folder, PRODUCER + ".lnk"))
    associate(target, False)
    try:
        with open(os.path.join(target, PLAYLIST), "r", encoding="utf-8") as fh:
            names = [os.path.basename(str(n)) for n in json.load(fh)["files"]]
    except (OSError, ValueError, KeyError, TypeError):
        names = ["_internal", EXE, PRODUCER + ".exe", UNINSTALLER]
    for n in names + [PLAYLIST, "_new", "_old_one"]:
        if n not in ("", ".", ".."):
            delete(os.path.join(target, n))
    try:
        os.rmdir(target)                                 # only if it was left empty
    except OSError:
        pass
    set_startup(target, False)
    try:
        winreg.DeleteKey(HIVE, KEY)
    except OSError:
        pass


# ---------------------------------------------------------------- without asking (/S)

def in_silence(target: str, start: bool) -> int:
    preview_text = installation()
    target = target or preview_text.get("folder") or default_folder()
    register("GIMEL %s -> %s (there was: %s)" % (version(), target, preview_text.get("version") or "nothing"))
    if not os.path.exists(payload()):
        register("ERROR: this installer does not carry the program")
        return 1
    if not wait_for_close(target, WAIT):
        register("GIMEL is still open after %.0f s: nothing was touched" % WAIT)
        return 2
    try:
        install(target, desktop=None if preview_text else True, startup=None)
    except Exception as e:
        register("ERROR: %s" % e)
        return 1
    register("instalado")
    if start:
        launch(target)
    return 0


# ---------------------------------------------------------------- wizard

BACKGROUND, PANEL, BORDER, TEXT, DIM, ACCENT = "#0f1216", "#171b21", "#2a323d", "#e6e9ee", "#8b96a5", "#ffb000"


class Wizard:
    """Two steps: the licence, and then where to install and with which options."""

    def __init__(self, target: str = ""):
        import tkinter as tk

        self.tk = tk
        self.preview_text = installation()
        self.done = False
        self.error = ""
        self._advance = 0.0
        self._installing = False  # from the moment Install is pressed until the window considers it finished
        self._end = None          # left by the installing thread: "" or the error
        v = self.v = tk.Tk()
        v.title(tr("Instalación de %s") % NAME)
        v.configure(bg=BACKGROUND)
        v.resizable(False, False)
        try:
            v.iconbitmap(os.path.join(here(), "gimel.ico"))
        except tk.TclError:
            pass
        box = tk.Frame(v, bg=BACKGROUND)                      # the two pages, one on top of the other
        box.pack(fill="both", expand=True)
        box.grid_rowconfigure(0, weight=1)
        box.grid_columnconfigure(0, weight=1)
        self.p_options = self._options(box, target)
        self.p_licence = self._licence(box)
        for p in (self.p_options, self.p_licence):
            if p is not None:
                p.grid(row=0, column=0, sticky="nsew")
        (self.p_licence or self.p_options).tkraise()    # it starts with the licence, if there is one
        v.protocol("WM_DELETE_WINDOW", self._close)

    def _header(self, frame_box, text: str) -> None:
        tk = self.tk
        tk.Label(frame_box, text=NAME, bg=BACKGROUND, fg=ACCENT, font=("Segoe UI", 22, "bold")).pack(anchor="w")
        tk.Label(frame_box, text=text, bg=BACKGROUND, fg=TEXT, font=("Segoe UI", 10), wraplength=600,
                 justify="left").pack(anchor="w", pady=(2, 16))

    def _licence(self, parent):
        """
        The GPL, to read it before installing. If the installer does not carry it, there is no page.
        """
        text = licence()
        if not text:
            return None
        tk = self.tk
        frame_box = tk.Frame(parent, bg=BACKGROUND, padx=26, pady=22)
        self._header(frame_box, tr("GIMEL es software libre: puedes usarlo, estudiarlo, compartirlo y mejorarlo "
                                   "con las condiciones de la licencia GNU GPL, versión 3."))
        frame_ = tk.Frame(frame_box, bg=BORDER, padx=1, pady=1)
        frame_.pack(fill="both", expand=True)
        bar = tk.Scrollbar(frame_)
        self.t_licence = tk.Text(frame_, width=80, height=17, wrap="word", bg="#0d1014", fg=TEXT,
                                 relief="flat", font=("Consolas", 9), padx=10, pady=8,
                                 yscrollcommand=bar.set)
        bar.configure(command=self.t_licence.yview)
        bar.pack(side="right", fill="y")
        self.t_licence.pack(side="left", fill="both", expand=True)
        self.t_licence.insert("1.0", text)
        self.t_licence.configure(state="disabled")
        footer = tk.Frame(frame_box, bg=BACKGROUND)
        footer.pack(fill="x", pady=(16, 0))
        self._button(footer, tr("Cancel"), self._close).pack(side="right")
        self._button(footer, tr("Next"), self.p_options.tkraise, True).pack(side="right", padx=(0, 8))
        return frame_box

    def _options(self, parent, target: str):
        from tkinter import ttk
        tk = self.tk
        frame_box = tk.Frame(parent, bg=BACKGROUND, padx=26, pady=22)
        if self.preview_text and self.preview_text["version"] != version():
            text = tr("Se va a actualizar GIMEL %s a la versión %s.") % (self.preview_text["version"], version())
        else:
            text = tr("Se va a instalar GIMEL %s.") % version()
        self._header(frame_box, text)

        tk.Label(frame_box, text=tr("Folder"), bg=BACKGROUND, fg=DIM, font=("Segoe UI", 9)).pack(anchor="w")
        row = tk.Frame(frame_box, bg=BACKGROUND)
        row.pack(fill="x", pady=(2, 12))
        self.folder = tk.StringVar(value=target or self.preview_text.get("folder") or default_folder())
        self.field = tk.Entry(row, textvariable=self.folder, width=52, bg="#0d1014", fg=TEXT,
                              insertbackground=TEXT, relief="flat", highlightthickness=1,
                              disabledbackground="#0d1014", disabledforeground=DIM,
                              highlightbackground=BORDER, highlightcolor=ACCENT, font=("Segoe UI", 10))
        self.field.pack(side="left", fill="x", expand=True, ipady=4)
        self.b_browse = self._button(row, tr("Browse…"), self._browse)
        self.b_browse.pack(side="left", padx=(8, 0))

        lnk = os.path.join(desktop_folder(), NAME + ".lnk")
        self.desktop = tk.BooleanVar(value=not self.preview_text or os.path.exists(lnk))
        self.startup = tk.BooleanVar(value=runs_at_startup())
        self.start = tk.BooleanVar(value=True)
        self.boxes = []
        for variable, caption in ((self.desktop, tr("Acceso directo en el escritorio")),
                                  (self.startup, tr("Abrir GIMEL al iniciar Windows")),
                                  (self.start, tr("Abrir GIMEL al terminar"))):
            c = tk.Checkbutton(frame_box, text=caption, variable=variable, bg=BACKGROUND, fg=TEXT, selectcolor=PANEL,
                               activebackground=BACKGROUND, activeforeground=TEXT, font=("Segoe UI", 10),
                               highlightthickness=0, bd=0)
            c.pack(anchor="w")
            self.boxes.append(c)

        style = ttk.Style(self.v)
        style.theme_use("clam")
        style.configure("gimel.Horizontal.TProgressbar", troughcolor=PANEL, background=ACCENT,
                        bordercolor=BORDER, lightcolor=ACCENT, darkcolor=ACCENT)
        self.bar = ttk.Progressbar(frame_box, style="gimel.Horizontal.TProgressbar", maximum=1.0)
        self.bar.pack(fill="x", pady=(18, 4))
        self.state = tk.Label(frame_box, text="", bg=BACKGROUND, fg=DIM, font=("Segoe UI", 9), anchor="w",
                              wraplength=600, justify="left")
        self.state.pack(fill="x")

        footer = tk.Frame(frame_box, bg=BACKGROUND)
        footer.pack(fill="x", side="bottom", pady=(16, 0))
        self.b_close = self._button(footer, tr("Cancel"), self._close)
        self.b_close.pack(side="right")
        self.b_install = self._button(footer, tr("Refresh") if self.preview_text else tr("Install"), self._install, True)
        self.b_install.pack(side="right", padx=(0, 8))
        self.b_back = self._button(footer, tr("Atrás"), lambda: self.p_licence.tkraise())
        if licence():
            self.b_back.pack(side="left")
        return frame_box

    def _button(self, parent, text: str, on_press, main_air: bool = False):
        tk = self.tk
        return tk.Button(parent, text=text, command=on_press, relief="flat", bd=0, padx=16, pady=6,
                         bg=ACCENT if main_air else "#1e242c", fg="#111111" if main_air else TEXT,
                         activebackground="#ffc233" if main_air else "#2f3a48",
                         activeforeground="#111111" if main_air else TEXT,
                         disabledforeground="#56606d", font=("Segoe UI", 10, "bold" if main_air else "normal"))

    def _browse(self) -> None:
        from tkinter import filedialog
        r = filedialog.askdirectory(parent=self.v, title=tr("Carpeta en la que instalar GIMEL"),
                                    initialdir=os.path.dirname(self.folder.get()) or None)
        if r:
            r = os.path.normpath(r)
            self.folder.set(r if os.path.basename(r).upper() == NAME else os.path.join(r, NAME))

    def _close(self) -> None:
        if self._installing:
            return                                        # no closing halfway through copying
        if self.done and self.start.get():
            launch(self.folder.get())
        self.v.destroy()

    def _install(self) -> None:
        from tkinter import messagebox
        target = os.path.abspath(self.folder.get().strip() or default_folder())
        self.folder.set(target)
        while is_open(target):
            if not messagebox.askretrycancel(NAME, tr("GIMEL o GIMEL Locuciones están abiertos. Ciérralos para seguir."), parent=self.v):
                return
        for w in [self.b_install, self.b_close, self.b_back, self.b_browse, self.field] + self.boxes:
            w.configure(state="disabled")
        self.state.configure(text=tr("Copiando ficheros…"), fg=DIM)
        self._end = None
        self._installing = True
        threading.Thread(target=self._job, daemon=True,
                         args=(target, self.desktop.get(), self.startup.get())).start()
        self._look()

    def _job(self, target: str, desktop: bool, startup: bool) -> None:
        try:
            install(target, desktop, startup, self._progress)
            self._end = ""
        except Exception as e:
            register("ERROR: %s" % e)
            self._end = str(e) or e.__class__.__name__

    def _progress(self, fraction: float) -> None:
        self._advance = fraction                           # the window reads it: Tk is not touched from another thread

    def _look(self) -> None:
        self.bar.configure(value=self._advance)
        if self._end is None:
            self.v.after(80, self._look)
            return
        self._installing = False
        self.b_close.configure(state="normal", text=tr("Close"))
        if self._end:
            self.error = self._end
            self.state.configure(text=tr("No se ha podido instalar: %s") % self._end, fg="#f87171")
            for w in [self.b_install, self.b_back, self.b_browse, self.field] + self.boxes:
                w.configure(state="normal")
        else:
            self.done = True
            self.b_install.pack_forget()                 # nothing left but closing
            self.b_back.pack_forget()
            self.bar.configure(value=1.0)
            self.state.configure(text=tr("GIMEL %s está instalado.") % version(), fg="#22c55e")

    def execute(self) -> int:
        self.v.update_idletasks()
        x = (self.v.winfo_screenwidth() - self.v.winfo_reqwidth()) // 2
        y = (self.v.winfo_screenheight() - self.v.winfo_reqheight()) // 3
        self.v.geometry("+%d+%d" % (x, y))
        self.v.mainloop()
        return 0 if self.done else 1


# ---------------------------------------------------------------- uninstaller

def remove(args: list, silence: bool) -> int:
    """
    What uninstall.exe does. A program cannot delete its own .exe while running: it copies itself to %TEMP% and goes
    on from there (/DE= tells it where it came from); that copy is deleted by itself at the next Windows start.
    """
    yo = os.path.abspath(sys.executable)
    temporary = os.path.join(tempfile.gettempdir(), "gimel-uninstall.exe")
    de = next((a[4:] for a in args if a.upper().startswith("/DE=")), "")
    if getattr(sys, "frozen", False) and not de:
        target = os.path.dirname(yo)
        if not silence and not message(tr("¿Desinstalar GIMEL de este equipo?\n\nLa configuración y el "
                                          "registro de emisión no se borran."), question=True):
            return 1
        shutil.copy2(yo, temporary)
        # the copy has to start clean, without inheriting the temporary folder of this .exe
        environ = {k: v for k, v in os.environ.items() if not k.startswith(("_MEI", "_PYI"))}
        environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        subprocess.Popen([temporary, "/DE=" + target] + (["/S"] if silence else []), env=environ,
                         cwd=tempfile.gettempdir())
        return 0
    target = de or installation().get("folder", "")
    if not target:
        register("there is nothing to uninstall")
        if not silence:
            message(tr("GIMEL no está instalado."))
        return 1
    register("uninstall %s" % target)
    if not wait_for_close(target, WAIT if silence else 0.0):
        if silence:
            register("GIMEL is still open: nothing was touched")
            return 2
        while is_open(target):
            if not message(tr("GIMEL o GIMEL Locuciones están abiertos. Ciérralos para seguir."), question=True):
                return 1
    time.sleep(0.6)                                       # let the folder's uninstaller finish closing
    try:
        uninstall(target)
    except Exception as e:
        register("ERROR: %s" % e)
        if not silence:
            message(tr("No se ha podido desinstalar: %s") % e, bad=True)
        return 1
    register("desinstalado")
    if os.path.normcase(yo) == os.path.normcase(temporary):
        ctypes.windll.kernel32.MoveFileExW(temporary, None, 4)     # deleted when Windows restarts
    if not silence:
        message(tr("GIMEL se ha desinstalado."))
    return 0


# ---------------------------------------------------------------- main

def main(args=None) -> int:
    args = list(sys.argv[1:] if args is None else args)
    caps = [a.upper() for a in args]
    silence = "/S" in caps
    if not is_admin():
        register("no administrator rights")
        if not silence:
            message(tr("Hace falta permiso de administrador."), bad=True)
        return 1
    if not os.path.exists(payload()):                       # without the program inside: it is the uninstaller
        if os.path.basename(sys.executable).lower().startswith(("uninstall", "gimel-uninstall")):
            return remove(args, silence)
        register("this installer does not carry the program")
        if not silence:
            message(tr("Este instalador no lleva el programa dentro."), bad=True)
        return 1
    target = next((a[3:].strip('"') for a in args if a.upper().startswith("/D=")), "")
    if silence:
        return in_silence(target, "/ARRANCAR" in caps)
    return Wizard(target).execute()


if __name__ == "__main__":
    sys.exit(main())
