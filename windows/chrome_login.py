"""Interactive desktop Chrome login helper for STATION M — Devis Rapide.

Runs in the user's OWN desktop session (Session 1) so Chrome/Edge opens visibly
on screen even when Station M runs in the background as a Windows Service (Session 0).
Saves captured B2B session cookies directly into data/sessions/<supplier_id>.json
and verifies the live session so the supplier rectangle turns GREEN immediately.
"""

from __future__ import annotations

import os
import sys
import urllib.request
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

# Force interactive desktop mode (never Session 0)
os.environ["STATION_M_SERVICE"] = "0"

from backend import db
from backend.suppliers.auth import _sync_launch_chrome_login


def _notify_running_service(supplier_id: str) -> None:
    port_file = db.DATA_DIR / "runtime_port.txt"
    port = "8765"
    if port_file.exists():
        try:
            port = port_file.read_text(encoding="utf-8").strip() or "8765"
        except Exception:
            pass
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/suppliers/{supplier_id}/check-session",
            method="POST",
            data=b"",
        )
        with urllib.request.urlopen(req, timeout=8.0):
            pass
    except Exception:
        pass


def _connect_one(supplier: dict) -> None:
    print("")
    print(f"--> Ouverture de Chrome pour {supplier['name']} ({supplier.get('login_url') or supplier['base_url']})...")
    print("    1. Connectez-vous normalement (validez le CAPTCHA / 2FA si demande).")
    print("    2. Verifiez que vos prix pro s'affichent.")
    print("    3. Fermez simplement la fenetre Chrome : la session sera enregistree automatiquement.")
    print("")
    try:
        res = _sync_launch_chrome_login(supplier)
    except Exception as exc:
        print(f"[ERREUR] {exc}")
        return

    icon = "[VERT - VERIFIE]" if res.get("ok") else "[ROUGE - NON FONCTIONNEL]"
    print(f"    Resultat : {icon} {res.get('message', '')}")
    if res.get("cookies_saved", 0) > 0:
        _notify_running_service(supplier["id"])


def main() -> None:
    os.chdir(str(APP_DIR))
    db.init_db()

    # Optional direct supplier argument: Connecter-Chrome-B2B.bat deshgsm
    if len(sys.argv) > 1:
        sid = sys.argv[1].strip().lower()
        sup = db.get_supplier(sid)
        if not sup:
            print(f"[ERREUR] Fournisseur inconnu : {sid}")
            sys.exit(1)
        _connect_one(sup)
        return

    while True:
        suppliers = db.list_suppliers()
        print("")
        print("==============================================================")
        print("  STATION M — Connexion Chrome B2B (compatible Service Windows)")
        print("==============================================================")
        for idx, s in enumerate(suppliers, start=1):
            st = s.get("session_state")
            if st == "active":
                tag = "VERT  (Verifiee)    "
            elif st == "unverified":
                tag = "JAUNE (A verifier)  "
            elif st == "expired":
                tag = "ROUGE (Expiree)     "
            else:
                tag = "ROUGE (Non connecte)"
            status_suffix = " [desactive]" if not s.get("enabled") else ""
            print(f"  [{idx:2d}] {s['name']:<18} | {tag}{status_suffix}")
        print("--------------------------------------------------------------")
        print("  Tapez le numero du fournisseur (ex. 1 pour DeshGSM) ou Q pour quitter.")
        print("==============================================================")

        try:
            choice = input("Votre choix : ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            break

        if choice in ("q", "quit", "exit", ""):
            break
        if choice.isdigit():
            i = int(choice)
            if 1 <= i <= len(suppliers):
                _connect_one(suppliers[i - 1])
                continue
        print("Choix invalide, reessayez.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nFermeture propre.")
