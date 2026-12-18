# Entry point for the frozen desktop app (Windows/Linux): opens the window unless a command is given.
import sys

from notracktunes.__main__ import main


def _maybe_run_yt_dlp() -> None:
    """The packaged app has no separate Python; the engine binary doubles as yt-dlp."""
    if len(sys.argv) > 1 and sys.argv[1] == "--run-yt-dlp":
        import yt_dlp
        sys.exit(yt_dlp.main(sys.argv[2:]))

if __name__ == "__main__":
    _maybe_run_yt_dlp()
    sys.exit(main(sys.argv[1:] or ["desktop"]))
