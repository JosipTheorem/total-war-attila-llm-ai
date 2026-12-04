import argparse
from pathlib import Path
import sys
import time
import uuid

DIR = Path(__file__).resolve().parent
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
REQ.write_text(spec, encoding="utf-8")

markers = (f'"request_id": "{token}"', f'"request_id":"{token}"')
last_sig: tuple[int, int] | None = None
deadline = time.monotonic() + 10.0
while time.monotonic() < deadline:
    if STATE.exists():
        try:
            st = STATE.stat()
            sig = (st.st_mtime_ns, st.st_size)
            if sig != last_sig:
                last_sig = sig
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
        except OSError:
            pass
    time.sleep(0.02)

raise SystemExit("Timed out waiting for game. Make sure Attila is running with a loaded campaign.")
