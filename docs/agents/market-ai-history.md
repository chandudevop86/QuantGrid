# Market history adapter

Internal opt-in library, not a public endpoint. Uses an idle psycopg connection
to the existing PostgreSQL trading database with a dedicated SELECT-only role.
Grant only the columns selected by rag/market_history.py on market_candles,
signal_evaluation_events and paper_trades. Do not grant access to orders,
positions, users or credentials. Verify grants and revoke inherited write
privileges before use. No production grants are applied by this PR.

The adapter reads up to 60 completed stored NIFTY one-minute bars, 500 signal
evaluation events over 24 hours and 500 closed generic paper trades. It does
not fetch Dhan directly, include option ledger positions, or claim net-of-cost
PnL. Range extrema are candidate levels, not validated support/resistance.
Gaps, mixed feed provenance and session boundaries require further validation.
Signal event ingestion must already be enabled and migrated; empty results
do not prove absence of signals. No live trading changes.
