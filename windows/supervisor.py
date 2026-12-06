"""Self-healing process supervisor for STATION M — Devis Rapide.

Used both inside the native Windows Service (`windows/service.py`) and as a
standalone background runner (`pythonw.exe windows/supervisor.py`).

Resilience features:
- Automatic free-port selection (default 8765, configurable via data/service_config.json)
- Writes active port to data/runtime_port.txt for desktop shortcuts & status scripts
- Automatic crash recovery with exponential backoff (2s -> 4s -> 8s -> 15s -> 30s)
- Active HTTP /api/health watchdog (restarts server if 3 consecutive probes fail)
- Rotating UTF-8 logs in data/logs/station-m-service.log (5 MB x 5 files max)
- Clean graceful shutdown preserving SQLite integrity
"""

from __future__ import annotations

import json
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable

APP_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("REPAIR_PRICE_DATA_DIR", str(APP_DIR / "data")))
LOG_DIR = DATA_DIR / "logs"
LOG_FILE = LOG_DIR / "station-m-service.log"
RUNTIME_PORT_FILE = DATA_DIR / "runtime_port.txt"
SERVICE_CONFIG_FILE = DATA_DIR / "service_config.json"


def setup_logger(log_file: Path | None = None) -> logging.Logger:
    target = log_file or LOG_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("station_m.service")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = RotatingFileHandler(
            str(target),
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
        handler.setFormatter(fmt)
        logger.addHandler(handler)
    return logger


def is_port_free(port: int) -> bool:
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
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def load_preferred_port(config_file: Path | None = None) -> int:
    env_port = os.environ.get("PORT")
    if env_port and env_port.isdigit():
        return int(env_port)
    cfg = config_file or SERVICE_CONFIG_FILE
    if cfg.exists():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
            p = int(data.get("port", 8765))
            if 1024 <= p <= 65535:
                return p
        except Exception:
            pass
    return 8765


def check_health(port: int, timeout: float = 4.0) -> bool:
    url = f"http://127.0.0.1:{port}/api/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status == 200 and b'"ok"' in resp.read()
    except Exception:
        return False


class ServiceSupervisor:
    """Supervises the Station M uvicorn server with auto-restart and health watchdog."""

    def __init__(
        self,
        stop_event: threading.Event | None = None,
        app_dir: Path | None = None,
        data_dir: Path | None = None,
        preferred_port: int | None = None,
        health_interval_sec: float = 30.0,
        startup_grace_sec: float = 15.0,
        max_health_failures: int = 3,
        child_cmd_builder: Callable[[int], list[str]] | None = None,
    ) -> None:
        self.stop_event = stop_event or threading.Event()
        self.app_dir = app_dir or APP_DIR
        self.data_dir = data_dir or DATA_DIR
        self.log_file = self.data_dir / "logs" / "station-m-service.log"
        self.runtime_port_file = self.data_dir / "runtime_port.txt"
        self.config_file = self.data_dir / "service_config.json"
        self.preferred_port = preferred_port
        self.health_interval_sec = health_interval_sec
        self.startup_grace_sec = startup_grace_sec
        self.max_health_failures = max_health_failures
        self.child_cmd_builder = child_cmd_builder
        self.logger = setup_logger(self.log_file)
        self.active_port: int | None = None
        self.restart_count: int = 0
        self._proc: subprocess.Popen[bytes] | None = None

    def _build_child_cmd(self, port: int) -> list[str]:
        if self.child_cmd_builder is not None:
            return self.child_cmd_builder(port)
        # Prefer python.exe over pythonservice.exe / pythonw.exe for clean child execution
        py_exe = Path(sys.executable)
        if py_exe.name.lower() in ("pythonservice.exe", "pythonw.exe"):
            candidate = py_exe.with_name("python.exe")
            if candidate.exists():
                py_exe = candidate
        return [
            str(py_exe),
            "-m",
            "uvicorn",
            "backend.main:app",
            "--host",
            "0.0.0.0",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ]

    def _terminate_child(self) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            self._proc = None
            return
        self.logger.info("Arrêt propre du processus serveur (PID %s)...", proc.pid)
        try:
            proc.terminate()
            proc.wait(timeout=8.0)
        except subprocess.TimeoutExpired:
            self.logger.warning("Le serveur n'a pas répondu à terminate(), arrêt forcé (PID %s).", proc.pid)
            try:
                proc.kill()
                proc.wait(timeout=4.0)
            except Exception:
                pass
        except Exception as exc:
            self.logger.warning("Erreur lors de l'arrêt du processus enfant : %s", exc)
        finally:
            self._proc = None

    def _write_runtime_port(self, port: int) -> None:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            self.runtime_port_file.write_text(str(port), encoding="utf-8")
        except Exception as exc:
            self.logger.warning("Impossible d'écrire runtime_port.txt : %s", exc)

    def run_forever(self) -> None:
        backoff_steps = [2.0, 4.0, 8.0, 15.0, 30.0]
        backoff_idx = 0
        self.logger.info("=== Démarrage du superviseur STATION M — Devis Rapide ===")

        while not self.stop_event.is_set():
            pref = self.preferred_port or load_preferred_port(self.config_file)
            port = pick_free_port(pref)
            self.active_port = port
            self._write_runtime_port(port)

            cmd = self._build_child_cmd(port)
            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"
            env["STATION_M_SERVICE"] = env.get("STATION_M_SERVICE", "1")
            env["REPAIR_PRICE_DATA_DIR"] = str(self.data_dir)
            env["PORT"] = str(port)

            popen_kwargs: dict[str, object] = {
                "cwd": str(self.app_dir),
                "env": env,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT,
            }
            if os.name == "nt":
                popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

            started_at = time.monotonic()
            self.logger.info("Lancement serveur sur http://127.0.0.1:%d (tentative #%d)", port, self.restart_count + 1)

            try:
                self._proc = subprocess.Popen(cmd, **popen_kwargs)  # type: ignore[arg-type]
            except Exception as exc:
                self.logger.error("Échec lancement processus serveur : %s", exc)
                self._proc = None
                wait_sec = backoff_steps[min(backoff_idx, len(backoff_steps) - 1)]
                backoff_idx += 1
                self.stop_event.wait(wait_sec)
                continue

            # Stream child output into rotating log in a daemon thread
            def _pipe_logs(p: subprocess.Popen[bytes]) -> None:
                if not p.stdout:
                    return
                try:
                    for raw in iter(p.stdout.readline, b""):
                        line = raw.decode("utf-8", errors="replace").rstrip()
                        if line:
                            self.logger.info("[server] %s", line)
                except Exception:
                    pass

            threading.Thread(target=_pipe_logs, args=(self._proc,), daemon=True).start()

            next_health_at = started_at + self.startup_grace_sec
            consecutive_failures = 0

            while not self.stop_event.is_set():
                code = self._proc.poll()
                if code is not None:
                    uptime = time.monotonic() - started_at
                    self.logger.warning(
                        "Processus serveur arrêté (code=%s, uptime=%.1fs).",
                        code,
                        uptime,
                    )
                    if uptime >= 60.0:
                        backoff_idx = 0
                    break

                now = time.monotonic()
                if now >= next_health_at:
                    if check_health(port):
                        consecutive_failures = 0
                        if now - started_at >= 60.0:
                            backoff_idx = 0
                    else:
                        consecutive_failures += 1
                        self.logger.warning(
                            "Watchdog santé KO sur port %d (%d/%d).",
                            port,
                            consecutive_failures,
                            self.max_health_failures,
                        )
                        if consecutive_failures >= self.max_health_failures:
                            self.logger.error(
                                "Serveur figé détecté (%d échecs /api/health) -> redémarrage automatique.",
                                consecutive_failures,
                            )
                            self._terminate_child()
                            break
                    next_health_at = now + self.health_interval_sec

                self.stop_event.wait(0.5)

            if self.stop_event.is_set():
                self._terminate_child()
                break

            self.restart_count += 1
            wait_sec = backoff_steps[min(backoff_idx, len(backoff_steps) - 1)]
            backoff_idx = min(backoff_idx + 1, len(backoff_steps) - 1)
            self.logger.info("Redémarrage automatique dans %.0f s...", wait_sec)
            self.stop_event.wait(wait_sec)

        self.logger.info("=== Arrêt propre du superviseur STATION M ===")


def main() -> None:
    stop_event = threading.Event()

    def _handle_sig(_signum: int, _frame: object) -> None:
        stop_event.set()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle_sig)
            except Exception:
                pass

    os.chdir(str(APP_DIR))
    sup = ServiceSupervisor(stop_event=stop_event)
    sup.run_forever()


if __name__ == "__main__":
    main()
