"""News collector: Alpaca's news feed, each headline scored for sentiment"""
import logging
from datetime import datetime, timedelta, timezone

from .sentiment import score_text

logger = logging.getLogger(__name__)


def _parse_time(value):
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).astimezone(timezone.utc).replace(tzinfo=None)
    except (TypeError, ValueError):
        return datetime.utcnow()


def collect_news(data_handler, symbols, hours=48, max_pages=3):
    """Yields intel item dicts, one per (article, symbol in our universe)"""
    universe = set(symbols)
    start = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime('%Y-%m-%dT%H:%M:%SZ')
    token = None
    for _ in range(max_pages):
        articles, token = data_handler.get_news(sorted(universe), start, limit=50, page_token=token)
        for article in articles:
            headline = (article.get('headline') or '').strip()
            if not headline:
                continue
            score = score_text(f"{headline}. {article.get('summary') or ''}")
            for symbol in set(article.get('symbols') or []) & universe:
                yield {
                    'kind': 'news',
                    'source': 'alpaca_news',
                    'external_id': f"{article.get('id')}:{symbol}",
                    'symbol': symbol,
                    'event_time': _parse_time(article.get('created_at')),
                    'title': headline,
                    'url': article.get('url'),
                    'score': round(score, 3),
                    'details': {'publisher': article.get('source'), 'author': article.get('author'),
                                'symbols': article.get('symbols') or []},
                }
        if not token:
            break
