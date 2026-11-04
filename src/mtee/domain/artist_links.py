"""Source links of an artist: normalization of the typed address and recognition of the service.

A link is a web address typed by the user. Only ``http`` and ``https`` are kept; an address
without a scheme gets ``https://``. The host is the only part lower-cased. ``recognize`` names
the service of a link from its host (the host itself or any of its subdomains). Pure functions:
no network access, nothing is fetched.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

__all__ = ["LINK_KINDS", "normalize_link", "recognize"]

_ALLOWED_SCHEMES = ("http", "https")
# A scheme-like prefix ("javascript:", "mailto:", "file:"). A host with a port ("host:443") is
# not one: a port is always digits.
_SCHEME_LIKE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:(?!\d)")

# (id, label, hosts). A host matches itself and every subdomain of it.
_SERVICES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("spotify", "Spotify", ("open.spotify.com", "spotify.com", "spotify.link")),
    ("tidal", "TIDAL", ("tidal.com", "listen.tidal.com")),
    ("soundcloud", "SoundCloud", ("soundcloud.com", "on.soundcloud.com")),
    ("deezer", "Deezer", ("deezer.com", "deezer.page.link", "link.deezer.com")),
    ("beatport", "Beatport", ("beatport.com",)),
    ("bandcamp", "Bandcamp", ("bandcamp.com",)),
    ("instagram", "Instagram", ("instagram.com", "instagr.am")),
    ("tiktok", "TikTok", ("tiktok.com", "vm.tiktok.com")),
    ("x", "X", ("x.com", "twitter.com")),
    ("youtube", "YouTube", ("youtube.com", "youtu.be", "music.youtube.com")),
    ("applemusic", "Apple Music", ("music.apple.com",)),
)
_WEBSITE = "website"

LINK_KINDS: tuple[str, ...] = (*(kind for kind, _, _ in _SERVICES), _WEBSITE)


def normalize_link(text: str) -> str | None:
    """Return the web address of ``text``, or ``None`` when it is not an http(s) address."""
    candidate = text.strip()
    if not candidate or any(character.isspace() for character in candidate):
        return None
    if "://" not in candidate:
        if _SCHEME_LIKE.match(candidate):
            return None
        candidate = f"https://{candidate}"
    try:
        parts = urlsplit(candidate)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme.lower() not in _ALLOWED_SCHEMES or not host:
        return None
    netloc = _lower_host(parts.netloc)
    return urlunsplit((parts.scheme.lower(), netloc, parts.path, parts.query, parts.fragment))


def recognize(url: str) -> dict[str, str]:
    """Return ``{"id", "label", "url"}`` for the service that ``url`` belongs to."""
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        host = ""
    for kind, label, hosts in _SERVICES:
        if any(host == known or host.endswith(f".{known}") for known in hosts):
            return {"id": kind, "label": label, "url": url}
    label = host[4:] if host.startswith("www.") else host
    return {"id": _WEBSITE, "label": label, "url": url}


def _lower_host(netloc: str) -> str:
    """Lower-case the host of ``netloc`` (``user@host:port``), keeping the rest as typed."""
    userinfo, at, hostport = netloc.rpartition("@")
    prefix = userinfo + at
    if hostport.startswith("["):
        end = hostport.find("]")
        host, rest = (hostport, "") if end < 0 else (hostport[: end + 1], hostport[end + 1 :])
    else:
        host, colon, port = hostport.partition(":")
        rest = colon + port
    return prefix + host.lower() + rest
