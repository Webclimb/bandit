"""Turn merged window rows into the features segmentation needs."""

from __future__ import annotations

import math

from .models import WINDOW_DAYS, WINDOWS, Account, AccountFeatures, WindowStats

SIZE_BANDS = {
    "SIZE_1": "SMB", "SIZE_2_TO_10": "SMB", "SIZE_11_TO_50": "SMB", "SIZE_51_TO_200": "SMB",
    "SIZE_201_TO_500": "MID", "SIZE_501_TO_1000": "MID",
    "SIZE_1001_TO_5000": "ENT", "SIZE_5001_TO_10000": "ENT", "SIZE_10001_OR_MORE": "ENT",
}

# Momentum thresholds on the 7d vs 30d daily engagement rate.
SURGE_RATIO = 1.5
COOL_RATIO = 0.5
MIN_ENGAGEMENTS_7D_FOR_SURGE = 3


def _longest(account: Account) -> WindowStats | None:
    for w in reversed(WINDOWS):
        if w in account.windows:
            return account.windows[w]
    return None


def _level(account: Account, window: str) -> int:
    ws = account.windows.get(window)
    return ws.level_rank if ws else -1


def velocity_7_30(account: Account) -> float | None:
    """Daily engagements in the last 7 days divided by daily engagements in the last 30."""
    w7, w30 = account.windows.get("LAST_7_DAYS"), account.windows.get("LAST_30_DAYS")
    e7 = w7.total_engagements if w7 else 0.0
    e30 = w30.total_engagements if w30 else 0.0
    if e30 <= 0:
        return None if e7 <= 0 else math.inf
    return (e7 / WINDOW_DAYS["LAST_7_DAYS"]) / (e30 / WINDOW_DAYS["LAST_30_DAYS"])


def momentum(account: Account, vel: float | None) -> str:
    w7 = account.windows.get("LAST_7_DAYS")
    e7 = w7.total_engagements if w7 else 0.0
    if vel is None:
        return "STEADY"
    if vel >= SURGE_RATIO and e7 >= MIN_ENGAGEMENTS_7D_FOR_SURGE:
        return "SURGING"
    # Engagement level jumping two steps between 30d and 7d also counts as a surge.
    if _level(account, "LAST_7_DAYS") - _level(account, "LAST_30_DAYS") >= 2:
        return "SURGING"
    if vel <= COOL_RATIO:
        return "COOLING"
    return "STEADY"


def hand_raises(account: Account) -> float:
    ws = _longest(account)
    if not ws:
        return 0.0
    m = ws.metrics
    return m.get("paidLeads", 0) + m.get("paidQualifiedLeads", 0) + m.get("conversions", 0)


def tier(account: Account, raises: float) -> str:
    if raises > 0:
        return "HAND_RAISER"
    # Use the best level seen across the recent windows so a hot week is not hidden by a quiet quarter.
    best = max((_level(account, w) for w in ("LAST_7_DAYS", "LAST_30_DAYS", "LAST_90_DAYS")), default=-1)
    if best >= 3:  # HIGH, VERY_HIGH
        return "HOT"
    if best == 2:  # MEDIUM
        return "WARM"
    return "COLD"


def intent_score(account: Account, vel: float | None, raises: float) -> float:
    """0-100 score for ranking accounts inside a bucket. Not used for bucketing itself."""
    level = max(_level(account, w) for w in ("LAST_7_DAYS", "LAST_30_DAYS", "LAST_90_DAYS"))
    ws = _longest(account)
    m = ws.metrics if ws else {}
    score = 0.0
    score += 12 * (level + 1)  # 0..60
    score += min(15, 3 * math.log1p(m.get("paidClicks", 0)))
    score += min(10, 2 * math.log1p(m.get("paidVideoViews", 0)))
    score += 10 if raises > 0 else 0
    if vel is not None:
        score += 5 if vel >= SURGE_RATIO else (-5 if vel <= COOL_RATIO else 0)
    return round(max(0.0, min(100.0, score)), 1)


def build_features(account: Account) -> AccountFeatures:
    vel = velocity_7_30(account)
    raises = hand_raises(account)
    return AccountFeatures(
        account=account,
        size_band=SIZE_BANDS.get(account.company_size or "", "UNKNOWN"),
        tier=tier(account, raises),
        momentum=momentum(account, vel),
        intent_score=intent_score(account, vel, raises),
        velocity_7_30=None if vel is None or math.isinf(vel) else round(vel, 3),
        hand_raises=raises,
    )
