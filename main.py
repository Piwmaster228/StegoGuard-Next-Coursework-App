"""Launch the Tk desktop application from any working directory."""

from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from stego_guard.application.app import main


if __name__ == "__main__":
    raise SystemExit(main())
