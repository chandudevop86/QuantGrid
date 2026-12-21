class ConsensusProviderAdapter:

    def __init__(self, provider):
        self.provider = provider
        self.name = provider.provider_name


    def get_quote(self, symbol: str):

        payload = self.provider.get_ltp(symbol)

        return {
            "ltp": payload.get("ltp"),

            "bid": payload.get("bid"),

            "ask": payload.get("ask"),

            "volume": payload.get("volume"),

            # Preserve missing exchange metadata; do not manufacture freshness.
            "timestamp": payload.get("timestamp"),
            "feed_delay_seconds": payload.get("feed_delay_seconds"),
        }