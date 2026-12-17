"""Download providers (optional subsystem, only loaded when features.downloads is on).

To add a provider: subclass DownloadProvider and add it to ``builtin_providers``.
"""

from .base import DownloadProvider, ProviderError, SearchResult


def builtin_providers() -> dict[str, DownloadProvider]:
    from .ytdlp import YtDlpProvider

    providers = [YtDlpProvider()]
    return {p.name: p for p in providers}


__all__ = ["DownloadProvider", "ProviderError", "SearchResult", "builtin_providers"]
