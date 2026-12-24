import argparse
import os
from pathlib import Path
import sys
import time
import uuid

_HERE_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_HERE_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_HERE_REPO_ROOT))
import app_paths  # noqa: E402

DIR = app_paths.state_reader_dir()
REQ = DIR / "request.txt"
STATE = DIR / "state.json"

parser = argparse.ArgumentParser(description="Request and print a campaign state snapshot from Attila.")
parser.add_argument("--full", action="store_true", help="Include full engine/UI introspection tables.")
parser.add_argument("--focus", default="", help="Comma-separated focus faction keys.")
args = parser.parse_args()

token = uuid.uuid4().hex
spec = token
if args.focus.strip():
    spec += f"|focus={args.focus.strip()}"
if args.full:
    spec += "|full=1"
DIR.mkdir(parents=True, exist_ok=True)
tmp_req = DIR / f"request.{os.getpid()}.tmp"
tmp_req.write_text(spec, encoding="utf-8")
for attempt in range(5):
    try:
        os.replace(tmp_req, REQ)
        break
    except PermissionError:
        if attempt == 4:
            try:
                tmp_req.unlink(missing_ok=True)
            except OSError:
                pass
            REQ.write_text(spec, encoding="utf-8")
        else:
            time.sleep(0.015 * (attempt + 1))

markers = (f'"request_id": "{token}"', f'"request_id":"{token}"')
last_sig: tuple[int, int] | None = None
deadline = time.monotonic() + 10.0
while time.monotonic() < deadline:
    if STATE.exists():
        try:
            st = STATE.stat()
            sig = (st.st_mtime_ns, st.st_size)
            if sig != last_sig:
                with STATE.open("rb") as fh:
                    head = fh.read(512).decode("utf-8", errors="ignore")
                matched = any(m in head for m in markers)
                text: str | None = None
                if not matched and "request_id" not in head:
                    text = STATE.read_text(encoding="utf-8")
                    matched = any(m in text for m in markers)
                if matched:
                    if text is None:
                        text = STATE.read_text(encoding="utf-8")
                    sys.stdout.reconfigure(encoding="utf-8")
                    print(text)
                    raise SystemExit(0)
                last_sig = sig  # only after a successful read: Windows can lock the file for a moment
        except OSError:
            pass
    time.sleep(0.02)

raise SystemExit("Timed out waiting for game. Make sure Attila is running with a loaded campaign.")
