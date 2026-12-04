"""UPI volume and value.

Two feeds:
1. data.gov.in API (automatic): yearly UPI totals from FY2016-17 plus a few months.
2. NPCI monthly table (manual inbox): NPCI blocks scripts, so a person downloads
   the table in a browser and saves it in data/inbox/npci_upi_monthly/. This
   collector reads every .csv / .xlsx file there.

Facts are stored with entity='UPI' and metrics:
  transaction_volume  (million transactions)
  transaction_value   (INR crore)
"""
from __future__ import annotations

import csv
import hashlib
import os
import re
from pathlib import Path

from ..config import INBOX_DIR, get_source
from ..db import upsert_document, upsert_fact
from ..http import PoliteClient
from ..periods import parse_period

# data.gov.in publishes this sample key for trying the API; it is capped at 10
# records per call. Set DATA_GOV_IN_KEY (free signup at data.gov.in) for real use.
SAMPLE_KEY = "579b464db66ec23bdd000001cdd3946e44ce4aad7209ff7b23ac571b"

VOLUME_UNIT = "million transactions"
VALUE_UNIT = "INR crore"


# ----------------------------------------------------------------- data.gov.in

def collect_datagovin(conn, client: PoliteClient) -> dict:
    src = get_source("datagovin_upi_yearly")
    key = os.environ.get("DATA_GOV_IN_KEY") or SAMPLE_KEY   # an unset GitHub secret arrives as ""
    rows, offset, title = [], 0, None
    while True:
        r = client.get(src["url"], params={"api-key": key, "format": "json",
                                           "limit": 10, "offset": offset})
        data = r.json()
        title = data.get("title", title)
        batch = data.get("records", [])
        rows.extend(batch)
        offset += len(batch)
        if not batch or offset >= int(data.get("total", 0)):
            break

    doc_id, _ = upsert_document(conn, source_id=src["id"], url=src["url"], title=title,
                                doc_type="DATASET", sector_hint="fintech",
                                status="extracted", meta={"records": len(rows)})
    changed, skipped = 0, []
    for row in rows:
        p = parse_period(row.get("_year"))
        if not p:
            skipped.append(row.get("_year"))
            continue
        period, ptype = p
        vol = row.get("volume__million_")
        val = row.get("value__rs__in_crore_")
        if vol is not None:
            changed += upsert_fact(conn, document_id=doc_id, entity="UPI", metric="transaction_volume",
                                   value=float(vol), unit=VOLUME_UNIT, period=period,
                                   period_type=ptype, method="api", raw=row)
        if val is not None:
            changed += upsert_fact(conn, document_id=doc_id, entity="UPI", metric="transaction_value",
                                   value=float(val), unit=VALUE_UNIT, period=period,
                                   period_type=ptype, method="api", raw=row)
    conn.commit()
    return {"feed": "data.gov.in", "records": len(rows), "facts_new_or_changed": changed,
            "unparsed_periods": skipped}


# ----------------------------------------------------------------- NPCI inbox

def _read_table(path: Path) -> list[list]:
    if path.suffix.lower() == ".csv":
        with open(path, newline="", encoding="utf-8-sig") as f:
            return [row for row in csv.reader(f)]
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb.worksheets[0]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    return []


def _to_number(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[,\s₹]", "", str(v))
    try:
        return float(s)
    except ValueError:
        return None


def _volume_multiplier(header: str) -> float | None:
    """Convert a volume column to millions based on its header."""
    h = header.lower()
    if "mn" in h or "million" in h:
        return 1.0
    if "lakh" in h:
        return 0.1
    if "crore" in h or re.search(r"\bcr\b", h):
        return 10.0
    if "bn" in h or "billion" in h:
        return 1000.0
    return None


def _value_multiplier(header: str) -> float | None:
    """Convert a value column to INR crore based on its header."""
    h = header.lower()
    if "crore" in h or re.search(r"\bcr\b", h):
        return 1.0
    if "lakh" in h:
        return 0.01
    if "mn" in h or "million" in h:
        return 0.1
    if "bn" in h or "billion" in h:
        return 100.0
    return None


def parse_npci_table(rows: list[list]) -> tuple[list[dict], list[str]]:
    """Find the header row (month / volume / value) and return parsed records + warnings."""
    warnings: list[str] = []
    for i, row in enumerate(rows[:20]):
        headers = [str(c or "").strip() for c in row]
        low = [h.lower() for h in headers]
        month_col = next((j for j, h in enumerate(low) if "month" in h), None)
        vol_col = next((j for j, h in enumerate(low) if "volume" in h), None)
        val_col = next((j for j, h in enumerate(low) if "value" in h), None)
        if month_col is None or (vol_col is None and val_col is None):
            continue
        vol_mult = _volume_multiplier(headers[vol_col]) if vol_col is not None else None
        val_mult = _value_multiplier(headers[val_col]) if val_col is not None else None
        if vol_col is not None and vol_mult is None:
            warnings.append(f"Volume column '{headers[vol_col]}' has no unit; assumed millions")
            vol_mult = 1.0
        if val_col is not None and val_mult is None:
            warnings.append(f"Value column '{headers[val_col]}' has no unit; assumed INR crore")
            val_mult = 1.0
        out = []
        for r in rows[i + 1:]:
            if month_col >= len(r):
                continue
            p = parse_period(r[month_col])
            if not p:
                continue
            rec = {"period": p[0], "period_type": p[1], "raw": [str(c) for c in r]}
            if vol_col is not None and vol_col < len(r):
                n = _to_number(r[vol_col])
                rec["volume"] = n * vol_mult if n is not None else None
            if val_col is not None and val_col < len(r):
                n = _to_number(r[val_col])
                rec["value"] = n * val_mult if n is not None else None
            out.append(rec)
        return out, warnings
    return [], ["No header row with 'Month' and 'Volume'/'Value' columns found"]


def collect_npci_inbox(conn) -> dict:
    src = get_source("npci_upi_monthly")
    inbox = INBOX_DIR / src["id"]
    inbox.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in inbox.iterdir() if p.suffix.lower() in (".csv", ".xlsx", ".xlsm"))
    summary = {"feed": "npci inbox", "folder": str(inbox), "files": len(files),
               "facts_new_or_changed": 0, "warnings": []}
    for path in files:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        records, warnings = parse_npci_table(_read_table(path))
        summary["warnings"] += [f"{path.name}: {w}" for w in warnings]
        if not records:
            continue
        doc_id, _ = upsert_document(conn, source_id=src["id"], url=f"inbox://{src['id']}/{digest}",
                                    title=f"NPCI UPI statistics ({path.name})", doc_type="DATASET",
                                    sector_hint="fintech", local_path=str(path), status="extracted",
                                    meta={"file": path.name, "rows": len(records)})
        for rec in records:
            for metric, key, unit in (("transaction_volume", "volume", VOLUME_UNIT),
                                      ("transaction_value", "value", VALUE_UNIT)):
                if rec.get(key) is not None:
                    summary["facts_new_or_changed"] += upsert_fact(
                        conn, document_id=doc_id, entity="UPI", metric=metric, value=rec[key],
                        unit=unit, period=rec["period"], period_type=rec["period_type"],
                        method="parser", page=path.name, raw=rec["raw"])
    conn.commit()
    return summary


def run(conn, client: PoliteClient) -> list[dict]:
    """Both feeds run even if one fails. data.gov.in refuses connections from outside India
    (e.g. GitHub's US servers), so this collector is meant to run on a machine in India."""
    out = []
    for feed in (lambda: collect_datagovin(conn, client), lambda: collect_npci_inbox(conn)):
        try:
            out.append(feed())
        except Exception as e:
            out.append({"error": f"{type(e).__name__}: {e}"})
    if all("error" in part for part in out):
        raise RuntimeError("; ".join(part["error"] for part in out))
    return out
