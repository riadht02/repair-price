import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from backend import db
from backend.suppliers import auth, credentials, recovery


class AutoReconnectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name)
        paths = patch.multiple(db, DATA_DIR=data, SESSIONS_DIR=data / "sessions", DB_PATH=data / "test.db")
        paths.start()
        self.addCleanup(paths.stop)
        db.init_db()

    def test_workbook_matches_accounts_and_ignores_ambiguous_names(self):
        rows = [("MDP", "Fournisseur", "Login"), (" with spaces ", "jensmobile", "one"),
                ("two", "utopia", "two"), ("one", "LCD Phone", "a"), ("two", "LCD-Phone", "b")]
        xml = "".join("<row>" + "".join(
            f'<c r="{col}{i}" t="inlineStr"><is><t>{v}</t></is></c>' for col, v in zip("ABC", values)
        ) + "</row>" for i, values in enumerate(rows, 1))
        path = credentials.workbook_path()
        with ZipFile(path, "w") as book:
            book.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="{credentials._NS[1:-1]}"><sheetData>{xml}</sheetData></worksheet>')
        self.assertEqual(credentials.read_accounts(path), {"jensmobiles": ("one", " with spaces "), "utopya": ("two", "two")})

    def test_background_worker_uses_the_matching_account_and_honors_manual_disconnect(self):
        credentials.workbook_path().touch()
        db.disconnect_session("mobilax")
        attempts = []
        stop = asyncio.Event()

        def sign_in(shop, account):
            attempts.append((shop["id"], account))
            return {"active": True}

        async def run():
            with patch.object(credentials, "read_accounts", return_value={"utopya": ("u", "p"), "mobilax": ("m", "q")}), \
                    patch.object(auth, "_sync_launch_chrome_login", side_effect=sign_in):
                task = asyncio.create_task(recovery.maintain_sessions(stop))
                try:
                    for _ in range(400):
                        if attempts:
                            break
                        await asyncio.sleep(.01)
                finally:
                    stop.set()
                    await task

        asyncio.run(run())
        self.assertEqual(attempts, [("utopya", ("u", "p"))])

    def test_timeout_checks_existing_session_before_submitting_password(self):
        db.save_session_cookies("utopya", cookie_header="sid=old")
        shop = db.get_supplier("utopya")
        with patch.object(auth, "_sync_http_get", side_effect=TimeoutError), patch.object(auth, "_sync_launch_chrome_login") as login:
            self.assertGreater(asyncio.run(recovery._recover(shop, ("u", "p"))), 0)
            login.assert_not_called()
        self.assertEqual(db.get_session_cookie_header("utopya"), "sid=old")
        with patch.object(auth, "_sync_http_get", return_value=(401, "text/html", "")), \
                patch.object(auth, "_sync_launch_chrome_login", side_effect=auth.ManualLoginRequired):
            self.assertEqual(asyncio.run(recovery._recover(shop, ("u", "p"))), float("inf"))
        self.assertEqual(db.get_session_cookie_header("utopya"), "sid=old")

    def test_automatic_login_refuses_edited_destinations_and_unverified_session(self):
        shop = db.get_supplier("utopya")
        with self.assertRaises(auth.ManualLoginRequired):
            auth._sync_launch_chrome_login({**shop, "login_url": "https://other.invalid"}, ("u", "p"))
        with patch.object(auth, "_sync_http_get", side_effect=TimeoutError):
            result = auth.onboard_session(shop, cookie_header="sid=candidate", verified_only=True)
        self.assertFalse(result["saved"])
        self.assertFalse(db.has_saved_session("utopya"))
