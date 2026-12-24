import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

from tests.test_asgi_skeleton import Boot


STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
SITE = "https://dailyfit.cc"


def test_public_discovery():
    urls = [node.text for node in ET.parse(STATIC / "sitemap.xml").iter(
        "{http://www.sitemaps.org/schemas/sitemap/0.9}loc"
    )]
    expected = {"/", "/about.html", "/bilibili.html", "/youtube.html", "/week.html", "/review.html"}
    assert sorted(urls) == sorted(SITE + path for path in expected)
    assert "Sitemap: " + SITE + "/sitemap.xml" in (STATIC / "robots.txt").read_text()
    directory = (STATIC / "llms.txt").read_text()
    linked = set()
    for url in urls:
        assert url in directory
        page = (STATIC / (urlsplit(url).path.strip("/") or "index.html")).read_text()
        assert f'<link rel="canonical" href="{url}"' in page
        assert f'<meta property="og:url" content="{url}"' in page
        schema = re.search(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)
        assert json.loads(schema[1])["@context"] == "https://schema.org"
        for link in re.findall(r'<a href="(/[^"]*)"', page):
            path = urlsplit(link).path
            assert path in expected or path == "/privacy.html", link
            if path in expected:
                linked.add(path)
    assert linked == expected


def test_search_http_headers():
    with Boot() as server:
        for path in ("/", "/about.html", "/week.html", "/youtube.html", "/bilibili.html",
                     "/review.html", "/privacy.html", "/en/privacy.html", "/zh/privacy.html",
                     "/robots.txt", "/sitemap.xml", "/llms.txt"):
            status, headers, body = server.raw("GET", path)
            assert status == 200 and body, path
            status, metadata, empty = server.raw("HEAD", path)
            assert status == 200 and not empty, path
            for field in ("content-length", "content-type", "etag"):
                assert headers[field] == metadata[field], path
        assert server.raw("HEAD", "/api/state")[0] == 405
        assert server.raw("HEAD", "/missing.html")[0] == 404
