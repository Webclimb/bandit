/* ==========================================================================
   Genetec Holotable — hero scorecard renderers (variants A–F)
   Plain JavaScript, no dependencies. Requires holotable.css.

   Usage:
     Holotable.scorecard(document.getElementById('hero'), {
       variant: 'A',                       // 'A' … 'F' (see SKILL.md)
       hero: { eyebrow: '01 // Active ads · all accounts', value: '420',
               blurb: 'Every ad that is running now…',
               stats: [{ value: '55', label: 'Campaigns' }] },
       labels: { entity: 'Account', volume: 'Live ads', money: 'Spend · 7D', rate: 'CTR · 7D',
                 moneyShort: 'Spend', rateShort: 'CTR' },
       rows: [{ name: 'NA', volume: 200, money: 9000, rate: 0.64 }, …],
       benchmark: 0.78,                    // rate the D/E/F variants compare against
       badge: { text: 'Sample values', kind: 'sample' },   // or kind: 'real'
       title: 'Accounts · scorecard',      // optional, a default exists per variant
       note: 'Footnote…'                   // optional, a default exists per variant
     });

   rows[].volume = a count (the real, always-available number)
   rows[].money  = spend / cost in currency units
   rows[].rate   = a percentage expressed in percent (0.64 means 0.64%)
   ========================================================================== */
(function (root) {
  'use strict';

  var MINUS = '−';

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function upper(s) { return String(s == null ? '' : s).toUpperCase(); }
  function entityColor(i) { return 'var(--hx-e' + ((i % 6) + 1) + ')'; }
  function defaultMoney(v) {
    if (v >= 1e6) return '$' + (v / 1e6).toFixed(1) + 'M';
    if (v >= 1e3) return '$' + (v / 1e3).toFixed(1) + 'K';
    return '$' + Math.round(v);
  }
  function defaultRate(v) { return v.toFixed(2) + '%'; }
  function signed(d) { return (d >= 0 ? '+' : MINUS) + Math.abs(d).toFixed(2); }
  function max(rows, key) { return rows.reduce(function (m, r) { return Math.max(m, r[key] || 0); }, 0) || 1; }
  function mean(rows, key) { return rows.reduce(function (s, r) { return s + (r[key] || 0); }, 0) / (rows.length || 1); }

  /* Diverging band of a rate vs the benchmark, in percentage points. */
  function band(diff, bands) {
    var near = bands.near, mild = bands.mild;
    if (Math.abs(diff) <= near) return 3;
    if (diff > 0) return diff <= mild ? 4 : 5;
    return -diff <= mild ? 2 : 1;
  }

  /* ---------- Shared shell ---------------------------------------------- */
  function heroHtml(h) {
    var stats = (h.stats || []).map(function (s) {
      return '<div class="hx-sc__stat"><b>' + esc(s.value) + '</b> <span>' + esc(s.label) + '</span></div>';
    }).join('');
    return '<div class="hx-sc__hero">' +
      '<div class="hx-sc__eyebrow">' + esc(h.eyebrow) + '</div>' +
      '<div class="hx-sc__value">' + esc(h.value) + '</div>' +
      (h.blurb ? '<div class="hx-sc__blurb">' + esc(h.blurb) + '</div>' : '') +
      (stats ? '<div class="hx-sc__stats">' + stats + '</div>' : '') +
      '</div>';
  }
  function panelHtml(title, badge, body, note, bodyClass) {
    var b = badge ? '<span class="hx-badge hx-badge--' + (badge.kind === 'real' ? 'real' : 'sample') + '">' + esc(badge.text) + '</span>' : '';
    return '<div class="hx-sc__panel">' +
      '<div class="hx-sc__head"><div class="hx-sc__title">' + esc(title) + '</div>' + b + '</div>' +
      '<div class="hx-sc__body ' + (bodyClass || '') + '">' + body + '</div>' +
      (note ? '<div class="hx-sc__foot">' + esc(note) + '</div>' : '') +
      '</div>';
  }

  /* ---------- A · Scorecard rows ---------------------------------------- */
  function renderA(c) {
    var L = c.labels, mv = max(c.rows, 'volume'), mm = max(c.rows, 'money');
    var head = '<div class="hx-a__header hx-sc__colhead">' +
      '<div class="hx-a__c1">' + esc(upper(L.entity)) + '</div><div class="hx-a__c2">' + esc(upper(L.volume)) + '</div>' +
      '<div class="hx-a__c3">' + esc(upper(L.money)) + '</div><div class="hx-a__c4">' + esc(upper(L.rate)) + '</div></div>';
    var rows = c.rows.map(function (r, i) {
      var vw = Math.max(2, Math.round(r.volume / mv * 52)), mw = Math.max(2, Math.round(r.money / mm * 30));
      return '<div class="hx-a__row">' +
        '<div class="hx-a__c1"><span class="hx-sc__swatch" style="background:' + entityColor(i) + '"></span><span>' + esc(upper(r.name)) + '</span></div>' +
        '<div class="hx-a__c2"><span class="hx-sc__bar" style="width:' + vw + 'px;background:var(--hx-volume)' + (vw < 4 ? ';border-radius:0' : '') + '"></span><span>' + esc(r.volume) + '</span></div>' +
        '<div class="hx-a__c3"><span class="hx-sc__bar" style="width:' + mw + 'px;background:var(--hx-money)' + (mw < 6 ? ';border-radius:0 2px 2px 0' : '') + '"></span><span>' + esc(c.fmt.money(r.money)) + '</span></div>' +
        '<div class="hx-a__c4">' + esc(c.fmt.rate(r.rate)) + '</div></div>';
    }).join('');
    return panelHtml(c.title || L.entity + 's · scorecard', c.badge, head + rows,
      c.note != null ? c.note : 'Bars: ' + L.volume.toLowerCase() + ' and ' + (L.moneyShort || 'spend').toLowerCase() + '.');
  }

  /* ---------- B · Unit grid --------------------------------------------- */
  function renderB(c) {
    var L = c.labels, mv = max(c.rows, 'volume');
    var unit = Math.max(1, Math.ceil(mv / 200));          /* at most 8 rows of 25 */
    var rows = c.rows.map(function (r, i) {
      var cells = Math.round(r.volume / unit), full = Math.floor(cells / 25), rem = cells % 25, col = entityColor(i);
      var grid;
      if (full && rem) {
        grid = '<div style="width:200px;flex-shrink:0;display:flex;flex-direction:column">' +
          '<div class="hx-b__cells" style="width:200px;height:' + full * 8 + 'px;background-color:' + col + '"></div>' +
          '<div class="hx-b__cells" style="width:' + rem * 8 + 'px;height:8px;background-color:' + col + '"></div></div>';
      } else {
        grid = '<div class="hx-b__cells" style="width:' + (full ? 200 : Math.max(8, rem * 8)) + 'px;height:' + (full ? full * 8 : 8) + 'px;background-color:' + col + '"></div>';
      }
      return '<div class="hx-b__row"><div class="hx-b__label"><span>' + esc(upper(r.name)) + '</span><span>' + esc(r.volume) + '</span></div>' + grid + '</div>';
    }).join('');
    var note = c.note != null ? c.note : 'One cell = ' + (unit === 1 ? 'one ' : unit + ' ') + L.volume.toLowerCase().replace(/s$/, '') + (unit === 1 ? '' : 's') + ', 25 per row.';
    return panelHtml(c.title || L.volume + ' · one cell each', c.badge || { text: 'Real counts', kind: 'real' }, rows, note, 'hx-b__body');
  }

  /* ---------- C · Rank ladder ------------------------------------------- */
  function ranks(rows, key) {
    var order = rows.map(function (r, i) { return i; }).sort(function (a, b) { return rows[b][key] - rows[a][key]; });
    var rank = []; order.forEach(function (idx, pos) { rank[idx] = pos + 1; });
    return { order: order, rank: rank };
  }
  function renderC(c) {
    var L = c.labels, n = c.rows.length, H = n * 28;
    var rv = ranks(c.rows, 'volume'), rm = ranks(c.rows, 'money'), rr = ranks(c.rows, 'rate');
    var xs = [10, 69, 128], y = function (k) { return 14 + (k - 1) * 28; };
    var svg = '<svg width="138" height="' + H + '" viewBox="0 0 138 ' + H + '" role="img" aria-label="Rank of each ' + esc(L.entity.toLowerCase()) + ' by ' + esc(L.volume) + ', ' + esc(L.money) + ' and ' + esc(L.rate) + '. Rank 1 at top." style="flex-shrink:0;display:block">';
    xs.forEach(function (x) { svg += '<line x1="' + x + '" y1="4" x2="' + x + '" y2="' + (H - 4) + '" style="stroke:var(--hx-line);stroke-width:1"></line>'; });
    for (var i = n - 1; i >= 0; i--) {
      var pts = [rv.rank[i], rm.rank[i], rr.rank[i]].map(function (k, j) { return xs[j] + ',' + y(k); }).join(' ');
      svg += '<polyline points="' + pts + '" style="fill:none;stroke:' + entityColor(i) + ';stroke-width:2;stroke-linejoin:round;stroke-linecap:round"></polyline>';
    }
    for (i = n - 1; i >= 0; i--) {
      [rv.rank[i], rm.rank[i], rr.rank[i]].forEach(function (k, j) {
        svg += '<circle cx="' + xs[j] + '" cy="' + y(k) + '" r="5" style="fill:' + entityColor(i) + ';stroke:var(--hx-card-bg);stroke-width:2"></circle>';
      });
    }
    svg += '</svg>';
    var left = rv.order.map(function (idx) { return '<div>' + esc(upper(c.rows[idx].name)) + ' · ' + esc(c.rows[idx].volume) + '</div>'; }).join('');
    var right = rr.order.map(function (idx) { return '<div>' + esc(upper(c.rows[idx].name)) + '</div>'; }).join('');
    var body = '<div class="hx-c__heads hx-sc__colhead"><div>' + esc(upper(L.volume)) + '</div><div>' + esc(upper(L.money)) + '</div><div>' + esc(upper(L.rate)) + '</div></div>' +
      '<div class="hx-c__grid" style="height:' + H + 'px"><div class="hx-c__left">' + left + '</div>' + svg + '<div class="hx-c__right">' + right + '</div></div>';
    return panelHtml(c.title || L.entity + 's · rank by metric', c.badge, body,
      c.note != null ? c.note : 'Rank 1 at top. Left: ' + L.volume.toLowerCase() + ' order. Right: ' + (L.rateShort || 'rate') + ' order.', 'hx-c__body');
  }

  /* ---------- D · Quadrant ---------------------------------------------- */
  function renderD(c) {
    var L = c.labels, mShort = upper(L.moneyShort || 'Spend'), rShort = upper(L.rateShort || 'Rate');
    var avg = mean(c.rows, 'money'), b = c.benchmark;
    var q = { tl: [], tr: [], bl: [], br: [] };
    c.rows.forEach(function (r, i) {
      var hi = r.money >= avg, up = r.rate >= b;
      q[(up ? 't' : 'b') + (hi ? 'r' : 'l')].push({ r: r, i: i });
    });
    function cell(items, name, flag) {
      items.sort(function (a, b2) { return b2.r.volume - a.r.volume; });
      var pills = items.map(function (it) {
        return '<div class="hx-d__pill"><span class="hx-sc__swatch" style="background:' + entityColor(it.i) + '"></span><span>' + esc(upper(it.r.name)) + ' · ' + esc(it.r.volume) + '</span></div>';
      }).join('');
      return '<div class="hx-d__cell"><div class="hx-d__name' + (flag ? ' hx-d__name--flag' : '') + '">' + esc(name) + '</div><div class="hx-d__pills">' + pills + '</div></div>';
    }
    var Q = c.quadrants || {};
    var body = '<div class="hx-d__xhead"><div>' + mShort + ' · LOWER</div><div>' + mShort + ' · HIGHER</div></div>' +
      '<div class="hx-d__main"><div class="hx-d__yhead"><div><span>' + rShort + ' · ABOVE</span></div><div><span>' + rShort + ' · BELOW</span></div></div>' +
      '<div class="hx-d__grid">' + cell(q.tl, Q.tl || 'Room to scale') + cell(q.tr, Q.tr || 'Working at scale') +
      cell(q.bl, Q.bl || 'Low stakes') + cell(q.br, Q.br || 'Review first', true) + '</div></div>';
    return panelHtml(c.title || L.entity + 's · ' + (L.moneyShort || 'spend') + ' vs ' + (L.rateShort || 'rate'), c.badge, body,
      c.note != null ? c.note : 'Split at average ' + (L.moneyShort || 'spend').toLowerCase() + ' and benchmark ' + (L.rateShort || 'rate') + ' ' + c.fmt.rate(b) + '.', 'hx-d__body');
  }

  /* ---------- E · Treemap ------------------------------------------------ */
  function squarify(items, x, y, w, h) {
    /* items: [{value}] sorted desc; returns rects in the same order */
    var out = [], total = items.reduce(function (s, it) { return s + it.value; }, 0) || 1;
    var scale = (w * h) / total, rest = items.map(function (it, i) { return { i: i, a: it.value * scale }; });
    function worst(row, side) {
      var s = row.reduce(function (t, r) { return t + r.a; }, 0), mx = 0, mn = Infinity;
      row.forEach(function (r) { mx = Math.max(mx, r.a); mn = Math.min(mn, r.a); });
      return Math.max(side * side * mx / (s * s), (s * s) / (side * side * mn));
    }
    while (rest.length) {
      var side = Math.min(w, h), row = [rest.shift()];
      while (rest.length && worst(row.concat([rest[0]]), side) <= worst(row, side)) row.push(rest.shift());
      var s = row.reduce(function (t, r) { return t + r.a; }, 0);
      if (w >= h) {
        var cw = s / h, cy = y;
        row.forEach(function (r) { var rh = r.a / cw; out[r.i] = { x: x, y: cy, w: cw, h: rh }; cy += rh; });
        x += cw; w -= cw;
      } else {
        var rh2 = s / w, cx = x;
        row.forEach(function (r) { var rw = r.a / rh2; out[r.i] = { x: cx, y: y, w: rw, h: rh2 }; cx += rw; });
        y += rh2; h -= rh2;
      }
    }
    return out;
  }
  function renderE(c) {
    var L = c.labels, W = 288, H = 180, G = 3, b = c.benchmark;
    var order = c.rows.map(function (r, i) { return { r: r, i: i, value: Math.max(r.volume, 0.0001) }; })
      .sort(function (a, b2) { return b2.value - a.value; });
    var rects = squarify(order, 0, 0, W + G, H + G), tiny = [];
    var tiles = order.map(function (it, k) {
      var rc = rects[k], w = Math.max(1, rc.w - G), h = Math.max(1, rc.h - G);
      var shade = 'var(--hx-div-' + band(it.r.rate - b, c.bands) + ')';
      var labelled = w >= 34 && h >= 28, m = Math.min(w, h);
      var size = m >= 80 ? 22 : m >= 50 ? 16 : 13, pad = size === 13 ? '6px 5px' : '8px';
      if (!labelled) tiny.push(upper(it.r.name) + ' · ' + it.r.volume);
      return '<div class="hx-e__tile" style="left:' + rc.x.toFixed(1) + 'px;top:' + rc.y.toFixed(1) + 'px;width:' + w.toFixed(1) + 'px;height:' + h.toFixed(1) + 'px;background:' + shade + ';padding:' + pad + '" title="' + esc(it.r.name) + ' · ' + esc(it.r.volume) + ' · ' + esc(c.fmt.rate(it.r.rate)) + '">' +
        (labelled ? '<span>' + esc(upper(it.r.name)) + '</span><b style="font-size:' + size + 'px;line-height:' + size + 'px">' + esc(it.r.volume) + '</b>' : '') + '</div>';
    }).join('');
    var scale = '<div class="hx-e__scale"><span>BELOW</span><span>' + [1, 2, 3, 4, 5].map(function (k) { return '<i style="background:var(--hx-div-' + k + ')"></i>'; }).join('') + '</span><span>ABOVE</span></div>';
    var body = '<div class="hx-e__map">' + tiles + '</div><div class="hx-e__legend">' + scale + '<div class="hx-e__tiny">' + esc(tiny.join(', ')) + (tiny.length ? ' ↑' : '') + '</div></div>';
    return panelHtml(c.title || L.volume + ' · shaded by ' + (L.rateShort || 'rate'), c.badge, body,
      c.note != null ? c.note : 'Tile area = ' + L.volume.toLowerCase() + '. Shade = ' + (L.rateShort || 'rate') + ' vs benchmark ' + c.fmt.rate(b) + '.', 'hx-e__body');
  }

  /* ---------- F · Variance bars ----------------------------------------- */
  function renderF(c) {
    var L = c.labels, b = c.benchmark;
    var items = c.rows.map(function (r) { return { r: r, d: r.rate - b }; }).sort(function (a, b2) { return b2.d - a.d; });
    var maxAbs = items.reduce(function (m, it) { return Math.max(m, Math.abs(it.d)); }, 0) || 1;
    var ppx = Math.min(100, 40 / maxAbs);       /* px per point; widest bar ≤ 40 px so the value label fits */
    var head = '<div class="hx-f__header hx-sc__colhead"><div style="width:66px;flex-shrink:0">' + esc(upper(L.entity)) + '</div>' +
      '<div style="width:150px;flex-shrink:0;display:flex"><div style="flex:1 1 0">BELOW</div><div>' + esc(c.fmt.rate(b)) + '</div><div style="flex:1 1 0;text-align:right">ABOVE</div></div>' +
      '<div style="width:56px;flex-shrink:0;text-align:right">' + esc(upper(L.money)) + '</div></div>';
    var rows = items.map(function (it) {
      var w = Math.max(2, Math.round(Math.abs(it.d) * ppx)), rad = Math.min(5, Math.floor(w / 2));
      var bar = '<div class="hx-f__bar" style="width:' + w + 'px;background:' + (it.d >= 0 ? 'var(--hx-div-5)' : 'var(--hx-div-1)') + ';border-radius:' + (it.d >= 0 ? '0 ' + rad + 'px ' + rad + 'px 0' : rad + 'px 0 0 ' + rad + 'px') + '"></div>';
      var neg = it.d < 0 ? '<span>' + signed(it.d) + '</span>' + bar : '', pos = it.d >= 0 ? bar + '<span>' + signed(it.d) + '</span>' : '';
      return '<div class="hx-f__row"><div class="hx-f__name">' + esc(upper(it.r.name)) + '</div><div class="hx-f__axis"><div class="hx-f__neg">' + neg + '</div><div class="hx-f__zero"></div><div class="hx-f__pos">' + pos + '</div></div><div class="hx-f__val">' + esc(c.fmt.money(it.r.money)) + '</div></div>';
    }).join('');
    return panelHtml(c.title || (L.rateShort || 'Rate') + ' vs benchmark', c.badge, head + rows,
      c.note != null ? c.note : 'Bar = ' + (L.rateShort || 'rate') + ' minus benchmark ' + c.fmt.rate(b) + ', in points.');
  }

  var RENDER = { A: renderA, B: renderB, C: renderC, D: renderD, E: renderE, F: renderF };

  function scorecard(el, cfg) {
    var v = String(cfg.variant || 'A').toUpperCase();
    if (!RENDER[v]) throw new Error('Holotable: unknown variant ' + v + ' (use A–F)');
    var labels = Object.assign({ entity: 'Account', volume: 'Live ads', money: 'Spend · 7D', rate: 'CTR · 7D', moneyShort: 'Spend', rateShort: 'CTR' }, cfg.labels || {});
    var rows = (cfg.rows || []).slice(0, 8);
    var c = Object.assign({}, cfg, {
      labels: labels, rows: rows,
      benchmark: cfg.benchmark != null ? cfg.benchmark : mean(rows, 'rate'),
      bands: Object.assign({ near: 0.08, mild: 0.2 }, cfg.bands || {}),
      fmt: Object.assign({ money: defaultMoney, rate: defaultRate }, cfg.format || {})
    });
    el.innerHTML = '<div class="hx-sc" data-variant="' + v + '">' + heroHtml(cfg.hero || {}) + RENDER[v](c) + '</div>';
    return el.firstChild;
  }

  var api = { scorecard: scorecard, variants: ['A', 'B', 'C', 'D', 'E', 'F'], squarify: squarify };
  if (typeof module === 'object' && module.exports) module.exports = api; else root.Holotable = api;
})(typeof window !== 'undefined' ? window : this);
