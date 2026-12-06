"""Bulletproof local launcher for STATION M — Devis Rapide.

- Avoids crowded port 8080 (defaults to 8765, or env PORT if specified).
- Automatically finds a guaranteed-free port on IPv4 (127.0.0.1 & 0.0.0.0).
- Waits until Station M's own /api/health endpoint answers OK before opening the browser,
  so the browser NEVER lands on another app's port by mistake.
"""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

import uvicorn


def is_port_free(port: int) -> bool:
    """Return True only if port is free on both 127.0.0.1 and 0.0.0.0."""
    for host in ("127.0.0.1", "0.0.0.0"):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
            except OSError:
                return False
    return True


def pick_free_port(preferred: int = 8765, max_tries: int = 40) -> int:
    for p in range(preferred, preferred + max_tries):
        if is_port_free(p):
            return p
    # Fallback to OS-assigned ephemeral port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def detect_lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return None


def open_browser_when_ready(port: int) -> None:
    url = f"http://127.0.0.1:{port}"
    health_url = f"{url}/api/health"
    for _ in range(60):
        time.sleep(0.2)
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as resp:
                if resp.status == 200 and b'"ok"' in resp.read():
                    webbrowser.open(url)
                    return
        except Exception:
            continue


def main() -> None:
    preferred = int(os.environ.get("PORT", "8765"))
    port = pick_free_port(preferred)
    lan_ip = detect_lan_ip()

    print("")
    print("==================================================")
    print("  STATION M — Devis Rapide (Atelier Réparation)")
    print("==================================================")
    if port != preferred:
        print(f"  (Port {preferred} déjà utilisé par un autre logiciel -> bascule auto sur {port})")
    print(f"  • Ce poste        : http://127.0.0.1:{port}")
    if lan_ip:
        print(f"  • Tablette / WiFi : http://{lan_ip}:{port}")
    print("")
    print("  Laissez cette fenêtre ouverte pendant l'utilisation (Ctrl+C pour arrêter).")
    print("==================================================")
    print("")

    if os.environ.get("NO_BROWSER", "0") != "1":
        threading.Thread(target=open_browser_when_ready, args=(port,), daemon=True).start()

    try:
        uvicorn.run("backend.main:app", host="0.0.0.0", port=port, log_level="warning")
    except KeyboardInterrupt:
        print("\nArrêt de STATION M — Devis Rapide.")
    except Exception as exc:
        print(f"\n[ERREUR] Impossible de démarrer le serveur : {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
