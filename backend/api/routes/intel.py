"""Market intel for the Intel tab"""
import logging
from datetime import datetime, timedelta

from flask import Blueprint, current_app, jsonify, request

from auth import admin_required
from models import IntelItem

logger = logging.getLogger(__name__)

intel_bp = Blueprint('intel', __name__)
KINDS = ('news', 'insider', 'filing', 'buzz', 'anomaly')


@intel_bp.route('/status', methods=['GET'])
def status():
    intel = current_app.intel
    return jsonify({'status': 'success', 'sources': intel.source_status(),
                    'affects_trading': bool(current_app.config.get('INTEL_AFFECTS_TRADING', True))
                    and bool(current_app.config.get('INTEL_ENABLED', True)),
                    'vetoed': getattr(current_app, 'last_scan', {}).get('vetoed', [])}), 200


@intel_bp.route('/summary', methods=['GET'])
def summary():
    """One row per analyzed stock: news mood, insider money, buzz, alerts, and the bot's intel votes"""
    intel = current_app.intel
    rows = []
    for symbol in current_app.scanner.symbols():
        votes, s = intel.votes(symbol)
        s['votes'] = {name: v['signal'] for name, v in votes.items()}
        rows.append(s)
    return jsonify({'status': 'success', 'summary': rows}), 200


@intel_bp.route('/feed', methods=['GET'])
def feed():
    """Latest intel items. Query: kind=news|insider|filing|buzz|anomaly, symbol=AAPL, hours=72, limit=100"""
    hours = min(max(request.args.get('hours', 72, type=int), 1), 24 * 60)
    limit = min(max(request.args.get('limit', 100, type=int), 1), 500)
    query = IntelItem.query.filter(IntelItem.event_time >= datetime.utcnow() - timedelta(hours=hours),
                                   IntelItem.kind.in_(KINDS))
    kind = request.args.get('kind')
    if kind in KINDS:
        query = query.filter(IntelItem.kind == kind)
    symbol = (request.args.get('symbol') or '').strip().upper()
    if symbol:
        query = query.filter(IntelItem.symbol == symbol)
    items = query.order_by(IntelItem.event_time.desc(), IntelItem.id.desc()).limit(limit).all()
    return jsonify({'status': 'success', 'items': [i.to_dict() for i in items]}), 200


@intel_bp.route('/refresh', methods=['POST'])
@admin_required
def refresh():
    """Run every intel source now (SEC included)"""
    try:
        result = current_app.intel.refresh(force_sec=True)
        return jsonify({'status': 'success', 'result': result,
                        'sources': current_app.intel.source_status()}), 200
    except Exception as e:
        logger.error(f"Intel refresh failed: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500
