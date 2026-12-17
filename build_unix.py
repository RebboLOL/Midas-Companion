# -*- coding: utf-8 -*-
"""
Builds Midas Companion for macOS and Linux (beta) with PyInstaller.

    pip install -r requirements.txt -r requirements-build.txt
    python build_unix.py            # build + package
    python build_unix.py --smoke    # also start the result once (--headless, own HOME)
    python build_unix.py --tls-check  # also reach midasmarket.app without system certificates

macOS:  MidasCompanion.app (windowed, menu bar only: LSUIElement), icon from
        assets/midas_uplink.ico, ad-hoc signature (codesign -s -, not notarized)
        -> dist/MidasCompanion-<ver>-macos-<arch>.zip (ditto, keeps the signature)
Linux:  one-file binary + midas-companion.desktop + icon + README.txt
        -> dist/MidasCompanion-<ver>-linux-<arch>.tar.gz
Each package gets a .sha256 file next to it. Work files go to build/unix.
Windows builds use build_exe.py / build.py (unchanged).
"""
import argparse
import hashlib
import io
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "MidasCompanion"
TITLE = "Midas Companion"
BUNDLE_ID = "app.midasmarket.companion"
ICO = HERE / "assets" / "midas_uplink.ico"
BUILD = Path(os.environ.get("MIDAS_BUILD_DIR") or HERE / "build" / "unix")
DIST = Path(os.environ.get("MIDAS_DIST_DIR") or HERE / "dist")


def version():
    sys.path.insert(0, str(HERE))
    import uploader
    return uploader.VERSION


def arch():
    m = platform.machine().lower()
    return {"amd64": "x86_64", "x64": "x86_64", "aarch64": "arm64"}.get(m, m)


def icon_png(size=256):
    """Largest image of the ICO as PNG (PyInstaller turns it into .icns on macOS)."""
    from PIL import Image
    BUILD.mkdir(parents=True, exist_ok=True)
    out = BUILD / f"midas-companion-{size}.png"
    with Image.open(ICO) as im:
        sizes = im.info.get("sizes")
        img = (im.ico.getimage(max(sizes)) if sizes and hasattr(im, "ico") else im).convert("RGBA")
    if img.size != (size, size):
        img = img.resize((size, size), Image.LANCZOS)
    img.save(out, format="PNG")
    return out


def ui_data_args():
    out = []
    for f in sorted((HERE / "ui").iterdir()):
        if f.is_file() and f.suffix in (".html", ".css", ".js", ".png") and "_backup_" not in f.name:
            out += ["--add-data", f"{f}{os.pathsep}ui"]
    return out


def pyinstaller(mac, png):
    import PyInstaller.__main__
    args = [
        str(HERE / "tray.py"),
        "--name", NAME,
        "--noconfirm", "--clean",
        "--icon", str(png),
        "--add-data", f"{ICO}{os.pathsep}assets",
        *ui_data_args(),
        "--hidden-import", "ui_server",
        "--hidden-import", "platform_support",
        "--exclude-module", "unittest",
        "--exclude-module", "pydoc",
        "--paths", str(HERE),
        "--distpath", str(BUILD / "dist"),
        "--workpath", str(BUILD / "work"),
        "--specpath", str(BUILD),
    ]
    if mac:
        args += ["--windowed", "--onedir", "--osx-bundle-identifier", BUNDLE_ID,
                 "--hidden-import", "pystray._darwin",
                 "--hidden-import", "PyObjCTools.AppHelper",
                 "--exclude-module", "tkinter"]          # macOS: folder dialog via osascript
    else:
        args += ["--onefile",
                 "--hidden-import", "pystray._xorg",
                 "--collect-submodules", "Xlib"]         # tkinter stays: folder dialog fallback
        for mod in ("pystray._appindicator", "pystray._gtk"):
            try:
                __import__(mod)
                args += ["--hidden-import", mod]
            except Exception:  # noqa: BLE001 -- backend without gi on the build machine
                pass
    PyInstaller.__main__.run(args)


def sha256_file(f):
    h = hashlib.sha256()
    with open(f, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    side = f.with_name(f.name + ".sha256")
    side.write_text(f"{h.hexdigest()}  {f.name}\n", encoding="ascii")
    return h.hexdigest()


def package_mac(ver):
    app = BUILD / "dist" / f"{NAME}.app"
    info = app / "Contents" / "Info.plist"
    with open(info, "rb") as fh:
        pl = plistlib.load(fh)
    pl.update({"CFBundleName": TITLE, "CFBundleDisplayName": TITLE,
               "CFBundleIdentifier": BUNDLE_ID,
               "CFBundleShortVersionString": ver, "CFBundleVersion": ver,
               "NSHumanReadableCopyright": "(c) 2026 Rebo",
               "LSUIElement": True,                      # menu bar app, no Dock icon
               "LSMinimumSystemVersion": pl.get("LSMinimumSystemVersion") or "11.0"})
    with open(info, "wb") as fh:
        plistlib.dump(pl, fh)
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    DIST.mkdir(parents=True, exist_ok=True)
    out = DIST / f"{NAME}-{ver}-macos-{arch()}.zip"
    if out.exists():
        out.unlink()
    subprocess.run(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(app), str(out)], check=True)
    return out, app / "Contents" / "MacOS" / NAME


DESKTOP = """[Desktop Entry]
Type=Application
Name=Midas Companion
Comment=Companion app for the World of Warcraft addon Midas
Exec=MidasCompanion
Icon=midas-companion
Terminal=false
Categories=Game;Utility;
"""

README = """Midas Companion {ver} for Linux (beta)

Install for the current user:

  mkdir -p ~/.local/bin ~/.local/share/applications ~/.local/share/icons/hicolor/256x256/apps
  cp MidasCompanion ~/.local/bin/
  cp midas-companion.desktop ~/.local/share/applications/
  cp midas-companion.png ~/.local/share/icons/hicolor/256x256/apps/

Start: "Midas Companion" in the app menu, or ~/.local/bin/MidasCompanion
(if ~/.local/bin is not in your PATH, put the full path into the Exec= line of the .desktop file)
Without tray icon or window (server, terminal): MidasCompanion --headless

Data: ~/.local/share/MidasUplink (state.json, uploader.log)
Game folders looked at: ~/.wine, ~/Games/battlenet, ~/Games/world-of-warcraft,
Bottles and Steam/Proton prefixes (drive_c/Program Files (x86)/World of Warcraft).
Another folder: choose it in the app window.
"""


def _tar_add(tar, name, data, mode):
    ti = tarfile.TarInfo(name)
    ti.size = len(data)
    ti.mode = mode
    ti.mtime = int(time.time())
    ti.uid = ti.gid = 0
    ti.uname = ti.gname = ""
    tar.addfile(ti, io.BytesIO(data))


def package_linux(ver, png):
    binary = BUILD / "dist" / NAME
    DIST.mkdir(parents=True, exist_ok=True)
    out = DIST / f"{NAME}-{ver}-linux-{arch()}.tar.gz"
    top = f"{NAME}-{ver}"
    with tarfile.open(out, "w:gz") as tar:
        _tar_add(tar, f"{top}/{NAME}", binary.read_bytes(), 0o755)
        _tar_add(tar, f"{top}/midas-companion.desktop", DESKTOP.encode("utf-8"), 0o644)
        _tar_add(tar, f"{top}/midas-companion.png", png.read_bytes(), 0o644)
        _tar_add(tar, f"{top}/README.txt", README.format(ver=ver).encode("utf-8"), 0o644)
        lic = HERE / "LICENSE"
        if lic.is_file():
            _tar_add(tar, f"{top}/LICENSE", lic.read_bytes(), 0o644)
    return out, binary


def smoke(exe):
    """Start the built app once with --headless in an own HOME (no real state,
    no real server: the URL points to the discard port) and wait for its log."""
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        wow = t / "World of Warcraft" / "_classic_era_" / "WTF" / "Account"
        wow.mkdir(parents=True)
        env = dict(os.environ, HOME=str(t / "home"), XDG_DATA_HOME=str(t / "home" / "data"),
                   XDG_CONFIG_HOME=str(t / "home" / "config"))
        env.pop("MIDAS_UPLINK_HOME", None)
        p = subprocess.Popen([str(exe), "--headless", "--only-wow", str(t / "World of Warcraft"),
                              "--url", "http://127.0.0.1:9/api/v1/snapshots"],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        out = b""
        try:
            end = time.monotonic() + 60
            while time.monotonic() < end and b"watching:" not in out:
                time.sleep(1)
                log = t / "home" / ("Library/Application Support" if sys.platform == "darwin" else "data")
                f = log / "MidasUplink" / "uploader.log"
                out = f.read_bytes() if f.is_file() else b""
        finally:
            p.terminate()
            try:
                p.wait(15)
            except subprocess.TimeoutExpired:
                p.kill()
        text = out.decode("utf-8", "replace")
        print(text)
        if "headless mode" not in text or "watching:" not in text:
            raise SystemExit("smoke test failed: no headless start in the log")
        print("smoke test ok")


TLS_CONTROL = ("import urllib.request as r\n"
               "r.urlopen('https://midasmarket.app/api/v1/health', timeout=30).read()\n")
TLS_REALM = "Smoke Test Realm"
TLS_SUMMARY = re.compile(r"server prices: \d+ written, \d+ unchanged")
TLS_WROTE = re.compile(r"server prices: wrote .* \((\d+) markets, (\d+) items\)")


def tls_check(exe):
    """Start the built app once against the real server, READ ONLY (sharing off, no
    snapshots, one seen market: the app only GETs /api/v1/export), with the system
    certificates hidden (SSL_CERT_FILE/SSL_CERT_DIR point to an empty folder), like on a
    PC where the bundled OpenSSL finds no trust anchors. Passes only if the embedded ISRG
    roots carry the handshake. A control run of this Python first shows that the
    certificates are really hidden."""
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        empty = t / "no-certs"
        empty.mkdir()
        hidden = dict(os.environ, SSL_CERT_FILE=str(empty / "none.pem"), SSL_CERT_DIR=str(empty))
        for k in ("MIDAS_UPLINK_HOME", "MIDAS_UPLINK_URL", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
            hidden.pop(k, None)
        ctl = subprocess.run([sys.executable, "-c", TLS_CONTROL], env=hidden,
                             capture_output=True, text=True, timeout=90)
        if ctl.returncode == 0 or "CERTIFICATE_VERIFY_FAILED" not in ctl.stderr:
            raise SystemExit("tls check failed: the control run did not fail without system "
                             "certificates, the check would prove nothing\n" + ctl.stderr[-1500:])
        print("tls check: control run without system certificates fails as expected")
        base = t / "World of Warcraft" / "_forever_"
        sv = base / "WTF" / "Account" / "ACC1" / "SavedVariables"
        sv.mkdir(parents=True)
        key = f"forever|EU|{TLS_REALM}|Alliance"
        (sv / "Midas.lua").write_bytes((
            'MidasUplinkDB = {\n["enabled"] = false,\n["format"] = 1,\n["addon"] = "1.3.11",\n'
            '["queue"] = {\n},\n["seen"] = {\n'
            f'["{key}"] = {{ ["client"] = "forever", ["region"] = "EU", ["realm"] = "{TLS_REALM}", '
            f'["faction"] = "Alliance", ["ruleset"] = "PvE", ["last"] = {int(time.time()) - 3600}, }},\n'
            '},\n}\n').encode("utf-8"))
        midas = base / "Interface" / "AddOns" / "Midas"
        midas.mkdir(parents=True)
        (midas / "Midas.toc").write_bytes(b"## Interface: 11509\n## Title: Midas\n## Version: 1.3.11\n"
                                          b"## SavedVariables: MidasDB, MidasUplinkDB\n\n"
                                          b"Prices.lua\nMidas.lua\n")
        (midas / "Prices.lua").write_bytes(b"MidasUplinkPrices = nil\n")
        env = dict(hidden, HOME=str(t / "home"), XDG_DATA_HOME=str(t / "home" / "data"),
                   XDG_CONFIG_HOME=str(t / "home" / "config"))
        p = subprocess.Popen([str(exe), "--headless", "--only-wow", str(t / "World of Warcraft")],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
        log = t / "home" / ("Library/Application Support" if sys.platform == "darwin" else "data")
        f = log / "MidasUplink" / "uploader.log"
        text = ""
        try:
            end = time.monotonic() + 120
            while time.monotonic() < end:
                time.sleep(1)
                text = f.read_bytes().decode("utf-8", "replace") if f.is_file() else ""
                if TLS_SUMMARY.search(text):
                    break
        finally:
            p.terminate()
            try:
                p.wait(15)
            except subprocess.TimeoutExpired:
                p.kill()
        text = f.read_bytes().decode("utf-8", "replace") if f.is_file() else text
        lines = text.splitlines()
        print("\n".join(ln for ln in lines if "server prices" in ln or "SSL" in ln
                        or "certificate" in ln.lower() or "start" in ln))
        summary = [ln for ln in lines if TLS_SUMMARY.search(ln)]
        bad = [ln for ln in lines if "SSL" in ln or "CERTIFICATE" in ln or "certificate verify" in ln
               or "Traceback" in ln or "pass failed" in ln]
        uploads = [ln for ln in lines if "sent full scan" in ln or "sent price scan" in ln]
        # real download: an empty Prices.lua is also "1 written" (e.g. market not recognized)
        got = [m for m in map(TLS_WROTE.search, lines) if m and int(m[1]) > 0 and int(m[2]) > 0]
        if not summary or "retry later" in summary[0] or bad or uploads or not got:
            raise SystemExit(f"tls check failed: summary {summary[:1]}, errors {bad[:3]}, "
                             f"uploads {uploads[:1]}, prices downloaded {bool(got)}")
        print("tls check ok: " + summary[0])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Midas Companion build for macOS and Linux")
    ap.add_argument("--smoke", action="store_true", help="start the result once (--headless)")
    ap.add_argument("--tls-check", action="store_true",
                    help="start the result once against midasmarket.app (read only) without "
                         "system certificates")
    a = ap.parse_args(argv)
    if sys.platform == "win32":
        raise SystemExit("build_unix.py runs on macOS or Linux; Windows: build_exe.py")
    mac = sys.platform == "darwin"
    ver = version()
    if BUILD.exists():
        shutil.rmtree(BUILD)
    png = icon_png()
    pyinstaller(mac, png)
    out, exe = package_mac(ver) if mac else package_linux(ver, png)
    print(f"{out}  {out.stat().st_size / 1024 / 1024:.1f} MB  sha256 {sha256_file(out)}")
    if a.smoke:
        smoke(exe)
    if a.tls_check:
        tls_check(exe)
    pyc = HERE / "__pycache__"
    if pyc.is_dir():
        shutil.rmtree(pyc, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
