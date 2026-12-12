"""Archive a CME settlements browser capture into the lake.

CME blocks scripted egress from this environment (HTTP 403 domain-wide,
verified 2026-11-15), so capture runs through Arjun's Chrome: a browser
task transcribes the settlements pages into the block format documented
in khriss_data.cme, and this script parses, validates, and archives it.

Usage:
    python pull_cme_settlements.py --capture-file /path/to/capture.md

Exit codes: 0 = every block archived (warnings allowed, printed);
2 = parse failure (no blocks parsed) or at least one block REFUSED by
the curve-shape check (front-month move > 25% day-over-day, or fewer
than 30 distinct settles) — refused blocks are not archived, pending
re-capture; clean blocks in the same file are still archived.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared"))

from khriss_data.cme import (  # noqa: E402
    parse_capture, validate_block, archive_blocks, load_archive,
    prior_front, shape_flags,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--capture-file", required=True)
    args = ap.parse_args()

    text = Path(args.capture_file).read_text()
    try:
        blocks = parse_capture(text)
    except ValueError as e:
        print(f"CME capture refused: {e}")
        return 2

    archive = load_archive()
    accepted: list = []
    refused: list[str] = []
    for b in blocks:
        flags = shape_flags(b, prior_front(archive, b.product, b.trade_date))
        if flags:
            refused += flags
        else:
            accepted.append(b)

    all_warns: list[str] = []
    for b in accepted:
        all_warns += validate_block(b)
    if accepted:
        merged = archive_blocks(accepted)
        total = len(merged)
    else:
        total = len(archive) if archive is not None else 0

    for b in accepted:
        front = b.rows.sort_values("contract_date").iloc[0]
        print(f"{b.product} {b.trade_date}: {len(b.rows)} months, front "
              f"{front['contract_month']} settle {front['settle']} {front['unit']}")
    for w in all_warns:
        print(f"WARN: {w}")
    for f in refused:
        print(f"REFUSED: {f}")
    print(f"archive rows total: {total}")
    return 2 if refused else 0


if __name__ == "__main__":
    raise SystemExit(main())
