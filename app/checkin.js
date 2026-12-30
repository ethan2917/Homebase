// Homebase check-in pieces shared by the touch screen and the phone app:
// the energy orb, the mood face, their sliders, and the Tomorrow forecast card.
(function () {
  const HB = (window.HBC = {});
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const mix = (a, b, t) => a.map((v, i) => Math.round(v + (b[i] - v) * t));
  const rgb = (c, a) => (a == null ? `rgb(${c})` : `rgba(${c},${a})`);
  function ramp(stops, v) {
    for (let i = 1; i < stops.length; i++) if (v <= stops[i][0]) {
      const [p0, c0] = stops[i - 1], [p1, c1] = stops[i];
      return mix(c0, c1, (v - p0) / (p1 - p0));
    }
    return stops[stops.length - 1][1];
  }
  const ENERGY_WORDS = [[15, 'Drained'], [35, 'Low'], [60, 'Okay'], [80, 'Good'], [101, 'Great']];
  const MOOD_WORDS = [[15, 'Rough'], [35, 'Meh'], [60, 'Okay'], [80, 'Pretty good'], [101, 'Great']];
  HB.word = (scale, v) => ((scale === 'mood' ? MOOD_WORDS : ENERGY_WORDS).find(([t]) => v < t) || [0, 'Great'])[1];

  // ---------- energy orb ----------
  // core / mid / edge / ring colours along the 0-100 scale: violet -> warm -> golden -> mint
  const ORB = [
    [0, [[232, 228, 255], [159, 139, 232], [91, 63, 176], [150, 120, 240]]],
    [28, [[255, 231, 214], [246, 169, 138], [180, 83, 62], [246, 140, 110]]],
    [55, [[255, 251, 232], [255, 224, 138], [217, 154, 43], [255, 205, 110]]],
    [85, [[255, 255, 255], [216, 255, 247], [94, 234, 212], [94, 234, 212]]],
    [100, [[255, 255, 255], [230, 255, 250], [94, 234, 212], [94, 234, 212]]],
  ];
  function orbCols(v) {
    for (let i = 1; i < ORB.length; i++) if (v <= ORB[i][0]) {
      const [p0, a] = ORB[i - 1], [p1, b] = ORB[i], t = (v - p0) / (p1 - p0);
      return a.map((c, j) => mix(c, b[j], t));
    }
    return ORB[ORB.length - 1][1];
  }
  function rand(seed) { let s = seed; return () => ((s = (s * 16807) % 2147483647) / 2147483647); }
  function blob(c, r, amp, seed, n = 8) {
    const rnd = rand(seed), p = [];
    for (let i = 0; i < n; i++) { const a = (i / n) * Math.PI * 2, rr = r * (1 + (rnd() * 2 - 1) * amp); p.push([c + Math.cos(a) * rr, c + Math.sin(a) * rr]); }
    let d = `M${p[0][0].toFixed(1)},${p[0][1].toFixed(1)} `;
    for (let i = 0; i < n; i++) {
      const p0 = p[(i - 1 + n) % n], p1 = p[i], p2 = p[(i + 1) % n], p3 = p[(i + 2) % n];
      d += `C${(p1[0] + (p2[0] - p0[0]) / 6).toFixed(1)},${(p1[1] + (p2[1] - p0[1]) / 6).toFixed(1)} ${(p2[0] - (p3[0] - p1[0]) / 6).toFixed(1)},${(p2[1] - (p3[1] - p1[1]) / 6).toFixed(1)} ${p2[0].toFixed(1)},${p2[1].toFixed(1)} `;
    }
    return d + 'Z';
  }
  let uid = 0;
  const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches || document.documentElement.dataset.motion === 'off';
  // A morphing blob with rings. v 0-100. The same element is restyled while dragging (HB.orbSet).
  HB.orb = function (v, size, faded) {
    const id = 'o' + (++uid), c = size / 2, r = size * 0.27, wob = 0.03 + (v / 100) * 0.1;
    const speed = 18 - (v / 100) * 12, anim = !still();
    const shapes = [1, 2, 3].map((s) => blob(c, r, wob, uid * 10 + s));
    const spl = 'calcMode="spline" keySplines=".45 0 .55 1;.45 0 .55 1;.45 0 .55 1"';
    let rings = '';
    for (let k = 0; k < 4; k++) {
      const rs = [0, 1, 2].map((j) => blob(c, r * (1.22 + k * 0.17), wob * 0.8, uid * 100 + k * 7 + j));
      rings += `<path class="hb-ring" data-k="${k}" d="${rs[0]}" fill="none" stroke-width="${(1.6 - k * 0.25).toFixed(2)}">${anim ? `<animate attributeName="d" dur="${(speed + k * 1.7).toFixed(1)}s" repeatCount="indefinite" values="${rs.concat(rs[0]).join(';')}" ${spl}/>` : ''}</path>`;
    }
    const html = `<svg class="hb-orb" data-id="${id}" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" aria-hidden="true" style="overflow:visible;transition:opacity .4s,filter .4s;${faded ? 'opacity:.4;filter:saturate(.35)' : ''}">
      <defs><radialGradient id="${id}g" cx="42%" cy="36%" r="70%"><stop offset="0"/><stop offset=".55"/><stop offset="1"/></radialGradient>
      <filter id="${id}f" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="${Math.round(size * 0.06)}"/></filter></defs>
      <g class="hb-scale" style="transform-origin:${c}px ${c}px;transition:transform .25s ease-out">
      <circle class="hb-glow" cx="${c}" cy="${c}" r="${(r * 1.25).toFixed(0)}" filter="url(#${id}f)">${anim ? `<animate attributeName="r" dur="${(speed / 2).toFixed(1)}s" repeatCount="indefinite" values="${(r * 1.15).toFixed(0)};${(r * 1.4).toFixed(0)};${(r * 1.15).toFixed(0)}"/>` : ''}</circle>
      ${rings}
      <path d="${shapes[0]}" fill="url(#${id}g)">${anim ? `<animate attributeName="d" dur="${speed.toFixed(1)}s" repeatCount="indefinite" values="${shapes.concat(shapes[0]).join(';')}" ${spl}/>` : ''}</path></g></svg>`;
    setTimeout(() => { const el = document.querySelector(`svg[data-id="${id}"]`); if (el) HB.orbSet(el, v, faded); }, 0);
    return html;
  };
  HB.orbSet = function (el, v, faded) {
    if (!el) return;
    const [core, mid, edge, ring] = orbCols(v), stops = el.querySelectorAll('stop');
    stops[0].setAttribute('stop-color', rgb(core)); stops[1].setAttribute('stop-color', rgb(mid)); stops[2].setAttribute('stop-color', rgb(edge));
    el.querySelector('.hb-glow').setAttribute('fill', rgb(ring, 0.45));
    el.querySelectorAll('.hb-ring').forEach((p) => p.setAttribute('stroke', rgb(ring, (0.42 - p.dataset.k * 0.08).toFixed(2))));
    el.querySelector('.hb-scale').style.transform = `scale(${(0.7 + (v / 100) * 0.42).toFixed(3)})`;
    el.style.opacity = faded ? '.4' : ''; el.style.filter = faded ? 'saturate(.35)' : '';
  };

  // ---------- mood face ----------
  const MOODC = [[0, [110, 120, 200]], [50, [150, 190, 220]], [100, [255, 214, 110]]];
  HB.face = function (v, size, faded) {
    const id = 'f' + (++uid);
    return `<svg class="hb-face" data-id="${id}" width="${size}" height="${size}" viewBox="0 0 100 100" aria-hidden="true" style="overflow:visible;transition:opacity .4s,filter .4s;${faded ? 'opacity:.4;filter:saturate(.35)' : ''}">${faceInner(v, id)}</svg>`;
  };
  function faceInner(v, id) {
    const t = v / 100, col = ramp(MOODC, v), lite = mix(col, [255, 255, 255], 0.55), curve = (t - 0.5) * 2;
    const my = 62, cy = my + curve * 13, eh = t > 0.25 ? 5 : 3.5, frown = t < 0.3 ? (0.3 - t) / 0.3 : 0;
    const brow = frown ? `<g stroke="#1a1d3a" stroke-width="2.5" stroke-linecap="round" opacity="${(0.3 + frown * 0.6).toFixed(2)}"><path d="M30,${36 + frown * 2} l10,${2 + frown * 2}"/><path d="M70,${36 + frown * 2} l-10,${2 + frown * 2}"/></g>` : '';
    const blush = t > 0.72 ? `<g fill="#ff8a8a" opacity="${((t - 0.72) * 1.6).toFixed(2)}"><circle cx="28" cy="57" r="4"/><circle cx="72" cy="57" r="4"/></g>` : '';
    return `<defs><radialGradient id="${id}g" cx="38%" cy="32%" r="75%"><stop offset="0" stop-color="${rgb(lite)}"/><stop offset="1" stop-color="${rgb(col)}"/></radialGradient>
      <filter id="${id}b" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="8"/></filter></defs>
      <circle cx="50" cy="50" r="42" fill="${rgb(col)}" opacity=".5" filter="url(#${id}b)"/>
      <circle cx="50" cy="50" r="38" fill="url(#${id}g)"/>${brow}
      <ellipse cx="37" cy="45" rx="3.5" ry="${eh}" fill="#1a1d3a"/><ellipse cx="63" cy="45" rx="3.5" ry="${eh}" fill="#1a1d3a"/>
      <path d="M37,${my} Q50,${cy.toFixed(1)} 63,${my}" stroke="#1a1d3a" stroke-width="4" fill="none" stroke-linecap="round"/>${blush}`;
  }
  HB.faceSet = function (el, v, faded) {
    if (!el) return;
    el.innerHTML = faceInner(v, el.dataset.id);
    el.style.opacity = faded ? '.4' : ''; el.style.filter = faded ? 'saturate(.35)' : '';
  };

  // ---------- check-in card ----------
  // opts: {scale, value (null = not logged), hint (energy: Body Battery), size, compact, onSave(v)}
  const GRAD = {
    energy: 'linear-gradient(90deg,#7c64d6,#f0a080 30%,#ffd98a 58%,#5eead4)',
    mood: 'linear-gradient(90deg,#6e78c8,#96bedc 50%,#ffd66e)',
  };
  HB.card = function (o) {
    const logged = o.value != null, v = logged ? o.value : (o.hint != null ? o.hint : 50);
    const id = 'c' + (++uid), size = o.size || 120;
    const vis = o.scale === 'energy' ? HB.orb(v, size, !logged) : HB.face(v, size, !logged);
    const ask = o.scale === 'energy' ? 'How\'s your energy?' : 'How\'s your mood?';
    const lo = o.scale === 'energy' ? 'Drained' : 'Rough', hi = o.scale === 'energy' ? 'Full' : 'Great';
    const marker = o.scale === 'energy' && o.hint != null
      ? `<div class="hbc-mark" title="Body Battery ${o.hint}" style="left:calc(${o.hint}% - 3px)"></div>` : '';
    const sub = logged ? (o.scale === 'energy' && o.hint != null ? `Body Battery says ${o.hint}` : 'Logged today')
      : (o.scale === 'energy' && o.hint != null ? `Drag to log · the dot is Body Battery (${o.hint})` : 'Drag to log');
    HB._cards = HB._cards || {}; HB._cards[id] = o;
    return `<div class="hbc ${o.compact ? 'compact' : ''} ${o.stack ? 'stack' : ''}" id="${id}" data-noswipe>
      <div class="hbc-vis" style="${o.stack ? `min-height:${Math.round(size * 0.9)}px` : ""}">${vis}</div>
      <div class="hbc-body">
        <div class="hbc-top"><span class="hbc-title">${o.scale === 'energy' ? 'Energy' : 'Mood'}</span><span class="hbc-word">${logged ? `${esc(HB.word(o.scale, v))} · ${v}` : ask}</span></div>
        <div class="hbc-track"><input type="range" min="0" max="100" step="1" value="${v}" aria-label="${o.scale === 'energy' ? 'Energy' : 'Mood'}, ${lo} to ${hi}"
          style="--fill:${v}%;--grad:${logged ? GRAD[o.scale] : 'rgba(255,255,255,.14)'}" oninput="HBC._in('${id}',this)" onchange="HBC._save('${id}',this)">${marker}</div>
        <div class="hbc-ends"><span>${lo}</span><span class="hbc-sub">${esc(sub)}</span><span>${hi}</span></div>
      </div></div>`;
  };
  HB._in = function (id, inp) {
    const o = HB._cards[id], v = +inp.value, root = document.getElementById(id);
    inp.style.setProperty('--fill', v + '%'); inp.style.setProperty('--grad', GRAD[o.scale]);
    root.querySelector('.hbc-word').textContent = `${HB.word(o.scale, v)} · ${v}`;
    if (o.scale === 'energy') HB.orbSet(root.querySelector('.hb-orb'), v, false);
    else HB.faceSet(root.querySelector('.hb-face'), v, false);
  };
  HB._save = function (id, inp) { const o = HB._cards[id]; o.value = +inp.value; if (o.onSave) o.onSave(+inp.value); };

  // ---------- Tomorrow forecast ----------
  // f: /api/forecast payload. Bedtime slider recomputes the score locally.
  function sleepPts(f, hours) {
    const diff = hours - f.goal_h;
    return Math.round(diff < 0 ? diff * f.per_hour_short : Math.min(diff, 1) * f.per_hour_extra);
  }
  function fmt(d) { return d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }); }
  HB.forecastState = {};
  HB.forecast = function (f, compact) {
    if (!f || f.score == null) return `<div class="hbf-empty">A forecast for tomorrow appears after a week or so of readiness scores.</div>`;
    const id = 'fc' + (++uid);
    HB.forecastState[id] = f;
    const wake = new Date(f.wake_iso), bed = new Date(f.bed_iso), lo = new Date(f.slider_from), hi = new Date(f.slider_to);
    const steps = Math.round((hi - lo) / 900000), at = Math.max(0, Math.min(steps, Math.round((bed - lo) / 900000)));
    return `<div class="hbf ${compact ? 'compact' : ''}" id="${id}" data-noswipe>
      ${HB.scene()}
      <div class="hbf-in">
        <div class="hbf-top"><span class="hbc-title">Tomorrow</span><span class="hbf-k">Forecast</span></div>
        <div class="hbf-score"><span class="hbf-n">--</span> <span class="hbf-u">readiness</span></div>
        <div class="hbf-why"></div>
        <div class="hbf-ctl">
          <div class="hbf-row"><span>Tonight in bed</span><b class="hbf-bed"></b></div>
          <input type="range" min="0" max="${steps}" step="1" value="${at}" aria-label="Bedtime tonight" oninput="HBC._fc('${id}',this)" style="--fill:${(at / steps * 100).toFixed(1)}%;--grad:linear-gradient(90deg,rgba(94,234,212,.2),rgba(94,234,212,.9))">
          <div class="hbf-row" style="margin-top:10px"><span>Today's effort</span><b>${esc(f.effort.label)}</b></div>
          <div class="hbf-bar"><div style="width:${f.effort.pct}%"></div></div>
        </div>
      </div></div>`;
  };
  HB._fc = function (id, inp) {
    const f = HB.forecastState[id], root = document.getElementById(id); if (!root) return;
    const lo = new Date(f.slider_from), bed = new Date(lo.getTime() + inp.value * 900000), wake = new Date(f.wake_iso);
    const hours = (wake - bed) / 3600000 - f.fall_asleep_h;
    const score = Math.max(1, Math.min(100, Math.round(f.base + f.other + sleepPts(f, hours))));
    inp.style.setProperty('--fill', (inp.value / inp.max * 100).toFixed(1) + '%');
    root.querySelector('.hbf-n').textContent = score;
    root.querySelector('.hbf-bed').textContent = fmt(bed);
    const h = Math.floor(hours), m = Math.round((hours - h) * 60);
    const bits = [`${h}h ${String(m).padStart(2, '0')}m of sleep`].concat(f.notes || []);
    root.querySelector('.hbf-why').textContent = bits.join(' · ');
  };
  HB.initForecasts = function () {
    document.querySelectorAll('.hbf input[type=range]').forEach((inp) => HB._fc(inp.closest('.hbf').id, inp));
  };
  HB.scene = function () {
    const stars = [[40, 30, 1.2, 0], [110, 60, 1, 1.3], [190, 22, 1.4, 2.1], [260, 70, 1, 0.6], [330, 40, 1.2, 2.8], [70, 95, 0.9, 1.9], [300, 100, 1, 0.3]]
      .map(([x, y, r, d]) => `<circle class="hbf-star" cx="${x}" cy="${y}" r="${r}" fill="#fff" style="animation-delay:${d}s"/>`).join('');
    return `<svg class="hbf-sky" viewBox="0 0 400 260" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <defs><linearGradient id="hbsky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0d1240"/><stop offset=".7" stop-color="#23306e"/><stop offset="1" stop-color="#3b3f8c"/></linearGradient>
      <radialGradient id="hbmoon"><stop offset="0" stop-color="rgba(220,240,255,.5)"/><stop offset="1" stop-color="rgba(220,240,255,0)"/></radialGradient></defs>
      <rect width="400" height="260" fill="url(#hbsky)"/>${stars}
      <circle cx="300" cy="80" r="80" fill="url(#hbmoon)"/><circle cx="300" cy="80" r="28" fill="#eef6ff"/>
      <path d="M0 172 Q88 135 180 164 T400 151 V260 H0Z" fill="#2a2f6a" opacity=".9"/>
      <path d="M0 198 Q120 166 240 192 T400 182 V260 H0Z" fill="#1b1f4d"/>
      <path d="M0 224 Q100 208 200 224 T400 218 V260 H0Z" fill="#11143a"/></svg>`;
  };

  // Render into el only when something changed and nobody is dragging, so refreshes don't reset a slider
  HB.dragging = false;
  addEventListener('pointerdown', (e) => { if (e.target.closest && e.target.closest('.hbc,.hbf')) HB.dragging = true; }, true);
  addEventListener('pointerup', () => { setTimeout(() => { HB.dragging = false; }, 300); }, true);
  addEventListener('pointercancel', () => { HB.dragging = false; }, true);
  HB.mount = function (el, key, html, after) {
    if (!el || HB.dragging || el.dataset.hbk === key) return;
    el.dataset.hbk = key; el.innerHTML = html; if (after) after();
  };

  // ---------- styles ----------
  const css = `
  .hbc{display:flex;align-items:center;gap:14px;min-width:0}
  .hbc-vis{flex:none;display:flex;align-items:center;justify-content:center}
  .hbc-body{flex:1;min-width:0;display:flex;flex-direction:column;gap:8px}
  .hbc-top{display:flex;justify-content:space-between;align-items:baseline;gap:8px}
  .hbc-title{font-weight:600;font-size:15px}
  .hbc-word{font-size:20px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .hbc-ends{display:flex;justify-content:space-between;gap:8px;font-size:12px;opacity:.6}
  .hbc-sub{text-align:center;flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .hbc-track{position:relative}
  .hbc-mark{position:absolute;bottom:-7px;width:6px;height:6px;border-radius:50%;background:currentColor;opacity:.7;pointer-events:none}
  .hbc input[type=range],.hbf input[type=range]{-webkit-appearance:none;appearance:none;width:100%;height:30px;margin:0;background:transparent;touch-action:none;cursor:pointer}
  .hbc input[type=range]::-webkit-slider-runnable-track,.hbf input[type=range]::-webkit-slider-runnable-track{height:8px;border-radius:99px;background:linear-gradient(90deg,transparent var(--fill),rgba(140,140,160,.28) var(--fill)),var(--grad)}
  .hbc input[type=range]::-webkit-slider-thumb,.hbf input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:28px;height:28px;margin-top:-10px;border-radius:50%;background:#fff;box-shadow:0 0 0 5px rgba(94,234,212,.25),0 4px 14px rgba(0,0,0,.4)}
  .hbc input[type=range]::-moz-range-track,.hbf input[type=range]::-moz-range-track{height:8px;border-radius:99px;background:linear-gradient(90deg,transparent var(--fill),rgba(140,140,160,.28) var(--fill)),var(--grad)}
  .hbc input[type=range]::-moz-range-thumb,.hbf input[type=range]::-moz-range-thumb{width:28px;height:28px;border:0;border-radius:50%;background:#fff}
  .hbc.compact .hbc-word{font-size:17px}
  .hbc.stack{flex-direction:column;align-items:stretch;gap:6px;width:100%;height:100%;justify-content:space-between}
  .hbc.stack .hbc-vis{flex:1;min-height:0}
  .hbf-why{max-width:62%}
  .hbf{position:relative;overflow:hidden;border-radius:20px;border:1px solid rgba(255,255,255,.13);color:#fff;min-height:0}
  .hbf-sky{position:absolute;inset:0;width:100%;height:100%}
  .hbf-star{animation:hbtw 4s ease-in-out infinite}@keyframes hbtw{0%,100%{opacity:.25}50%{opacity:.9}}
  .hbf-in{position:relative;height:100%;box-sizing:border-box;padding:14px 18px 16px;display:flex;flex-direction:column}
  .hbf-top{display:flex;justify-content:space-between;font-size:14px}.hbf-k{opacity:.6}
  .hbf-score{margin-top:4px}.hbf-n{font-size:44px;font-weight:700;letter-spacing:-.02em;font-variant-numeric:tabular-nums}.hbf-u{font-size:15px;opacity:.8}
  .hbf-why{font-size:13px;opacity:.78;line-height:1.35}
  .hbf-ctl{margin-top:auto;padding:10px 12px 12px;border-radius:14px;background:rgba(8,10,30,.45);backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px)}
  .hbf-row{display:flex;justify-content:space-between;font-size:13px;opacity:.9}
  .hbf-bar{height:8px;border-radius:99px;background:rgba(255,255,255,.12);margin-top:8px;overflow:hidden}.hbf-bar div{height:100%;border-radius:99px;background:linear-gradient(90deg,rgba(150,120,240,.3),rgba(150,120,240,.95))}
  .hbf.compact .hbf-n{font-size:36px}
  .hbf-empty{font-size:14px;opacity:.7;padding:14px}
  @media (prefers-reduced-motion: reduce){.hbf-star{animation:none}}`;
  const st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);
})();
