#!/usr/bin/env python3
"""Senate committee hearing pages + papers, for committee sites that turn away our server.

The Capitol SITREP server (in Europe) gets "403 Forbidden" from some Senate committee sites
(the Banking Committee's, since Dec. 2026), though they answer GitHub. For each such site this
copies its lists of hearings, the hearing pages on them from the last DAYS days, and the PDFs
those pages link to (testimony, statements), under legislative/committees/<host>/<path>. A path
ending in "/" is saved as index.html. The server reads them from GitHub instead (SENATE_MIRROR_URL).

Polite: one request every GAP seconds, PDFs only once, at most MAX_PAGES pages and MAX_PDFS
PDFs a run, and it stops for the run when a site says 403 or 429.
"""
import datetime, os, re, sys, time, urllib.error, urllib.parse, urllib.request

SITES = {"www.banking.senate.gov": ["/hearings/", "/hearings/markups/"]}
ROOT = "legislative/committees"
UA = "CapitolSITREP-mirror/1.0 (+https://capitolsitrep.com/about)"
GAP = float(os.environ.get("GAP", "2"))
DAYS = int(os.environ.get("COMMITTEE_DAYS", "90"))
RECHECK_DAYS = 21  # papers are often posted after the hearing: re-read recent pages hourly
MAX_PAGES = int(os.environ.get("COMMITTEE_MAX_PAGES", "30"))
MAX_PDFS = int(os.environ.get("COMMITTEE_MAX_PDFS", "40"))
MAX_PDF_BYTES = 25 * 1024 * 1024


class Refused(Exception):
    pass


def get(url):
    time.sleep(GAP)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read(MAX_PDF_BYTES + 1)
    except urllib.error.HTTPError as e:
        print(f"  {e.code} for {url}")
        if e.code in (403, 429):
            raise Refused(url)
        return None
    except Exception as e:  # timeouts, resets: skip this one
        print(f"  failed {url}: {e}")
        return None


def local(host, path):
    path = urllib.parse.unquote(path)
    if path.endswith("/"):
        path += "index.html"
    safe = os.path.normpath(path.lstrip("/"))
    if safe.startswith(".."):
        raise ValueError(path)
    return os.path.join(ROOT, host, safe)


def clean(html):
    """Scripts, styles and stylesheet links change on every visit (cache-busting numbers): drop
    them, so a page that didn't really change isn't committed again. The words and links stay."""
    text = html.decode("utf-8", "replace")
    text = re.sub(r"<script\b.*?</script\s*>", "", text, flags=re.S | re.I)
    text = re.sub(r"<style\b.*?</style\s*>", "", text, flags=re.S | re.I)
    text = re.sub(r"<link\b[^>]*>", "", text, flags=re.I)
    text = re.sub(r"<noscript\b.*?</noscript\s*>", "", text, flags=re.S | re.I)
    text = re.sub(r"(?<=[_-])[0-9a-f]{13}\b", "", text)  # per-visit ids like "wrapper-6b2849d07932f"
    return text.encode("utf-8")


def save(file, data):
    os.makedirs(os.path.dirname(file), exist_ok=True)
    with open(file + ".new", "wb") as f:
        f.write(data)
    os.replace(file + ".new", file)


def mirror(host, lists):
    today = datetime.date.today()
    pages = pdfs = 0
    hearing = re.compile(r"https://" + re.escape(host) + r"(/hearings/(\d\d)/(\d\d)/(\d{4})/[^\"'#?<>\s]+/)")
    pdf = re.compile(r"href=[\"'](https://" + re.escape(host) + r"(/[^\"'#?<>]+\.pdf))[\"']", re.I)
    found = {}
    for path in lists:
        html = get(f"https://{host}{path}")
        if not html or len(html) < 500 or b"<html" not in html[:2000].lower():
            print(f"  no list at {path}")
            continue
        save(local(host, path), clean(html))
        for m in hearing.finditer(html.decode("utf-8", "replace")):
            try:
                day = datetime.date(int(m.group(4)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                continue
            if (today - day).days <= DAYS:
                found[m.group(1)] = day
    for path, day in sorted(found.items(), key=lambda x: x[1], reverse=True):
        file = local(host, path)
        # New pages at once; recent ones again about once an hour (the run near the top of the hour).
        recheck = (today - day).days <= RECHECK_DAYS and datetime.datetime.utcnow().minute < 10
        if not os.path.exists(file) or recheck:
            if pages >= MAX_PAGES:
                continue
            html = get(f"https://{host}{path}")
            pages += 1
            if html and len(html) > 500:
                save(file, clean(html))
        if not os.path.exists(file):
            continue
        with open(file, "rb") as f:
            text = f.read().decode("utf-8", "replace")
        for m in pdf.finditer(text):
            out = local(host, m.group(2))
            if os.path.exists(out) or pdfs >= MAX_PDFS:
                continue
            data = get(m.group(1))
            pdfs += 1
            if data and data[:5] == b"%PDF-" and len(data) <= MAX_PDF_BYTES:
                save(out, data)
    print(f"{host}: {len(found)} hearing(s) in the last {DAYS} days, {pages} page(s) read, {pdfs} PDF(s) fetched")


for host, lists in SITES.items():
    try:
        mirror(host, lists)
    except Refused:
        print(f"{host} said slow down; stopping it until next run.")
    except Exception as e:  # never fail the vote mirror over a committee site
        print(f"{host}: {e}", file=sys.stderr)
