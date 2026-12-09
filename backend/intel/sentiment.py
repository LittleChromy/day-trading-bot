"""
Headline sentiment with a small finance word list. Runs locally: no model download,
no external AI service. It is deliberately simple and conservative: most headlines
score 0 (neutral), and only clearly positive/negative wording moves the score.
"""
import re

POSITIVE = {
    'beat': 1.0, 'beats': 1.0, 'tops': 0.8, 'surge': 1.0, 'surges': 1.0, 'soar': 1.0, 'soars': 1.0,
    'jump': 0.7, 'jumps': 0.7, 'rally': 0.7, 'rallies': 0.7, 'gain': 0.5, 'gains': 0.5, 'rises': 0.5,
    'climbs': 0.5, 'record': 0.6, 'upgrade': 1.0, 'upgrades': 1.0, 'upgraded': 1.0, 'outperform': 0.8,
    'buy rating': 0.8, 'raises guidance': 1.2, 'raises outlook': 1.2, 'raises forecast': 1.2,
    'boosts guidance': 1.2, 'strong demand': 0.8, 'approval': 0.9, 'approved': 0.9, 'approves': 0.9,
    'wins': 0.6, 'awarded': 0.6, 'contract': 0.3, 'partnership': 0.5, 'buyback': 0.7, 'repurchase': 0.6,
    'dividend increase': 0.8, 'raises dividend': 0.8, 'profit': 0.3, 'profitable': 0.6, 'breakthrough': 0.7,
    'expands': 0.4, 'acquire': 0.3, 'to be acquired': 1.0, 'takeover': 0.6, 'bullish': 0.8, 'all-time high': 0.8,
}
NEGATIVE = {
    'miss': 1.0, 'misses': 1.0, 'missed': 1.0, 'plunge': 1.2, 'plunges': 1.2, 'plummets': 1.2,
    'tumble': 1.0, 'tumbles': 1.0, 'sinks': 0.9, 'slump': 0.9, 'slumps': 0.9, 'falls': 0.5, 'drops': 0.5,
    'declines': 0.5, 'slides': 0.6, 'downgrade': 1.0, 'downgrades': 1.0, 'downgraded': 1.0,
    'underperform': 0.8, 'sell rating': 0.8, 'cuts guidance': 1.2, 'lowers guidance': 1.2,
    'cuts outlook': 1.2, 'lowers outlook': 1.2, 'cuts forecast': 1.2, 'weak demand': 0.8, 'warning': 0.7,
    'warns': 0.8, 'lawsuit': 0.8, 'sued': 0.8, 'probe': 0.9, 'investigation': 0.9, 'subpoena': 1.0,
    'fraud': 1.3, 'charged': 0.9, 'recall': 0.9, 'recalls': 0.9, 'bankruptcy': 1.5, 'chapter 11': 1.5,
    'default': 1.0, 'layoffs': 0.6, 'cuts jobs': 0.6, 'delay': 0.6, 'delayed': 0.6, 'halted': 1.0,
    'halt': 0.8, 'short seller': 1.0, 'short report': 1.1, 'offering': 0.6, 'dilution': 0.9,
    'resigns': 0.6, 'loss': 0.4, 'losses': 0.4, 'bearish': 0.8, 'rejected': 0.8, 'rejects': 0.8,
    'fine': 0.4, 'fined': 0.8, 'penalty': 0.7, 'crash': 1.2, 'selloff': 0.9, 'sell-off': 0.9,
}
NEGATORS = {'not', 'no', "n't", 'never', 'without', 'fails to', 'denies'}

_TOKEN = re.compile(r"[a-z0-9'\-]+")


def _find(text, phrase):
    return re.search(r'(?<![a-z0-9])' + re.escape(phrase) + r'(?![a-z0-9])', text)


def score_text(text):
    """
    Returns a score from -1 (clearly negative) to +1 (clearly positive), 0 when the
    text has no clear finance wording.
    """
    text = (text or '').lower()
    if not text:
        return 0.0
    total = 0.0
    hits = 0
    for words, sign in ((POSITIVE, 1), (NEGATIVE, -1)):
        for phrase, weight in words.items():
            match = _find(text, phrase)
            if not match:
                continue
            before = text[max(0, match.start() - 25):match.start()]
            negated = any(_find(before, n) for n in NEGATORS)
            total += -sign * weight if negated else sign * weight
            hits += 1
    if not hits:
        return 0.0
    # squash: one strong word ~ +-0.6, several agreeing words approach +-1
    return max(-1.0, min(1.0, total / (abs(total) + 0.6))) if total else 0.0
