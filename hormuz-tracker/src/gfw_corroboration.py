"""Global Fishing Watch berth corroboration for the LNG registry.

The live collector's berth poller is blind: Open Waters' upstreams
return zero vessels for the Qatari coast (verified repeatedly since
2026-11-15), so Ras Laffan / Das Island corroboration cannot come from
that feed. GFW's Events API carries satellite+terrestrial AIS port
visits at days-scale latency — retrospective, anchorage-level
corroboration:

  - a registry hull whose port-visit event touches a watched terminal
    anchorage inside the trailing window is logged as corroborated
    (logs/gfw_corroboration.jsonl) — evidence the hull called there,
    NOT a berthing timestamp: GFW port-visit events span port-to-port,
    so the record is window-level;
  - an unmatched tanker-type hull of LNG-carrier size at a watched
    terminal is logged as a registry candidate
    (logs/lng_candidates.jsonl, signal "gfw_port_visit") — never
    auto-classified, same rule as every other candidate path.

Auth: the registered connection custom.globalfishingwatch via the
dynamic-credentials surrogate (same pattern as the connector helper
bin/gfw_get.py); the gateway is behind Cloudflare, so a browser
User-Agent is mandatory. Non-commercial use; attribution to Global
Fishing Watch is required in anything published from this data.

Run: .venv/bin/python src/gfw_corroboration.py [--days 30]
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request, read_response_body

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
import collector as _collector  # noqa: E402  (import applies geo.json)
from collector import _norm_name, load_lng_registry  # noqa: E402

HOST = "gateway.api.globalfishingwatch.org"
CONNECTION = "custom.globalfishingwatch"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
EVENTS_DATASET = "public-global-port-visits-events:latest"
IDENTITY_DATASET = "public-global-vessel-identity:latest"

CORROB_LOG = ROOT / "logs" / "gfw_corroboration.jsonl"
CANDIDATES_LOG = ROOT / "logs" / "lng_candidates.jsonl"
STATUS_FILE = ROOT / "logs" / "gfw_status.json"
STATE_DIR = ROOT / "data" / "gfw"
SEEN_FILE = STATE_DIR / "seen_visits.json"
IDENTITY_CACHE = STATE_DIR / "identity_cache.json"

# Anchorage ids pinned from observed GFW events (2026-12-12). Terminal
# assignment prefers an anchorage-id match; otherwise it falls back to
# the event position inside the terminal's geo.json box. New ids seen
# in a watched box are recorded in the status file so this table can
# be extended from evidence.
KNOWN_ANCHORAGES = {"qat-raslaffan": "Ras Laffan",
                    "are-dasisland": "Das Island"}


def gfw_request(path: str, body: dict | None = None) -> dict:
    url = f"https://{HOST}{path}"
    headers = {"Accept": "application/json", "User-Agent": UA}
    data = None
    method = "GET"
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
        method = "POST"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method=method)
    add_surrogate_to_request(req, CONNECTION, entry_name="access_token",
                             allowed_hosts=[HOST])
    with urllib.request.urlopen(req, timeout=90) as resp:
        return json.loads(read_response_body(resp).decode("utf-8",
                                                          "replace"))


def polygon_for(bbox, pad: float = 0.15) -> dict:
    lat0, lon0, lat1, lon1 = bbox
    ring = [[lon0 - pad, lat0 - pad], [lon1 + pad, lat0 - pad],
            [lon1 + pad, lat1 + pad], [lon0 - pad, lat1 + pad],
            [lon0 - pad, lat0 - pad]]
    return {"type": "Polygon", "coordinates": [ring]}


def event_anchorages(event: dict) -> list[dict]:
    pv = event.get("port_visit") or {}
    out = []
    for key in ("startAnchorage", "intermediateAnchorage", "endAnchorage"):
        a = pv.get(key)
        if a:
            out.append(a)
    return out


def assign_terminal(event: dict, terminals: list[dict]) -> str | None:
    """Terminal name for an event, or None if it is not one of ours."""
    for a in event_anchorages(event):
        if a.get("id") in KNOWN_ANCHORAGES:
            return KNOWN_ANCHORAGES[a["id"]]
    pos = event.get("position") or {}
    lat, lon = pos.get("lat"), pos.get("lon")
    if lat is None or lon is None:
        return None
    for t in terminals:
        lat0, lon0, lat1, lon1 = t["bbox"]
        if lat0 <= lat <= lat1 and lon0 <= lon <= lon1:
            return t["name"]
    return None


def is_lng_sized(identity: dict | None) -> bool:
    """Size gate for name matches and candidates: LNG carriers are big.
    Length >= 150 m when known, else gross tonnage >= 80,000 (the
    rejected 'Mesaieed' name record carried GT 57,243)."""
    if not identity:
        return False
    length = identity.get("length_m")
    if length:
        return length >= 150
    gt = identity.get("tonnage_gt")
    return bool(gt and gt >= 80000)


def resolve_identity(ssvid: str, cache: dict) -> dict | None:
    """GFW vessel identity for an MMSI, cached on disk across runs."""
    if ssvid in cache:
        return cache[ssvid]
    q = urllib.parse.quote(ssvid)
    try:
        data = gfw_request(
            f"/v3/vessels/search?query={q}"
            f"&datasets[0]={urllib.parse.quote(IDENTITY_DATASET)}")
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return None
    ident = None
    for entry in data.get("entries", []):
        for rec in entry.get("registryInfo", []):
            if str(rec.get("ssvid")) == str(ssvid):
                ident = {
                    "name": rec.get("shipname"),
                    "imo": int(rec["imo"]) if rec.get("imo") else None,
                    "mmsi": int(ssvid),
                    "flag": rec.get("flag"),
                    "tonnage_gt": rec.get("tonnageGt"),
                    "length_m": rec.get("lengthM"),
                    "geartypes": rec.get("geartypes") or [],
                }
                break
        if ident:
            break
    cache[ssvid] = ident
    return ident


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    args = ap.parse_args()

    geo = _collector.GEO
    terminals = [t for t in geo["terminals"]
                 if t.get("role") == "liquefaction"]
    registry = load_lng_registry()
    if registry is None:
        print("registry missing — run src/build_lng_registry.py first")
        return 1

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    if SEEN_FILE.exists():
        seen = set(json.loads(SEEN_FILE.read_text()))
    cache: dict = {}
    if IDENTITY_CACHE.exists():
        cache = json.loads(IDENTITY_CACHE.read_text())
    known_candidate_keys: set[tuple] = set()
    if CANDIDATES_LOG.exists():
        for line in CANDIDATES_LOG.read_text().splitlines():
            try:
                d = json.loads(line)
                known_candidate_keys.add(
                    (d.get("mmsi"), d.get("terminal") or d.get("destination")))
            except json.JSONDecodeError:
                continue

    end = datetime.now(timezone.utc).date()
    start = end - timedelta(days=args.days)
    summary = {"ran_at": datetime.now(timezone.utc).isoformat(),
               "window": [str(start), str(end)], "events_seen": 0,
               "terminals": {}, "corroborated_new": 0,
               "candidates_new": 0, "anchorage_ids_seen": {}}
    corrob_f = open(CORROB_LOG, "a")
    cand_f = open(CANDIDATES_LOG, "a")
    try:
        for t in terminals:
            body = {"datasets": [EVENTS_DATASET],
                    "startDate": str(start), "endDate": str(end),
                    "geometry": polygon_for(t["bbox"])}
            offset, total = 0, None
            t_counts = {"events": 0, "corroborated": 0, "candidates": 0}
            while total is None or offset < total:
                data = gfw_request(
                    f"/v3/events?limit=50&offset={offset}", body=body)
                total = data.get("total", 0)
                entries = data.get("entries", [])
                if not entries:
                    break
                offset += len(entries)
                summary["events_seen"] += len(entries)
                t_counts["events"] += len(entries)
                for event in entries:
                    for a in event_anchorages(event):
                        aid = a.get("id")
                        if aid:
                            summary["anchorage_ids_seen"][aid] = \
                                summary["anchorage_ids_seen"].get(aid, 0) + 1
                    term = assign_terminal(event, terminals)
                    if term != t["name"]:
                        continue
                    pv = event.get("port_visit") or {}
                    visit_id = pv.get("visitId") or event.get("id")
                    if visit_id in seen:
                        continue
                    vessel = event.get("vessel") or {}
                    ssvid = str(vessel.get("ssvid") or "")
                    name = vessel.get("name")
                    identity = resolve_identity(ssvid, cache) if ssvid \
                        else None
                    # Registry match, priority IMO > MMSI > guarded name
                    # (same discipline as the live collector).
                    rec = None
                    match_key = None
                    imo = (identity or {}).get("imo")
                    if imo and imo in registry.by_imo:
                        rec, match_key = registry.by_imo[imo], "imo"
                    elif ssvid.isdigit() and int(ssvid) in registry.by_mmsi:
                        rec = registry.by_mmsi[int(ssvid)]
                        match_key = "mmsi"
                    else:
                        cand_name = name or (identity or {}).get("name")
                        if cand_name:
                            r = registry.by_name.get(_norm_name(cand_name))
                            if r is not None and is_lng_sized(identity):
                                rec, match_key = r, "name"
                    base = {
                        "ts": summary["ran_at"], "terminal": term,
                        "visit_id": visit_id,
                        "event_start": event.get("start"),
                        "event_end": event.get("end"),
                        "confidence": pv.get("confidence"),
                        "anchorages": [a.get("id")
                                       for a in event_anchorages(event)],
                        "vessel_name": name or (identity or {}).get("name"),
                        "mmsi": int(ssvid) if ssvid.isdigit() else None,
                        "imo": imo,
                        "source": "global fishing watch port visits "
                                  "(non-commercial, CC BY-NC 4.0)",
                    }
                    if rec is not None:
                        base.update({
                            "registry_name": rec["name"],
                            "capacity_class": rec["capacity_class"],
                            "capacity_m3": rec["capacity_m3"],
                            "match_key": match_key,
                        })
                        corrob_f.write(json.dumps(base) + "\n")
                        seen.add(visit_id)
                        t_counts["corroborated"] += 1
                        summary["corroborated_new"] += 1
                    elif identity and "TANKER" in identity["geartypes"] \
                            and is_lng_sized(identity):
                        key = (base["mmsi"], term)
                        if key not in known_candidate_keys:
                            base.update({
                                "signal": "gfw_port_visit",
                                "candidate_name": identity["name"],
                                "candidate_imo": identity["imo"],
                                "tonnage_gt": identity["tonnage_gt"],
                                "note": "unmatched tanker of LNG-carrier "
                                        "size at an LNG load terminal "
                                        "(GFW) — registry candidate only, "
                                        "never auto-classified",
                            })
                            cand_f.write(json.dumps(base) + "\n")
                            known_candidate_keys.add(key)
                            t_counts["candidates"] += 1
                            summary["candidates_new"] += 1
                        seen.add(visit_id)
                    else:
                        seen.add(visit_id)
                if offset >= 2000:  # runaway guard
                    break
            summary["terminals"][t["name"]] = t_counts
    finally:
        corrob_f.close()
        cand_f.close()
    SEEN_FILE.write_text(json.dumps(sorted(seen)))
    IDENTITY_CACHE.write_text(json.dumps(cache))
    STATUS_FILE.write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
