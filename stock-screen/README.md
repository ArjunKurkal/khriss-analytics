# Stock Screen — high-growth value at a discount

A daily screen of US-listed large caps looking for high-upside value on
first principles: strong forward growth, a forward valuation that does
not overpay for that growth, a price below trend (market offering a
discount), and a balance sheet that is not a risk. Refined criteria,
first run 2026-12-12.

## Universe

S&P 500 + Nasdaq-100 constituents (Wikipedia), deduped; market cap
≥ $10B. ASML and MELI are non-US-domiciled but NYSE/Nasdaq-listed,
which satisfies "listed in the US".

## Criteria (all must hold; consensus estimates throughout)

1. **Forward PEG < 2.5** — forward P/E (Yahoo `forwardPE`) divided by
   next-year consensus EPS growth in %. Trailing PEG is not used.
2. **EPS growth, next year > 25%** — analyst consensus, `+1y` row of
   Yahoo's earnings estimates.
3. **Revenue growth, next year > 25%** — analyst consensus, `+1y` row
   of Yahoo's revenue estimates.
4. **Price below the 200-day moving average.**
5. **Net debt / EBITDA < 3.0** — (total debt − total cash) / EBITDA.
   Net-cash companies (negative net debt) pass automatically. EBITDA
   falls back to the annual income statement (`EBITDA`, then
   `Normalized EBITDA`) when the headline field is absent.
6. **Trailing revenue growth > 15%** — last completed fiscal year vs
   the year before (annual income statement).
7. **Trailing earnings growth > 15%, with a one-year profitability
   gate** — the last completed fiscal year must be profitable; a
   swing from a prior-year loss to a current-year profit passes the
   growth test. Implemented as net income growth (the statement pull
   carries no per-share row). Criteria 6–7 added 2026-12-12 (v3).

## Incomplete-data rule

A stock missing any field is not dropped on the first pass. The runner
(`run_screen.py`) paces its pulls to avoid Yahoo rate limits, runs
targeted re-pull rounds for tickers with gaps, then tries fallback
sources (statements, fast_info, fresh-session retry). Only a field that
stays missing after all of that drops the stock, logged by field in
`results/dropped-YYYY-MM-DD.csv`. EBITDA ≤ 0 is treated as incomplete
(the leverage ratio is undefined). Note: Yahoo publishes no EBITDA for
most banks/insurers, so financials are systematically dropped by this
rule — acceptable, since net debt/EBITDA is not a meaningful solvency
measure for them anyway.

## Rankings

Two rankings of each day's qualifiers, recorded in `history.csv`. The
screen is a production process: every daily run is rebuilt from first
principles on raw data pulled that morning — no cached fundamentals,
no carried-forward values or rankings.

- **quality_rank** — by the fixed quality score computed in
  `run_screen.py` (v3.1, 2026-12-12): a 0–100 blend on absolute
  anchors (not within-set percentiles, so scores are comparable
  across days) — profitability 30 (operating margin, FCF margin,
  gross margin), growth 25 (half forward, half trailing), value 25
  (forward PEG on a log scale, discount to the 200DMA), balance
  sheet 20 (net debt/EBITDA). Top 10, or fewer when fewer than 10
  stocks qualify.
- **upside_rank** — by 5-year most ambitious upside case: bull-case
  magnitude if execution goes right. A judgment ranking (a scenario
  assessment, not a statistic), with a one-line driver per name in
  the morning brief. Top 10, or fewer when fewer than 10 stocks
  qualify.

The qualifier count will expand and contract over time as prices,
estimates, and balance sheets move; a short list is a valid output,
not an error.

(The 2026-12-12 first entry also carries a `durability_rank` column
from the initial three-ranking design; from 2026-12-13 onward only
`quality_rank` and `upside_rank` are produced and that column is left
blank.)

## Files

- `history.csv` — one row per qualifier per day: date, ticker, the
  criterion values, the quality and upside ranks, top-10 flags. Built
  for tracking the list's progression and later backtesting.
- Runner and dated outputs live outside this folder
  (`~/workspace/stock-screen/run_screen.py`,
  `~/workspace/stock-screen/results/`).

## Caveats

- Yahoo Finance data as returned at run time; its estimate and PEG
  conventions differ from Bloomberg/FactSet, so counts will not match
  other vendors exactly. Yahoo class-level estimate data can be
  internally inconsistent (e.g. GOOG vs GOOGL).
- Knife-edge names (e.g. a qualifier passing revenue growth at
  +25.0%) will churn in and out on routine analyst revisions.
- Yahoo rate-limits aggressively; the runner's pacing and re-pull
  rounds are load-bearing, not optional.
