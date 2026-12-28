# Order Flow V1 — paper-only implementation plan

## Scope
This first slice adds deterministic, read-only analytics over already-normalized bid/ask depth snapshots. It does not connect to Dhan, infer participant identity, claim spoofing, calculate absorption without executed trades, create CE/PE signals, or submit orders.

## Safety contract
- Reject naive, stale, future, missing, malformed, crossed and locked depth.
- Emit analytics only; `trade_signal` is always `NO_TRADE`.
- Displayed liquidity reductions are observations, not proof of cancellation or spoofing.
- Absorption requires time-aligned executed trade data and price response.
- Keep all downstream paper execution behind the existing QuantGrid risk gate and kill switch.
- Live execution remains disabled.

## V1 sequence
1. Pure depth normalization and validation.
2. Top-N order-book imbalance.
3. Relative displayed-liquidity wall flags.
4. Snapshot-to-snapshot displayed-liquidity reduction alerts.
5. Deterministic unit tests.
6. Later: verify Dhan feed entitlement/schema and adapter behavior before any live data integration.
7. Later: integrate dashboard and paper-only signal research after independent review.

## Validation
Run from repository root:
```bash
python -m pytest services/tests/test_order_flow.py -q
```

This change is a research primitive, not a trading strategy and not evidence of profitability.
