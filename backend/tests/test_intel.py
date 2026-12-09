import json
from datetime import datetime, timedelta

import pytest
import requests

from conftest import make_bars
from intel.anomalies import detect
from intel.sec import parse_form4
from intel.sentiment import score_text
from intel.service import IntelService
from intel.social import count_mentions
from models import db, IntelItem, StrategyPerformance

NOW = datetime.utcnow()
ISO = lambda dt: dt.strftime('%Y-%m-%dT%H:%M:%SZ')  # noqa: E731


def form4(code='P', shares='10000', price='50.00', owner='DOE JANE', title='Chief Executive Officer'):
    return f"""<?xml version="1.0"?>
<ownershipDocument>
  <issuer><issuerCik>0000000001</issuerCik><issuerTradingSymbol>ACME</issuerTradingSymbol></issuer>
  <reportingOwner>
    <reportingOwnerId><rptOwnerCik>0000000009</rptOwnerCik><rptOwnerName>{owner}</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship><isDirector>1</isDirector><isOfficer>1</isOfficer>
      <officerTitle>{title}</officerTitle></reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <transactionDate><value>2026-12-01</value></transactionDate>
      <transactionCoding><transactionFormType>4</transactionFormType><transactionCode>{code}</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>{shares}</value></transactionShares>
        <transactionPricePerShare><value>{price}</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>{'A' if code in 'PA' else 'D'}</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>""".encode()


class FakeResponse:
    def __init__(self, url, status=200, body=None, content=None):
        self.url, self.status_code = url, status
        self._body, self.content = body, content if content is not None else json.dumps(body or {}).encode()

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f'{self.status_code}', response=self)


class FakeHttp:
    """Routes URL prefixes to canned responses and records every call"""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def _respond(self, method, url, kwargs):
        self.calls.append((method, url, kwargs.get('headers', {})))
        for prefix, response in self.routes.items():
            if url.startswith(prefix):
                return response(url) if callable(response) else response
        return FakeResponse(url, 404)

    def get(self, url, **kwargs):
        return self._respond('GET', url, kwargs)

    def post(self, url, **kwargs):
        return self._respond('POST', url, kwargs)


def sec_routes():
    days_ago = lambda n: (NOW - timedelta(days=n)).strftime('%Y-%m-%d')  # noqa: E731
    submissions = {'filings': {'recent': {
        'form': ['4', '4', 'SC 13D', '4', '10-K'],
        'accessionNumber': ['0000000001-26-000004', '0000000001-26-000003', '0000000001-26-000002',
                            '0000000001-26-000001', '0000000001-25-000009'],
        'filingDate': [days_ago(1), days_ago(3), days_ago(5), days_ago(10), days_ago(90)],
        'primaryDocument': ['xslF345X05/buy.xml', 'xslF345X05/grant.xml', 'sc13d.htm', 'xslF345X05/sell.xml', 'k.htm'],
    }}}
    return {
        'https://www.sec.gov/files/company_tickers.json': FakeResponse('t', body={
            '0': {'cik_str': 1, 'ticker': 'ACME', 'title': 'Acme Corp'}}),
        'https://data.sec.gov/submissions/CIK0000000001.json': FakeResponse('s', body=submissions),
        'https://www.sec.gov/Archives/edgar/data/1/000000000126000004/buy.xml':
            FakeResponse('b', content=form4('P', '20000', '50.00')),
        'https://www.sec.gov/Archives/edgar/data/1/000000000126000003/grant.xml':
            FakeResponse('g', content=form4('A', '5000', '0')),
        'https://www.sec.gov/Archives/edgar/data/1/000000000126000001/sell.xml':
            FakeResponse('x', content=form4('S', '1000', '55.00', owner='ROE RICHARD', title='CFO')),
    }


@pytest.fixture
def intel_app(app, fake_data):
    app.config.update(SEC_USER_AGENT='DayTradingBot test@example.com', STOCK_SYMBOLS=['ACME'], INTEL_STOCKTWITS=False)
    return app


def use_http(app, routes):
    http = FakeHttp(routes)
    app.intel = IntelService(app, http=http)
    return http


# ------------------------------------------------------------------ pieces
def test_sentiment_scores():
    assert score_text('Acme beats estimates and raises guidance') > 0.5
    assert score_text('Acme plunges after SEC probe and recall') < -0.5
    assert score_text('Acme to present at a conference') == 0
    assert score_text('Acme did not miss estimates') > 0


def test_form4_parser_keeps_only_open_market_trades():
    owner, role, txs = parse_form4(form4('P', '1500', '20.5'))
    assert owner == 'DOE JANE' and 'Chief Executive Officer' in role and 'Director' in role
    assert txs == [{'code': 'P', 'shares': 1500.0, 'price': 20.5, 'date': '2026-12-01', 'value': 30750.0}]
    assert parse_form4(form4('A'))[2] == []  # stock grant: not a market opinion


def test_mention_counting_avoids_word_tickers():
    counts = count_mentions(['I think AI is the future', 'Loading up on $AI calls', 'TSLA and $NVDA to the moon',
                             'NVDAX is not NVDA'], ['AI', 'TSLA', 'NVDA'])
    assert counts == {'AI': 1, 'TSLA': 1, 'NVDA': 2}


def test_anomaly_detection():
    bars = make_bars(n=80, vol=0.001, seed=4)
    assert detect('X', bars) == []
    bars.iloc[-1, bars.columns.get_loc('volume')] = bars['volume'].iloc[-21:-1].mean() * 6
    bars.iloc[-1, bars.columns.get_loc('close')] = bars['close'].iloc[-2] * 1.03
    kinds = {i['details']['type'] for i in detect('X', bars, day_change_pct=-7.5)}
    assert kinds == {'volume_spike', 'price_shock', 'big_day_move'}


# ----------------------------------------------------------------- sources
def test_sec_insider_trades_and_stake_filings(intel_app, client):
    http = use_http(intel_app, sec_routes())
    with intel_app.app_context():
        assert intel_app.intel.refresh(force_sec=True)['sec'] == 4  # buy, grant (skip marker), 13D, sell
        insiders = IntelItem.query.filter_by(kind='insider').order_by(IntelItem.magnitude.desc()).all()
        assert [round(i.magnitude) for i in insiders] == [1_000_000, -55_000]
        assert insiders[0].title.startswith('DOE JANE (Chief Executive Officer, Director) bought 20,000 shares')
        assert IntelItem.query.filter_by(kind='filing').one().title.startswith('SC 13D')
        s = intel_app.intel.summary('ACME')
        assert s['insider_net'] == 945_000 and s['insider_buyers'] == 1 and s['stake_filings'] == 1
    # the SEC asks for an identifying User-Agent on every request
    assert all(h.get('User-Agent') == 'DayTradingBot test@example.com' for _, _, h in http.calls)

    # second run downloads no Form 4 again
    before = len(http.calls)
    with intel_app.app_context():
        assert intel_app.intel.refresh(force_sec=True)['sec'] == 0
    assert not any('/Archives/' in url for _, url, _ in http.calls[before:])


def test_sec_disabled_without_user_agent(app, client):
    app.intel = IntelService(app, http=FakeHttp({}))
    sec = next(s for s in client.get('/api/intel/status').get_json()['sources'] if s['source'] == 'sec')
    assert sec['enabled'] is False and 'SEC_USER_AGENT' in sec['note']


def test_news_collection(intel_app, fake_data):
    use_http(intel_app, {})
    fake_data.news = [
        {'id': 1, 'headline': 'Acme beats estimates, raises guidance', 'summary': '', 'symbols': ['ACME', 'ZZZ'],
         'created_at': ISO(NOW), 'url': 'https://news.example/1', 'source': 'benzinga'},
        {'id': 2, 'headline': 'Acme to attend conference', 'symbols': ['ACME'], 'created_at': ISO(NOW)},
    ]
    with intel_app.app_context():
        assert intel_app.intel.refresh(sources=['news'])['news'] == 2
        assert intel_app.intel.refresh(sources=['news'])['news'] == 0  # no duplicates
        s = intel_app.intel.summary('ACME')
        assert s['news_count'] == 2 and s['news_scored'] == 1 and s['news_sentiment'] > 0.5


def test_stocktwits_buzz_with_baseline(intel_app):
    intel_app.config['INTEL_STOCKTWITS'] = True
    state = {'n': 4}

    def stream(url):
        msgs = [{'id': i, 'created_at': ISO(NOW - timedelta(minutes=i)),
                 'entities': {'sentiment': {'basic': 'Bullish'}}} for i in range(state['n'])]
        return FakeResponse(url, body={'messages': msgs})

    use_http(intel_app, {'https://api.stocktwits.com/api/2/streams/symbol/ACME.json': stream})
    with intel_app.app_context():
        for hour in range(3):  # build a baseline of ~4 messages
            intel_app.intel._store([dict(i, external_id=f'ACME:base{hour}', event_time=NOW - timedelta(hours=hour + 1))
                                    for i in intel_app.intel._buzz(['ACME'], 'stocktwits')])
        state['n'] = 20
        intel_app.intel.refresh(sources=['stocktwits'])
        buzz = intel_app.intel.summary('ACME')['buzz']['stocktwits']
        assert buzz['mentions'] == 20 and buzz['ratio'] == 5.0 and buzz['lean'] == 1.0
        votes, _ = intel_app.intel.votes('ACME')
        assert votes['social_buzz']['signal'] == 'BUY'


def test_reddit_mentions(intel_app):
    intel_app.config.update(REDDIT_CLIENT_ID='id', REDDIT_CLIENT_SECRET='secret')
    posts = {'data': {'children': [
        {'data': {'title': '$ACME earnings play', 'selftext': '', 'created_utc': NOW.timestamp()}},
        {'data': {'title': 'ACME looks cheap', 'selftext': 'thoughts?', 'created_utc': NOW.timestamp()}},
        {'data': {'title': 'old ACME post', 'selftext': '', 'created_utc': (NOW - timedelta(days=3)).timestamp()}},
    ]}}
    http = use_http(intel_app, {
        'https://www.reddit.com/api/v1/access_token': FakeResponse('t', body={'access_token': 'tok', 'expires_in': 3600}),
        'https://oauth.reddit.com/r/': FakeResponse('p', body=posts),
    })
    with intel_app.app_context():
        intel_app.intel.refresh(sources=['reddit'])
        item = IntelItem.query.filter_by(source='reddit').one()
        assert item.magnitude == 10  # 2 recent posts x 5 subreddits (same fake feed)
    gets = [h for m, u, h in http.calls if m == 'GET']
    assert gets and all(h['Authorization'] == 'Bearer tok' for h in gets)
    assert sum(1 for m, u, _ in http.calls if m == 'POST') == 1  # token reused


def test_failing_source_is_reported_not_fatal(intel_app, client):
    use_http(intel_app, {'https://www.sec.gov/': FakeResponse('https://www.sec.gov/files/x', 403)})
    res = client.post('/api/intel/refresh').get_json()
    sec = next(s for s in res['sources'] if s['source'] == 'sec')
    assert res['result']['sec'] == 0 and '403' in sec['last_error']


# ----------------------------------------------------------- bot decisions
def _signal(app, client, fake_data):
    fake_data.bars['ACME'] = make_bars(n=150, drift=0.002, vol=0.0005, seed=1)
    return client.post('/api/signals/generate', json={'symbols': ['ACME']}).get_json()


def _add(app, **item):
    with app.app_context():
        db.session.add(IntelItem(**{'source': 'test', 'event_time': datetime.utcnow(), 'title': 't', **item}))
        db.session.commit()


def test_bad_news_blocks_a_buy(intel_app, client, fake_data):
    use_http(intel_app, {})
    for i in range(2):
        _add(intel_app, kind='news', external_id=f'n{i}', symbol='ACME', score=-0.8)
    body = _signal(intel_app, client, fake_data)
    assert body['count'] == 0
    vetoed = client.get('/api/intel/status').get_json()['vetoed']
    assert vetoed[0]['symbol'] == 'ACME' and 'bad news' in vetoed[0]['reason']


def test_insider_buying_boosts_and_is_scored(intel_app, client, fake_data):
    use_http(intel_app, {})
    baseline = _signal(intel_app, client, fake_data)['signals'][0]
    with intel_app.app_context():
        IntelItem.query.delete()
        from models import Signal
        Signal.query.delete()
        db.session.commit()
    _add(intel_app, kind='insider', external_id='i1', symbol='ACME', score=1, magnitude=2_000_000,
         details=json.dumps({'owner': 'CEO'}))
    _add(intel_app, kind='news', external_id='n1', symbol='ACME', score=0.7)
    sig = _signal(intel_app, client, fake_data)['signals'][0]
    assert sig['confidence'] == pytest.approx(baseline['confidence'] + 0.06, abs=1e-3)
    assert sig['strategies']['insider_activity']['signal'] == 'BUY'
    assert sig['strategies']['news_sentiment']['signal'] == 'BUY'

    # trade it and close at a profit: the intel sources get scorecard credit
    trade = client.post(f"/api/signals/{sig['id']}/execute", json={}).get_json()['trade']
    fake_data.prices['ACME'] = trade['entry_price'] * 1.01
    client.put(f"/api/trades/close/{trade['id']}", json={})
    with intel_app.app_context():
        names = {p.strategy_name for p in StrategyPerformance.query.all()}
    assert {'insider_activity', 'news_sentiment'} <= names


def test_intel_can_be_display_only(intel_app, client, fake_data):
    use_http(intel_app, {})
    intel_app.config['INTEL_AFFECTS_TRADING'] = False
    for i in range(2):
        _add(intel_app, kind='news', external_id=f'n{i}', symbol='ACME', score=-0.9)
    assert _signal(intel_app, client, fake_data)['count'] == 1


def test_intel_api(intel_app, client, user_client):
    use_http(intel_app, {})
    _add(intel_app, kind='news', external_id='n1', symbol='ACME', score=0.6, title='Acme wins contract')
    _add(intel_app, kind='insider_skip', external_id='s1', symbol='ACME', title='hidden')
    feed = user_client.get('/api/intel/feed').get_json()['items']
    assert [i['title'] for i in feed] == ['Acme wins contract']
    assert user_client.get('/api/intel/feed?kind=insider').get_json()['items'] == []
    row = user_client.get('/api/intel/summary').get_json()['summary'][0]
    assert row['symbol'] == 'ACME' and row['votes'] == {'news_sentiment': 'BUY'}
    assert user_client.post('/api/intel/refresh').status_code == 403
    assert user_client.get('/api/intel/status').status_code == 200
