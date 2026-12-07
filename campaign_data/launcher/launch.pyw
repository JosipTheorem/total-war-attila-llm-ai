"""Double-click entry point for Windows Python installations with Tk."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import app_paths

app_paths.ensure_runtime_sys_paths()

from campaign_data.launcher.web_app import main


if __name__ == "__main__":
    main()
