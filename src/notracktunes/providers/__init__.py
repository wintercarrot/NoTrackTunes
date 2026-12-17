"""Download providers (optional subsystem, only loaded when features.downloads is on).

To add a provider: subclass DownloadProvider and add it to ``builtin_providers``.
"""

from .base import DownloadProvider, ProviderError, SearchResult


def builtin_providers(config=None) -> dict[str, DownloadProvider]:
    from .ytdlp import YtDlpProvider

    providers: list[DownloadProvider] = [YtDlpProvider()]
    if config is not None and config.slskd_url and config.slskd_api_key and config.slskd_downloads_dir:
        from .slskd import SlskdProvider
        providers.append(SlskdProvider(config.slskd_url, config.slskd_api_key, config.slskd_downloads_dir))
    return {p.name: p for p in providers}


__all__ = ["DownloadProvider", "ProviderError", "SearchResult", "builtin_providers"]
