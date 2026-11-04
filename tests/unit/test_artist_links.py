"""Source links of an artist: normalization of the typed address and service recognition."""

from __future__ import annotations

import pytest

from mtee.domain.artist_links import LINK_KINDS, normalize_link, recognize


@pytest.mark.parametrize(
    ("url", "kind", "label"),
    [
        ("https://open.spotify.com/artist/1", "spotify", "Spotify"),
        ("https://spotify.com/x", "spotify", "Spotify"),
        ("https://spotify.link/abc", "spotify", "Spotify"),
        ("https://tidal.com/artist/2", "tidal", "TIDAL"),
        ("https://listen.tidal.com/artist/2", "tidal", "TIDAL"),
        ("https://soundcloud.com/artist", "soundcloud", "SoundCloud"),
        ("https://on.soundcloud.com/abc", "soundcloud", "SoundCloud"),
        ("https://www.deezer.com/artist/3", "deezer", "Deezer"),
        ("https://deezer.page.link/abc", "deezer", "Deezer"),
        ("https://link.deezer.com/s/abc", "deezer", "Deezer"),
        ("https://www.beatport.com/artist/x/4", "beatport", "Beatport"),
        ("https://artist.bandcamp.com", "bandcamp", "Bandcamp"),
        ("https://bandcamp.com/artist", "bandcamp", "Bandcamp"),
        ("https://www.instagram.com/artist", "instagram", "Instagram"),
        ("https://instagr.am/artist", "instagram", "Instagram"),
        ("https://www.tiktok.com/@artist", "tiktok", "TikTok"),
        ("https://vm.tiktok.com/abc", "tiktok", "TikTok"),
        ("https://x.com/artist", "x", "X"),
        ("https://twitter.com/artist", "x", "X"),
        ("https://www.youtube.com/@artist", "youtube", "YouTube"),
        ("https://youtu.be/abc", "youtube", "YouTube"),
        ("https://music.youtube.com/channel/abc", "youtube", "YouTube"),
        ("https://music.apple.com/artist/5", "applemusic", "Apple Music"),
    ],
)
def test_each_service_host_is_recognized(url: str, kind: str, label: str) -> None:
    assert recognize(url) == {"id": kind, "label": label, "url": url}


def test_other_hosts_are_websites_labelled_without_www() -> None:
    assert recognize("https://www.example.org/band") == {
        "id": "website",
        "label": "example.org",
        "url": "https://www.example.org/band",
    }


def test_apple_domain_without_music_is_a_website() -> None:
    assert recognize("https://apple.com/artist")["id"] == "website"


def test_a_host_that_only_ends_like_a_service_is_not_that_service() -> None:
    assert recognize("https://notspotify.com/artist")["id"] == "website"
    assert recognize("https://fakex.com/artist")["id"] == "website"
    assert recognize("https://bandcamp.com.evil.example/artist")["id"] == "website"


def test_link_kinds_list_every_id_once() -> None:
    assert LINK_KINDS == (
        "spotify",
        "tidal",
        "soundcloud",
        "deezer",
        "beatport",
        "bandcamp",
        "instagram",
        "tiktok",
        "x",
        "youtube",
        "applemusic",
        "website",
    )


def test_missing_scheme_gets_https() -> None:
    assert normalize_link("open.spotify.com/artist/1") == "https://open.spotify.com/artist/1"


def test_surrounding_spaces_are_removed() -> None:
    assert normalize_link("  https://tidal.com/artist/2  ") == "https://tidal.com/artist/2"


def test_only_the_host_is_lower_cased() -> None:
    assert normalize_link("HTTPS://Open.Spotify.COM/Artist/AbC") == (
        "https://open.spotify.com/Artist/AbC"
    )


def test_uppercase_host_without_scheme_is_lower_cased() -> None:
    assert normalize_link("Bandcamp.COM/Artist") == "https://bandcamp.com/Artist"


def test_http_is_kept() -> None:
    assert normalize_link("http://example.org") == "http://example.org"


@pytest.mark.parametrize(
    "text",
    [
        "javascript:alert(1)",
        "JavaScript:alert(1)",
        "file:///C:/Users/secret.txt",
        "mailto:someone@example.org",
        "ftp://example.org/file",
        "data:text/html,hello",
        "https://",
        "https:///path-only",
        "",
        "   ",
        "not a link",
        "https://exa mple.org",
    ],
)
def test_other_schemes_and_empty_or_invalid_addresses_are_refused(text: str) -> None:
    assert normalize_link(text) is None
