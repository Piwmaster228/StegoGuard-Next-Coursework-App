"""Launch the Tk desktop application from any working directory."""

from pathlib import Path
import subprocess
import sys


def main():
    script = Path(__file__).resolve()
    project = script.parent
    environment = project / ".venv"
    python = environment / "Scripts" / "python.exe"
    if sys.platform == "win32" and python.is_file() and Path(sys.prefix).resolve() != environment.resolve():
        return subprocess.call([str(python), str(script), *sys.argv[1:]])

    sys.path.insert(0, str(project / "src"))
    from stego_guard.application.app import main as start_app

    return start_app()


if __name__ == "__main__":
    raise SystemExit(main())
