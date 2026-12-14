"""Start the Windows workshop server on demand and open it in Chrome."""

import argparse
import ctypes
import json
import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import winreg

import supervisor

DEFAULT_PORT = 8767


def running_url():
    try:
        recorded = int(supervisor.RUNTIME_PORT_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        recorded = DEFAULT_PORT
    for port in dict.fromkeys((recorded, DEFAULT_PORT, 8765, 8766)):
        if not 1 <= port <= 65535:
            continue
        url = f"http://127.0.0.1:{port}"
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=0.4) as response:
                status = json.load(response)
            if status.get("ok") is True and "shop" in status:
                return url
        except (OSError, ValueError, AttributeError):
            continue
    return None


def serve():
    supervisor.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with (supervisor.DATA_DIR / "devis.lock").open("a+b") as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return  # The shortcut or startup has already started a supervisor.
        if not running_url():
            os.environ["PORT"] = str(DEFAULT_PORT)
            supervisor.main()


def ensure_running():
    url = running_url()
    if url:
        return url
    subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--serve"],
                     cwd=supervisor.APP_DIR, creationflags=subprocess.CREATE_NO_WINDOW,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        url = running_url()
        if url:
            return url
        time.sleep(0.35)
    raise RuntimeError("STATION M ne répond pas. Consultez data\\logs\\station-m-service.log.")


def chrome_path():
    key = r"Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, key) as entry:
                path = Path(winreg.QueryValue(entry, None))
            if path.is_file():
                return path
        except OSError:
            pass
    for folder in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        root = os.environ.get(folder)
        if root:
            path = Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe"
            if path.is_file():
                return path
    raise RuntimeError("Google Chrome est introuvable sur ce poste.")


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--startup", action="store_true")
    mode.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    try:
        if args.serve:
            serve()
        else:
            url = ensure_running()
            if not args.startup:
                subprocess.Popen([str(chrome_path()), url], cwd=supervisor.APP_DIR)
    except Exception as exc:
        supervisor.setup_logger().exception("Le lanceur Devis a échoué")
        if not (args.startup or args.serve):
            ctypes.windll.user32.MessageBoxW(None, str(exc), "Devis — STATION M", 0x10)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
