"""Small local launcher. Run 'py -3.12 start.py' in the extracted folder."""
import argparse
import hashlib
import http.client
import os
import re
import socket
import subprocess
import sys
import threading
import time
import venv
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".venv"
PYTHON = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
REQUIREMENTS = ROOT / "requirements.txt"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"


def prepare():
    if not PYTHON.is_file():
        print("[1/2] Creating the project's private Python environment ...", flush=True)
        venv.create(ENV, with_pip=True)
    marker = ENV / ".installed"
    digest = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    if not marker.exists() or marker.read_text(encoding="ascii") != digest:
        print("[2/2] Installing libraries from requirements.txt. This needs internet ...", flush=True)
        subprocess.run([str(PYTHON), "-m", "pip", "install", "--disable-pip-version-check",
                        "--no-input", "-r", str(REQUIREMENTS)], check=True)
        marker.write_text(digest, encoding="ascii")


def ready(port):
    for _ in range(120):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
        try:
            conn.request("GET", "/api/health")
            if conn.getresponse().status == 200:
                webbrowser.open(f"http://127.0.0.1:{port}/")
                return
        except (OSError, http.client.HTTPException):
            pass
        finally:
            conn.close()
        time.sleep(0.25)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description="Run the Twiggy developer build locally")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--test", action="store_true", help="Run tests with a temporary database")
    mode.add_argument("--probe", action="store_true", help="Exercise all MCP tools on local server")
    mode.add_argument("--eval", action="store_true", help="Run official inputs against local server")
    mode.add_argument("--gemini", action="store_true", help="Use a private .env file for model extraction")
    parser.add_argument("--port", default=8000, type=int)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if sys.version_info < (3, 12):
        raise SystemExit("Use Python 3.12. On Windows run: py -3.12 start.py")
    if not 1024 <= args.port <= 65535:
        parser.error("Pick a port between 1024 and 65535.")
    prepare()
    child = os.environ.copy()
    child["PYTHONUTF8"] = "1"
    for key in ("MODEL_URL", "MODEL_KEY", "MODEL_NAME", "GEMINI_API_KEY"):
        child.pop(key, None)
    base = f"http://127.0.0.1:{args.port}"
    if args.test:
        command = ["-m", "unittest", "discover", "-v"]
    elif args.probe:
        command = ["-m", "scripts.probe", base]
    elif args.eval:
        command = ["-m", "scripts.evaluate", "--base", base, "--out", "results/my-run.json"]
    else:
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", args.port))
            except OSError:
                raise SystemExit(f"Port {args.port} unavailable. Stop the old server or use --port 8010.")
        if args.gemini:
            # Use only these two settings. Never read a provider endpoint from the file.
            settings = {}
            if (ROOT/".env").is_file():
                for line in (ROOT/".env").read_text(encoding="utf-8-sig").splitlines():
                    k, sep, v = line.partition("=")
                    if sep and k.strip() in {"MODEL_NAME","MODEL_KEY"}:
                        settings[k.strip()] = v.strip().strip("\"'")
            if not re.fullmatch(r"gemini-[A-Za-z0-9._-]+", settings.get("MODEL_NAME","")) or not settings.get("MODEL_KEY"):
                raise SystemExit("Missing MODEL_NAME or MODEL_KEY. See START-HERE.html for Gemini setup.")
            child.update(settings, MODEL_URL=GEMINI_URL)
            print("Gemini enabled. Food requests may be sent to Google and count toward usage.", flush=True)
        else:
            print("Local planner enabled. No external language model.", flush=True)
        print(f"Open {base}/ once ready. Leave this window open. Press Ctrl+C to stop.", flush=True)
        if not args.no_browser:
            threading.Thread(target=ready, args=(args.port,), daemon=True).start()
        command = ["-m", "uvicorn", "twiggy.main:app", "--host", "127.0.0.1",
                   "--port", str(args.port), "--timeout-graceful-shutdown", "3", "--no-access-log"]
    raise SystemExit(subprocess.call([str(PYTHON), *command], env=child))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Stopped.")
    except subprocess.CalledProcessError:
        raise SystemExit("Setup failed. Check your network and the error above, then rerun start.py.")
