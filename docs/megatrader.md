# JARVIS MegaTrader — 100 research diagnostics

The existing MegaEmpire 12-slot paper fleet stays the execution authority.
MegaTrader is an additional read-only intelligence layer, not a new trader,
broker, capital allocator, or live deployment. It has no order submission,
broker write, strategy enable, or risk-override path.

After this branch is reviewed and installed on the paper host, restart JARVIS.
Ask "MegaTrader scorecard" or "MegaTrader execution desk." The voice tool
megatrader returns ten desk coverage counts or ten individual diagnostics.
The existing authenticated tool channel and allowlist remain in effect.

Ten desks contain ten deterministic checks each: market, macro, technical,
rotation, options, events, risk, execution, learning and governance.
megatrader.py is the registry, including units, comparison thresholds and
freshness budgets. Every result is pass, flag, unknown, stale or invalid.
Pass means only that the configured comparison was met; it conveys no trading
clearance or edge. Thresholds are illustrative, not calibrated or approved
risk settings. No automatic actions follow from this scorecard.

## Integration and data limitations

19 of 100 metric slots can be populated natively when existing JARVIS cached
market/fleet evidence is available: 10 market, five execution, four learning.
The market cache is delayed research; its data-through time is the existing
engine's estimated cutoff, NOT individual quote provenance. Allocation and
watchdog files provide only their own report evidence; they do not establish
broker reconciliation or runtime qualification. Older/future/invalid inputs
do not count as measured. All 81 remaining slots need additional validated
data adapters to populate in voice mode. The offline command accepts all 100
metrics in a JSON evidence file for research/testing.

Run:
    python megatrader.py evidence.json
    python -m unittest discover -s tests -p test_megatrader.py -v

Evidence is keyed by catalog metric, each entry is
{"value": 1.4, "observed_at": 1798761600, "source": "fixture", "unit": "ratio"}.
Timestamps are UTC Unix seconds supplied by a trusted local adapter. Unknown
metrics are rejected. This command evaluates supplied evidence, not its
authenticity. Do not load unverified data into a trading decision.

## Promotion boundary

1. Attach authenticated read-only macro/event, quotes/options, broker risk,
   rotation/backtest and governance adapters with explicit per-metric times.
2. Validate units against sources, prove no look-ahead and test failure modes;
   paper-shadow diagnostics with immutable snapshots.
3. Compare incremental results against the unmodified governor on at least
   30 consecutive paper sessions, including costs, drawdown, and zero broker
   reconciliation mismatches. Do not infer profitability from a passing check.
4. Review a separate execution integration only if paper evidence merits it.
   Existing risk controls and protective exits stay independent.

Rollback is to revert this branch's changes. Neither the current 12 bots nor
their order/risk/configuration settings change.
