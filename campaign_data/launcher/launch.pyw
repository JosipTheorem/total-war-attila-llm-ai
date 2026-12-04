"""Double-click entry point for Windows Python installations with Tk."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from campaign_data.launcher.app import main


if __name__ == "__main__":
    main()
