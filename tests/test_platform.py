"""macOS/Linux beta (1.4.0): platform layer (data folder, WoW search, autostart
files, instance lock, language, folder dialog) with mocked platforms and an own
home folder, the tray on a mocked macOS/Linux and the --headless mode.
Windows paths stay as before (checked here as well)."""
import io
import os
import plistlib
import sys
import threading
import time
from pathlib import Path

import pytest

import platform_support as PS
import tray as T
import uploader as U
from test_uploader import ITEMS_A, snap_lua, write_sv

POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="fcntl lock: macOS/Linux only")


def mkdirs(*paths):
    for p in paths:
        Path(p).mkdir(parents=True, exist_ok=True)


# --------------------------------------------------------------------------- #
# data folder
# --------------------------------------------------------------------------- #
def test_data_dir_per_system(tmp_path):
    home = tmp_path / "h"
    assert PS.data_dir("win32", {"APPDATA": r"C:\Users\x\AppData\Roaming"}, home) == \
        Path(r"C:\Users\x\AppData\Roaming") / "MidasUplink"
    assert PS.data_dir("win32", {}, home) == home / "MidasUplink"            # as before: home without APPDATA
    assert PS.data_dir("darwin", {}, home) == home / "Library" / "Application Support" / "MidasUplink"
    assert PS.data_dir("linux", {}, home) == home / ".local" / "share" / "MidasUplink"
    assert PS.data_dir("linux", {"XDG_DATA_HOME": str(tmp_path / "xdg")}, home) == tmp_path / "xdg" / "MidasUplink"
    assert PS.data_dir("linux", {"XDG_DATA_HOME": "relative/path"}, home) == home / ".local" / "share" / "MidasUplink"
    for plat in ("win32", "darwin", "linux"):                                  # packaged / tests: always wins
        assert PS.data_dir(plat, {"MIDAS_UPLINK_HOME": str(tmp_path / "pkg"), "APPDATA": "x"}, home) == tmp_path / "pkg"


def test_state_dir_unchanged_on_this_system(own_appdata):
    assert U.state_dir() == own_appdata / "MidasUplink"
    if sys.platform == "win32":
        assert U.state_dir() == Path(os.environ["APPDATA"]) / "MidasUplink"


def test_system_names():
    assert [PS.system(p) for p in ("win32", "darwin", "linux", "freebsd14")] == \
        ["windows", "macos", "linux", "linux"]
    assert PS.is_windows("win32") and not PS.is_windows("darwin")


# --------------------------------------------------------------------------- #
# World of Warcraft search
# --------------------------------------------------------------------------- #
def test_wow_places_windows_keeps_drive_search(tmp_path):
    assert PS.wow_places("win32", {}, tmp_path) is None


def test_wow_places_macos(tmp_path):
    assert PS.wow_places("darwin", {}, tmp_path) == [Path("/Applications/World of Warcraft"),
                                                      tmp_path / "Applications" / "World of Warcraft"]


def test_wow_places_linux_prefixes_without_deep_search(tmp_path):
    h = tmp_path
    bottle = h / ".var/app/com.usebottles.bottles/data/bottles/bottles/Battle.net"
    proton = h / ".steam/steam/steamapps/compatdata/123456/pfx"
    deep = h / "Games/other/deeper/drive_c/Program Files (x86)/World of Warcraft"
    mkdirs(bottle, proton, deep)
    got = PS.wow_places("linux", {"WINEPREFIX": str(h / "custom")}, h)
    wine = "Program Files (x86)/World of Warcraft"
    for want in (h / "custom/drive_c" / wine, h / ".wine/drive_c" / wine,
                 h / "Games/battlenet/drive_c" / wine, h / "Games/world-of-warcraft/drive_c" / wine,
                 bottle / "drive_c" / wine, proton / "drive_c" / wine,
                 h / ".wine/drive_c/Program Files/World of Warcraft"):
        assert want in got
    assert deep not in got and all("deeper" not in str(p) for p in got)       # never the whole home


def _fake_linux(monkeypatch, home):
    """tray/uploader see Linux; every path stays below the test's own folder."""
    monkeypatch.setattr(PS, "system", lambda plat=None: "linux" if plat is None else
                        ("windows" if plat.startswith("win") else "macos" if plat == "darwin" else "linux"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path(home)))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(Path(home) / ".config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(Path(home) / ".local" / "share"))
    monkeypatch.setenv("MIDAS_UPLINK_HOME", str(Path(home) / "data"))
    monkeypatch.delenv("WINEPREFIX", raising=False)


def test_wow_roots_on_linux_finds_wine_install_and_sv_files(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _fake_linux(monkeypatch, home)
    root = home / "Games/battlenet/drive_c/Program Files (x86)/World of Warcraft"
    f = write_sv(root, [snap_lua(100, ITEMS_A)], flavor="_classic_era_")
    # exact case as WoW writes it (Linux file systems are case-sensitive)
    assert f.relative_to(root).as_posix() == "_classic_era_/WTF/Account/ACC1/SavedVariables/Midas_Uplink.lua"
    (home / "Games/battlenet/drive_c/Program Files/World of Warcraft").mkdir(parents=True)   # no flavor: still a root
    roots = U.wow_roots([])
    assert roots[0] == root
    assert list(U.sv_files([root])) == [f]
    assert U.normalize_wow_dir(str(root / "_classic_era_")) == root.resolve()


def test_wow_roots_on_linux_skips_symlinked_duplicate(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _fake_linux(monkeypatch, home)
    real = home / ".local/share/Steam/steamapps/compatdata/42/pfx/drive_c/Program Files (x86)/World of Warcraft"
    (real / "_forever_").mkdir(parents=True)
    (home / ".steam").mkdir(parents=True)
    try:
        os.symlink(home / ".local/share/Steam", home / ".steam/steam", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks here")
    assert U.wow_roots([]) == [home / ".steam/steam/steamapps/compatdata/42/pfx/drive_c/Program Files (x86)/World of Warcraft"]


# --------------------------------------------------------------------------- #
# autostart files
# --------------------------------------------------------------------------- #
def test_autostart_file_places(tmp_path):
    assert PS.autostart_file("darwin", {}, tmp_path) == tmp_path / "Library/LaunchAgents/app.midasmarket.companion.plist"
    assert PS.autostart_file("linux", {}, tmp_path) == tmp_path / ".config/autostart/midas-companion.desktop"
    assert PS.autostart_file("linux", {"XDG_CONFIG_HOME": str(tmp_path / "cfg")}, tmp_path) == \
        tmp_path / "cfg/autostart/midas-companion.desktop"
    assert PS.autostart_file("win32", {}, tmp_path) is None


def test_launch_agent_content():
    argv = ["/Applications/Midas Companion.app/Contents/MacOS/MidasCompanion", "--autostart"]
    d = plistlib.loads(PS.autostart_content(argv, "darwin"))
    assert d == {"Label": "app.midasmarket.companion", "ProgramArguments": argv,
                 "RunAtLoad": True, "ProcessType": "Interactive"}
    assert "KeepAlive" not in d                    # Quit stays quit


def test_desktop_entry_content_and_quoting():
    argv = ["/home/b/Mi das/MidasCompanion", "--autostart"]
    text = PS.autostart_content(argv, "linux").decode("utf-8")
    lines = text.splitlines()
    assert lines[0] == "[Desktop Entry]" and "Type=Application" in lines and "Terminal=false" in lines
    assert "Name=Midas Companion" in lines and "X-GNOME-Autostart-enabled=true" in lines
    assert 'Exec="/home/b/Mi das/MidasCompanion" --autostart' in lines
    assert PS.desktop_exec(["/usr/bin/python3", "/opt/x/tray.py", "--autostart"]) == \
        "/usr/bin/python3 /opt/x/tray.py --autostart"
    # $ and " and \ escaped inside the quotes, then backslashes doubled, % doubled
    assert PS.desktop_exec(['/a b/$x"y\\z', "100%"]) == '"/a b/\\\\$x\\\\"y\\\\\\\\z" 100%%'
    with pytest.raises(ValueError):
        PS.desktop_exec(["/a\nb"])


@pytest.mark.parametrize("plat", ["darwin", "linux"])
def test_set_autostart_writes_and_removes(tmp_path, plat):
    env = {}
    assert not PS.autostart_enabled(plat, env, tmp_path)                     # default off
    assert PS.set_autostart(True, ["/x/MidasCompanion", "--autostart"], plat, env, tmp_path)
    f = PS.autostart_file(plat, env, tmp_path)
    assert f.is_file() and PS.autostart_enabled(plat, env, tmp_path)
    assert not list(f.parent.glob(".*.tmp"))
    if sys.platform != "win32":
        assert f.stat().st_mode & 0o022 == 0                                 # launchd: not group/world-writable
    assert PS.set_autostart(False, [], plat, env, tmp_path) and not f.exists()
    assert PS.set_autostart(False, [], plat, env, tmp_path)                  # idempotent


def test_tray_autostart_on_fake_linux(own_appdata, tmp_path, monkeypatch):
    home = tmp_path / "home"
    _fake_linux(monkeypatch, home)
    assert not T.autostart_enabled()
    assert T.set_autostart(True) and T.autostart_enabled()
    f = home / ".config/autostart/midas-companion.desktop"
    text = f.read_text(encoding="utf-8")
    assert text.rstrip().splitlines()[4].startswith("Exec=") and "--autostart" in text
    assert T.launch_argv()[-1] == "--autostart" and T.launch_argv()[:-1] == T.self_argv()
    assert not (Path(os.environ["APPDATA"]) / "Microsoft").exists()           # no Windows shortcut
    assert T.set_autostart(False) and not T.autostart_enabled() and not f.exists()


def test_tray_autostart_failure_is_logged(own_appdata, tmp_path, monkeypatch):
    _fake_linux(monkeypatch, tmp_path / "home")
    lg = T.setup_log()

    def fail(*a, **kw):
        raise OSError("read-only file system")
    monkeypatch.setattr(PS, "set_autostart", fail)
    assert T.set_autostart(True) is False
    for h in lg.handlers:
        h.flush()
    assert "autostart entry not changed" in T.log_file().read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# single instance (lock file)
# --------------------------------------------------------------------------- #
@POSIX_ONLY
def test_instance_lock_and_open_request(tmp_path):
    lk = PS.InstanceLock(tmp_path / PS.LOCK_NAME)
    assert PS.request_open(tmp_path) is False                 # nobody runs
    assert lk.acquire()
    assert PS.InstanceLock(tmp_path / PS.LOCK_NAME).acquire() is False
    assert PS.lock_held_by_other(tmp_path / PS.LOCK_NAME)
    assert PS.request_open(tmp_path) is True
    assert PS.take_open_request(tmp_path) is True and PS.take_open_request(tmp_path) is False
    lk.release()
    assert not PS.lock_held_by_other(tmp_path / PS.LOCK_NAME)
    assert PS.InstanceLock(tmp_path / PS.LOCK_NAME).acquire()


@POSIX_ONLY
def test_tray_single_instance_with_lock_file(own_appdata):
    assert T.single_instance() is True
    assert (U.state_dir() / "instance.lock").is_file()
    assert T.single_instance() is False                        # second start
    assert T.signal_running_instance() is True
    assert (U.state_dir() / "open.request").is_file()


# --------------------------------------------------------------------------- #
# language, uptime, tray possible
# --------------------------------------------------------------------------- #
def test_ui_lang_from_environment():
    assert PS.ui_lang("linux", {"LANG": "de_DE.UTF-8"}) == "de"
    assert PS.ui_lang("linux", {"LANG": "en_GB.UTF-8"}) == "en"
    assert PS.ui_lang("linux", {"LC_ALL": "de_AT.UTF-8", "LANG": "en_US.UTF-8"}) == "de"
    assert PS.ui_lang("linux", {"LC_ALL": "C.UTF-8", "LANG": "de_DE.UTF-8"}) == "de"   # C does not count
    assert PS.ui_lang("darwin", {}, defaults=lambda: '(\n    "de-DE",\n    "en-DE"\n)') in ("de", "en")


def test_ui_lang_macos_language_list(monkeypatch):
    import locale
    monkeypatch.setattr(locale, "getlocale", lambda: (None, None))
    assert PS.ui_lang("darwin", {}, defaults=lambda: '(\n    "de-DE",\n    "en-DE"\n)') == "de"
    assert PS.ui_lang("darwin", {}, defaults=lambda: '(\n    "fr-FR"\n)') == "en"
    assert PS.ui_lang("linux", {}) == "en"


def test_tray_possible_on_linux():
    assert PS.tray_possible("linux", {}) is False
    assert PS.tray_possible("linux", {"DISPLAY": ":0"}) is True
    assert PS.tray_possible("linux", {"WAYLAND_DISPLAY": "wayland-0"}) is True
    assert PS.tray_possible("darwin", {}) is True and PS.tray_possible("win32", {}) is True


def test_system_uptime_is_a_number():
    assert PS.system_uptime("darwin") > 0
    assert PS.system_uptime("linux") > 0                        # /proc/uptime or the fallback


# --------------------------------------------------------------------------- #
# folder dialog
# --------------------------------------------------------------------------- #
def test_pick_folder_without_any_dialog_raises():
    nothing = lambda name: None                                 # noqa: E731
    with pytest.raises(PS.NoDialog):
        PS.pick_folder("t", None, "linux", which=nothing)
    with pytest.raises(PS.NoDialog):
        PS.pick_folder("t", None, "darwin", which=nothing)


def test_pick_folder_tools(monkeypatch):
    calls = []
    monkeypatch.setattr(PS, "_run_dialog", lambda argv, cancel_codes=(1,), own=False: calls.append(argv) or "/games/wow")
    have = {"osascript", "zenity", "kdialog"}
    assert PS.pick_folder('Pick "it"', None, "darwin", which=lambda n: n in have and n) == "/games/wow"
    assert calls[-1][:2] == ["osascript", "-e"] and 'prompt "Pick \\"it\\""' in calls[-1][2]
    PS.pick_folder("Pick", None, "linux", which=lambda n: n in have and n)
    assert calls[-1][:3] == ["zenity", "--file-selection", "--directory"]
    PS.pick_folder("Pick", None, "linux", which=lambda n: n == "kdialog" and n)
    assert calls[-1][:2] == ["kdialog", "--getexistingdirectory"]
    PS.pick_folder("Pick", ["/x/MidasCompanion"], "linux", which=lambda n: None)
    assert calls[-1] == ["/x/MidasCompanion", "--pick-folder", "Pick"]      # tkinter in a child process


def test_run_dialog_results():
    py = sys.executable
    assert PS._run_dialog([py, "-c", "print('/a/b/')"]) == "/a/b"
    assert PS._run_dialog([py, "-c", "raise SystemExit(1)"]) is None          # cancelled
    with pytest.raises(PS.NoDialog):
        PS._run_dialog([py, "-c", "raise SystemExit(3)"])                     # no tkinter / display
    with pytest.raises(PS.NoDialog):
        PS._run_dialog([str(Path(py).parent / "no-such-dialog-tool")])


def test_tray_pick_without_dialog_answers_no_dialog(own_appdata, tmp_path, monkeypatch):
    _fake_linux(monkeypatch, tmp_path / "home")

    def none(*a, **kw):
        raise PS.NoDialog("no folder dialog")
    monkeypatch.setattr(PS, "pick_folder", none)
    app = T.App(U.DEFAULT_URL, [], 30, lang="en")
    try:
        assert app.action("pick", {}) == {"ok": False, "error": "no_dialog"}
        root = tmp_path / "World of Warcraft"
        (root / "_forever_").mkdir(parents=True)
        assert app.action("folder", {"path": str(root)})["ok"] is True       # typed path still works
    finally:
        _close(app)


def test_ui_has_path_field_and_no_dialog_text():
    import ui_server as UI
    html = (UI.ui_dir() / "index.html").read_text(encoding="utf-8")
    js = (UI.ui_dir() / "app.js").read_text(encoding="utf-8")
    assert 'id="folder-in"' in html and 'id="b-folder-set"' in html and 'id="b-quit"' in html
    assert '"no_dialog"' in js and "Pfad bitte im Fenster eingeben" in js and "type the path in the window" in js
    assert "Beim Anmelden starten" in js and "Start at login" in js and "s.beta" in js


# --------------------------------------------------------------------------- #
# tray on a mocked macOS/Linux
# --------------------------------------------------------------------------- #
def _close(app):
    for h in list(app.log.handlers):
        h.close()
        app.log.removeHandler(h)


def test_status_and_actions_on_fake_linux(own_appdata, tmp_path, monkeypatch):
    _fake_linux(monkeypatch, tmp_path / "home")
    opened = []
    monkeypatch.setattr(PS, "open_url", lambda url: opened.append(url) or True)
    monkeypatch.setattr(PS, "open_path", lambda p, plat=None: opened.append(str(p)) or True)
    app = T.App(U.DEFAULT_URL, [], 30, lang="en")
    try:
        d = app.status_data()
        assert d["platform"] == "linux" and d["beta"] is True and d["tray"] is True
        assert T.open_window("http://127.0.0.1:1/s/x/") == "browser" and opened[-1] == "http://127.0.0.1:1/s/x/"
        assert app.action("open", {"what": "web"}) == {"ok": True} and opened[-1] == T.WEB_URL
        app.open_folder()
        assert opened[-1] == str(U.state_dir())
        app.tray_on = False
        assert app.status_data()["tray"] is False
        assert app.action("quit", {}) == {"ok": True}
        assert app.stop.wait(5)
    finally:
        _close(app)


def test_windows_status_and_actions_unchanged(own_appdata, monkeypatch):
    monkeypatch.setattr(PS, "system", lambda plat=None: "windows")
    app = T.App(U.DEFAULT_URL, [], 30, lang="en")
    try:
        d = app.status_data()
        assert not {"platform", "beta", "tray"} & set(d)
        assert app.action("quit", {}) == {"ok": False, "error": "unknown"}
        assert not app.stop.is_set()
    finally:
        _close(app)
    import ui_server as UI
    assert ("quit" in UI.ACTIONS) == (sys.platform != "win32")


def test_run_unix_without_tray_opens_window_and_quits(own_appdata, tmp_path, monkeypatch):
    _fake_linux(monkeypatch, tmp_path / "home")
    monkeypatch.setattr(PS, "tray_possible", lambda plat=None, env=None: False)
    opened = []
    monkeypatch.setattr(PS, "open_url", lambda url: opened.append(url) or True)
    app = T.App(U.DEFAULT_URL, [], 30, only_wow=[str(tmp_path / "none")], lang="en")
    th = threading.Thread(target=app.run_unix, kwargs={"show": False}, daemon=True)
    th.start()
    end = time.monotonic() + 10
    while time.monotonic() < end and not opened:
        time.sleep(0.05)
    try:
        assert opened and "/s/" in opened[0] and "ticket=" in opened[0]     # window in the browser
        assert app.tray_on is False and app.status_data()["tray"] is False
    finally:
        app.quit()
        th.join(10)
        _close(app)
    assert not th.is_alive()


def test_run_unix_falls_back_when_tray_backend_fails(own_appdata, tmp_path, monkeypatch):
    _fake_linux(monkeypatch, tmp_path / "home")
    monkeypatch.setattr(PS, "tray_possible", lambda plat=None, env=None: True)
    opened = []
    monkeypatch.setattr(PS, "open_url", lambda url: opened.append(url) or True)

    class BrokenIcon:
        def run(self, setup=None):
            raise RuntimeError("no tray backend")

        def stop(self):
            pass

    app = T.App(U.DEFAULT_URL, [], 30, only_wow=[str(tmp_path / "none")], lang="en")
    monkeypatch.setattr(app, "_make_icon", lambda text: BrokenIcon())
    th = threading.Thread(target=app.run_unix, daemon=True)
    th.start()
    end = time.monotonic() + 10
    while time.monotonic() < end and not opened:
        time.sleep(0.05)
    try:
        assert opened and app.tray_on is False and app.icon is None
    finally:
        app.quit()
        th.join(10)
        _close(app)
    assert not th.is_alive()


def test_tray_setup_without_tray_area_shows_window(own_appdata, tmp_path, monkeypatch):
    """GNOME has no XEmbed tray: pystray's xorg backend fails in the setup thread."""
    _fake_linux(monkeypatch, tmp_path / "home")
    opened = []
    monkeypatch.setattr(PS, "open_url", lambda url: opened.append(url) or True)

    class Undocked:
        @property
        def visible(self):
            return False

        @visible.setter
        def visible(self, v):
            raise AssertionError("not docked")

    app = T.App(U.DEFAULT_URL, [], 30, lang="en")
    try:
        app.tray_on = True
        app._tray_setup(Undocked())
        assert app.tray_on is False and app.status_data()["tray"] is False and opened
        # the real xorg backend logs a failed docking itself: no error, manager stays None
        monkeypatch.setattr(T.time, "sleep", lambda s: None)
        undocked = type("X", (), {"visible": False, "_systray_manager": None})()
        app.tray_on, opened[:] = True, []
        app._tray_setup(undocked)
        assert undocked.visible is True and app.tray_on is False and opened
        docked = type("X", (), {"visible": False, "_systray_manager": object()})()
        app.tray_on = True
        app._tray_setup(docked)
        assert app.tray_on is True
        ok = type("Ok", (), {"visible": False})()
        app.tray_on = True
        app._tray_setup(ok)
        assert ok.visible is True and app.tray_on is True
    finally:
        if app.ui:
            app.ui.close()
        _close(app)


def test_launch_agent_refused_from_app_translocation(tmp_path):
    argv = ["/private/var/folders/x/AppTranslocation/ABC/d/MidasCompanion.app/Contents/MacOS/MidasCompanion",
            "--autostart"]
    with pytest.raises(OSError):
        PS.set_autostart(True, argv, "darwin", {}, tmp_path)
    assert not PS.autostart_enabled("darwin", {}, tmp_path)


@POSIX_ONLY
def test_second_start_does_not_wait_for_a_headless_window(tmp_path):
    lk = PS.InstanceLock(tmp_path / PS.LOCK_NAME)
    assert lk.acquire("headless")
    assert PS.request_open(tmp_path) is False and not (tmp_path / PS.OPEN_REQUEST).exists()
    lk.release()


def test_dialog_that_cannot_open_a_display_is_no_dialog():
    py = sys.executable
    with pytest.raises(PS.NoDialog):
        PS._run_dialog([py, "-c", "import sys; sys.stderr.write('cannot open display'); sys.exit(1)"])


def test_system_env_for_frozen_builds():
    env = {"LD_LIBRARY_PATH": "/tmp/_MEI123", "LD_LIBRARY_PATH_ORIG": "/opt/lib", "PATH": "/usr/bin"}
    assert PS.system_env("linux", env, frozen=False) is None                # from source: inherit
    assert PS.system_env("win32", env, frozen=True) is None
    e = PS.system_env("linux", env, frozen=True)
    assert e["LD_LIBRARY_PATH"] == "/opt/lib" and "LD_LIBRARY_PATH_ORIG" not in e and e["PATH"] == "/usr/bin"
    e = PS.system_env("linux", {"LD_LIBRARY_PATH": "/tmp/_MEI123"}, frozen=True)
    assert "LD_LIBRARY_PATH" not in e                                       # the user had none
    e = PS.system_env("darwin", {"DYLD_LIBRARY_PATH": "/x", "LD_LIBRARY_PATH": "/y"}, frozen=True)
    assert e == {"DYLD_LIBRARY_PATH": "/x", "LD_LIBRARY_PATH": "/y"}     # macOS bootloader sets none
    e = PS.system_env("darwin", {"DYLD_LIBRARY_PATH": "/b", "DYLD_LIBRARY_PATH_ORIG": "/a"}, frozen=True)
    assert e == {"DYLD_LIBRARY_PATH": "/a"}


def test_system_programs_get_clean_env_but_own_child_does_not(monkeypatch):
    import subprocess
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(PS, "system", lambda plat=None: "linux" if plat is None else
                        ("windows" if plat.startswith("win") else "linux"))
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEIxyz")
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    seen = []

    class R:
        returncode, stdout, stderr = 0, b"/games/wow\n", b""

    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: seen.append((argv, kw.get("env"))))
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: seen.append((argv, kw.get("env"))) or R())
    import webbrowser
    monkeypatch.setattr(webbrowser, "open", lambda url: pytest.fail("xdg-open first"))
    assert PS.open_url("http://127.0.0.1:1/", which=lambda n: "/usr/bin/" + n)
    assert PS.open_path("/home/x/data")
    PS.pick_folder("t", None, "linux", which=lambda n: n == "zenity" and n)
    PS.pick_folder("t", ["/opt/MidasCompanion"], "linux", which=lambda n: None)
    assert [a[0] for a in seen] == [["xdg-open", "http://127.0.0.1:1/"], ["xdg-open", "/home/x/data"],
                                    ["zenity", "--file-selection", "--directory", "--title=t"],
                                    ["/opt/MidasCompanion", "--pick-folder", "t"]]
    for argv, env in seen[:3]:                                             # system programs
        assert env is not None and "LD_LIBRARY_PATH" not in env
    assert seen[3][1] is None                                              # own child: inherited


def test_webbrowser_fallback_with_clean_environ(monkeypatch):
    import webbrowser
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEIxyz")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/local/lib")
    got = []
    monkeypatch.setattr(webbrowser, "open", lambda url: got.append(
        (os.environ.get("LD_LIBRARY_PATH"), os.environ.get("LD_LIBRARY_PATH_ORIG"))) or True)
    assert PS.open_url("http://127.0.0.1:1/", plat="linux", which=lambda n: None)   # no xdg-open
    assert got == [("/usr/local/lib", None)]
    assert os.environ["LD_LIBRARY_PATH"] == "/tmp/_MEIxyz"                   # restored afterwards
    assert os.environ["LD_LIBRARY_PATH_ORIG"] == "/usr/local/lib"


def test_second_start_while_headless_says_so(own_appdata, monkeypatch, capsys):
    monkeypatch.setattr(PS, "system", lambda plat=None: "linux" if plat is None else
                        ("windows" if plat.startswith("win") else "linux"))
    monkeypatch.setattr(PS, "ui_lang", lambda *a, **kw: "de")
    monkeypatch.setattr(T, "single_instance", lambda mode="": False)
    monkeypatch.setattr(PS, "running_mode", lambda folder: "headless")
    monkeypatch.setattr(T, "signal_running_instance", lambda: pytest.fail("no window to open"))
    assert T.main([]) == 0
    assert "Midas Companion läuft bereits (headless)" in capsys.readouterr().err
    lg = T.setup_log()
    for h in lg.handlers:
        h.flush()
    assert "already running (headless)" in T.log_file().read_text(encoding="utf-8")


@POSIX_ONLY
def test_running_mode_from_lock_file(tmp_path):
    assert PS.running_mode(tmp_path) is None
    lk = PS.InstanceLock(tmp_path / PS.LOCK_NAME)
    assert lk.acquire("headless") and PS.running_mode(tmp_path) == "headless"
    lk.release()
    lk = PS.InstanceLock(tmp_path / PS.LOCK_NAME)
    assert lk.acquire() and PS.running_mode(tmp_path) == ""
    lk.release()


def test_windows_build_needs_allow_version_for_beta_version(monkeypatch):
    pytest.importorskip("PIL")
    BE = pytest.importorskip("build_exe")              # not in the build repository

    def no_build(*a, **kw):                            # never start a real build from a test
        raise AssertionError("build started")
    monkeypatch.setattr(BE, "make_icon", no_build)
    monkeypatch.setattr(BE.U, "VERSION", "1.4.0")
    with pytest.raises(SystemExit):
        BE.check_version(False)
    BE.check_version(True)
    with pytest.raises(SystemExit):
        BE.main([])                                    # stops before anything is built
    with pytest.raises(AssertionError):
        BE.main(["--allow-version"])                   # with the switch it would build
    monkeypatch.setattr(BE.U, "VERSION", "1.3.4")
    BE.check_version(False)


def test_tray_menu_label_on_unix(own_appdata, tmp_path, monkeypatch):
    import types

    class Item:                         # stand-in: the real pystray opens a display on import (xorg)
        def __init__(self, text, action, **kw):
            self.text = text

    class Menu:
        SEPARATOR = Item("-", None)

        def __init__(self, *items):
            self.items = items

    fake = types.SimpleNamespace(MenuItem=Item, Menu=Menu, Icon=lambda *a: a)
    monkeypatch.setitem(sys.modules, "pystray", fake)
    app = T.App(U.DEFAULT_URL, [], 30, lang="de")
    try:
        name, _img, title, menu = app._make_icon(app.t["auto_login"])
        texts = [i.text for i in menu.items]
        assert "Beim Anmelden starten" in texts and app.t["auto"] not in texts
        assert name == "MidasUplink" and title == "Midas Companion"
    finally:
        _close(app)


# --------------------------------------------------------------------------- #
# --headless (all systems)
# --------------------------------------------------------------------------- #
def test_headless_uploads_and_logs_to_stdout(own_appdata, tmp_path, server, monkeypatch):
    root = tmp_path / "World of Warcraft"
    write_sv(root, [snap_lua(100, ITEMS_A)])
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    app = T.App(server.url, [], 1, only_wow=[str(root)], lang="en")
    th = threading.Thread(target=app.run_headless, daemon=True)
    th.start()
    end = time.monotonic() + 15
    while time.monotonic() < end and not server.bodies:
        time.sleep(0.05)
    app.quit()
    th.join(10)
    try:
        assert not th.is_alive()
        assert server.bodies and server.bodies[0]["snapshot"]["ts"] == 100
        assert app.ui is None and app.icon is None                         # no window server, no tray
        text = out.getvalue()
        assert "headless mode" in text and "sent full scan" in text
        for h in app.log.handlers:
            h.flush()
        assert "sent full scan" in T.log_file().read_text(encoding="utf-8")
    finally:
        _close(app)


def test_main_headless_takes_no_tray_path(own_appdata, monkeypatch):
    calls = []
    monkeypatch.setattr(T, "single_instance", lambda mode="": True)
    monkeypatch.setattr(T.App, "run_headless", lambda self: calls.append("headless") or 0)
    monkeypatch.setattr(T.App, "run", lambda self, show=False: calls.append("tray"))
    assert T.main(["--headless", "--only-wow", "x"]) == 0
    assert calls == ["headless"]


def test_main_headless_second_instance(own_appdata, monkeypatch, capsys):
    monkeypatch.setattr(T, "single_instance", lambda mode="": False)
    monkeypatch.setattr(T, "signal_running_instance", lambda: pytest.fail("headless must not open a window"))
    assert T.main(["--headless"]) == 0
    assert "already running" in capsys.readouterr().err
