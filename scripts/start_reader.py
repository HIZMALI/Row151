"""Resolve the private input on every service start and pin it for all web reads."""
import os
import sys
from row151.box import CourseReader, Unavailable, discover


def start():
    try:
        selected = CourseReader(discover()).resolve()
    except (Unavailable, ValueError, OSError):
        sys.exit("Cannot resolve the approved course path.")
    os.environ["ROW151_BOX_FILE"] = selected
    os.environ.pop("ROW151_PROOFS_FOLDER", None)
    os.execv(sys.executable, [sys.executable, "-m", "row151"])


if __name__ == "__main__":
    start()
