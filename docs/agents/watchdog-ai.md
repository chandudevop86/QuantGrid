# Opt-in host AI monitoring

Existing systemd watchdog invokes the bounded one-shot monitor when
QUANTGRID_AI_MONITOR_ENABLED=true. Configure in /etc/quantgrid/watchdog.env
(mode 0600): QUANTGRID_AI_READ_DATABASE_URL (dedicated SELECT-only role),
QUANTGRID_OPTION_PAPER_LEDGER (existing absolute path), QUANTGRID_NSE_HOLIDAYS
(comma-separated dates), QUANTGRID_TELEGRAM_BOT_TOKEN and
QUANTGRID_TELEGRAM_CHAT_ID. Install psycopg in /root/venv separately.
Never reuse trading credentials. No configuration is enabled by this change.
Market checks run weekdays 09:35–15:30 IST excluding configured holidays;
option ledger checks run throughout the day. Special sessions are not supported.
Telegram sends failure transitions and recovery, not raw market data.
A lock and atomic state file suppress repeat successful deliveries; a crash
after remote acceptance but before local state persistence can duplicate a message.
No order submission, automatic repair or LLM inference is performed.
