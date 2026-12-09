import React, { useCallback, useEffect, useState } from 'react';
import { intelAPI, errorMessage } from '../api/client';
import { useAccess } from '../access';

const KINDS = [
  { id: '', label: 'All' },
  { id: 'news', label: 'News' },
  { id: 'insider', label: 'Insider trades' },
  { id: 'filing', label: '5%+ stakes' },
  { id: 'buzz', label: 'Social buzz' },
  { id: 'anomaly', label: 'Unusual activity' },
];
const KIND_PILL = { news: 'pill-blue', insider: 'pill-yellow', filing: 'pill-yellow', buzz: 'pill-gray', anomaly: 'pill-red' };
const VOTE_LABEL = {
  news_sentiment: 'news', insider_activity: 'insiders', social_buzz: 'buzz', unusual_activity: 'activity',
};

const ago = (iso) => {
  if (!iso) return 'never';
  const mins = Math.round((Date.now() - new Date(iso + (iso.endsWith('Z') ? '' : 'Z')).getTime()) / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  if (mins < 48 * 60) return `${Math.round(mins / 60)}h ago`;
  return `${Math.round(mins / 1440)}d ago`;
};
const money = (v) => {
  if (!v) return '—';
  const a = Math.abs(v);
  const s = a >= 1e9 ? `${(a / 1e9).toFixed(1)}B` : a >= 1e6 ? `${(a / 1e6).toFixed(1)}M` : a >= 1e3 ? `${Math.round(a / 1e3)}K` : a.toFixed(0);
  return `${v < 0 ? '-' : '+'}$${s}`;
};
const tone = (v) => (v > 0 ? 'text-green' : v < 0 ? 'text-red' : 'muted');

const Mood = ({ value, count }) => {
  if (value == null) return <span className="muted">{count ? `${count} neutral` : '—'}</span>;
  const word = value >= 0.25 ? 'good' : value <= -0.25 ? 'bad' : 'mixed';
  return <span className={tone(Math.abs(value) >= 0.25 ? value : 0)}>{word} ({value > 0 ? '+' : ''}{value.toFixed(2)})</span>;
};

const IntelPanel = () => {
  const { isAdmin } = useAccess();
  const [status, setStatus] = useState(null);
  const [summary, setSummary] = useState([]);
  const [items, setItems] = useState([]);
  const [kind, setKind] = useState('');
  const [symbol, setSymbol] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const [msg, setMsg] = useState(null);

  const load = useCallback(async () => {
    try {
      const params = { limit: 150, hours: 24 * 14 };
      if (kind) params.kind = kind;
      if (symbol) params.symbol = symbol;
      const [st, sm, fd] = await Promise.all([intelAPI.status(), intelAPI.summary(), intelAPI.feed(params)]);
      setStatus(st.data);
      setSummary(sm.data.summary);
      setItems(fd.data.items);
      setErr(null);
    } catch (e) {
      setErr(errorMessage(e));
    }
  }, [kind, symbol]);

  useEffect(() => {
    load();
    const interval = setInterval(load, 60000);
    return () => clearInterval(interval);
  }, [load]);

  const refresh = async () => {
    setBusy(true);
    setMsg(null);
    try {
      const res = await intelAPI.refresh();
      const added = Object.entries(res.data.result || {}).map(([k, v]) => `${k} ${v}`).join(', ');
      setMsg(res.data.result?.skipped ? 'A refresh is already running' : `Refreshed. New items: ${added || 'none'}`);
      await load();
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  if (!status) return err ? <div className="error-message">{err}</div> : <div className="loading">Loading intel…</div>;

  const interesting = summary.filter((s) => s.news_count || s.insider_net || s.stake_filings
    || Object.keys(s.buzz || {}).length || s.anomalies.length);

  return (
    <div className="intel-panel">
      <div className="panel-header">
        <h2>Market Intel</h2>
        <div className="row-gap wrap">
          <span className={`pill ${status.affects_trading ? 'pill-green' : 'pill-gray'}`}>
            {status.affects_trading ? 'used by the bot' : 'display only'}
          </span>
          {isAdmin && (
            <button className="btn btn-primary" onClick={refresh} disabled={busy}>
              {busy ? 'Collecting…' : 'Refresh now'}
            </button>
          )}
        </div>
      </div>

      {err && <div className="error-message">{err}</div>}
      {msg && <div className="info-message">{msg}</div>}

      <div className="source-grid">
        {status.sources.map((s) => (
          <div key={s.source} className={`source-card ${s.enabled ? (s.last_error ? 'err' : 'on') : 'off'}`}>
            <div className="row-between">
              <span className="bold small">{s.label}</span>
              <span className="dot" />
            </div>
            {s.enabled ? (
              <p className="muted small">
                {s.last_error ? <span className="text-red">{s.last_error}</span>
                  : s.last_run ? `checked ${ago(s.last_run)} · ${s.added} new` : 'waiting for first check'}
              </p>
            ) : (
              <p className="muted small">Off: {s.note}</p>
            )}
          </div>
        ))}
      </div>

      {status.vetoed?.length > 0 && (
        <div className="warning-message">
          Last scan, intel blocked: {status.vetoed.map((v) => `${v.signal} ${v.symbol} (${v.reason})`).join('; ')}
        </div>
      )}

      <div className="card">
        <div className="row-between">
          <h3>What the intel says about each stock</h3>
          <span className="muted small">news: 24h · insiders: 30 days · alerts: 6h</span>
        </div>
        {interesting.length ? (
          <div className="table-wrap">
            <table className="data-table compact">
              <thead>
                <tr>
                  <th>Stock</th><th>News mood</th><th className="num">Insiders net</th><th className="num">5%+ stakes</th>
                  <th>Buzz</th><th>Alerts</th><th>Bot leans</th>
                </tr>
              </thead>
              <tbody>
                {interesting.map((s) => {
                  const b = s.buzz.stocktwits || s.buzz.reddit;
                  return (
                    <tr key={s.symbol}>
                      <td><button className="link-button bold" onClick={() => setSymbol(s.symbol)}>{s.symbol}</button></td>
                      <td><Mood value={s.news_sentiment} count={s.news_count} /> <span className="muted small">{s.news_count ? `${s.news_count} art.` : ''}</span></td>
                      <td className={`num ${tone(s.insider_net)}`}>{money(s.insider_net)}</td>
                      <td className="num">{s.stake_filings || '—'}</td>
                      <td>
                        {b ? (
                          <span className={b.ratio >= 3 ? 'text-green' : ''}>
                            {b.ratio != null ? `${b.ratio.toFixed(1)}x` : `${b.mentions} msgs`}
                            {b.lean != null && <span className={`small ${tone(b.lean)}`}> {b.lean > 0 ? 'bullish' : 'bearish'}</span>}
                          </span>
                        ) : <span className="muted">—</span>}
                      </td>
                      <td className="small">{s.anomalies.length ? <span className={tone(s.anomalies[0].score)}>{s.anomalies[0].title}</span> : <span className="muted">—</span>}</td>
                      <td>
                        {Object.entries(s.votes).map(([name, side]) => (
                          <span key={name} className={`pill ${side === 'BUY' ? 'pill-green' : 'pill-red'}`} style={{ marginRight: 4 }}>
                            {VOTE_LABEL[name] || name} {side === 'BUY' ? '↑' : '↓'}
                          </span>
                        ))}
                        {!Object.keys(s.votes).length && <span className="muted small">neutral</span>}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted small">Nothing collected yet for the stocks being analyzed.</p>
        )}
        <p className="muted small" style={{ marginTop: '0.75rem' }}>
          The bot only trades signals from its price indicators. Intel nudges their confidence up or down (by at most 10
          points) and bad news can block a buy. Each intel source's real win rate shows in Analytics → Strategy scorecard.
        </p>
      </div>

      <div className="card">
        <div className="row-between wrap">
          <h3>Feed{symbol ? ` · ${symbol}` : ''}</h3>
          <div className="row-gap wrap">
            {KINDS.map((k) => (
              <button key={k.id} className={`btn btn-sm ${kind === k.id ? 'btn-primary' : 'btn-secondary'}`} onClick={() => setKind(k.id)}>
                {k.label}
              </button>
            ))}
            {symbol && <button className="btn btn-sm btn-secondary" onClick={() => setSymbol('')}>✕ {symbol}</button>}
          </div>
        </div>
        {items.length ? (
          <ul className="intel-feed">
            {items.map((i) => (
              <li key={i.id}>
                <span className="muted small time">{ago(i.time)}</span>
                <span className={`pill ${KIND_PILL[i.kind] || 'pill-gray'}`}>{i.kind}</span>
                {i.symbol && <button className="link-button bold sym" onClick={() => setSymbol(i.symbol)}>{i.symbol}</button>}
                <span className={`title ${i.score > 0.2 ? 'text-green' : i.score < -0.2 ? 'text-red' : ''}`}>
                  {i.url ? <a href={i.url} target="_blank" rel="noopener noreferrer">{i.title}</a> : i.title}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted small">No items yet.</p>
        )}
      </div>
    </div>
  );
};

export default IntelPanel;
