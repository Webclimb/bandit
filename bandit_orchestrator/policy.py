"""Segment accounts and choose a funnel bucket for each segment.

V1 uses an editable rules table (config/funnel_rules.json). ThompsonPolicy is the hook for the
contextual bandit: once outcomes (demo requests, document downloads) are logged per segment and
bucket, it samples Beta posteriors and picks the bucket with the best draw, starting from the
rules as a prior.
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass
from pathlib import Path

from .models import AccountFeatures, Bucket, Decision


def segment_key(f: AccountFeatures) -> str:
    return f"{f.size_band}·{f.tier}·{f.momentum}"


def in_control(account_key: str, pct: float, salt: str) -> bool:
    """Deterministic holdout: the same account stays in (or out of) control on every run."""
    if pct <= 0:
        return False
    digest = hashlib.sha256(f"{salt}:{account_key}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64 < pct


@dataclass(frozen=True)
class Rule:
    id: str
    when: dict[str, tuple[str, ...]]
    bucket: Bucket
    why: str = ""

    def matches(self, f: AccountFeatures) -> bool:
        values = {"tier": f.tier, "momentum": f.momentum, "size_band": f.size_band}
        return all(values.get(k) in allowed for k, allowed in self.when.items())


class RulePolicy:
    name = "rules-v1"

    def __init__(self, rules: list[Rule], default: Bucket):
        self.rules = rules
        self.default = default

    @classmethod
    def from_file(cls, path: Path) -> "RulePolicy":
        cfg = json.loads(Path(path).read_text())
        known = {"tier", "momentum", "size_band"}
        rules = []
        for r in cfg["rules"]:
            unknown = set(r.get("when", {})) - known
            if unknown:
                raise ValueError(f"rule {r['id']}: unknown fields {unknown}")
            rules.append(Rule(
                id=r["id"],
                when={k: tuple(v) for k, v in r.get("when", {}).items()},
                bucket=Bucket(r["bucket"]),
                why=r.get("why", ""),
            ))
        return cls(rules, Bucket(cfg.get("default_bucket", "awareness")))

    def explain(self, rule_id: str) -> str:
        for rule in self.rules:
            if rule.id == rule_id:
                return rule.why or rule.id
        return f"No rule matched; default bucket {self.default.value}."

    def choose(self, f: AccountFeatures) -> tuple[Bucket, str]:
        for rule in self.rules:
            if rule.matches(f):
                return rule.bucket, rule.id
        return self.default, "default"


class ThompsonPolicy:
    """Beta-Bernoulli Thompson sampling per (segment, bucket), seeded by the rules.

    outcomes: {segment: {bucket_value: (successes, trials)}}
    Every bucket starts with `prior_strength` pseudo-trials. The rules' bucket is centred on
    `prior_rate`, the others on `prior_rate * alt_ratio`, so with no data the policy mostly follows
    the rules (with some exploration) and moves only as real outcomes arrive.
    """

    name = "thompson-v1"

    def __init__(self, rules: RulePolicy, outcomes: dict[str, dict[str, tuple[int, int]]],
                 prior_rate: float = 0.05, prior_strength: float = 200.0, alt_ratio: float = 0.5,
                 seed: int | None = None):
        self.rules = rules
        self.outcomes = outcomes
        self.prior_rate = prior_rate
        self.prior_strength = prior_strength
        self.alt_ratio = alt_ratio
        self.rng = random.Random(seed)

    def choose(self, f: AccountFeatures) -> tuple[Bucket, str]:
        rule_bucket, rule_id = self.rules.choose(f)
        seg = self.outcomes.get(segment_key(f), {})
        best, best_draw = rule_bucket, -1.0
        for bucket in Bucket:
            rate = self.prior_rate if bucket == rule_bucket else self.prior_rate * self.alt_ratio
            a = 1 + rate * self.prior_strength
            b = 1 + (1 - rate) * self.prior_strength
            s, n = seg.get(bucket.value, (0, 0))
            draw = self.rng.betavariate(a + s, b + (n - s))
            if draw > best_draw:
                best, best_draw = bucket, draw
        return best, (rule_id if best == rule_bucket else f"thompson:{best.value}:over:{rule_id}")

    def explain(self, rule_id: str) -> str:
        if rule_id.startswith("thompson:"):
            _, bucket, _, base = rule_id.split(":", 3)
            return (f"Bandit sampled {bucket} over the rules' choice ({base}) "
                    f"based on observed outcomes for this segment.")
        return self.rules.explain(rule_id)


def decide(features: list[AccountFeatures], policy, control_pct: float, control_salt: str) -> list[Decision]:
    """Decide once per segment so every account in a segment lands in the same bucket."""
    by_segment: dict[str, tuple[Bucket, str]] = {}
    decisions = []
    for f in features:
        seg = segment_key(f)
        if seg not in by_segment:
            by_segment[seg] = policy.choose(f)
        bucket, rule_id = by_segment[seg]
        decisions.append(Decision(
            features=f,
            segment=seg,
            bucket=bucket,
            is_control=in_control(f.account.key, control_pct, control_salt),
            rule_id=rule_id,
            policy=policy.name,
            reason=policy.explain(rule_id),
        ))
    return decisions
