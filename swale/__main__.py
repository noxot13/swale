import os
import sys

if __package__ in (None, ""):  # PyInstaller entry point
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from swale.app import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
