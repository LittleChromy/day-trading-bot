import React, { useEffect, useState } from 'react';
import { botAPI } from '../api/client';

// Shared poller: the ticker tape and the heatmap read the same quotes
const listeners = new Set();
let latest = null;
let timer = null;

const refresh = () =>
  botAPI
    .quotes()
    .then((r) => {
      latest = r.data.quotes;
      listeners.forEach((fn) => fn(latest));
    })
    .catch(() => {});

export const useQuotes = () => {
  const [quotes, setQuotes] = useState(latest);
  useEffect(() => {
    listeners.add(setQuotes);
    if (!timer) {
      refresh();
      timer = setInterval(refresh, 30000);
    }
    return () => {
      listeners.delete(setQuotes);
      if (!listeners.size) {
        clearInterval(timer);
        timer = null;
      }
    };
  }, []);
  return quotes;
};

const fmtChange = (c) => (c == null ? '' : `${c > 0 ? '▲' : c < 0 ? '▼' : '■'} ${Math.abs(c).toFixed(2)}%`);
const changeClass = (c) => (c > 0 ? 'text-green' : c < 0 ? 'text-red' : 'muted');

export const TickerTape = () => {
  const quotes = useQuotes();
  if (!quotes) return <div className="ticker"><span className="ticker-empty">Loading prices…</span></div>;
  if (!quotes.length) {
    return <div className="ticker"><span className="ticker-empty">No live prices (market data unavailable)</span></div>;
  }
  // Repeat the list so the tape is always full, and scale the speed to its length
  const items = quotes.length < 12 ? [...quotes, ...quotes] : quotes;
  return (
    <div className="ticker" aria-label="Live prices">
      <div className="ticker-track" style={{ '--ticker-duration': `${Math.max(30, items.length * 3.5)}s` }}>
        {items.map((q, i) => (
          <span className="ticker-item" key={`${q.symbol}-${i}`}>
            <span className="sym">{q.symbol}</span>
            <span className="px">{q.price.toFixed(2)}</span>
            <span className={changeClass(q.change_pct)}>{fmtChange(q.change_pct)}</span>
          </span>
        ))}
      </div>
    </div>
  );
};

// Green for up, red for down; stronger color for bigger moves (saturates at ±4%)
const tileColor = (c) => {
  if (c == null) return '#1a222c';
  const strength = Math.min(Math.abs(c) / 4, 1);
  const alpha = 0.18 + strength * 0.62;
  return c >= 0 ? `rgba(16, 185, 112, ${alpha})` : `rgba(230, 57, 75, ${alpha})`;
};

export const Heatmap = () => {
  const quotes = useQuotes();
  if (!quotes) return <p className="muted small">Loading…</p>;
  if (!quotes.length) return <p className="muted small">No prices yet. The market may be closed or data is unavailable.</p>;
  const sorted = [...quotes].sort((a, b) => (b.change_pct ?? -999) - (a.change_pct ?? -999));
  return (
    <div className="heatmap">
      {sorted.map((q) => (
        <div key={q.symbol} className="heat-tile" style={{ background: tileColor(q.change_pct) }}
             title={`${q.symbol} $${q.price.toFixed(2)} (${q.source})`}>
          <span className="sym">{q.symbol}</span>
          <span className="chg">{q.change_pct == null ? '—' : `${q.change_pct > 0 ? '+' : ''}${q.change_pct.toFixed(2)}%`}</span>
          <span className="tag">{q.source}</span>
        </div>
      ))}
    </div>
  );
};
