# -*- coding: utf-8 -*-
"""
Platform layer of Midas Companion (standard library only).

Windows keeps its own code paths in uploader.py and tray.py, unchanged (drive
search, Edge app window, named mutex, Startup shortcut / StartupTask, shell32
folder dialog, UI language). This module adds macOS and Linux (beta):

- system()            "windows" | "macos" | "linux"
- data_dir()          state, log and price cache
                        macOS  ~/Library/Application Support/MidasUplink
                        Linux  $XDG_DATA_HOME/MidasUplink or ~/.local/share/MidasUplink
- wow_places()        usual World of Warcraft folders (None on Windows: drive search)
- autostart_*()       LaunchAgent (macOS) / XDG autostart entry (Linux), default off
- InstanceLock        one running app per user: fcntl lock file in the data folder
- open_path(), open_url(), pick_folder(), ui_lang(), system_uptime(), tray_possible()

Every function takes the platform (and environment / home folder) as optional
arguments, so the tests can check all systems on any machine.
"""
import os
import sys
import time
from pathlib import Path

# Everything else is imported where it is used: the Windows Store package leaves
# out e.g. xml (plistlib) and must still import this module.

APP_DIR = "MidasUplink"                         # same folder name on every system
APP_TITLE = "Midas Companion"
LAUNCH_LABEL = "app.midasmarket.companion"      # macOS LaunchAgent
DESKTOP_NAME = "midas-companion.desktop"        # Linux autostart entry
LOCK_NAME = "instance.lock"
OPEN_REQUEST = "open.request"                   # second start -> running app opens its window
WOW = "World of Warcraft"
WINE_PLACES = ("Program Files (x86)/" + WOW, "Program Files/" + WOW)
WINE_GLOBS = (".var/app/com.usebottles.bottles/data/bottles/bottles/*",        # Bottles (Flatpak)
              ".local/share/bottles/bottles/*",                               # Bottles
              ".steam/steam/steamapps/compatdata/*/pfx",                      # Steam Proton
              ".local/share/Steam/steamapps/compatdata/*/pfx",
              ".var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/compatdata/*/pfx")
GLOB_MAX = 200                                  # prefixes looked at per pattern
DIALOG_START_ERRORS = ("cannot open display", "could not connect to display", "no protocol specified")


class NoDialog(Exception):
    """No folder dialog on this system: the path has to be typed in the window."""


def system(plat=None):
    p = sys.platform if plat is None else plat
    if p.startswith("win"):
        return "windows"
    if p == "darwin":
        return "macos"
    return "linux"


def is_windows(plat=None):
    return system(plat) == "windows"


def _env(env):
    return os.environ if env is None else env


def _home(home):
    return Path.home() if home is None else Path(home)


def _xdg(env, var, home, default):
    v = _env(env).get(var)
    return Path(v) if v and os.path.isabs(v) else _home(home) / default


# --------------------------------------------------------------------------- #
# Folders
# --------------------------------------------------------------------------- #
def data_dir(plat=None, env=None, home=None):
    """MIDAS_UPLINK_HOME if set, else the folder of the system (Windows as before:
    %APPDATA%\\MidasUplink)."""
    e = _env(env)
    h = e.get("MIDAS_UPLINK_HOME")
    if h:
        return Path(h)
    s = system(plat)
    if s == "windows":
        return Path(e.get("APPDATA") or _home(home)) / APP_DIR
    if s == "macos":
        return _home(home) / "Library" / "Application Support" / APP_DIR
    return _xdg(env, "XDG_DATA_HOME", home, Path(".local") / "share") / APP_DIR


def wine_prefixes(env=None, home=None):
    """Wine/Proton prefixes where a Battle.net install usually lives. Only these
    places are looked at (one '*' level for Bottles and Steam), never the whole home."""
    import glob
    h = _home(home)
    out = []
    wp = _env(env).get("WINEPREFIX")
    if wp and os.path.isabs(wp):
        out.append(Path(wp))
    out += [h / ".wine", h / "Games" / "battlenet", h / "Games" / "battle-net",
            h / "Games" / "world-of-warcraft"]
    for pat in WINE_GLOBS:
        try:
            hits = sorted(glob.glob(os.path.join(glob.escape(str(h)), pat)))
        except (OSError, ValueError):
            hits = []
        out += [Path(x) for x in hits[:GLOB_MAX]]
    return out


def wow_places(plat=None, env=None, home=None):
    """Candidate World of Warcraft folders of macOS/Linux (existence is checked by
    the caller). None on Windows: the drive search of uploader.wow_roots applies."""
    s = system(plat)
    if s == "windows":
        return None
    h = _home(home)
    if s == "macos":
        return [Path("/Applications") / WOW, h / "Applications" / WOW]
    out = []
    for pfx in wine_prefixes(env, home):
        out += [pfx / "drive_c" / rel for rel in WINE_PLACES]
    return out


def path_key(p):
    """Duplicate check for found folders on macOS/Linux (symlinked Steam folders)."""
    try:
        return os.path.realpath(str(p))
    except (OSError, ValueError):
        return str(p)


# --------------------------------------------------------------------------- #
# Autostart (macOS LaunchAgent, Linux XDG autostart), default off
# --------------------------------------------------------------------------- #
def autostart_file(plat=None, env=None, home=None):
    s = system(plat)
    if s == "macos":
        return _home(home) / "Library" / "LaunchAgents" / f"{LAUNCH_LABEL}.plist"
    if s == "linux":
        return _xdg(env, "XDG_CONFIG_HOME", home, ".config") / "autostart" / DESKTOP_NAME
    return None


_EXEC_RESERVED = set(" \t\n\"'\\><~|&;$*?#()`")


def desktop_exec(argv):
    """Exec= value of a desktop entry (freedesktop rules: quoting of arguments,
    then the string escape of the key value, '%' doubled)."""
    parts = []
    for a in argv:
        a = str(a)
        if "\n" in a or "\r" in a:
            raise ValueError("line break in autostart argument")
        if not a or any(c in _EXEC_RESERVED for c in a):
            a = '"' + "".join("\\" + c if c in '"`$\\' else c for c in a) + '"'
        parts.append(a)
    return " ".join(parts).replace("\\", "\\\\").replace("%", "%%")


def autostart_content(argv, plat=None):
    """Bytes of the autostart file for argv (program + arguments)."""
    if system(plat) == "macos":
        import plistlib
        return plistlib.dumps({"Label": LAUNCH_LABEL, "ProgramArguments": [str(a) for a in argv],
                               "RunAtLoad": True, "ProcessType": "Interactive"})
    text = ("[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={APP_TITLE}\n"
            "Comment=Companion app for the World of Warcraft addon Midas\n"
            f"Exec={desktop_exec(argv)}\n"
            "Icon=midas-companion\n"
            "Terminal=false\n"
            "X-GNOME-Autostart-enabled=true\n")
    return text.encode("utf-8")


def autostart_enabled(plat=None, env=None, home=None):
    f = autostart_file(plat, env, home)
    try:
        return f is not None and f.is_file()
    except OSError:
        return False


def set_autostart(on, argv, plat=None, env=None, home=None):
    """Write or remove the autostart file. -> True when the wish is in place.
    Raises OSError/ValueError on failure (the caller logs it)."""
    f = autostart_file(plat, env, home)
    if f is None:
        raise OSError("no autostart on this system")
    if not on:
        try:
            f.unlink()
        except FileNotFoundError:
            pass
        return True
    if system(plat) == "macos" and any("/AppTranslocation/" in str(a) for a in argv):
        raise OSError("the app runs from a temporary copy (App Translocation) - "
                      "move it to the Applications folder first")
    f.parent.mkdir(parents=True, exist_ok=True)
    data = autostart_content(argv, plat)
    tmp = f.with_name(f".{f.name}.tmp")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)               # launchd ignores group/world-writable agents
        os.replace(tmp, f)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    return f.is_file()


# --------------------------------------------------------------------------- #
# One instance per user (lock file, fcntl.flock)
# --------------------------------------------------------------------------- #
class InstanceLock:
    """Exclusive flock on <data folder>/instance.lock, held while the app runs.
    The lock goes with the process (crash included), the file itself stays."""

    def __init__(self, path):
        self.path = Path(path)
        self.fh = None

    def acquire(self, mode=""):
        import fcntl
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self.fh = fh
        try:
            fh.seek(0)
            fh.truncate()
            fh.write(f"{os.getpid()} {mode}".strip().encode("ascii"))
            fh.flush()
        except OSError:
            pass
        return True

    def release(self):
        if self.fh is not None:
            try:
                self.fh.close()
            finally:
                self.fh = None


def lock_held_by_other(path):
    """True when another process (or another lock object) holds the lock."""
    try:
        import fcntl
        with open(path, "rb") as fh:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            return False
    except (OSError, ImportError):
        return False


def running_mode(folder):
    """Mode of the running instance: None (none runs), "" (with tray/window)
    or "headless"."""
    folder = Path(folder)
    if not lock_held_by_other(folder / LOCK_NAME):
        return None
    try:
        if (folder / LOCK_NAME).read_bytes().split()[1:] == [b"headless"]:
            return "headless"
    except OSError:
        pass
    return ""


def request_open(folder):
    """Second start: ask the running app to open its window. -> True when one runs."""
    folder = Path(folder)
    if running_mode(folder) != "":            # none runs, or --headless: no window
        return False
    try:
        (folder / OPEN_REQUEST).write_bytes(b"1")
        return True
    except OSError:
        return False


def take_open_request(folder):
    f = Path(folder) / OPEN_REQUEST
    try:
        f.unlink()
        return True
    except OSError:
        return False


# --------------------------------------------------------------------------- #
# Opening things, folder dialog
# --------------------------------------------------------------------------- #
LIB_VARS = ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "DYLD_FRAMEWORK_PATH", "LIBPATH")


def system_env(plat=None, env=None, frozen=None):
    """Environment for system programs (xdg-open, browser, zenity, kdialog,
    osascript) started from the PyInstaller build, or None (inherit as is).
    The Linux bootloader puts its own library folder into LD_LIBRARY_PATH and
    keeps the user's value in LD_LIBRARY_PATH_ORIG; handed on, the bundled
    libraries would be loaded by those programs. Restored from *_ORIG, else
    removed (Linux LD_LIBRARY_PATH; the macOS bootloader sets no DYLD_*
    variable, a *_ORIG there is restored the same way)."""
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if not frozen or system(plat) == "windows":
        return None
    e = dict(_env(env))
    for var in LIB_VARS:
        orig = e.pop(var + "_ORIG", None)
        if orig is not None:
            e[var] = orig
        elif var == "LD_LIBRARY_PATH" and system(plat) == "linux":
            e.pop(var, None)
    return e


def _spawn(argv):
    import subprocess
    try:
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True,
                         env=system_env())
        return True
    except OSError:
        return False


def open_path(p, plat=None):
    """Open a file or folder with the system's default app."""
    s = system(plat)
    if s == "windows":
        os.startfile(str(p))
        return True
    return _spawn(["open" if s == "macos" else "xdg-open", str(p)])


def open_url(url, plat=None, which=None):
    """Default browser. Linux: xdg-open with the clean environment; otherwise
    (and as fallback) webbrowser, with os.environ cleaned for that moment."""
    import shutil
    import webbrowser
    if system(plat) == "linux" and (which or shutil.which)("xdg-open"):
        if _spawn(["xdg-open", url]):
            return True
    clean = system_env(plat)
    saved = {k: os.environ.get(k) for k in LIB_VARS + tuple(v + "_ORIG" for v in LIB_VARS)} if clean is not None else {}
    try:
        for k in saved:
            if k in clean:
                os.environ[k] = clean[k]
            else:
                os.environ.pop(k, None)
        return bool(webbrowser.open(url))
    except Exception:  # noqa: BLE001 -- no browser on this system
        return False
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _applescript_str(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _run_dialog(argv, cancel_codes=(1,), own=False):
    """-> path | None (cancelled). Raises NoDialog when the tool is missing or
    cannot start (no display: exit 1 with such a message on stderr).
    own=True: a child process of this app (keeps the bootloader environment)."""
    import subprocess
    try:
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=3600,
                           env=None if own else system_env())
    except (OSError, subprocess.SubprocessError) as e:
        raise NoDialog(str(e)) from e
    out = r.stdout.decode("utf-8", "replace").strip()
    if r.returncode == 0 and out:
        return out.rstrip("/") or "/"
    err = r.stderr.decode("utf-8", "replace").lower()
    if r.returncode in cancel_codes and not any(w in err for w in DIALOG_START_ERRORS):
        return None
    raise NoDialog(f"exit {r.returncode}")


def pick_folder(title, self_argv=None, plat=None, which=None):
    """Folder dialog of macOS/Linux. -> path or None (cancelled); NoDialog when
    no dialog is available (then the path is typed into the window).
    macOS: AppleScript 'choose folder' (Tk would need the main thread, which
    belongs to the tray icon there). Linux: zenity, kdialog, else tkinter in a
    child process of this app (self_argv + ['--pick-folder', title])."""
    import shutil
    which = which or shutil.which
    s = system(plat)
    if s == "macos":
        if not which("osascript"):
            raise NoDialog("osascript missing")
        return _run_dialog(["osascript", "-e",
                            f"POSIX path of (choose folder with prompt {_applescript_str(title)})"])
    if s == "linux":
        if which("zenity"):
            return _run_dialog(["zenity", "--file-selection", "--directory", f"--title={title}"])
        if which("kdialog"):
            return _run_dialog(["kdialog", "--getexistingdirectory", str(Path.home()), "--title", title])
        if self_argv:
            return _run_dialog(list(self_argv) + ["--pick-folder", title], cancel_codes=(1,), own=True)
    raise NoDialog("no folder dialog")


def tk_pick_main(title):
    """Child process for pick_folder: tkinter dialog, path on stdout.
    Exit 0 = chosen, 1 = cancelled, 3 = no tkinter / no display."""
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
    except Exception:  # noqa: BLE001 -- tkinter missing or no display
        return 3
    try:
        root.withdraw()
        p = filedialog.askdirectory(title=title, mustexist=True, parent=root)
    finally:
        root.destroy()
    if not p:
        return 1
    sys.stdout.write(str(p) + "\n")
    sys.stdout.flush()
    return 0


# --------------------------------------------------------------------------- #
# Language, uptime, tray
# --------------------------------------------------------------------------- #
def _lang_of(v):
    v = (v or "").strip().lower()
    if not v or v.startswith(("c.", "posix")) or v in ("c",):
        return None
    return "de" if v.startswith(("de", "german")) else "en"


def ui_lang(plat=None, env=None, defaults=None):
    """'de' or 'en' from LC_ALL / LC_MESSAGES / LANG / LANGUAGE, then the locale,
    then (macOS apps started from Finder carry no LANG) the user's language list."""
    import locale
    import subprocess
    e = _env(env)
    for var in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        lang = _lang_of(e.get(var))
        if lang:
            return lang
    try:
        lang = _lang_of(locale.getlocale()[0])
    except (ValueError, TypeError):
        lang = None
    if lang:
        return lang
    if system(plat) == "macos":
        try:
            out = defaults() if defaults else subprocess.run(
                ["defaults", "read", "-g", "AppleLanguages"], capture_output=True,
                timeout=3).stdout.decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError):
            out = ""
        for tok in out.replace("(", " ").replace(")", " ").replace(",", " ").split():
            lang = _lang_of(tok.strip('"'))
            if lang:
                return lang
    return "en"


def system_uptime(plat=None):
    """Seconds since boot (no window right after logon); large on any error."""
    try:
        if system(plat) == "linux":
            with open("/proc/uptime", "rb") as fh:
                return float(fh.read().split()[0])
        return time.clock_gettime(time.CLOCK_MONOTONIC)
    except (OSError, ValueError, IndexError, AttributeError):
        return 1e9


def tray_possible(plat=None, env=None):
    """Linux: a tray icon needs a graphical session (X11/XWayland for the xorg
    backend, a session bus for AppIndicator). Without one the app runs without
    tray and shows its window in the browser."""
    if system(plat) != "linux":
        return True
    e = _env(env)
    return bool(e.get("DISPLAY") or e.get("WAYLAND_DISPLAY"))
