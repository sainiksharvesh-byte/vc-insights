"""SEBI draft offer documents (DRHP, UDRHP, RHP, addenda).

Reads the public listing page (latest 25 filings), records each filing as a Document,
then opens the detail page of each new filing once to find its PDF link.

SEBI's firewall blocks scripted paging through older results, so we don't do it.
Running daily keeps the archive complete from the first run onward.

Optional: download the PDFs of filings tagged fintech or d2c (they are large, often
20-50 MB each) so the extraction step can read them.
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from ..config import RAW_DIR, get_source, load_settings
from ..db import upsert_document
from ..http import Blocked, PoliteClient
from ..periods import parse_indian_date

PDF_RE = re.compile(r"https?://[^\s'\"<>]+?\.pdf", re.I)


def classify_doc_type(title: str) -> str:
    t = title.lower()
    if "addendum" in t:
        return "ADDENDUM"
    if "corrigendum" in t:
        return "CORRIGENDUM"
    if "udrhp" in t:
        return "UDRHP"
    if "drhp" in t or "draft red herring" in t:
        return "DRHP"
    if re.search(r"\brhp\b", t) or "red herring" in t:
        return "RHP"
    if "abridged" in t:
        return "ABRIDGED"
    if "prospectus" in t:
        return "PROSPECTUS"
    return "OTHER"


def extract_company(title: str) -> str:
    m = re.match(r"\s*(.+?\b(?:Limited|Ltd\.?))(?=\W|$)", title, re.I)
    if m:
        return m.group(1).strip()
    return re.split(r"\s+[-–_]\s+|_", title, maxsplit=1)[0].strip()


def sector_hint(company: str) -> str | None:
    kw = load_settings()["sector_keywords"]
    name = company.lower()
    hits = [sector for sector, words in kw.items()
            if any(re.search(r"\b" + re.escape(w), name) for w in words)]
    return ",".join(sorted(hits)) or None


def parse_listing(html: str, base_url: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", id="sample_1")
    if table is None:
        raise ValueError("SEBI listing table not found; the page layout may have changed")
    out = []
    for tr in table.select("tbody tr"):
        tds = tr.find_all("td")
        if len(tds) < 2:
            continue
        link = tds[-1].find("a")
        if link is None or not link.get("href"):
            continue
        # The title attribute holds the main title, sometimes followed by "<br><a ...>extra doc</a>".
        raw_title = link.get("title") or link.get_text(" ", strip=True)
        title = BeautifulSoup(raw_title.split("<br")[0], "html.parser").get_text(" ", strip=True)
        extra_pdfs = sorted(set(PDF_RE.findall(str(tds[-1]))))
        out.append({
            "date": parse_indian_date(tds[0].get_text(strip=True)),
            "title": title,
            "url": urljoin(base_url, link["href"]),
            "extra_pdfs": extra_pdfs,
        })
    return out


def find_pdf_on_detail(html: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    for iframe in soup.find_all("iframe"):
        src = iframe.get("src", "")
        q = parse_qs(urlparse(src).query)
        if "file" in q and q["file"][0].lower().endswith(".pdf"):
            return q["file"][0]
    m = PDF_RE.search(html)
    return m.group(0) if m else None


def run(conn, client: PoliteClient, *, download_pdfs: bool = False, max_details: int = 30) -> list[dict]:
    src = get_source("sebi_drhp")
    summary = {"feed": "sebi listing", "listed": 0, "new": 0, "pdf_links_found": 0,
               "detail_not_live_yet": 0, "downloaded": 0, "errors": []}

    listing = parse_listing(client.get(src["url"]).text, src["url"])
    summary["listed"] = len(listing)

    for item in listing:
        company = extract_company(item["title"])
        doc_id, is_new = upsert_document(
            conn, source_id=src["id"], url=item["url"], title=item["title"],
            doc_type=classify_doc_type(item["title"]), company=company,
            sector_hint=sector_hint(company), published_date=item["date"],
            meta={"extra_pdfs": item["extra_pdfs"]} if item["extra_pdfs"] else None)
        summary["new"] += is_new
    conn.commit()

    # Visit detail pages only for filings we don't have a PDF link for yet.
    pending = conn.execute(
        "SELECT id, url, sector_hint FROM documents WHERE source_id=? AND file_url IS NULL "
        "ORDER BY published_date DESC LIMIT ?", (src["id"], max_details)).fetchall()
    for doc in pending:
        try:
            pdf = find_pdf_on_detail(client.get(doc["url"]).text)
        except Blocked:
            raise
        except requests.HTTPError as e:
            # SEBI often lists a filing a day or two before its page goes live.
            if e.response is not None and e.response.status_code == 404:
                summary["detail_not_live_yet"] += 1
            else:
                summary["errors"].append(f"{doc['url']}: {e}")
            continue
        except Exception as e:  # one bad page shouldn't stop the run
            summary["errors"].append(f"{doc['url']}: {e}")
            continue
        if pdf:
            conn.execute("UPDATE documents SET file_url=? WHERE id=?", (pdf, doc["id"]))
            summary["pdf_links_found"] += 1
    conn.commit()

    if download_pdfs:
        summary["downloaded"] = _download_relevant(conn, client, src["id"], summary["errors"])
    return [summary]


def _download_with_resume(client: PoliteClient, url: str, tmp: Path, attempts: int = 5) -> None:
    """SEBI's server sometimes drops the connection halfway through a 10 MB PDF. That is a
    network hiccup, not a refusal, so retry a few times (slowly), continuing from the byte
    where it stopped. A real refusal (403/429) still raises Blocked and is never retried."""
    tmp.unlink(missing_ok=True)
    for attempt in range(1, attempts + 1):
        have = tmp.stat().st_size if tmp.exists() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        try:
            r = client.get(url, stream=True, headers=headers)
            mode = "ab" if have and r.status_code == 206 else "wb"   # 200 = server restarted the file
            with open(tmp, mode) as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
            return
        except (requests.exceptions.ChunkedEncodingError, requests.exceptions.ConnectionError,
                requests.exceptions.Timeout):
            if attempt == attempts:
                raise
            time.sleep(10 * attempt)


def download_document(conn, client: PoliteClient, doc_id: int) -> str:
    """Download one document's PDF into data/raw/<source>/ and return the local path."""
    row = conn.execute("SELECT id, source_id, file_url, local_path FROM documents WHERE id=?",
                       (doc_id,)).fetchone()
    if row is None or not row["file_url"]:
        raise ValueError(f"Document {doc_id} has no PDF link yet")
    if row["local_path"] and Path(row["local_path"]).exists():
        return row["local_path"]
    folder = RAW_DIR / row["source_id"]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{row['id']}_{row['file_url'].rsplit('/', 1)[-1].lower()}"
    tmp = path.with_suffix(".part")
    _download_with_resume(client, row["file_url"], tmp)
    tmp.replace(path)
    # Re-downloading (e.g. on a fresh GitHub runner) must not undo 'extracted' or 'skipped'.
    conn.execute("UPDATE documents SET local_path=?, status=CASE WHEN status='discovered' "
                 "THEN 'downloaded' ELSE status END WHERE id=?", (str(path), row["id"]))
    conn.commit()
    return str(path)


def _download_relevant(conn, client: PoliteClient, source_id: str, errors: list) -> int:
    rows = conn.execute(
        "SELECT id, file_url FROM documents WHERE source_id=? AND file_url IS NOT NULL "
        "AND local_path IS NULL AND (sector_hint LIKE '%fintech%' OR sector_hint LIKE '%d2c%')",
        (source_id,)).fetchall()
    n = 0
    for row in rows:
        try:
            download_document(conn, client, row["id"])
        except Blocked:
            raise
        except Exception as e:
            errors.append(f"download {row['file_url']}: {e}")
            continue
        n += 1
    return n
