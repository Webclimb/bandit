"""Self-contained HTML run report in the Holotable design language (dark default, light toggle)."""

from __future__ import annotations

import html
import json
from collections import Counter

from .config import PACKAGE_DIR
from .models import Bucket, Decision

FONTS = ("https://fonts.googleapis.com/css2?family=Outfit:wght@300;400;500;600;700"
         "&family=Manrope:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap")


SHORT = {Bucket.AWARENESS: "Awareness", Bucket.MID_FUNNEL: "Mid", Bucket.LOWER_FUNNEL: "Lower"}


def _e(s) -> str:
    return html.escape("" if s is None else str(s))


def render_report(decisions: list[Decision], run_date: str, source: str, windows: tuple[str, ...],
                  segments: list[dict], provenance: str) -> str:
    css = (PACKAGE_DIR / "assets" / "holotable.css").read_text()
    js = (PACKAGE_DIR / "assets" / "holotable.js").read_text()
    real = source in ("linkedin", "bigquery")

    treatment = [d for d in decisions if not d.is_control]
    control = [d for d in decisions if d.is_control]
    counts = Counter(d.bucket for d in treatment)
    # Entity colours follow volume order (largest first), per Holotable.
    order = sorted(Bucket, key=lambda b: -counts.get(b, 0))
    colour = {b: f"var(--hx-e{i + 1})" for i, b in enumerate(order)}
    badge = {"text": "Real counts", "kind": "real"} if real else {"text": "Sample counts", "kind": "sample"}
    hero = {
        "variant": "B",
        "hero": {
            "eyebrow": "01 // Accounts pushed · all buckets",
            "value": str(len(treatment)),
            "blurb": "Accounts assigned to a funnel audience this run, control holdout excluded.",
            "stats": [
                {"value": str(len(segments)), "label": "Segments"},
                {"value": str(len(control)), "label": "Control"},
                {"value": str(len(decisions)), "label": "Seen"},
            ],
        },
        "labels": {"entity": "Bucket", "volume": "Accounts", "money": "", "rate": ""},
        "rows": [{"name": SHORT[b], "volume": counts.get(b, 0)} for b in order],
        "badge": badge,
        "title": "Accounts by bucket · " + run_date,
        "note": "One cell = one account." + ("" if real else " Fixture data: all counts are samples."),
    }

    def kpi(b: Bucket) -> str:
        return (f'<div class="hx-glass hx-kpi"><div class="hx-kpi__head"><span class="hx-kpi__key" style="background:{colour[b]}"></span>'
                f'<span class="hx-label">{_e(b.label)}</span></div><div class="hx-kpi__value">{counts.get(b, 0)}</div>'
                f'<div class="hx-kpi__sub">{sum(1 for s in segments if s["bucket"] == b.value)} segments</div></div>')

    kpis = "".join(kpi(b) for b in Bucket) + (
        '<div class="hx-glass hx-kpi"><div class="hx-kpi__head"><span class="hx-kpi__key" style="background:var(--hx-e5)"></span>'
        f'<span class="hx-label">Control holdout</span></div><div class="hx-kpi__value">{len(control)}</div>'
        '<div class="hx-kpi__sub">not moved · lift baseline</div></div>')

    # Panel 02: accounts per segment as LED blocks, coloured by bucket.
    max_seg = max((s["accounts"] for s in segments), default=1)
    unit = max(1, -(-max_seg // 40))
    led = "".join(
        f'<div class="hx-led-row"><span class="hx-note hx-trunc" style="font-size:12px" title="{_e(s["rule_id"])}">{_e(s["segment"])}</span>'
        f'<span class="hx-led">{"".join(f"<i style=\"background:{colour[Bucket(s["bucket"])]}\"></i>" for _ in range(max(1, round(s["accounts"] / unit))))}</span>'
        f'<span class="hx-num" style="font-size:18px;text-align:right">{s["accounts"]}</span></div>'
        for s in segments)
    legend = "".join(f'<span><i style="background:{colour[b]}"></i>{_e(b.value.replace("_", " "))}</span>' for b in Bucket)

    # Panel 03: top lower-funnel accounts by intent score.
    top = sorted((d for d in treatment if d.bucket == Bucket.LOWER_FUNNEL), key=lambda d: -d.features.intent_score)[:10]
    top_rows = "".join(
        f'<div class="hx-meter-row"><span class="hx-note hx-trunc" title="{_e(d.features.account.name)}">{_e(d.features.account.name)}</span>'
        f'<span class="hx-meter"><i style="width:{d.features.intent_score:.0f}%;background:var(--hx-cyan)"></i></span>'
        f'<span class="hx-num" style="font-size:15px;text-align:right">{d.features.intent_score:.0f}</span></div>'
        for d in top) or '<p class="hx-small hx-muted">No accounts in the lower funnel this run.</p>'

    rows = "".join(
        f'<tr data-bucket="{d.bucket.value if not d.is_control else "control"}">'
        f'<td>{_e(d.features.account.name)}</td>'
        f'<td class="hx-id">{_e(d.segment)}</td>'
        f'<td>{"<span class=\"hx-chip hx-chip--count\">Control</span>" if d.is_control else f"<span class=\"hx-chip hx-chip--info\">{_e(d.bucket.value.replace("_", " "))}</span>"}</td>'
        f'<td class="hx-id">{_e(d.rule_id)}</td>'
        f'<td style="text-align:right" class="hx-num">{d.features.intent_score:.0f}</td>'
        f'<td style="text-align:right" class="hx-id">{"" if d.features.velocity_7_30 is None else f"{d.features.velocity_7_30:.2f}"}</td></tr>'
        for d in sorted(decisions, key=lambda d: (d.is_control, d.bucket.value, -d.features.intent_score)))

    sample_badge = ('<span class="hx-badge hx-badge--real">Real counts</span>' if real
                    else '<span class="hx-badge hx-badge--sample">Sample data</span>')
    window_note = " · ".join(w.replace("LAST_", "").replace("_DAYS", "D") for w in windows)

    return f"""<!doctype html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bandit orchestration · {_e(run_date)}</title>
<link rel="stylesheet" href="{FONTS}">
<style>{css}</style>
</head>
<body style="margin:0">
<div class="hx-page">
  <svg class="hx-floor" aria-hidden="true" viewBox="0 0 1440 420" preserveAspectRatio="xMidYMin slice">
    <path d="M720 120 L-480 420 M720 120 L-120 420 M720 120 L240 420 M720 120 L600 420 M720 120 L840 420 M720 120 L1200 420 M720 120 L1560 420 M720 120 L1920 420"></path>
    <path d="M380 205 H1060 M220 245 H1220 M40 290 H1400 M-160 340 H1600 M-400 400 H1840"></path>
  </svg>
  <div class="hx-wrap">
    <header class="hx-glass hx-bar">
      <div class="hx-brand">
        <span class="hx-wordmark">GENETEC</span>
        <span style="display:flex;flex-direction:column">
          <span class="hx-app">Bandit orchestration</span>
          <span class="hx-note">LINKEDIN COMPANY INTELLIGENCE · {_e(window_note)}</span>
        </span>
      </div>
      <nav class="hx-nav" aria-label="View"><a href="#" aria-current="page">Funnel buckets</a></nav>
      <div class="hx-actions">
        <span class="hx-chip {'hx-chip--live' if real else 'hx-chip--warn'}">{'<span class="hx-dot"></span>' if real else ''}{'Run' if real else 'Fixture run'} {_e(run_date)}</span>
        <button type="button" class="hx-tab" id="themeToggle" aria-pressed="false">Light</button>
      </div>
    </header>

    <section class="hx-row">
      <div class="hx-grow" style="overflow-x:auto"><div id="hero"></div></div>
      <div class="hx-side hx-kpis">{kpis}</div>
    </section>

    <section class="hx-glass hx-filters" aria-label="Filters">
      <label class="hx-field"><span class="hx-label">Bucket</span>
        <select class="hx-input" id="fBucket"><option value="">All buckets</option>
          {''.join(f'<option value="{b.value}">{_e(b.label)}</option>' for b in Bucket)}<option value="control">Control holdout</option></select></label>
      <label class="hx-field"><span class="hx-label">Search</span><input class="hx-input" id="fSearch" type="search" placeholder="Company, segment, rule…"></label>
    </section>

    <section class="hx-row">
      <div class="hx-glass hx-pad hx-half">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:18px">
          <h2 class="hx-title">02 // Accounts by segment</h2>
          <div class="hx-legend hx-label">{legend}</div>
        </div>
        <div style="display:flex;flex-direction:column;gap:10px">{led}</div>
        <p class="hx-note" style="margin:14px 0 0">1 block ≈ {unit} account{'s' if unit > 1 else ''} · segment = size · tier · momentum. Includes control accounts.</p>
      </div>
      <div class="hx-glass hx-pad hx-half">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:18px">
          <h2 class="hx-title">03 // Top demo-ad accounts · intent score</h2>{sample_badge}
        </div>
        <div style="display:flex;flex-direction:column;gap:9px">{top_rows}</div>
        <p class="hx-note" style="margin:14px 0 0">Intent score 0–100 from engagement level, clicks, video views, hand-raises and 7D vs 30D momentum.</p>
      </div>
    </section>

    <section class="hx-glass hx-pad">
      <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:12px">
        <h3 class="hx-title" style="flex:1 1 360px">04 // Account decisions · {_e(run_date)}</h3>
        <span class="hx-chip hx-chip--count" id="rowCount">{len(decisions)} accounts</span>
      </div>
      <div class="hx-table-wrap" style="max-height:640px;overflow:auto">
        <table class="hx-table">
          <thead><tr><th>Company</th><th>Segment</th><th>Bucket</th><th>Rule</th><th style="text-align:right">Intent</th><th style="text-align:right">Velocity 7D/30D</th></tr></thead>
          <tbody id="rows">{rows}</tbody>
        </table>
      </div>
    </section>

    <footer class="hx-footer">
      <span>READ-ONLY</span>
      <span>{_e(provenance)}</span>
      <span>RUN {_e(run_date)}</span>
      <span style="flex:1 1 320px">Accounts pushed = accounts in a funnel audience this run, excluding the control holdout</span>
    </footer>
  </div>
</div>
<script>{js}</script>
<script>
  Holotable.scorecard(document.getElementById('hero'), {json.dumps(hero)});
  var t = document.getElementById('themeToggle');
  t.addEventListener('click', function () {{
    var light = document.documentElement.getAttribute('data-theme') !== 'light';
    document.documentElement.setAttribute('data-theme', light ? 'light' : 'dark');
    t.textContent = light ? 'Dark' : 'Light'; t.setAttribute('aria-pressed', String(light));
  }});
  if (new URLSearchParams(location.search).get('theme') === 'light') t.click();
  var fb = document.getElementById('fBucket'), fs = document.getElementById('fSearch');
  function filter() {{
    var b = fb.value, q = fs.value.trim().toLowerCase(), n = 0;
    document.querySelectorAll('#rows tr').forEach(function (tr) {{
      var show = (!b || tr.dataset.bucket === b) && (!q || tr.textContent.toLowerCase().indexOf(q) >= 0);
      tr.style.display = show ? '' : 'none'; if (show) n++;
    }});
    document.getElementById('rowCount').textContent = n + ' accounts';
  }}
  fb.addEventListener('change', filter); fs.addEventListener('input', filter);
</script>
</body>
</html>
"""
