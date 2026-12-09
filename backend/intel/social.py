"""
Social buzz: how much people are talking about a stock right now, and which way.

* StockTwits: public symbol streams. Posters can tag a message Bullish or Bearish.
* Reddit: official API (free "script" app credentials), counting cashtag/ticker
  mentions in new posts on the big stock subreddits.

Talk is not evidence. Sudden buzz is treated as "something is happening", and the
direction only counts when posters clearly lean one way.
"""
import logging
import re
import time
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

STOCKTWITS_URL = 'https://api.stocktwits.com/api/2/streams/symbol/{symbol}.json'
REDDIT_TOKEN_URL = 'https://www.reddit.com/api/v1/access_token'
REDDIT_NEW_URL = 'https://oauth.reddit.com/r/{sub}/new'
SUBREDDITS = ('wallstreetbets', 'stocks', 'investing', 'StockMarket', 'options')
# Tickers that are also everyday words: only counted when written as a cashtag ($ON)
AMBIGUOUS = {'A', 'AI', 'ALL', 'ANY', 'ARE', 'BE', 'CAN', 'CAR', 'DD', 'EAT', 'FOR', 'GO', 'GOOD', 'HAS',
             'IT', 'KEY', 'LOVE', 'NEW', 'NOW', 'ON', 'ONE', 'OPEN', 'OR', 'OUT', 'PLAY', 'REAL', 'RUN',
             'SEE', 'SO', 'TV', 'TWO', 'UP', 'USA', 'WELL', 'YOU', 'CEO', 'IPO', 'ATH', 'EV', 'PM', 'AM'}


def _parse_time(value):
    try:
        return datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ')
    except (TypeError, ValueError):
        return None


def stocktwits_symbol(http, symbol, user_agent):
    """{'messages_24h', 'bullish', 'bearish', 'latest'} from the 30 newest messages"""
    response = http.get(STOCKTWITS_URL.format(symbol=symbol), headers={'User-Agent': user_agent}, timeout=15)
    response.raise_for_status()
    messages = response.json().get('messages') or []
    cutoff = datetime.utcnow() - timedelta(hours=24)
    recent = [m for m in messages if (_parse_time(m.get('created_at')) or datetime.min) >= cutoff]
    sentiments = [((m.get('entities') or {}).get('sentiment') or {}).get('basic') for m in recent]
    return {
        'messages_24h': len(recent),
        'bullish': sentiments.count('Bullish'),
        'bearish': sentiments.count('Bearish'),
        # 30 messages all inside an hour means the stream is moving fast
        'saturated': len(messages) >= 30 and len(recent) == len(messages),
    }


class RedditClient:
    def __init__(self, http, client_id, client_secret, user_agent):
        self.http = http
        self.client_id = client_id
        self.client_secret = client_secret
        self.user_agent = user_agent
        self._token = None
        self._token_expires = 0.0

    def _auth(self):
        if self._token and time.time() < self._token_expires - 60:
            return self._token
        response = self.http.post(REDDIT_TOKEN_URL, auth=(self.client_id, self.client_secret),
                                  data={'grant_type': 'client_credentials'},
                                  headers={'User-Agent': self.user_agent}, timeout=15)
        response.raise_for_status()
        body = response.json()
        if 'access_token' not in body:
            raise RuntimeError(f"Reddit login failed: {body.get('error', 'no token')}")
        self._token = body['access_token']
        self._token_expires = time.time() + float(body.get('expires_in', 3600))
        return self._token

    def new_posts(self, subreddit, limit=100):
        response = self.http.get(REDDIT_NEW_URL.format(sub=subreddit), params={'limit': limit},
                                 headers={'User-Agent': self.user_agent,
                                          'Authorization': f'Bearer {self._auth()}'}, timeout=15)
        response.raise_for_status()
        return [child.get('data', {}) for child in response.json().get('data', {}).get('children', [])]


def count_mentions(texts, symbols):
    """{symbol: number of texts mentioning it} with ticker-word false positives filtered out"""
    counts = {s: 0 for s in symbols}
    patterns = {}
    for s in symbols:
        if s in AMBIGUOUS or len(s) <= 1:
            patterns[s] = re.compile(r'\$' + re.escape(s) + r'\b')
        else:
            patterns[s] = re.compile(r'(?<![A-Za-z0-9])\$?' + re.escape(s) + r'(?![A-Za-z0-9])')
    for text in texts:
        for s, pattern in patterns.items():
            if pattern.search(text):
                counts[s] += 1
    return counts


def reddit_mentions(client, symbols, hours=24):
    cutoff = time.time() - hours * 3600
    texts = []
    for sub in SUBREDDITS:
        for post in client.new_posts(sub):
            if float(post.get('created_utc') or 0) >= cutoff:
                texts.append(f"{post.get('title') or ''}\n{post.get('selftext') or ''}")
    return count_mentions(texts, symbols), len(texts)
