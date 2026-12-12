"""Dark (transponder-off) transit INFERENCE for the Strait of Hormuz.

Method — read this before using any number from this module:

GFW's gap events record where a vessel stopped transmitting AIS
(offPosition) and where it reappeared (onPosition). A gap whose two
endpoints lie on OPPOSITE sides of the strait, with a duration and
implied speed consistent with a strait transit, is a CANDIDATE
INFERRED dark transit. It is an inference, never an observation: the
vessel may have transited dark, may have loitered dark near the
strait and crossed later in the same gap, or (rarely) the endpoints
may be identity-stitching artefacts — the duration / speed /
distance gates below exist to suppress the artefacts.

Coverage limits, stated plainly:
  - GFW is AIS-derived. A vessel that NEVER broadcasts, or broadcasts
    only a spoofed identity, produces no gap event and is invisible
    here. Counts from this module are a FLOOR on dark transits.
  - GFW gap-event "position" is the MIDPOINT of the gap (verified
    2026-12-12), so the census query uses a wide polygon (Gulf +
    Arabian Sea approaches) and all classification is client-side on
    the off/on endpoints.
  - The registry-hull pass (per-vessel queries) catches hulls whose
    gap midpoint falls outside the census polygon.

Rule (v1.1):
  sides: GULF  = 47.0 <= lon <= 56.45 and 23.5 <= lat <= 30.5
                 (lower bound added in QA: v1's open west edge
                 admitted a Red Sea reappearance — FRONT NEIDEN at
                 lon 43.7E — as 'gulf'; the Persian Gulf basin does
                 not extend there)
         OMAN  = lon >= 56.85 and 21.0 <= lat <= 28.5
         STRAIT= 56.45 < lon < 56.85 (either endpoint inside the
                 strait itself still counts, flagged)
  tiers: A = endpoints strictly GULF<->OMAN; B = one endpoint in the
         strait band (arrival at the strait proven, completion not)
  known sensitivity (measured, not silently retuned): the OMAN
  latitude bound (>= 21N) excludes a coherent 2026-03-12 cluster of
  support vessels that went dark at 19.5-21.0N and reappeared inside
  the Gulf — reported alongside the candidates as a labelled
  near-miss group.
  candidate: endpoints on opposite sides (GULF<->OMAN, or one
             endpoint STRAIT and the other across it)
  gates: 4h <= duration <= 120h; 2 <= implied speed <= 30 kn;
         distance >= 50 km
  direction: GULF->OMAN outbound, OMAN->GULF inbound
  class: LNG registry match (IMO/MMSI) > GFW identity geartype >
         event vessel type > unknown

Outputs (all labelled inferred):
  data/gfw/gap_events.parquet          every classified event
  data/gfw/dark_transit_candidates.parquet   candidates only
  logs/dark_transits_summary.json      counts by month/class/direction

Run: .venv/bin/python src/dark_transits.py [--start 2025-01-01]
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from gfw_corroboration import (IDENTITY_CACHE, gfw_request,  # noqa: E402
                               resolve_identity)
from collector import _norm_name, load_lng_registry  # noqa: E402

GAPS_DATASET = "public-global-gaps-events:latest"
IDENTITY_DATASET = "public-global-vessel-identity:latest"
OUT_DIR = ROOT / "data" / "gfw"
SUMMARY_FILE = ROOT / "logs" / "dark_transits_summary.json"
HULL_IDS_FILE = OUT_DIR / "hull_vessel_ids.json"

# Census polygon: midpoints of any Gulf <-> Arabian Sea gap land here.
CENSUS_POLY = {"type": "Polygon", "coordinates": [[
    [48.0, 19.0], [66.0, 19.0], [66.0, 31.0], [48.0, 31.0], [48.0, 19.0]]]}

WEST_LON, EAST_LON = 56.45, 56.85


def side_of(lat: float, lon: float) -> str:
    if 47.0 <= lon <= WEST_LON and 23.5 <= lat <= 30.5:
        return "gulf"
    if lon >= EAST_LON and 21.0 <= lat <= 28.5:
        return "oman"
    if WEST_LON < lon < EAST_LON and 24.0 <= lat <= 28.5:
        return "strait"
    return "other"


def classify_gap(off: dict, on: dict, duration_h: float,
                 speed_kn: float, distance_km: float) -> dict:
    """Pure classification of one gap event. Returns side labels, a
    candidate flag, direction, and the gate that failed (if any)."""
    s_off, s_on = side_of(off["lat"], off["lon"]), side_of(on["lat"],
                                                          on["lon"])
    out = {"side_off": s_off, "side_on": s_on, "candidate": False,
           "direction": None, "gate_failed": None}
    pair = {s_off, s_on}
    crosses = pair == {"gulf", "oman"} or (
        "strait" in pair and pair & {"gulf", "oman"})
    if not crosses:
        out["gate_failed"] = "endpoints_not_opposite_sides"
        return out
    if not (4 <= duration_h <= 120):
        out["gate_failed"] = "duration_out_of_range"
        return out
    if not (2 <= speed_kn <= 30):
        out["gate_failed"] = "implied_speed_out_of_range"
        return out
    if distance_km < 50:
        out["gate_failed"] = "distance_too_short"
        return out
    out["candidate"] = True
    out["direction"] = "outbound" if s_off in ("gulf", "strait") \
        and s_on == "oman" else "inbound" if s_on in ("gulf", "strait") \
        and s_off == "oman" else "outbound" if s_off == "gulf" else "inbound"
    return out


def month_slices(start: date, end: date):
    cur = start
    while cur <= end:
        nxt = (cur.replace(day=28) + timedelta(days=4)).replace(day=1)
        yield cur, min(nxt - timedelta(days=1), end)
        cur = nxt


def pull_events(body_extra: dict, start: date, end: date,
                monthly: bool = True) -> list[dict]:
    events, seen_ids = [], set()
    windows = month_slices(start, end) if monthly else [(start, end)]
    for w0, w1 in windows:
        offset, total = 0, None
        while total is None or offset < total:
            body = {"datasets": [GAPS_DATASET], "startDate": str(w0),
                    "endDate": str(w1), **body_extra}
            data = gfw_request(f"/v3/events?limit=100&offset={offset}",
                               body=body)
            total = data.get("total", 0)
            entries = data.get("entries", [])
            if not entries:
                break
            offset += len(entries)
            for e in entries:
                if e["id"] not in seen_ids:
                    seen_ids.add(e["id"])
                    events.append(e)
            if offset >= 20000:
                break
    return events


def vessel_class(ssvid: str, name: str | None, event_type: str | None,
                 registry, cache: dict) -> tuple[str, dict | None]:
    """(class, identity) with LNG registry match first."""
    if ssvid.isdigit() and int(ssvid) in registry.by_mmsi:
        return "lng_carrier", None
    identity = resolve_identity(ssvid, cache) if ssvid else None
    if identity and identity.get("imo") in registry.by_imo:
        return "lng_carrier", identity
    if identity and name:
        rec = registry.by_name.get(_norm_name(name))
        gt = identity.get("tonnage_gt") or 0
        if rec is not None and (identity.get("length_m") or 0) >= 150 \
                or (rec is not None and gt >= 80000):
            return "lng_carrier", identity
    if identity and "TANKER" in (identity.get("geartypes") or []):
        return "tanker", identity
    if identity and identity.get("geartypes"):
        return identity["geartypes"][0].lower(), identity
    return (event_type or "unknown").lower(), identity


def event_row(e: dict, registry, cache: dict, origin: str,
              forced_class: str | None = None) -> dict:
    gap = e.get("gap") or {}
    off = gap.get("offPosition") or {}
    on = gap.get("onPosition") or {}
    vessel = e.get("vessel") or {}
    dur = float(gap.get("durationHours") or 0)
    spd = float(gap.get("impliedSpeedKnots") or 0)
    dist = float(gap.get("distanceKm") or 0)
    cls = classify_gap(off, on, dur, spd, dist) if off and on else {
        "side_off": "other", "side_on": "other", "candidate": False,
        "direction": None, "gate_failed": "missing_endpoints"}
    # Identity resolution costs an API call per vessel: spend it only
    # where the class matters — candidates, and hull-pass events
    # (whose class is forced to lng_carrier by construction).
    if forced_class:
        vclass, identity = forced_class, None
    elif cls["candidate"]:
        vclass, identity = vessel_class(str(vessel.get("ssvid") or ""),
                                        vessel.get("name"),
                                        vessel.get("type"), registry, cache)
    else:
        vclass, identity = (vessel.get("type") or "unknown").lower(), None
    return {
        "event_id": e["id"], "origin": origin,
        "start": e.get("start"), "end": e.get("end"),
        "ssvid": vessel.get("ssvid"), "vessel_name": vessel.get("name"),
        "vessel_type_event": vessel.get("type"),
        "imo": (identity or {}).get("imo"),
        "identity_name": (identity or {}).get("name"),
        "vessel_class": vclass,
        "off_lat": off.get("lat"), "off_lon": off.get("lon"),
        "on_lat": on.get("lat"), "on_lon": on.get("lon"),
        "side_off": cls["side_off"], "side_on": cls["side_on"],
        "duration_h": dur, "implied_speed_kn": spd, "distance_km": dist,
        "intentional_disabling": gap.get("intentionalDisabling"),
        "candidate": cls["candidate"], "direction": cls["direction"],
        "tier": ("A" if cls["candidate"] and
                 {cls["side_off"], cls["side_on"]} == {"gulf", "oman"}
                 else "B" if cls["candidate"] else None),
        "gate_failed": cls["gate_failed"],
        "basis": "INFERRED from AIS gap endpoints (GFW gaps events); "
                 "not an observed transit",
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2025-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--skip-hulls", action="store_true")
    args = ap.parse_args()
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end) if args.end else date.today()

    registry = load_lng_registry()
    if registry is None:
        print("registry missing")
        return 1
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cache: dict = {}
    if IDENTITY_CACHE.exists():
        cache = json.loads(IDENTITY_CACHE.read_text())

    rows: list[dict] = []
    census = pull_events({"geometry": CENSUS_POLY}, start, end)
    print(f"census gap events: {len(census)}")
    for e in census:
        rows.append(event_row(e, registry, cache, "census"))

    if not args.skip_hulls:
        hull_ids: dict = {}
        if HULL_IDS_FILE.exists():
            hull_ids = json.loads(HULL_IDS_FILE.read_text())
        missing = [r for r in registry.by_imo.values()
                   if str(r["imo"]) not in hull_ids]
        for r in missing:
            q = urllib.parse.quote(str(r["imo"]))
            try:
                d = gfw_request(
                    f"/v3/vessels/search?query={q}&datasets[0]="
                    f"{urllib.parse.quote(IDENTITY_DATASET)}")
            except Exception:
                continue
            vid = None
            for entry in d.get("entries", []):
                for c in entry.get("combinedSourcesInfo", []):
                    vid = c.get("vesselId") or vid
            hull_ids[str(r["imo"])] = vid
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        HULL_IDS_FILE.write_text(json.dumps(hull_ids))
        have = {r["event_id"] for r in rows}
        n_hull_events = 0
        for imo, vid in hull_ids.items():
            if not vid:
                continue
            evs = pull_events({"vessels": [vid]}, start, end,
                              monthly=False)
            for e in evs:
                if e["id"] in have:
                    continue
                have.add(e["id"])
                rows.append(event_row(e, registry, cache, "registry_hull",
                                      forced_class="lng_carrier"))
                n_hull_events += 1
        print(f"registry-hull extra gap events: {n_hull_events}")

    IDENTITY_CACHE.write_text(json.dumps(cache))
    import pyarrow as pa
    import pyarrow.parquet as pq
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tbl = pa.Table.from_pylist(rows)
    pq.write_table(tbl, OUT_DIR / "gap_events.parquet")
    cand = [r for r in rows if r["candidate"]]
    pq.write_table(pa.Table.from_pylist(cand),
                   OUT_DIR / "dark_transit_candidates.parquet")

    from collections import Counter
    summary = {
        "generated_at": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc).isoformat(),
        "window": [str(start), str(end)],
        "basis": "INFERRED candidates from GFW AIS gap endpoints; "
                 "a floor on dark transits, never an observed count",
        "events_classified": len(rows),
        "candidates_total": len(cand),
        "candidates_by_class": dict(Counter(
            r["vessel_class"] for r in cand)),
        "candidates_by_direction": dict(Counter(
            r["direction"] for r in cand)),
        "candidates_by_month": dict(sorted(Counter(
            (r["start"] or "")[:7] for r in cand).items())),
        "gate_failures": dict(Counter(
            r["gate_failed"] for r in rows if r["gate_failed"])),
    }
    SUMMARY_FILE.write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
