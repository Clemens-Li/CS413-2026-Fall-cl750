import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

from flask import request, send_file
from werkzeug.serving import make_server

from MySolution.app import create_app


class BrowserTest(unittest.TestCase):
    def test_live_studio(self):
        tests = Path(__file__).resolve().parent
        browser = next((path for path in (
            os.environ.get("CHROME_BIN"), shutil.which("google-chrome"), shutil.which("chromium"),
            shutil.which("chromium-browser"), r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        ) if path and Path(path).is_file()), None)
        self.assertIsNotNone(browser, "Install Chrome/Chromium or set CHROME_BIN to its executable.")
        # The child imports Assignment 7 from its own working directory.
        script = ("from MySolution.app import app; from werkzeug.serving import make_server; "
                  "s=make_server('127.0.0.1',0,app); print(s.server_port,flush=True); s.serve_forever()")
        rpc = subprocess.Popen([sys.executable, "-B", "-c", script], cwd=tests.parents[2] / "07",
                               stdout=subprocess.PIPE, text=True)
        self.addCleanup(rpc.stdout.close)
        self.addCleanup(rpc.wait, 10)
        self.addCleanup(rpc.terminate)
        startup = rpc.stdout.readline().strip()
        self.assertTrue(startup.isdecimal(), "Assignment 7 could not start; see its stderr above.")
        port = int(startup)
        app = create_app()
        app.config["LAMBDA_RPC_URL"] = f"http://127.0.0.1:{port}/rpc"
        results = queue.Queue()

        @app.get("/test")
        def harness():
            return send_file(tests / "browser.html")

        @app.post("/test-result")
        def result():
            results.put(request.get_data(as_text=True))
            return "", 204

        @app.post("/test-stop-lambda")
        def stop_lambda():
            rpc.terminate()
            rpc.wait(timeout=10)
            return "", 204

        server = make_server("127.0.0.1", 0, app, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
            chrome = subprocess.Popen([browser, "--headless=new", "--disable-gpu", "--no-first-run",
                                       "--disable-background-timer-throttling", f"--user-data-dir={profile}",
                                       f"http://127.0.0.1:{server.server_port}/test"],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                try:
                    outcome = results.get(timeout=75)
                except queue.Empty:
                    self.fail(f"Studio did not report a result in 75s (browser exit code: {chrome.poll()}).")
                self.assertEqual(outcome, "ok")
            finally:
                chrome.terminate()
                chrome.wait(timeout=10)
