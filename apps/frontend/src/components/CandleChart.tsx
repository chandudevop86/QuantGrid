import type { CSSProperties } from "react";

export type Candle = {
  symbol?: string;
  timestamp: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
};

type CandleChartProps = {
  candles: Candle[];
};

export default function CandleChart({ candles }: CandleChartProps) {
  candles = candles.filter(c => [c.open,c.high,c.low,c.close].every(Number.isFinite)
    && c.high >= Math.max(c.open,c.close) && c.low <= Math.min(c.open,c.close)
    && Number.isFinite(Date.parse(c.timestamp)));
  if (candles.length === 0) {
    return (
      <div className="empty-state">
        No candles available yet.
      </div>
    );
  }

  const prices = candles.flatMap((candle) => [candle.high, candle.low]);
  const minPrice = Math.min(...prices);
  const maxPrice = Math.max(...prices);
  const priceRange = Math.max(maxPrice - minPrice, 0.01);
  const candleWidth = candles.length <= 20 ? 18 : candles.length <= 40 ? 12 : candles.length <= 70 ? 8 : 6;
  const candleGap = candles.length <= 20 ? 5 : candles.length <= 50 ? 3 : 2;
  const labelEvery = Math.max(1, Math.ceil(candles.length / 10));
  const chartStyle = {
    "--candle-width": `${candleWidth}px`,
    "--candle-gap": `${candleGap}px`,
  } as CSSProperties;

  const yFor = (price: number) => 6 + ((maxPrice - price) / priceRange) * 82;

  return (
    <div className="candle-chart" role="img" aria-label="Candlestick chart" style={chartStyle}>
      <div className="price-axis">
        <span>{maxPrice.toFixed(2)}</span>
        <span>{((maxPrice + minPrice) / 2).toFixed(2)}</span>
        <span>{minPrice.toFixed(2)}</span>
      </div>

      <div className="candle-plot">
        {candles.map((candle, index) => {
          const isUp = candle.close >= candle.open;
          const highY = yFor(candle.high);
          const lowY = yFor(candle.low);
          const openY = yFor(candle.open);
          const closeY = yFor(candle.close);
          const bodyTop = Math.min(openY, closeY);
          const bodyHeight = Math.abs(openY - closeY);
          const time = new Date(candle.timestamp).toLocaleTimeString("en-GB", {
            timeZone: "Asia/Kolkata",
            hourCycle: "h23",
            hour: "2-digit",
            minute: "2-digit",
          });

          return (
            <div className="candle-column" key={`${candle.timestamp}-${index}`} title={`${time} O ${candle.open} H ${candle.high} L ${candle.low} C ${candle.close}`}>
              <div
                className="candle-wick"
                style={{
                  top: `${highY}%`,
                  height: `${Math.max(lowY - highY, 0.8)}%`,
                }}
              />
              <div
                className={`candle-body${isUp ? " up" : " down"}`}
                style={{
                  top: `${bodyTop}%`,
                  height: `${Math.max(bodyHeight, 1.6)}%`,
                }}
              />
              {index % labelEvery === 0 && <span>{time}</span>}
            </div>
          );
        })}
      </div>
    </div>
  );
}
