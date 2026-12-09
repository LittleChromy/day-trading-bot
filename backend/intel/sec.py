"""
SEC EDGAR collector: what insiders (CEOs, directors, 10%+ owners - including
billionaire founders and funds) actually bought and sold, from the Form 4
filings they are legally required to submit within two business days, plus
Schedule 13D/13G filings (someone took a 5%+ stake).

SEC rules: identify yourself in the User-Agent (SEC_USER_AGENT, e.g.
"DayTradingBot you@example.com") and stay under 10 requests per second.
"""
import logging
import time
from datetime import datetime, timedelta

try:
    from defusedxml import ElementTree as ET
except ImportError:  # pragma: no cover
    from xml.etree import ElementTree as ET

logger = logging.getLogger(__name__)

TICKERS_URL = 'https://www.sec.gov/files/company_tickers.json'
SUBMISSIONS_URL = 'https://data.sec.gov/submissions/CIK{cik:010d}.json'
ARCHIVE_URL = 'https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}'
FILING_INDEX_URL = 'https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/'
STAKE_FORMS = {'SC 13D', 'SC 13D/A', 'SC 13G', 'SC 13G/A', 'SCHEDULE 13D', 'SCHEDULE 13D/A',
               'SCHEDULE 13G', 'SCHEDULE 13G/A'}
# Open-market trades only. Grants (A), option exercises (M), tax withholding (F) and
# gifts (G) say nothing about what the insider thinks of the stock.
CODES = {'P': 'bought', 'S': 'sold'}


class SecClient:
    def __init__(self, http, user_agent, min_interval=0.15):
        self.http = http
        self.headers = {'User-Agent': user_agent, 'Accept-Encoding': 'gzip, deflate'}
        self.min_interval = min_interval
        self._last = 0.0
        self._tickers = None
        self._tickers_at = 0.0

    def _get(self, url):
        wait = self.min_interval - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.time()
        response = self.http.get(url, headers=self.headers, timeout=20)
        response.raise_for_status()
        return response

    def cik_for(self, symbol):
        if self._tickers is None or time.time() - self._tickers_at > 86400:
            data = self._get(TICKERS_URL).json()
            self._tickers = {str(row['ticker']).upper(): int(row['cik_str']) for row in data.values()}
            self._tickers_at = time.time()
        return self._tickers.get(symbol.upper())

    def recent_filings(self, cik, days):
        recent = self._get(SUBMISSIONS_URL.format(cik=cik)).json().get('filings', {}).get('recent', {})
        cutoff = (datetime.utcnow() - timedelta(days=days)).strftime('%Y-%m-%d')
        forms = recent.get('form', [])
        for i, form in enumerate(forms):
            filed = recent['filingDate'][i]
            if filed < cutoff:
                break  # newest first
            yield {
                'form': form,
                'accession': recent['accessionNumber'][i],
                'filed': filed,
                'document': recent.get('primaryDocument', [''] * len(forms))[i],
            }

    def form4_xml(self, cik, accession, document):
        # primaryDocument is the styled HTML view ("xslF345X05/form4.xml"); the raw XML sits
        # next to it without the stylesheet folder
        raw = document.split('/')[-1]
        url = ARCHIVE_URL.format(cik=cik, accession=accession.replace('-', ''), document=raw)
        return self._get(url).content, url


def _text(node, path):
    found = node.find(path)
    return found.text.strip() if found is not None and found.text else None


def _num(node, path):
    try:
        return float(_text(node, path))
    except (TypeError, ValueError):
        return None


def parse_form4(xml_bytes):
    """
    Returns (owner, role, [transactions]) where each transaction is
    {'code', 'shares', 'price', 'date', 'value'} for open-market buys/sells only.
    """
    root = ET.fromstring(xml_bytes)
    owner = _text(root, './reportingOwner/reportingOwnerId/rptOwnerName') or 'Unknown insider'
    rel = root.find('./reportingOwner/reportingOwnerRelationship')
    roles = []
    if rel is not None:
        title = _text(rel, 'officerTitle')
        if _text(rel, 'isOfficer') in ('1', 'true') and title:
            roles.append(title)
        elif _text(rel, 'isOfficer') in ('1', 'true'):
            roles.append('Officer')
        if _text(rel, 'isDirector') in ('1', 'true'):
            roles.append('Director')
        if _text(rel, 'isTenPercentOwner') in ('1', 'true'):
            roles.append('10% owner')
    transactions = []
    for tx in root.findall('./nonDerivativeTable/nonDerivativeTransaction'):
        code = _text(tx, './transactionCoding/transactionCode')
        if code not in CODES:
            continue
        shares = _num(tx, './transactionAmounts/transactionShares/value') or 0.0
        price = _num(tx, './transactionAmounts/transactionPricePerShare/value') or 0.0
        transactions.append({
            'code': code,
            'shares': shares,
            'price': price,
            'date': _text(tx, './transactionDate/value'),
            'value': shares * price,
        })
    return owner, ', '.join(roles) or 'Insider', transactions


def _money(value):
    value = abs(value)
    if value >= 1e9:
        return f'${value / 1e9:.1f}B'
    if value >= 1e6:
        return f'${value / 1e6:.1f}M'
    if value >= 1e3:
        return f'${value / 1e3:.0f}K'
    return f'${value:.0f}'


def collect_sec(client, symbols, days=30, max_form4_per_symbol=12, known=lambda key: False):
    """
    Yields intel item dicts. `known(external_id)` lets the caller skip filings it has
    already stored, so each Form 4 is downloaded only once.
    """
    for symbol in symbols:
        try:
            cik = client.cik_for(symbol)
        except Exception as e:
            logger.warning(f"SEC ticker lookup failed: {e}")
            raise
        if not cik:
            continue  # ETFs and some foreign listings have no CIK entry
        fetched = 0
        for filing in client.recent_filings(cik, days):
            form = filing['form']
            key = f"{filing['accession']}:{symbol}"
            if known(key):
                continue
            filed_at = datetime.strptime(filing['filed'], '%Y-%m-%d')
            if form in STAKE_FORMS:
                activist = '13D' in form
                yield {
                    'kind': 'filing', 'source': 'sec', 'external_id': key, 'symbol': symbol,
                    'event_time': filed_at,
                    'title': f"{form}: an investor reported a 5%+ stake"
                             + (' and may push for changes (activist)' if activist else ' (passive)'),
                    'url': FILING_INDEX_URL.format(cik=cik, accession=filing['accession'].replace('-', '')),
                    'score': 0.3 if activist else 0.1,
                    'details': {'form': form, 'filed': filing['filed']},
                }
            elif form == '4' and fetched < max_form4_per_symbol:
                fetched += 1
                try:
                    xml, url = client.form4_xml(cik, filing['accession'], filing['document'])
                    owner, role, txs = parse_form4(xml)
                except Exception as e:
                    logger.info(f"Skipping Form 4 {filing['accession']} for {symbol}: {e}")
                    continue
                if not txs:
                    # grants, exercises and the like: remember it so it is not downloaded again
                    yield {'kind': 'insider_skip', 'source': 'sec', 'external_id': key, 'symbol': symbol,
                           'event_time': filed_at, 'title': 'no open-market trade', 'details': {}}
                    continue
                bought = sum(t['value'] for t in txs if t['code'] == 'P')
                sold = sum(t['value'] for t in txs if t['code'] == 'S')
                net = bought - sold
                shares = sum(t['shares'] for t in txs)
                avg_price = (bought + sold) / shares if shares else 0
                verb = 'bought' if net >= 0 else 'sold'
                yield {
                    'kind': 'insider', 'source': 'sec', 'external_id': key, 'symbol': symbol,
                    'event_time': filed_at,
                    'title': f"{owner} ({role}) {verb} {shares:,.0f} shares at ~${avg_price:,.2f} ({_money(net)})",
                    'url': url,
                    'score': 1.0 if net > 0 else -1.0,
                    'magnitude': round(net, 2),
                    'details': {'owner': owner, 'role': role, 'transactions': txs, 'filed': filing['filed']},
                }
