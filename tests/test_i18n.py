"""Tests for DailyFit i18n backend detection, SEO HTML localization, and frontend parity."""
from __future__ import annotations

import pathlib
import re
import unittest

from app import i18n

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "static"


def _extract_locale_dict(path: pathlib.Path) -> dict[str, str]:
    txt = path.read_text(encoding="utf-8")
    pairs = re.findall(r'"([a-zA-Z0-9_.-]+)":\s*"((?:\\.|[^"\\])*)"', txt)
    return {k: v for k, v in pairs}


class TestLocaleDetection(unittest.TestCase):
    def test_parse_accept_language_respects_q_weights(self) -> None:
        self.assertEqual(i18n.parse_accept_language("en-US,en;q=0.9,zh-CN;q=0.8"), "en")
        self.assertEqual(i18n.parse_accept_language("fr-FR;q=0.5,zh-Hans;q=0.9,en;q=0.8"), "zh")
        self.assertEqual(i18n.parse_accept_language("zh-TW,zh;q=0.9"), "zh")
        # Unsupported languages fall back to DEFAULT_LOCALE ("en")
        self.assertEqual(i18n.parse_accept_language("es-ES,fr;q=0.8"), "en")
        self.assertEqual(i18n.parse_accept_language(""), "en")
        self.assertEqual(i18n.parse_accept_language(None), "en")

    def test_four_tier_priority(self) -> None:
        # 1) URL prefix overrides cookie and Accept-Language
        self.assertEqual(
            i18n.detect_request_locale(
                path_locale="en",
                cookie_locale="zh",
                accept_language="zh-CN,zh;q=0.9",
            ),
            "en",
        )
        self.assertEqual(
            i18n.detect_request_locale(
                path_locale="zh",
                cookie_locale="en",
                accept_language="en-US,en;q=0.9",
            ),
            "zh",
        )
        # 2) Cookie overrides Accept-Language
        self.assertEqual(
            i18n.detect_request_locale(
                path_locale=None,
                cookie_locale="zh",
                accept_language="en-US,en;q=0.9",
            ),
            "zh",
        )
        # 3) Accept-Language used when no URL prefix or cookie
        self.assertEqual(
            i18n.detect_request_locale(
                path_locale=None,
                cookie_locale=None,
                accept_language="zh-CN,zh;q=0.9,en;q=0.8",
            ),
            "zh",
        )
        # 4) Global default fallback is English
        self.assertEqual(
            i18n.detect_request_locale(
                path_locale=None,
                cookie_locale=None,
                accept_language="de-DE,fr-FR;q=0.8",
            ),
            "en",
        )


class TestHtmlLocalization(unittest.TestCase):
    def test_localize_index_en_rewrites_seo_and_hreflang(self) -> None:
        raw = (STATIC / "index.html").read_text(encoding="utf-8")
        out = i18n.localize_html(raw, "index.html", "en", "en", explicit_prefix=True)
        self.assertIn('<html lang="en"', out)
        self.assertIn('name="dailyfit-detected-lang" content="en"', out)
        self.assertIn('hreflang="zh-CN"', out)
        self.assertIn('hreflang="en"', out)
        self.assertIn('hreflang="x-default"', out)
        self.assertIn('/en/"', out)
        self.assertIn('/zh/"', out)
        self.assertIn('"inLanguage":"en"', out)

    def test_localize_guide_zh_keeps_zh_and_adds_hreflang(self) -> None:
        raw = (STATIC / "about.html").read_text(encoding="utf-8")
        out = i18n.localize_html(raw, "about.html", "zh", "zh", explicit_prefix=True)
        self.assertIn('<html lang="zh-CN"', out)
        self.assertIn('name="dailyfit-detected-lang" content="zh"', out)
        self.assertIn('/en/about.html"', out)
        self.assertIn('/zh/about.html"', out)


class TestLocaleParityAndStaticInvariants(unittest.TestCase):
    def test_zh_and_en_locale_keys_and_placeholders_match(self) -> None:
        zh = _extract_locale_dict(STATIC / "locales" / "zh.js")
        en = _extract_locale_dict(STATIC / "locales" / "en.js")
        self.assertGreater(len(zh), 800)
        self.assertEqual(set(zh.keys()), set(en.keys()))
        placeholder_re = re.compile(r"\{([a-zA-Z0-9_]+)\}")
        for key in zh:
            self.assertTrue(zh[key], f"Empty zh value for {key}")
            self.assertTrue(en[key], f"Empty en value for {key}")
            # Every placeholder used in English must also be passed by callers (present in zh).
            self.assertTrue(
                set(placeholder_re.findall(en[key])).issubset(set(placeholder_re.findall(zh[key]))),
                f"Unexpected placeholder in en for key {key}: {en[key]} vs {zh[key]}",
            )

    def test_all_referenced_keys_exist_in_both_locales(self) -> None:
        zh = _extract_locale_dict(STATIC / "locales" / "zh.js")
        en = _extract_locale_dict(STATIC / "locales" / "en.js")

        for fn in ["app.js", "timer-widget.js", "muscles-viz.js", "share-card.js", "week.js"]:
            txt = (STATIC / fn).read_text(encoding="utf-8")
            for m in re.finditer(r'\bt\(\s*["\']([a-zA-Z0-9_.-]+)["\']', txt):
                key = m.group(1)
                if key.endswith("."):
                    continue
                self.assertIn(key, zh, f"Missing zh key {key} referenced in {fn}")
                self.assertIn(key, en, f"Missing en key {key} referenced in {fn}")

        for fn in ["index.html", "about.html", "week.html", "review.html", "youtube.html", "bilibili.html"]:
            txt = (STATIC / fn).read_text(encoding="utf-8")
            for m in re.finditer(r'data-i18n(?:-[a-z-]+)?="([a-zA-Z0-9_.-]+)"', txt):
                if m.group(0).startswith("data-i18n-href="):
                    continue
                key = m.group(1)
                self.assertIn(key, zh, f"Missing zh key {key} referenced in {fn}")
                self.assertIn(key, en, f"Missing en key {key} referenced in {fn}")

    def test_html_pages_include_i18n_scripts_and_switcher(self) -> None:
        for fn in ["index.html", "about.html", "week.html", "review.html", "youtube.html", "bilibili.html"]:
            txt = (STATIC / fn).read_text(encoding="utf-8")
            self.assertIn("/static/locales/zh.js", txt, fn)
            self.assertIn("/static/locales/en.js", txt, fn)
            self.assertIn("/static/i18n.js", txt, fn)
            self.assertIn('data-lang-choice="zh"', txt, fn)
            self.assertIn('data-lang-choice="en"', txt, fn)

    def test_existing_theme_and_asgi_invariants_preserved(self) -> None:
        for fn in ["index.html", "about.html"]:
            txt = (STATIC / fn).read_text(encoding="utf-8")
            self.assertIn('href="/static/theme.css"', txt, fn)
            self.assertIn('src="/static/theme.js"', txt, fn)
            self.assertIn('data-theme-choice="auto"', txt, fn)
            self.assertIn('data-theme-choice="light"', txt, fn)
            self.assertIn('data-theme-choice="dark"', txt, fn)
        theme_css = (STATIC / "theme.css").read_text(encoding="utf-8")
        self.assertIn("--accent-rgb: 31 112 66", theme_css)
        self.assertIn("--bg: #f4f7f2", theme_css)
        self.assertIn("color-scheme: light", theme_css)

        asgi_src = (ROOT / "app" / "asgi.py").read_text(encoding="utf-8")
        route_paths = re.findall(r'@app\.(?:get|post|put|patch|delete|api_route)\(\s*"([^"]+)"', asgi_src)
        self.assertTrue(route_paths)
        self.assertEqual(route_paths[-1], "/{rel:path}")
        for expected in (
            "/en",
            "/en/",
            "/zh",
            "/zh/",
            "/demo",
            "/demo/",
            "/en/demo",
            "/en/demo/",
            "/zh/demo",
            "/zh/demo/",
            "/en/{page}",
            "/zh/{page}",
        ):
            self.assertIn(expected, route_paths)
        # /en/demo and /zh/demo must be registered before /en/{page} and /zh/{page}
        self.assertLess(route_paths.index("/en/demo"), route_paths.index("/en/{page}"))
        self.assertLess(route_paths.index("/zh/demo"), route_paths.index("/zh/{page}"))


if __name__ == "__main__":
    unittest.main()
