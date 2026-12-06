"""Native Windows Service (SCM) wrapper for STATION M — Devis Rapide.

Service name : StationMDevisRapide
Display name : STATION M — Devis Rapide (Atelier Réparation)

Features:
- Starts automatically at Windows boot (before user login)
- Delegates to `ServiceSupervisor` (auto-restart, HTTP /api/health watchdog, rotating logs)
- Reports SCM status cleanly to prevent Error 1053
- Includes `--setup-dlls` helper to copy pywin32 DLLs into .venv\\Scripts so venv services
  always start reliably under LocalSystem without PATH issues.
"""

from __future__ import annotations

import os
import shutil
import sys
import threading
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))


def copy_pywin32_dlls() -> int:
    """Copy pywintypes*.dll and pythoncom*.dll next to pythonservice.exe inside .venv\\Scripts."""
    copied = 0
    scripts_dir = Path(sys.executable).resolve().parent
    candidates = [
        scripts_dir.parent / "Lib" / "site-packages" / "pywin32_system32",
        Path(sys.prefix) / "Lib" / "site-packages" / "pywin32_system32",
    ]
    for src_dir in candidates:
        if not src_dir.is_dir():
            continue
        for dll in src_dir.glob("*.dll"):
            dst = scripts_dir / dll.name
            if not dst.exists() or dst.stat().st_size != dll.stat().st_size:
                shutil.copy2(dll, dst)
                copied += 1
        # Also copy pythonservice.exe into Scripts if only present in site-packages/win32
        win32_dir = src_dir.parent / "win32"
        py_svc = win32_dir / "pythonservice.exe"
        if py_svc.exists():
            dst_svc = scripts_dir / "pythonservice.exe"
            if not dst_svc.exists():
                shutil.copy2(py_svc, dst_svc)
                copied += 1
        break
    return copied


if "--setup-dlls" in sys.argv:
    n = copy_pywin32_dlls()
    print(f"pywin32 DLL setup OK ({n} fichier(s) copié(s)).")
    sys.exit(0)


import servicemanager  # type: ignore[import-not-found]
import win32event  # type: ignore[import-not-found]
import win32service  # type: ignore[import-not-found]
import win32serviceutil  # type: ignore[import-not-found]

from windows.supervisor import ServiceSupervisor


class StationMWindowsService(win32serviceutil.ServiceFramework):
    _svc_name_ = "StationMDevisRapide"
    _svc_display_name_ = "STATION M - Devis Rapide (Atelier Reparation)"
    _svc_description_ = (
        "Serveur comptoir multi-fournisseurs STATION M. "
        "Demarrage automatique au boot Windows avec redemarrage sur erreur et surveillance sante."
    )

    def __init__(self, args: list[str]) -> None:
        super().__init__(args)
        self._win_stop_event = win32event.CreateEvent(None, 0, 0, None)
        self._stop_event = threading.Event()
        self._supervisor: ServiceSupervisor | None = None

    def SvcStop(self) -> None:  # noqa: N802
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        self._stop_event.set()
        win32event.SetEvent(self._win_stop_event)

    def SvcShutdown(self) -> None:  # noqa: N802
        self.SvcStop()

    def SvcDoRun(self) -> None:  # noqa: N802
        os.chdir(str(APP_DIR))
        os.environ["STATION_M_SERVICE"] = "1"
        servicemanager.LogMsg(
            servicemanager.EVENTLOG_INFORMATION_TYPE,
            servicemanager.PYS_SERVICE_STARTED,
            (self._svc_name_, ""),
        )
        self.ReportServiceStatus(win32service.SERVICE_RUNNING)
        self._supervisor = ServiceSupervisor(stop_event=self._stop_event)
        try:
            self._supervisor.run_forever()
        except Exception as exc:
            servicemanager.LogErrorMsg(f"StationMDevisRapide error: {exc}")
            raise
        finally:
            self.ReportServiceStatus(win32service.SERVICE_STOPPED)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(StationMWindowsService)
        servicemanager.StartServiceCtrlDispatcher()
    else:
        win32serviceutil.HandleCommandLine(StationMWindowsService)
