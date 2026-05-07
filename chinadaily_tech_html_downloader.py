#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
China Daily Technology — Crawl ALL article URLs under:
    https://www.chinadaily.com.cn/business/tech

What it does
------------
1) Walks every paginated listing page (page_2.html, page_3.html, ...).
2) Collects article links in both formats:
   - Modern: /a/YYYYMM/DD/<slug>.html
   - Legacy: /business/tech/YYYY-MM/DD/content_########.htm
3) Saves an index CSV with columns:
   url, date_from_url, page_index, saved_html_path, http_status, error
4) Downloads the raw HTML for each article to ./tech_html/YYYY-MM-DD/<slug>.html

Usage
-----
pip install beautifulsoup4 requests
python chinadaily_tech_html_downloader.py

Options (edit below)
--------------------
- START_DATE / END_DATE to restrict by URL date (YYYY-MM-DD)
- RATE_LIMIT_S_LIST / RATE_LIMIT_S_ART to adjust crawling speed
"""

import csv
import os
import re
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

BASE = "https://www.chinadaily.com.cn/business/companies"
LIST_URL = BASE
OUTPUT_CSV = "chinadaily_company_urls_and_html.csv"
HTML_DIR = "company_html"

# ---- Controls ----
RATE_LIMIT_S_LIST = 0.4     # delay between listing-page requests
RATE_LIMIT_S_ART  = 0.3     # delay between article fetches
TIMEOUT_S = 20
RETRIES = 3

START_DATE = None           # e.g. "2018-01-01" or None
END_DATE   = None           # e.g. "2025-08-31" or None

HDRS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
}

ALLOWED_HOSTS = {"www.chinadaily.com.cn", "chinadaily.com.cn", "global.chinadaily.com.cn"}

# Patterns
RE_MODERN_PATH = re.compile(r"/a/(?P<ym>\d{6})/(?P<d>\d{2})/(?P<slug>[^/]+)\.html$")
RE_LEGACY_PATH = re.compile(r"/business/tech/(?P<y>\d{4})-(?P<m>\d{2})/(?P<d>\d{2})/content_(?P<id>\d+)\.htm$")


def _get(url, *, allow_redirects=True, stream=False):
    for i in range(RETRIES):
        try:
            resp = requests.get(url, headers=HDRS, timeout=TIMEOUT_S, allow_redirects=allow_redirects, stream=stream)
            resp.raise_for_status()
            return resp
        except Exception as e:
            if i == RETRIES - 1:
                raise
            time.sleep(1 + i)
    raise RuntimeError("Unreachable")


def find_last_page_index() -> int:
    resp = _get(LIST_URL)
    soup = BeautifulSoup(resp.text, "html.parser")
    max_idx = 1
    for a in soup.select("a[href]"):
        href = a.get("href", "").strip()
        m = re.search(r"page_(\d+)\.html$", href)
        if m:
            try:
                n = int(m.group(1))
                if n > max_idx:
                    max_idx = n
            except ValueError:
                pass
    return max_idx


def iter_listing_pages(last_page: int):
    yield 1, LIST_URL
    for i in range(2, last_page + 1):
        yield i, f"{BASE}/page_{i}.html"


def normalize_url(href: str) -> str:
    href = href.strip()
    if href.startswith("//"):
        href = "https:" + href
    return urljoin(BASE, href)


def domain_allowed(u: str) -> bool:
    try:
        host = urlparse(u).netloc.lower().lstrip("m.")
        return host in ALLOWED_HOSTS
    except Exception:
        return False


def parse_date_and_slug(u: str):
    """Return (yyyy-mm-dd, slug) parsed from URL, or (None, None)."""
    path = urlparse(u).path
    m = RE_MODERN_PATH.search(path)
    if m:
        ym = m.group("ym")
        d = m.group("d")
        slug = m.group("slug")
        return f"{ym[:4]}-{ym[4:6]}-{d}", slug
    m = RE_LEGACY_PATH.search(path)
    if m:
        y, mo, d = m.group("y"), m.group("m"), m.group("d")
        slug = f"content_{m.group('id')}"
        return f"{y}-{mo}-{d}", slug
    return None, None


def date_in_range(date_str: str) -> bool:
    if date_str is None:
        return True
    if START_DATE and date_str < START_DATE:
        return False
    if END_DATE and date_str > END_DATE:
        return False
    return True


def ensure_dir(path: str):
    os.makedirs(path, exist_ok=True)


def collect_urls():
    last_page = find_last_page_index()
    print(f"[i] Detected last page index: {last_page}")
    seen = set()
    items = []
    total_new = 0

    for page_idx, url in iter_listing_pages(last_page):
        time.sleep(RATE_LIMIT_S_LIST)
        resp = _get(url)
        soup = BeautifulSoup(resp.text, "html.parser")

        anchors = soup.select("a[href]")
        page_new = 0

        for a in anchors:
            href = a.get("href", "")
            if not href:
                continue
            abs_url = normalize_url(href)
            if not domain_allowed(abs_url):
                continue

            date_from_url, slug = parse_date_and_slug(abs_url)
            if not date_from_url or not date_in_range(date_from_url):
                continue

            if abs_url in seen:
                continue
            seen.add(abs_url)

            items.append({
                "url": abs_url,
                "page_index": page_idx,
                "date_from_url": date_from_url,
                "slug": slug
            })
            page_new += 1

        total_new += page_new
        print(f"[i] Page {page_idx}/{last_page}: kept {page_new} (total={total_new})")

    if total_new == 0:
        print("[!] No URLs matched. Site markup may have changed.")
    return items


def save_html(url: str, date_str: str, slug: str):
    """Download raw HTML for a given article and save it under tech_html/YYYY-MM-DD/slug.html"""
    subdir = os.path.join(HTML_DIR, date_str)
    ensure_dir(subdir)
    filename = f"{slug}.html"
    out_path = os.path.join(subdir, filename)

    try:
        resp = _get(url, stream=True)
        with open(out_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)
        return out_path, resp.status_code, None
    except Exception as e:
        return "", getattr(e, "response", None).status_code if hasattr(e, "response") and e.response else None, str(e)


def main():
    scraped_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ensure_dir(HTML_DIR)
    items = collect_urls()

    fields = ["url", "date_from_url", "page_index", "saved_html_path", "http_status", "error", "scraped_at_utc"]
    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()

        for i, it in enumerate(items, 1):
            url = it["url"]
            date_from_url = it["date_from_url"]
            slug = it["slug"]
            time.sleep(RATE_LIMIT_S_ART)
            path, status, err = save_html(url, date_from_url, slug)
            w.writerow({
                "url": url,
                "date_from_url": date_from_url,
                "page_index": it["page_index"],
                "saved_html_path": path,
                "http_status": status if status is not None else "",
                "error": err if err else "",
                "scraped_at_utc": scraped_at,
            })
            if i % 50 == 0:
                print(f"[i] Downloaded {i}/{len(items)} HTML pages")

    print(f"[✓] Done. Index: {OUTPUT_CSV} | HTML dir: {HTML_DIR}/")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[!] Interrupted by user")
        sys.exit(130)
    except Exception as e:
        print(f"[!] Error: {e}")
        sys.exit(1)
