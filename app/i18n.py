"""Internationalization helpers for URL-prefixed routing, Accept-Language detection, and SEO tags.

Language resolution follows the 4-tier priority chain:
  1. Explicit URL prefix (/en/... or /zh/...)
  2. Persisted user preference cookie (dailyfit_lang)
  3. Browser Accept-Language header
  4. Global default fallback ("en")
"""

from __future__ import annotations

import re
from typing import Mapping

SITE_ORIGIN = "https://dailyfit.cc"
SUPPORTED_LOCALES: tuple[str, ...] = ("zh", "en")
DEFAULT_LOCALE = "en"
LANG_COOKIE_NAME = "dailyfit_lang"

HTML_PAGES: frozenset[str] = frozenset({
    "index.html",
    "about.html",
    "week.html",
    "review.html",
    "youtube.html",
    "bilibili.html",
    "privacy.html",
})

_HREFLANG_MAP: dict[str, str] = {
    "zh": "zh-CN",
    "en": "en",
}

_OG_LOCALE_MAP: dict[str, str] = {
    "zh": "zh_CN",
    "en": "en_US",
}

# English SEO metadata overrides for public pages when served under /en/...
_EN_PAGE_META: dict[str, dict[str, str]] = {
    "index.html": {
        "title": "DailyFit · Free & Open-Source YouTube Workout Planner & Calendar",
        "description": "Free & open-source workout planner. Organize YouTube workout playlists (plus Bilibili bonus), schedule your training calendar, log sessions, and review progress.",
        "og_title": "DailyFit · Free & Open-Source YouTube Workout Planner & Calendar",
        "og_description": "Organize YouTube workout playlists into a daily training calendar and track every completed session.",
    },
    "about.html": {
        "title": "About DailyFit · Free & Open-Source Home Workout Planner",
        "description": "DailyFit is a free, open-source workout planner and training log. Organize YouTube workout playlists (plus Bilibili bonus) into a daily calendar and track your progress.",
        "og_title": "About DailyFit · Free & Open-Source Home Workout Planner",
        "og_description": "Turn saved YouTube workout videos into an actionable training calendar and track every session.",
    },
    "week.html": {
        "title": "Weekly Home Workout Schedule Template | DailyFit",
        "description": "Plan your weekly follow-along workouts around your real schedule. Customize sessions and minutes to calculate your weekly training time.",
        "og_title": "Weekly Home Workout Schedule Template",
        "og_description": "Plan your weekly follow-along workouts around your real schedule and calculate total weekly training minutes.",
    },
    "review.html": {
        "title": "How to Log Workouts & Run a Weekly Training Review | DailyFit",
        "description": "Track completed sessions, duration, and effort (RPE), then compare actual logs against your plan each week.",
        "og_title": "How to Log Workouts & Run a Weekly Training Review",
        "og_description": "Track completed sessions, duration, and effort (RPE), then review your weekly training rhythm.",
    },
    "youtube.html": {
        "title": "How to Turn a YouTube Playlist into a Workout Schedule | DailyFit",
        "description": "Import full YouTube workout playlists or single videos into DailyFit and schedule them across your training calendar.",
        "og_title": "How to Turn a YouTube Playlist into a Workout Schedule",
        "og_description": "Import YouTube workout playlists or individual videos and build an automatic follow-along schedule.",
    },
    "bilibili.html": {
        "title": "How to Import Bilibili Workout Videos, Collections & Favorites | DailyFit",
        "description": "Learn the difference between multi-part BV videos, creator collections, and favorites when importing Bilibili workouts into DailyFit.",
        "og_title": "How to Import Bilibili Workout Videos, Collections & Favorites",
        "og_description": "Import multi-part BV videos, collections, and favorites from Bilibili into your DailyFit library.",
    },
    "privacy.html": {
        "title": "Privacy Policy & Terms of Use | DailyFit",
        "description": "Learn what data DailyFit stores, how it is used, and how to export your data or delete your account.",
        "og_title": "Privacy Policy & Terms of Use | DailyFit",
        "og_description": "What data DailyFit stores and how to export or delete your account.",
    },
}


def normalize_locale(raw: str | None) -> str | None:
    """Normalize a locale tag (e.g. 'zh-CN', 'en-GB') to a supported locale code, or None."""
    if not raw:
        return None
    tag = raw.strip().lower().replace("_", "-")
    if not tag:
        return None
    primary = tag.split("-", 1)[0]
    if primary in SUPPORTED_LOCALES:
        return primary
    return None


def parse_accept_language(header: str | None) -> str:
    """Parse HTTP Accept-Language with q-values and return the best supported locale.

    Falls back to DEFAULT_LOCALE ("en") when no supported language matches.
    """
    if not header:
        return DEFAULT_LOCALE

    ranked: list[tuple[float, int, str]] = []
    for index, part in enumerate(header.split(",")):
        item = part.strip()
        if not item:
            continue
        pieces = item.split(";")
        lang_tag = pieces[0].strip()
        q = 1.0
        for param in pieces[1:]:
            param = param.strip().lower()
            if param.startswith("q="):
                try:
                    q = float(param[2:])
                except ValueError:
                    q = 0.0
        if q <= 0:
            continue
        norm = normalize_locale(lang_tag)
        if norm:
            ranked.append((q, -index, norm))

    if not ranked:
        return DEFAULT_LOCALE
    ranked.sort(reverse=True)
    return ranked[0][2]


def detect_request_locale(
    path_locale: str | None = None,
    cookie_locale: str | None = None,
    accept_language: str | None = None,
) -> str:
    """Resolve locale using the 4-tier priority chain: URL > Cookie > Browser > Default."""
    for candidate in (path_locale, cookie_locale):
        norm = normalize_locale(candidate)
        if norm:
            return norm
    return parse_accept_language(accept_language)


def page_url(page: str, locale: str | None = None) -> str:
    """Build canonical absolute URL for a public HTML page."""
    suffix = "" if page == "index.html" else page
    if locale in SUPPORTED_LOCALES:
        return f"{SITE_ORIGIN}/{locale}/{suffix}"
    return f"{SITE_ORIGIN}/{suffix}"


def _build_hreflang_block(page: str, detected_locale: str) -> str:
    lines = [
        f'  <meta name="dailyfit-detected-lang" content="{detected_locale}" />',
    ]
    for loc in SUPPORTED_LOCALES:
        hreflang = _HREFLANG_MAP[loc]
        lines.append(f'  <link rel="alternate" hreflang="{hreflang}" href="{page_url(page, loc)}" />')
    lines.append(f'  <link rel="alternate" hreflang="x-default" href="{page_url(page, DEFAULT_LOCALE)}" />')
    return "\n".join(lines)


def _replace_meta_content(html: str, attr_name: str, attr_value: str, new_content: str) -> str:
    pattern = re.compile(
        rf'(<meta\s+[^>]*{attr_name}="{re.escape(attr_value)}"[^>]*content=")([^"]*)(")',
        re.IGNORECASE,
    )
    return pattern.sub(rf"\g<1>{new_content}\g<3>", html, count=1)


def localize_html(
    html: str,
    page: str,
    locale: str,
    detected_locale: str,
    explicit_prefix: bool = False,
) -> str:
    """Inject hreflang/detection metadata and localize head SEO tags for prefixed routes."""
    hreflang_block = _build_hreflang_block(page, detected_locale)

    if "</head>" in html:
        html = html.replace("</head>", f"{hreflang_block}\n</head>", 1)

    if not explicit_prefix:
        return html

    target_lang_attr = _HREFLANG_MAP.get(locale, "en")
    target_og_locale = _OG_LOCALE_MAP.get(locale, "en_US")
    canonical = page_url(page, locale)

    html = re.sub(r'<html\s+lang="[^"]*"', f'<html lang="{target_lang_attr}"', html, count=1)
    html = re.sub(
        r'<link\s+rel="canonical"\s+href="[^"]*"',
        f'<link rel="canonical" href="{canonical}"',
        html,
        count=1,
    )
    html = _replace_meta_content(html, "property", "og:url", canonical)
    html = _replace_meta_content(html, "property", "og:locale", target_og_locale)

    if locale == "en" and page in _EN_PAGE_META:
        meta = _EN_PAGE_META[page]
        html = re.sub(r"<title>[^<]*</title>", f"<title>{meta['title']}</title>", html, count=1)
        html = _replace_meta_content(html, "name", "description", meta["description"])
        html = _replace_meta_content(html, "property", "og:title", meta["og_title"])
        html = _replace_meta_content(html, "property", "og:description", meta["og_description"])
        html = html.replace('"inLanguage":"zh-CN"', '"inLanguage":"en"')
        html = html.replace('"inLanguage": "zh-CN"', '"inLanguage": "en"')

    return html


def extract_headers_locale(headers: Mapping[str, str], cookies: Mapping[str, str]) -> str:
    """Detect preferred locale from request cookies + Accept-Language header."""
    return detect_request_locale(
        path_locale=None,
        cookie_locale=cookies.get(LANG_COOKIE_NAME),
        accept_language=headers.get("accept-language"),
    )
