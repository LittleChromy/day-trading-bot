"""
Market intel: runs the collectors, stores what they find, and turns it into
votes the bot can use next to its technical strategies.

How intel affects a signal (all configurable, see config.py INTEL_*):
  * Each intel source that has a clear opinion adds a vote to the signal's
    strategy list (news_sentiment, insider_activity, social_buzz,
    unusual_activity). Votes that agree with the signal raise its confidence by
    INTEL_BOOST, votes against lower it, capped at +-INTEL_MAX_ADJUST.
  * Strongly bad news blocks a BUY (and strongly good news blocks a SELL) when
    INTEL_NEWS_VETO is on.
  * Because the votes are stored with the signal, the Analytics "Strategy
    scorecard" shows each intel source's real win rate over time, so you can
    see whether it helps.
"""
import json
import logging
import threading
from datetime import datetime, timedelta

import requests
from sqlalchemy.exc import IntegrityError

from models import db, IntelItem
from .anomalies import detect
from .news import collect_news
from .sec import SecClient, collect_sec
from .social import RedditClient, reddit_mentions, stocktwits_symbol

logger = logging.getLogger(__name__)

SOURCES = ('news', 'sec', 'stocktwits', 'reddit', 'anomalies')
SOURCE_LABELS = {
    'news': 'News headlines (Alpaca)',
    'sec': 'Insider trades & big stakes (SEC)',
    'stocktwits': 'StockTwits chatter',
    'reddit': 'Reddit mentions',
    'anomalies': 'Unusual market activity',
}
APP_USER_AGENT = 'DayTradingBot/1.6 (market intel; +https://github.com/LittleChromy/day-trading-bot)'


class IntelService:
    def __init__(self, app, http=None):
        self.app = app
        self.cfg = app.config
        self.http = http or requests.Session()
        self._lock = threading.Lock()
        self.status = {s: {'last_run': None, 'last_error': None, 'added': 0} for s in SOURCES}
        self._last_sec_run = None
        self._sec = None
        self._reddit = None

    # ------------------------------------------------------------- sources
    def enabled(self, source):
        cfg = self.cfg
        if not cfg.get('INTEL_ENABLED', True):
            return False
        if source == 'news':
            return bool(cfg.get('INTEL_NEWS', True)) and self.app.data_handler.configured
        if source == 'sec':
            return bool((cfg.get('SEC_USER_AGENT') or '').strip())
        if source == 'stocktwits':
            return bool(cfg.get('INTEL_STOCKTWITS', True))
        if source == 'reddit':
            return bool(cfg.get('REDDIT_CLIENT_ID') and cfg.get('REDDIT_CLIENT_SECRET'))
        if source == 'anomalies':
            return bool(cfg.get('INTEL_ANOMALIES', True)) and self.app.data_handler.configured
        return False

    def why_disabled(self, source):
        if not self.cfg.get('INTEL_ENABLED', True):
            return 'INTEL_ENABLED=false'
        return {
            'news': 'Needs Alpaca API keys (and INTEL_NEWS=true)',
            'sec': 'Set SEC_USER_AGENT in .env (the SEC requires a name and email, e.g. "DayTradingBot you@example.com")',
            'stocktwits': 'INTEL_STOCKTWITS=false',
            'reddit': 'Set REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET in .env (free Reddit "script" app)',
            'anomalies': 'Needs Alpaca API keys (and INTEL_ANOMALIES=true)',
        }[source]

    def source_status(self):
        rows = []
        for s in SOURCES:
            st = self.status[s]
            on = self.enabled(s)
            rows.append({
                'source': s,
                'label': SOURCE_LABELS[s],
                'enabled': on,
                'note': None if on else self.why_disabled(s),
                'last_run': st['last_run'].isoformat() if st['last_run'] else None,
                'last_error': st['last_error'],
                'added': st['added'],
            })
        return rows

    def sec_client(self):
        if self._sec is None:
            self._sec = SecClient(self.http, self.cfg['SEC_USER_AGENT'].strip())
        return self._sec

    def reddit_client(self):
        if self._reddit is None:
            self._reddit = RedditClient(self.http, self.cfg['REDDIT_CLIENT_ID'], self.cfg['REDDIT_CLIENT_SECRET'],
                                        self.cfg.get('REDDIT_USER_AGENT') or APP_USER_AGENT)
        return self._reddit

    # ------------------------------------------------------------- storage
    @staticmethod
    def _known(source, external_id):
        return db.session.query(IntelItem.id).filter_by(source=source, external_id=external_id).first() is not None

    def _store(self, items):
        added = 0
        for item in items:
            if self._known(item['source'], item['external_id']):
                continue
            row = IntelItem(
                kind=item['kind'], source=item['source'], external_id=str(item['external_id'])[:200],
                symbol=item.get('symbol'), event_time=item.get('event_time') or datetime.utcnow(),
                title=str(item.get('title') or '')[:2000], url=item.get('url'), score=item.get('score'),
                magnitude=item.get('magnitude'), details=json.dumps(item.get('details') or {}, default=str),
            )
            db.session.add(row)
            try:
                db.session.commit()
                added += 1
            except IntegrityError:  # stored by a parallel run
                db.session.rollback()
        return added

    def _run(self, source, fn):
        st = self.status[source]
        try:
            added = self._store(fn())
            st.update(last_run=datetime.utcnow(), last_error=None, added=added)
            return added
        except Exception as e:
            db.session.rollback()
            message = str(e)
            if isinstance(e, requests.HTTPError) and e.response is not None:
                from urllib.parse import urlparse
                host = urlparse(str(e.response.url)).netloc or 'the source'
                hint = {401: ' (check the credentials)', 403: ' (access refused: blocked or wrong credentials)',
                        429: ' (rate limited, will retry next run)'}.get(e.response.status_code, '')
                message = f'HTTP {e.response.status_code} from {host}{hint}'
            st.update(last_run=datetime.utcnow(), last_error=message[:300], added=0)
            logger.warning(f"Intel source {source} failed: {message}")
            return 0

    # --------------------------------------------------------- collectors
    def _news(self, symbols):
        return list(collect_news(self.app.data_handler, symbols))

    def _sec_items(self, symbols):
        return list(collect_sec(self.sec_client(), symbols, days=self.cfg.get('INTEL_SEC_DAYS', 30),
                                known=lambda key: self._known('sec', key)))

    def _anomalies(self, symbols):
        data = self.app.data_handler
        quotes = {}
        try:
            quotes = data.get_snapshot_quotes(symbols)
        except Exception as e:
            logger.info(f"No snapshot quotes for anomaly check: {e}")
        items = []
        for symbol in symbols:
            bars = data.get_bars(symbol, self.cfg.get('BAR_TIMEFRAME'), 100)
            items += detect(symbol, bars, (quotes.get(symbol) or {}).get('change_pct'))
        return items

    def _buzz(self, symbols, source):
        """One buzz reading per symbol per hour, with a ratio against its own recent average"""
        hour = datetime.utcnow().strftime('%Y-%m-%dT%H')
        items = []
        if source == 'stocktwits':
            limit = self.cfg.get('INTEL_STOCKTWITS_MAX_SYMBOLS', 15)
            readings = {}
            for symbol in symbols[:limit]:
                readings[symbol] = stocktwits_symbol(self.http, symbol, APP_USER_AGENT)
        else:
            counts, posts = reddit_mentions(self.reddit_client(), symbols)
            readings = {s: {'messages_24h': c, 'posts_scanned': posts} for s, c in counts.items()}

        since = datetime.utcnow() - timedelta(days=7)
        for symbol, r in readings.items():
            history = [i.magnitude for i in IntelItem.query.filter(
                IntelItem.kind == 'buzz', IntelItem.source == source, IntelItem.symbol == symbol,
                IntelItem.event_time >= since).all() if i.magnitude is not None]
            mentions = r['messages_24h']
            baseline = (sum(history) / len(history)) if len(history) >= 3 else None
            ratio = round(mentions / max(baseline, 1.0), 2) if baseline is not None else None
            bull, bear = r.get('bullish', 0), r.get('bearish', 0)
            tagged = bull + bear
            lean = round((bull - bear) / tagged, 2) if tagged >= 5 else None
            title = f"{mentions} {'messages' if source == 'stocktwits' else 'posts'} in 24h"
            if ratio is not None:
                title += f" ({ratio:.1f}x its normal)"
            if lean is not None:
                title += f", {bull} bullish / {bear} bearish"
            items.append({
                'kind': 'buzz', 'source': source, 'external_id': f'{symbol}:{hour}', 'symbol': symbol,
                'event_time': datetime.utcnow(), 'title': title,
                'url': f'https://stocktwits.com/symbol/{symbol}' if source == 'stocktwits' else None,
                'score': lean, 'magnitude': float(mentions),
                'details': {**r, 'ratio': ratio, 'baseline': round(baseline, 2) if baseline is not None else None},
            })
        return items

    # ---------------------------------------------------------------- run
    def refresh(self, symbols=None, sources=None, force_sec=False):
        """Run every enabled collector. Must be called inside an app context."""
        if not self._lock.acquire(blocking=False):
            return {'skipped': 'a refresh is already running'}
        try:
            symbols = list(symbols or self.app.scanner.symbols())
            wanted = [s for s in (sources or SOURCES) if self.enabled(s)]
            result = {}
            if 'news' in wanted:
                result['news'] = self._run('news', lambda: self._news(symbols))
            if 'anomalies' in wanted:
                result['anomalies'] = self._run('anomalies', lambda: self._anomalies(symbols))
            if 'stocktwits' in wanted:
                result['stocktwits'] = self._run('stocktwits', lambda: self._buzz(symbols, 'stocktwits'))
            if 'reddit' in wanted:
                result['reddit'] = self._run('reddit', lambda: self._buzz(symbols, 'reddit'))
            sec_every = timedelta(hours=self.cfg.get('INTEL_SEC_HOURS', 6))
            if 'sec' in wanted and (force_sec or not self._last_sec_run
                                    or datetime.utcnow() - self._last_sec_run >= sec_every):
                self._last_sec_run = datetime.utcnow()
                result['sec'] = self._run('sec', lambda: self._sec_items(symbols))
            self.prune()
            return result
        finally:
            self._lock.release()

    def prune(self, days=60):
        """Keep the table small: drop old buzz readings and old items"""
        IntelItem.query.filter(IntelItem.kind == 'buzz',
                               IntelItem.event_time < datetime.utcnow() - timedelta(days=8)).delete()
        IntelItem.query.filter(IntelItem.kind != 'insider_skip',
                               IntelItem.event_time < datetime.utcnow() - timedelta(days=days)).delete()
        IntelItem.query.filter(IntelItem.kind == 'insider_skip',
                               IntelItem.event_time < datetime.utcnow() - timedelta(days=days + 30)).delete()
        db.session.commit()

    # ------------------------------------------------------------ summary
    def summary(self, symbol):
        now = datetime.utcnow()
        q = IntelItem.query.filter(IntelItem.symbol == symbol)
        news = q.filter(IntelItem.kind == 'news', IntelItem.event_time >= now - timedelta(hours=24)).all()
        scored = [n.score for n in news if n.score]
        insiders = q.filter(IntelItem.kind == 'insider',
                            IntelItem.event_time >= now - timedelta(days=self.cfg.get('INTEL_SEC_DAYS', 30))).all()
        stakes = q.filter(IntelItem.kind == 'filing', IntelItem.event_time >= now - timedelta(days=30)).count()
        anomalies = q.filter(IntelItem.kind == 'anomaly', IntelItem.event_time >= now - timedelta(hours=6)) \
            .order_by(IntelItem.event_time.desc()).all()
        buzz = {}
        for source in ('stocktwits', 'reddit'):
            latest = q.filter(IntelItem.kind == 'buzz', IntelItem.source == source,
                              IntelItem.event_time >= now - timedelta(hours=3)) \
                .order_by(IntelItem.event_time.desc()).first()
            if latest:
                d = latest.get_details()
                buzz[source] = {'mentions': latest.magnitude, 'ratio': d.get('ratio'), 'lean': latest.score}
        insider_net = sum(i.magnitude or 0 for i in insiders)
        return {
            'symbol': symbol,
            'news_count': len(news),
            'news_sentiment': round(sum(scored) / len(scored), 3) if scored else None,
            'news_scored': len(scored),
            'insider_net': round(insider_net, 2),
            'insider_buyers': len({i.get_details().get('owner') for i in insiders if (i.magnitude or 0) > 0}),
            'insider_sellers': len({i.get_details().get('owner') for i in insiders if (i.magnitude or 0) < 0}),
            'stake_filings': stakes,
            'buzz': buzz,
            'anomalies': [{'title': a.title, 'score': a.score, 'time': a.event_time.isoformat()} for a in anomalies[:3]],
        }

    # -------------------------------------------------------------- votes
    def votes(self, symbol):
        """Pseudo-strategy entries ({'name': {'signal', 'weight', ...}}) from the intel"""
        cfg = self.cfg
        s = self.summary(symbol)
        weight = cfg.get('INTEL_VOTE_WEIGHT', 0.1)
        votes = {}

        sentiment = s['news_sentiment']
        if sentiment is not None and abs(sentiment) >= 0.25:
            votes['news_sentiment'] = {'signal': 'BUY' if sentiment > 0 else 'SELL', 'weight': weight,
                                       'value': sentiment, 'articles': s['news_scored']}

        net = s['insider_net']
        if net >= cfg.get('INTEL_INSIDER_BUY_USD', 100_000):
            votes['insider_activity'] = {'signal': 'BUY', 'weight': weight, 'net_usd': net,
                                         'buyers': s['insider_buyers']}
        elif net <= -cfg.get('INTEL_INSIDER_SELL_USD', 10_000_000) and s['insider_buyers'] == 0:
            # insiders sell for many reasons (taxes, houses), so only heavy selling counts
            votes['insider_activity'] = {'signal': 'SELL', 'weight': weight, 'net_usd': net,
                                         'sellers': s['insider_sellers']}

        for source, b in s['buzz'].items():
            if b.get('ratio') is not None and b['ratio'] >= cfg.get('INTEL_BUZZ_RATIO', 3.0) \
                    and b.get('lean') is not None and abs(b['lean']) >= 0.3:
                votes['social_buzz'] = {'signal': 'BUY' if b['lean'] > 0 else 'SELL', 'weight': weight,
                                        'ratio': b['ratio'], 'lean': b['lean'], 'source': source}
                break

        if s['anomalies']:
            latest = s['anomalies'][0]
            if latest['score']:
                votes['unusual_activity'] = {'signal': 'BUY' if latest['score'] > 0 else 'SELL',
                                             'weight': weight, 'what': latest['title']}
        return votes, s

    def apply(self, symbol, side, confidence, details):
        """
        Adjust an engine signal with intel. Returns (confidence, veto_reason or None).
        Adds the intel votes to `details` in place.
        """
        cfg = self.cfg
        if not cfg.get('INTEL_ENABLED', True) or not cfg.get('INTEL_AFFECTS_TRADING', True):
            return confidence, None
        votes, s = self.votes(symbol)
        details.update(votes)

        sentiment = s['news_sentiment']
        if cfg.get('INTEL_NEWS_VETO', True) and sentiment is not None and s['news_scored'] >= 2:
            threshold = cfg.get('INTEL_VETO_SENTIMENT', 0.5)
            if side == 'BUY' and sentiment <= -threshold:
                return confidence, f'blocked by bad news (sentiment {sentiment:+.2f} across {s["news_scored"]} articles)'
            if side == 'SELL' and sentiment >= threshold:
                return confidence, f'blocked by good news (sentiment {sentiment:+.2f} across {s["news_scored"]} articles)'

        boost = cfg.get('INTEL_BOOST', 0.03)
        cap = cfg.get('INTEL_MAX_ADJUST', 0.1)
        delta = sum(boost if v['signal'] == side else -boost for v in votes.values())
        delta = max(-cap, min(cap, delta))
        return max(0.0, min(1.0, confidence + delta)), None
