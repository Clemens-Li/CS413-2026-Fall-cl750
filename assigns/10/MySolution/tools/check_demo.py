"""Run both end-to-end checks on an isolated local instance with no existing accounts."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]


def main():
    sys.path.insert(0, str(ROOT))
    from dbservice import create_app

    # Werkzeug chooses an unused loopback port before we configure the exact origin.
    with tempfile.TemporaryDirectory() as folder, make_server("127.0.0.1", 0, None, threaded=True) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        os.environ["LAMBDA_APPLICATION_ORIGIN"] = origin
        os.environ["LAMBDA_SECURE_COOKIES"] = "0"
        os.environ.pop("LAMBDA_SECRET_KEY", None)
        server.app = create_app(database=str(Path(folder) / "demo.sqlite3"))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            subprocess.run([sys.executable, "tools/integration_demo.py", "--database", origin], cwd=ROOT, check=True)
            subprocess.run(["node", "tests/browser_walkthrough.cjs", origin], cwd=ROOT, check=True)
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
