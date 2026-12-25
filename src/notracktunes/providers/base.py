"""Pluggable download-provider interface.

Rules for implementations (security):
- Never build shell command strings. Spawn subprocesses with an argv list
  (``subprocess.run([...], shell=False)``) and pass user input after ``--``.
- Write only into the staging ``dest_dir`` you're given; the manager validates
  and moves files into the library.
- Treat everything returned by the remote source as untrusted.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from pathlib import Path


class ProviderError(Exception):
    """User-presentable provider failure."""


@dataclass(frozen=True)
class SearchResult:
    provider: str
    ref: str  # provider-specific opaque identifier
    title: str
    artist: str | None = None
    album: str | None = None
    duration: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


class DownloadProvider(ABC):
    name: str
    label: str

    def available(self) -> bool:
        """Whether the provider's backend (binary, service) is usable right now."""
        return True

    @abstractmethod
    def search(self, query: str, limit: int = 20) -> list[SearchResult]: ...

    @abstractmethod
    def download(self, result: SearchResult, dest_dir: Path, fmt: str = "original") -> list[Path]:
        """Download into dest_dir (a staging dir). Return the files written.
        fmt (see convert.FORMATS) is a hint for picking a source; the manager converts whatever comes back."""
