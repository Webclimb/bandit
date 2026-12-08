"""Core data types shared by every stage of the run."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

# Lookback windows the Company Intelligence API accepts (filterCriteria.lookbackWindow).
WINDOWS = (
    "LAST_7_DAYS",
    "LAST_30_DAYS",
    "LAST_60_DAYS",
    "LAST_90_DAYS",
    "LAST_180_DAYS",
    "LAST_365_DAYS",
)
WINDOW_DAYS = {w: int(w.split("_")[1]) for w in WINDOWS}

# engagementLevel values, lowest first. Absent from a window counts as -1.
ENGAGEMENT_LEVELS = ("VERY_LOW", "LOW", "MEDIUM", "HIGH", "VERY_HIGH")
LEVEL_RANK = {lvl: i for i, lvl in enumerate(ENGAGEMENT_LEVELS)}

# Numeric metrics on each accountIntelligence element.
METRIC_FIELDS = (
    "organicImpressions",
    "organicEngagements",
    "paidImpressions",
    "paidClicks",
    "paidEngagements",
    "paidLeads",
    "paidQualifiedLeads",
    "conversions",
    "paidVideoViews",
)


class Bucket(str, Enum):
    """The three funnel stages an account segment can be pushed into."""

    AWARENESS = "awareness"
    MID_FUNNEL = "mid_funnel"  # case study / document offer
    LOWER_FUNNEL = "lower_funnel"  # "watch a demo" ad

    @property
    def label(self) -> str:
        return {
            Bucket.AWARENESS: "Awareness",
            Bucket.MID_FUNNEL: "Mid-funnel · case study",
            Bucket.LOWER_FUNNEL: "Lower funnel · watch a demo",
        }[self]


@dataclass
class WindowStats:
    """One company's row from one lookback window."""

    engagement_level: str | None
    metrics: dict[str, float]

    @property
    def level_rank(self) -> int:
        return LEVEL_RANK.get(self.engagement_level or "", -1)

    @property
    def total_engagements(self) -> float:
        return self.metrics.get("paidEngagements", 0) + self.metrics.get("organicEngagements", 0)


@dataclass
class Account:
    """A company merged across every lookback window we pulled."""

    key: str
    name: str
    website: str | None = None
    page_url: str | None = None
    company_size: str | None = None
    industry: str | None = None
    country_code: str | None = None
    windows: dict[str, WindowStats] = field(default_factory=dict)


@dataclass
class AccountFeatures:
    account: Account
    size_band: str  # SMB | MID | ENT | UNKNOWN
    tier: str  # COLD | WARM | HOT | HAND_RAISER
    momentum: str  # SURGING | STEADY | COOLING
    intent_score: float  # 0-100
    velocity_7_30: float | None  # daily engagement rate, 7d vs 30d
    hand_raises: float  # leads + qualified leads + conversions, longest window


@dataclass
class Decision:
    features: AccountFeatures
    segment: str
    bucket: Bucket
    is_control: bool
    rule_id: str
    policy: str
    reason: str = ""  # human-readable why, from the rule that fired
    previous_bucket: Bucket | None = None  # from the CDP accounts table, when available
    bucket_since: str | None = None  # ISO date the account entered its current bucket
