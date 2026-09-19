"""PyInstaller entry point.

cli.py uses relative imports (`from . import ...`), so PyInstaller can't
target that file directly as a script — it must import the installed
package and call its main(). This tiny launcher does exactly that.
"""
from __future__ import annotations

from acapilot.cli import main

if __name__ == "__main__":
    main()
