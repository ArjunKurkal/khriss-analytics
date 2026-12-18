"""Pull IMF PortWatch daily series into the local data lake (Parquet).

Sources (public ArcGIS REST, no auth; metered anonymous quota since
~2026-12-09 — pulls are incremental by default, --full for a complete
re-pull; see query_all for the quota behaviour):
  * Daily_Chokepoints_Data - Strait of Hormuz (portid='chokepoint6'),
    full history. Fields are counts by 5 vessel classes + DWT capacity.
    NO direction, NO crude/products split, NO gas carriers (see audit).
  * Daily_Ports_Data - daily port calls + import/export tonnage by the
    same 5 classes, for the Gulf validation ports in PORTS below.

Fetches go through curl: urllib via this VM's egress proxy truncates
chunked responses at exactly 32 KiB (observed 2026-11-15).

Usage: .venv/bin/python src/pull_portwatch.py
Writes:
  data/portwatch/chokepoint_hormuz.parquet
  data/portwatch/ports.parquet
  data/portwatch/pull_meta.json
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

PROJECT = Path(__file__).resolve().parent.parent
OUT = PROJECT / "data" / "portwatch"
HOST = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services"

# Validation ports: Gulf load ports inside the strait + Fujairah
# (outside the strait = bypass control). Ras Tanura / Ras Laffan ids are
# resolved by exact-name query at pull time (see resolve_port).
PORT_NAMES = ["Ras Tanura", "Ras Laffan", "Jebel Ali", "Fujairah",
              "Jubail", "Mina Al Ahmadi", "Basrah Oil Terminal",
              "Khor Fakkan"]


def fetch_json(url: str) -> dict:
    out = subprocess.run(["curl", "-s", "--max-time", "120", url],
                         capture_output=True, timeout=150, check=True)
    return json.loads(out.stdout)


def query_all(service: str, where: str, fields: str) -> list[dict]:
    """Page through an ArcGIS query (2000-row pages; sorted locally).

    Since ~2026-12-09 the PortWatch services sit behind a metered
    anonymous quota (6,000 request units/min, shared globally): when
    the pool is exhausted, anonymous queries are refused with 499
    'Token Required' or 429 quota errors, while cheap calls (counts,
    layer metadata) still pass. The service stays public (portal item
    access=public) — the remedy is frugality + patience, not a token:
    incremental pulls (see main) and a retry that waits out the
    per-minute quota window on 499/429.
    """
    import time
    rows: list[dict] = []
    offset = 0
    while True:
        from urllib.parse import urlencode
        params = {"where": where, "outFields": fields,
                  "resultOffset": offset,
                  "resultRecordCount": 2000, "f": "json"}
        url = f"{HOST}/{service}/FeatureServer/0/query?{urlencode(params)}"
        for attempt in range(12):
            data = fetch_json(url)
            err = data.get("error") or {}
            if err.get("code") not in (499, 429):
                break
            print(f"  quota refusal ({err.get('code')}) on {service} "
                  f"page offset {offset}; waiting 65 s "
                  f"(attempt {attempt + 1}/12)")
            time.sleep(65)
        if "error" in data:
            raise RuntimeError(f"ArcGIS error for {service}: {data['error']}")
        feats = data.get("features", [])
        rows.extend(f["attributes"] for f in feats)
        if not data.get("exceededTransferLimit") or not feats:
            return rows
        offset += len(feats)


def resolve_port(name: str) -> tuple[str, str] | None:
    """Exact portname match in Daily_Ports_Data (distinct values)."""
    from urllib.parse import urlencode
    params = {"where": f"portname = '{name}'",
              "outFields": "portid,portname,country",
              "returnDistinctValues": "true", "f": "json"}
    url = f"{HOST}/Daily_Ports_Data/FeatureServer/0/query?{urlencode(params)}"
    data = fetch_json(url)
    feats = data.get("features", [])
    if not feats:
        return None
    a = feats[0]["attributes"]
    return a["portid"], a["country"]


def ms_to_date(v) -> str:
    """ArcGIS returns this service's date as epoch ms in some queries and
    as an ISO string in others; accept both."""
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v / 1000, timezone.utc).strftime("%Y-%m-%d")
    s = str(v)
    return s[:10]


def load_existing(path: Path) -> list[dict]:
    return pq.read_table(path).to_pylist() if path.exists() else []


def merge_rows(existing: list[dict], new: list[dict],
               key_fields: tuple[str, ...]) -> list[dict]:
    """New rows win on key collision (PortWatch revises recent days)."""
    by_key = {tuple(r[k] for k in key_fields): r for r in existing}
    for r in new:
        by_key[tuple(r[k] for k in key_fields)] = r
    return sorted(by_key.values(), key=lambda r: r["date"])


def since_clause(existing: list[dict], full: bool) -> str:
    """Incremental window: re-pull from 13 days before the last stored
    date (revision overlap), as an epoch-ms date filter. Empty string
    for a full pull. Slice-level by design — the metered anonymous
    quota (see query_all) makes full-history pulls the expensive
    failure mode that triggered the 499s."""
    if full or not existing:
        return ""
    from datetime import timedelta
    last = max(r["date"] for r in existing)
    since = datetime.fromisoformat(last) - timedelta(days=13)
    # Hosted ArcGIS rejects epoch-ms numeric comparisons on date
    # fields (400 'Invalid query parameters', verified 2026-12-16);
    # the timestamp literal form is the accepted syntax.
    return f" AND date >= timestamp '{since:%Y-%m-%d} 00:00:00'"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    full = "--full" in sys.argv
    meta: dict = {"pulled_at": datetime.now(timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"), "mode": "full" if full else "incremental"}
    prev_meta = {}
    if (OUT / "pull_meta.json").exists():
        prev_meta = json.loads((OUT / "pull_meta.json").read_text())

    # --- Chokepoint series -------------------------------------------------
    fields = ("date,year,month,day,portid,portname,n_container,n_dry_bulk,"
              "n_general_cargo,n_roro,n_tanker,n_cargo,n_total,"
              "capacity_container,capacity_dry_bulk,capacity_general_cargo,"
              "capacity_roro,capacity_tanker,capacity_cargo,capacity")
    existing = load_existing(OUT / "chokepoint_hormuz.parquet")
    rows = query_all("Daily_Chokepoints_Data",
                     "portid='chokepoint6'" + since_clause(existing, full),
                     fields)
    for r in rows:
        r["date"] = ms_to_date(r["date"])
    merged = merge_rows(existing, rows, ("portid", "date"))
    table = pa.table({k: [r[k] for r in merged] for k in merged[0].keys()})
    pq.write_table(table, OUT / "chokepoint_hormuz.parquet")
    meta["chokepoint"] = {"rows": len(merged), "first": merged[0]["date"],
                          "last": merged[-1]["date"],
                          "fetched": len(rows)}
    print(f"chokepoint: {len(merged)} rows "
          f"{merged[0]['date']}..{merged[-1]['date']} "
          f"(fetched {len(rows)})")

    # --- Ports --------------------------------------------------------------
    pfields = ("date,portid,portname,country,portcalls_container,"
               "portcalls_dry_bulk,portcalls_general_cargo,portcalls_roro,"
               "portcalls_tanker,portcalls,export_tanker,export_container,"
               "export_dry_bulk,export,import_tanker,import")
    existing_ports = load_existing(OUT / "ports.parquet")
    by_port: dict[str, list[dict]] = {}
    for r in existing_ports:
        by_port.setdefault(r["portid"], []).append(r)
    all_ports: list[dict] = []
    meta["ports"] = {}
    for name in PORT_NAMES:
        cached = (prev_meta.get("ports") or {}).get(name)
        if isinstance(cached, dict) and cached.get("portid"):
            portid, country = cached["portid"], cached["country"]
        else:
            resolved = resolve_port(name)
            if not resolved:
                meta["ports"][name] = "NOT FOUND by exact name"
                print(f"port {name}: NOT FOUND")
                continue
            portid, country = resolved
        pexisting = by_port.get(portid, [])
        prows = query_all("Daily_Ports_Data",
                          f"portid='{portid}'"
                          + since_clause(pexisting, full), pfields)
        for r in prows:
            r["date"] = ms_to_date(r["date"])
        pmerged = merge_rows(pexisting, prows, ("portid", "date"))
        all_ports.extend(pmerged)
        meta["ports"][name] = {"portid": portid, "country": country,
                               "rows": len(pmerged),
                               "first": pmerged[0]["date"] if pmerged else None,
                               "last": pmerged[-1]["date"] if pmerged else None,
                               "fetched": len(prows)}
        print(f"port {name} ({portid}, {country}): {len(pmerged)} rows "
              f"(fetched {len(prows)})")
    if all_ports:
        keys = list(all_ports[0].keys())
        table = pa.table({k: [r.get(k) for r in all_ports] for k in keys})
        pq.write_table(table, OUT / "ports.parquet")

    (OUT / "pull_meta.json").write_text(json.dumps(meta, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
