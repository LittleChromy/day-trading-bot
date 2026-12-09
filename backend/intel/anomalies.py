"""
Unusual market activity, computed from price and volume bars:

* volume spike   - the latest bar traded far more shares than usual
* price shock    - the latest bar moved far more than the stock normally moves
* big day move   - the stock is up or down a lot since yesterday's close
"""
import math

import numpy as np

VOLUME_SPIKE_RATIO = 3.0
PRICE_SHOCK_Z = 3.0
BIG_DAY_MOVE_PCT = 6.0


def detect(symbol, bars, day_change_pct=None):
    """Returns a list of intel item dicts (usually empty)"""
    found = []
    if bars is not None and len(bars) >= 30:
        last_time = bars.index[-1]
        volume = bars['volume'].to_numpy(dtype=float)
        close = bars['close'].to_numpy(dtype=float)
        avg_volume = float(np.mean(volume[-21:-1]))
        returns = np.diff(close) / close[:-1]
        last_return = float(returns[-1])
        std = float(np.std(returns[-51:-1])) if len(returns) > 10 else 0.0
        stamp = str(last_time)

        if avg_volume > 0 and volume[-1] / avg_volume >= VOLUME_SPIKE_RATIO:
            ratio = volume[-1] / avg_volume
            direction = 1.0 if last_return > 0 else -1.0 if last_return < 0 else 0.0
            found.append({
                'kind': 'anomaly', 'source': 'market', 'external_id': f'vol:{symbol}:{stamp}', 'symbol': symbol,
                'event_time': last_time.to_pydatetime().replace(tzinfo=None) if hasattr(last_time, 'to_pydatetime') else None,
                'title': f'Volume spike: {ratio:.1f}x normal volume while price moved {last_return * 100:+.2f}%',
                'score': direction, 'magnitude': round(ratio, 2),
                'details': {'type': 'volume_spike', 'ratio': round(ratio, 2), 'return_pct': round(last_return * 100, 3)},
            })
        if std > 0 and math.isfinite(last_return) and abs(last_return) / std >= PRICE_SHOCK_Z:
            z = last_return / std
            found.append({
                'kind': 'anomaly', 'source': 'market', 'external_id': f'px:{symbol}:{stamp}', 'symbol': symbol,
                'event_time': last_time.to_pydatetime().replace(tzinfo=None) if hasattr(last_time, 'to_pydatetime') else None,
                'title': f'Price shock: {last_return * 100:+.2f}% in one bar ({abs(z):.1f}x its usual move)',
                'score': 1.0 if z > 0 else -1.0, 'magnitude': round(z, 2),
                'details': {'type': 'price_shock', 'z': round(z, 2), 'return_pct': round(last_return * 100, 3)},
            })
    if day_change_pct is not None and abs(day_change_pct) >= BIG_DAY_MOVE_PCT:
        from datetime import datetime
        today = datetime.utcnow().strftime('%Y-%m-%d')
        found.append({
            'kind': 'anomaly', 'source': 'market', 'external_id': f'day:{symbol}:{today}:{int(day_change_pct > 0)}',
            'symbol': symbol, 'event_time': datetime.utcnow(),
            'title': f'Big move today: {day_change_pct:+.1f}% since yesterday\'s close',
            'score': 1.0 if day_change_pct > 0 else -1.0, 'magnitude': round(day_change_pct, 2),
            'details': {'type': 'big_day_move', 'change_pct': round(day_change_pct, 2)},
        })
    for item in found:
        if item.get('event_time') is None:
            from datetime import datetime
            item['event_time'] = datetime.utcnow()
    return found
