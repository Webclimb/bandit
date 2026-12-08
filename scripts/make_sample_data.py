"""Generate a synthetic Company Intelligence fixture (fake companies) for local runs and tests.

    python scripts/make_sample_data.py > fixtures/sample_company_intelligence.json
"""

import json
import random

LEVELS = ["VERY_LOW", "LOW", "MEDIUM", "HIGH", "VERY_HIGH"]
SIZES = ["SIZE_51_TO_200", "SIZE_201_TO_500", "SIZE_501_TO_1000", "SIZE_1001_TO_5000",
         "SIZE_5001_TO_10000", "SIZE_10001_OR_MORE", "SIZE_11_TO_50"]
INDUSTRIES = ["urn:li:industry:4", "urn:li:industry:6", "urn:li:industry:75", "urn:li:industry:87", "urn:li:industry:135"]
COUNTRIES = ["US", "CA", "GB", "FR", "DE", "AU"]
WORDS = ["Northwind", "Contoso", "Fabrikam", "Tailspin", "Litware", "Adatum", "Proseware", "Woodgrove",
         "Lucerne", "Wingtip", "Alpine", "Coho", "Datum", "Humongous", "Margie", "Trey", "Blue Yonder", "Fourth Coffee"]
SUFFIX = ["Logistics", "Health", "Transit", "Energy", "Retail", "Airports", "Utilities", "City Services"]


def level_from(score):
    return LEVELS[max(0, min(4, int(score)))]


def main(seed=7, n=120):
    rng = random.Random(seed)
    windows = {"LAST_7_DAYS": [], "LAST_30_DAYS": [], "LAST_90_DAYS": []}
    names = set()
    assert n <= len(WORDS) * len(SUFFIX)
    while len(names) < n:
        names.add(f"{rng.choice(WORDS)} {rng.choice(SUFFIX)}")
    for name in sorted(names):
        slug = name.lower().replace(" ", "-")
        base = rng.betavariate(1.3, 3.0) * 5          # long-term engagement 0..5
        trend = rng.choice([-1.5, -0.8, 0, 0, 0, 0.8, 1.8])
        firmo = {
            "companyName": name,
            "companyPageUrl": f"https://www.linkedin.com/company/{slug}",
            "companyWebsite": f"http://www.{slug.replace('-', '')}.example",
            "companySize": rng.choice(SIZES),
            "industry": rng.choice(INDUSTRIES),
            "countryCode": rng.choice(COUNTRIES),
        }
        hand_raiser = rng.random() < 0.06
        for window, days, lvl in (("LAST_90_DAYS", 90, base), ("LAST_30_DAYS", 30, base + trend / 2), ("LAST_7_DAYS", 7, base + trend)):
            lvl = max(0.0, lvl + rng.uniform(-0.3, 0.3))
            if lvl < 0.35 and window == "LAST_7_DAYS" and rng.random() < 0.5:
                continue  # quiet accounts drop out of short windows
            rate = (0.2 + lvl) ** 2                   # engagements per day
            eng = int(rate * days * rng.uniform(0.7, 1.3))
            impr = eng * rng.randint(12, 30)
            windows[window].append({
                **firmo,
                "engagementLevel": level_from(lvl),
                "organicImpressions": impr // 3,
                "organicEngagements": eng // 3,
                "paidImpressions": impr,
                "paidClicks": int(eng * 0.35),
                "paidEngagements": eng - eng // 3,
                "paidLeads": (1 if hand_raiser and window != "LAST_7_DAYS" else 0),
                "paidQualifiedLeads": 0,
                "conversions": (1 if hand_raiser and window == "LAST_90_DAYS" else 0),
                "paidVideoViews": int(eng * rng.uniform(0.1, 0.6)),
                "costInLocalCurrencyPerPaidQualifiedLead": 0.0,
            })
    print(json.dumps(windows, indent=1))


if __name__ == "__main__":
    main()
