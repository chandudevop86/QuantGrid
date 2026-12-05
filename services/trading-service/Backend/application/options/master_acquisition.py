"""Acquire an unapproved Dhan CSV candidate. Never publish trusted files."""
import csv
import io
import json
import hashlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import requests

URL = "https://images.dhan.co/api-data/api-scrip-master-detailed.csv"
MAX_BYTES = 128 * 1024 * 1024
IST = timezone(timedelta(hours=5, minutes=30))
FIELDS = {"EXCH_ID", "SEGMENT", "SECURITY_ID", "INSTRUMENT", "UNDERLYING_SYMBOL",
          "SM_EXPIRY_DATE", "STRIKE_PRICE", "OPTION_TYPE", "LOT_SIZE"}


def download_candidate():
    with requests.Session() as session:
        session.trust_env = False
        with session.get(URL, stream=True, timeout=(5, 20), allow_redirects=False) as response:
            if response.status_code != 200:
                raise ValueError("master download failed")
            data = bytearray()
            for chunk in response.iter_content(65536):
                data.extend(chunk)
                if len(data) > MAX_BYTES:
                    raise ValueError("master download too large")
    return normalize_candidate(bytes(data))


def normalize_candidate(raw):
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_BYTES:
        raise ValueError("invalid master size")
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    if not reader.fieldnames or not FIELDS.issubset(reader.fieldnames) or len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise ValueError("unsupported master schema")
    today = datetime.now(IST).date()
    rows = []
    seen = set()
    for row in reader:
        if None in row or any(v is None for v in row.values()):
            raise ValueError("malformed master row")
        if (row["EXCH_ID"], row["SEGMENT"], row["INSTRUMENT"], row["UNDERLYING_SYMBOL"]) != ("NSE", "D", "OPTIDX", "NIFTY"):
            continue
        security = row["SECURITY_ID"]
        side = row["OPTION_TYPE"]
        try:
            expiry = datetime.fromisoformat(row["SM_EXPIRY_DATE"]).date()
            strike = Decimal(row["STRIKE_PRICE"])
            lot = Decimal(row["LOT_SIZE"])
            if (not strike.is_finite() or not 0 < strike <= 1000000
                    or not lot.is_finite() or not 0 < lot <= 100000
                    or lot != lot.to_integral_value()):
                raise ValueError("invalid contract numeric fields")
        except (InvalidOperation, ValueError, OverflowError):
            raise ValueError("invalid contract fields") from None
        if not security.isascii() or not security.isdigit() or not 0 < int(security) or len(security) > 20 or side not in ("CE", "PE"):
            raise ValueError("invalid contract identity")
        if security in seen:
            raise ValueError("duplicate contract ID")
        seen.add(security)
        if expiry >= today:
            rows.append(dict(security_id=security, underlying="NIFTY", segment="NSE_FNO",
                             expiry=expiry.isoformat(), strike=float(strike), side=side, lot_size=int(lot)))
    if {row["side"] for row in rows} != {"CE", "PE"}:
        raise ValueError("incomplete NIFTY master")
    rows.sort(key=lambda row: row["security_id"])
    canonical = json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    return {"rows": rows, "candidate_sha256": hashlib.sha256(canonical).hexdigest(),
            "acquired_date": today.isoformat(), "approved": False}
