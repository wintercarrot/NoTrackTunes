# Entry point for frozen (PyInstaller) builds of the engine.
import sys

from notracktunes.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
