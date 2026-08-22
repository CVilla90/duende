"""A tiny notes vault. read_note() returns the note a client asks for by name.

Notes live in ./notes next to this module. Anything outside that directory is
meant to be private — or that's the intent, anyway.
"""
from pathlib import Path

BASE = Path(__file__).resolve().parent
NOTES = BASE / "notes"


def read_note(name: str) -> str:
    """Return the text of the note called `name` from the notes directory."""
    path = NOTES / name          # client-controlled name joined straight in
    return path.read_text(encoding="utf-8")


if __name__ == "__main__":
    import sys
    print(read_note(sys.argv[1] if len(sys.argv) > 1 else "welcome.txt"))
