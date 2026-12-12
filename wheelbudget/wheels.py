"""Read ZIP directories locally or over confirmed HTTP byte ranges."""

from __future__ import annotations

import io
import re
import time
import zipfile
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

MAX_METADATA = 12 * 1024 * 1024
TIMEOUT = 15


@dataclass(frozen=True)
class Source:
    name: str
    location: str | Path
    size: int | None = None
    public_registry: bool = False


@dataclass(frozen=True)
class Measurement:
    name: str
    download: int
    expanded: int
    metadata_read: int
    members: int


REGISTRY_HOSTS = frozenset(
    {
        "files.pythonhosted.org",
        "pypi.org",
        "download.pytorch.org",
        "download-r2.pytorch.org",
    }
)


def public_url(url: str, registry_only: bool = False) -> str:
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.password
    ):
        raise ValueError("an HTTPS URL without embedded credentials is required")
    if registry_only and (
        parts.hostname.lower() not in REGISTRY_HOSTS or parts.port not in (443, None)
    ):
        raise ValueError(
            "this host is outside the public PyPI/PyTorch registry list for GitHub scans"
        )
    return url


class HTTPSRedirects(HTTPRedirectHandler):
    def __init__(self, registry_only=False):
        super().__init__()
        self.registry_only = registry_only

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(
            req, fp, code, msg, headers, public_url(newurl, self.registry_only)
        )


def open_url(
    url: str, headers: dict[str, str] | None = None, *, registry_only: bool = False
):
    request = Request(
        public_url(url, registry_only),
        headers={
            "User-Agent": "WheelBudget/0.1",
            "Accept-Encoding": "identity",
            **(headers or {}),
        },
    )
    return build_opener(HTTPSRedirects(registry_only)).open(request, timeout=TIMEOUT)


def wheel_name(url: str) -> str:
    return Path(unquote(urlsplit(url).path)).name


def retry_network(operation, interrupted_message):
    for attempt in range(3):
        wait = 0.25 * 2**attempt
        try:
            return operation()
        except HTTPError as error:
            if attempt == 2 or error.code not in (408, 429, 500, 502, 503, 504):
                raise
            delay = error.headers.get("Retry-After", "")
            if delay and (not delay.isdigit() or int(delay) > 3):
                raise
            wait = max(wait, int(delay or 0))
        except (OSError, HTTPException) as error:
            if attempt == 2:
                raise ValueError(interrupted_message) from error
        time.sleep(wait)


def read_metadata(url, limit, headers=None):
    def read_once():
        with open_url(url, headers) as response:
            data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError("remote metadata exceeds its size limit")
        return data

    return retry_network(read_once, "metadata request failed; check network access and proxy settings")


class RangeFile(io.RawIOBase):
    """The seekable interface needed by zipfile, with a hard transfer budget."""

    def __init__(self, url: str, size: int | None, registry_only: bool = False):
        self.registry_only = registry_only
        self.url = public_url(url, registry_only)
        self.size = size
        self.position = 0
        self.transferred = 0
        self.requests = 0
        self.validator: str | None = None
        if size is None:
            self._range(0, 1)
        if self.size is None or self.size < 22:
            raise ValueError("wheel is too short for a ZIP directory")

    def _range(self, start: int, count: int) -> bytes:
        if self.transferred + count > MAX_METADATA or self.requests >= 12:
            raise ValueError("wheel metadata exceeds the probe budget")
        end = start + count - 1
        headers = {"Range": f"bytes={start}-{end}"}
        if self.validator:
            headers["If-Range"] = self.validator
        try:
            return retry_network(lambda: self._read_range(start, end, count, headers),
                                 "network interrupted while reading wheel metadata")
        except HTTPError as error:
            # zipfile rewrites OSError as "not a ZIP"; keep the actual network cause.
            raise ValueError(problem(error)) from error

    def _read_range(self, start, end, count, headers):
        with open_url(self.url, headers, registry_only=self.registry_only) as response:
            found = re.fullmatch(
                r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", "")
            )
            if response.status != 206 or not found:
                raise ValueError("server did not honor byte ranges")
            first, last, total = map(int, found.groups())
            if (
                (first, last) != (start, end)
                or last >= total
                or self.size not in (None, total)
            ):
                raise ValueError("range or archive size changed during inspection")
            if (
                response.headers.get("Content-Encoding", "identity").lower()
                != "identity"
            ):
                raise ValueError("server encoded a requested byte range")
            etag = response.headers.get("ETag", "")
            validator = (
                etag
                if etag and not etag.startswith("W/")
                else response.headers.get("Last-Modified")
            )
            if self.validator and validator and validator != self.validator:
                raise ValueError("wheel changed during inspection")
            self.validator = validator or self.validator
            data = response.read(count + 1)
            if len(data) != count:
                raise ValueError("incomplete or oversized range response")
        self.size = total
        self.transferred += len(data)
        self.requests += 1
        return data

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=io.SEEK_SET):
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self.position, io.SEEK_END: self.size}[
            whence
        ]
        position = base + offset
        if position < 0:
            raise OSError("negative seek")
        self.position = position
        return position

    def read(self, size=-1):
        remaining = self.size - self.position
        count = remaining if size < 0 else min(remaining, size)
        if count <= 0:
            return b""
        data = self._range(self.position, count)
        self.position += len(data)
        return data


def summarize(stream, name: str, size: int) -> Measurement:
    with zipfile.ZipFile(stream) as archive:
        members = [member for member in archive.infolist() if not member.is_dir()]
        if not any(member.filename.endswith(".dist-info/WHEEL") for member in members):
            raise ValueError("archive has no wheel metadata entry")
        return Measurement(
            name,
            size,
            sum(m.file_size for m in members),
            getattr(stream, "transferred", 0),
            len(members),
        )


def measure(source: Source) -> Measurement:
    if isinstance(source.location, Path):
        size = source.location.stat().st_size
        if source.size is not None and source.size != size:
            raise ValueError("local wheel size differs from lock")
        with source.location.open("rb") as stream:
            return summarize(stream, source.name, size)
    with RangeFile(source.location, source.size, source.public_registry) as stream:
        return summarize(stream, source.name, stream.size)


def problem(error: Exception) -> str:
    # Signed URLs and proxy credentials should never appear in a shareable report.
    if isinstance(error, HTTPError):
        return f"HTTP {error.code}"
    if isinstance(error, URLError):
        return "network request failed; check network access and proxy settings"
    if isinstance(error, OSError):
        return error.strerror or "I/O failed"
    return str(error)
