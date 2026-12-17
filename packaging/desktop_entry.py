# Entry point for the frozen desktop app (Windows/Linux): opens the window unless a command is given.
import sys

from notracktunes.__main__ import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["desktop"]))
