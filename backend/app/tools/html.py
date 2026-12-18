"""HTML file or web page to PDF with WeasyPrint.

Rendering runs in a child process (`python -m app.tools.html`) so a page that
takes too long or eats memory can be stopped without taking the server down.
"""

import io
import ipaddress
import json
import socket
import sys
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import HTTPException

from .common import run

EXTENSIONS = {".html", ".htm", ".xhtml"}
PAGE_SIZES = {"a4": "A4", "letter": "letter", "a3": "A3", "legal": "legal"}
MARGINS = {"none": "0", "small": "10mm", "big": "25mm"}
RENDER_TIMEOUT = 180
# Address space the rendering process may use, so a huge or hostile page fails
# on its own instead of pushing the whole container out of memory.
RENDER_MEMORY = 2 * 1024**3


class BlockedURL(ValueError):
    pass


def check_url(url: str, allow_private: bool) -> None:
    """Only http(s) to public addresses, unless private ones are allowed.
    Called for the page and for every image, stylesheet and redirect it pulls in."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as e:  # e.g. a port that isn't a number or is out of range
        raise BlockedURL(f"{url[:80]} is not a valid web address") from e
    if parts.scheme == "data":
        return
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BlockedURL(f"Only http and https addresses can be fetched, not {url[:80]}")
    if allow_private:
        return
    try:
        infos = socket.getaddrinfo(parts.hostname, port or 443, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError) as e:  # unknown host, or a name DNS can't encode
        raise BlockedURL(f"Could not find {parts.hostname[:80]}") from e
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if not address.is_global:
            raise BlockedURL(
                f"{parts.hostname} is on a private network. "
                "Set PDFYARD_ALLOW_PRIVATE_URLS=true to allow this."
            )


def normalise_url(url: str) -> str:
    url = url.strip()
    if url and "://" not in url:
        url = "https://" + url
    return url


def html_to_pdf(
    source: Path | str,
    label: str,
    out: Path,
    page_size: str = "a4",
    orientation: str = "portrait",
    margin: str = "small",
    screen: bool = True,
) -> None:
    """`source` is a saved HTML file or a URL."""
    if page_size not in PAGE_SIZES:
        raise HTTPException(400, f"Unknown page size '{page_size}'")
    if orientation not in ("portrait", "landscape"):
        raise HTTPException(400, "Orientation must be portrait or landscape")
    if margin not in MARGINS:
        raise HTTPException(400, f"Unknown margin '{margin}'")
    if isinstance(source, str):
        from ..config import settings

        try:
            check_url(source, settings.allow_private_urls)
        except BlockedURL as e:
            raise HTTPException(400, str(e)) from e
    job = {
        "source": str(source),
        "is_url": isinstance(source, str),
        "out": str(out),
        "css": f"@page {{ size: {PAGE_SIZES[page_size]} {orientation}; "
        f"margin: {MARGINS[margin]} }}",
        "media": "screen" if screen else "print",
    }
    result = run(
        [sys.executable, "-m", "app.tools.html", json.dumps(job)],
        label,
        "Conversion",
        timeout=RENDER_TIMEOUT,
        check=False,
    )
    if result.returncode != 0 or not out.is_file():
        message = result.stderr.strip().splitlines()[-1:] or [""]
        if message[0].startswith("PDFYARD: "):
            raise HTTPException(400, message[0].removeprefix("PDFYARD: "))
        raise HTTPException(400, f"{label} could not be converted")


def _render(job: dict) -> None:
    from weasyprint import CSS, HTML
    from weasyprint.urls import URLFetcher

    from ..config import settings

    class SafeFetcher(URLFetcher):
        # A blocked image or stylesheet is skipped; a blocked page (or a page
        # redirecting somewhere blocked) stops the conversion.
        def fetch(self, url, headers=None):
            check_url(url, settings.allow_private_urls)
            return super().fetch(url, headers)

    fetcher = SafeFetcher(timeout=20, allowed_protocols={"http", "https", "data"})
    if job["is_url"]:
        doc = HTML(url=job["source"], url_fetcher=fetcher, media_type=job["media"])
    else:
        # Local file: relative links have nowhere to point, so give no base URL
        # (that also stops it reading other files on the server).
        html = io.BytesIO(Path(job["source"]).read_bytes())
        doc = HTML(file_obj=html, base_url=None, url_fetcher=fetcher, media_type=job["media"])
    doc.write_pdf(job["out"], stylesheets=[CSS(string=job["css"])])


def _limit_memory() -> None:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (RENDER_MEMORY, RENDER_MEMORY))
    except (ImportError, ValueError, OSError):
        pass  # not supported here; the timeout still applies


if __name__ == "__main__":
    job = json.loads(sys.argv[1])
    _limit_memory()
    try:
        _render(job)
    except BlockedURL as e:
        text = str(e)
    except MemoryError:
        text = "The page is too large to convert"
    except (OSError, ValueError) as e:  # URLError, HTTPError and timeouts are OSErrors
        text = "The page could not be converted"
        if job["is_url"]:
            reason = getattr(e, "reason", None) or e
            text = f"Could not load {job['source'][:100]} ({str(reason)[:160]})"
    except Exception:
        text = "The page could not be converted"
    else:
        sys.exit(0)
    print(f"PDFYARD: {text}", file=sys.stderr)
    sys.exit(1)
