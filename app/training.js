// The Train tab's pictures, shared by the touch screen (hub.html) and the phone page (m.html):
// the Glow muscle map, weekly volume bars and line charts. Colors come from each page's theme.
window.HBT = (() => {
  const ACC = 'var(--accent, var(--blue))';
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const num = (v, d = 1) => Number(v).toLocaleString('en-US', { maximumFractionDigits: d });
  let body = null, uid = 0;

  async function load() {  // the body drawing, fetched once
    if (!body) { const r = await fetch('/body.json'); if (!r.ok) throw new Error('body.json'); body = await r.json(); }
    return body;
  }

  // ---------- muscle map ----------
  const STOPS = [[0, [46, 52, 88]], [.35, [54, 112, 140]], [.65, [80, 220, 196]], [.8, [252, 176, 72]], [1, [250, 118, 48]]];
  function color(v) {
    const i = Math.max(1, STOPS.findIndex(([at]) => v <= at)), [a, ca] = STOPS[i - 1], [b, cb] = STOPS[i], t = (v - a) / (b - a);
    return `rgb(${ca.map((c, k) => Math.round(c + (cb[k] - c) * t)).join(',')})`;
  }
  const SKIN = ['head', 'hair', 'hands', 'feet', 'ankles', 'knees'];
  function figure(map, side) {
    if (!body) return '';
    const id = `hbt${++uid}`, B = body[side];
    let base = '', halo = '', fill = '', edge = '';
    B.parts.forEach((p) => {
      const d = p.d.join(' ');
      base += `<path d="${d}" fill="#0d1026"/>`;
      if (SKIN.includes(p.slug)) { edge += `<path d="${d}" fill="none" stroke="#5b6390" stroke-width="2.4" stroke-opacity=".35"/>`; return; }
      const v = Math.max(0, Math.min(1, map[p.slug] ?? map[`${p.slug}-${side}`] ?? 0)), c = color(v);
      if (v > .25) halo += `<path d="${d}" fill="${c}" fill-opacity="${v}"/>`;
      fill += `<path d="${d}" fill="${c}" fill-opacity="${(.12 + v * .55).toFixed(2)}"/>`;
      edge += `<path d="${d}" fill="none" stroke="${c}" stroke-width="3.2" stroke-linejoin="round" stroke-opacity="${(.35 + v * .65).toFixed(2)}"/>`;
    });
    return `<svg viewBox="${B.box}" style="flex:1 1 0;min-width:0;height:100%;display:block;overflow:visible" aria-hidden="true"><defs>
      <filter id="${id}h" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="16"/></filter><filter id="${id}s"><feGaussianBlur stdDeviation="3"/></filter></defs>
      <g>${base}</g><g filter="url(#${id}h)" opacity=".8">${halo}</g><g filter="url(#${id}s)">${fill}</g><g>${fill}</g><g>${edge}</g></svg>`;
  }
  function figures(W, h) {  // front and back side by side, h = CSS height
    const top = W.groups.filter((g) => g.sets > 0).sort((a, b) => b.sets - a.sets).slice(0, 3).map((g) => `${g.name} ${g.sets}`).join(', ');
    return `<div role="img" aria-label="Muscle map, front and back. Most sets: ${esc(top || 'none')}" style="display:flex;justify-content:space-evenly;height:${h};min-height:0">${figure(W.map, 'front')}${figure(W.map, 'back')}</div>`;
  }
  const legend = () => `<div style="display:flex;align-items:center;gap:8px;font-size:12px;color:var(--sub)"><span>Rest</span><span style="width:96px;height:7px;border-radius:9px;background:linear-gradient(90deg,${STOPS.map(([at, c]) => `rgb(${c}) ${at * 100}%`).join(',')})"></span><span>Heavy</span></div>`;

  // ---------- weekly volume ----------
  function volume(groups, o = {}) {
    const max = Math.max(...groups.map((g) => Math.max(g.sets, g.max))) * 1.06, px = (v) => `${(v / max * 100).toFixed(1)}%`;
    return groups.map((g) => `<div style="display:flex;align-items:center;gap:10px;${o.row || ''}" aria-label="${esc(g.name)}: ${g.sets} sets, target ${g.min} to ${g.max}">
      <span style="width:${o.label || 92}px;flex:none;font-size:${o.font || 14}px;color:var(--text)">${esc(g.name)}</span>
      <span style="flex:1;height:14px;position:relative;display:block"><span style="position:absolute;left:0;right:0;top:3px;height:8px;border-radius:9px;background:var(--card2)"></span>
        <span style="position:absolute;left:0;top:3px;height:8px;border-radius:9px;width:${px(g.sets)};background:${g.ok ? ACC : 'var(--muted)'}"></span>
        <span style="position:absolute;top:0;height:14px;box-sizing:border-box;border-radius:9px;border:1px dashed var(--muted);opacity:.65;left:${px(g.min)};width:${px(g.max - g.min)}"></span></span>
      <b class="num" style="width:34px;text-align:right;font-size:${(o.font || 14) + 1}px">${num(g.sets)}</b></div>`).join('');
  }

  // ---------- line chart ----------
  const day = (s) => { const [y, m, d] = s.split('-').map(Number); return Date.UTC(y, m - 1, d); };
  const label = (t, long) => new Date(t).toLocaleDateString('en-US', { timeZone: 'UTC', month: 'short', ...(long ? { year: '2-digit' } : { day: 'numeric' }) });
  // pts: [[date, value]], o: { height (CSS), goal, dots: [[date, value]] }
  function line(pts, o = {}) {
    if (!pts.length) return '<div style="padding:18px 0;color:var(--muted)">Nothing in this range.</div>';
    const id = `hbt${++uid}`, xs = pts.map((p) => day(p[0])), x0 = xs[0], x1 = Math.max(xs[xs.length - 1], x0 + 864e5);
    const dots = (o.dots || []).filter((p) => p[1] != null), all = pts.concat(dots).map((p) => p[1]).concat(o.goal != null ? [o.goal] : []);
    let lo = Math.min(...all), hi = Math.max(...all); const pad = Math.max((hi - lo) * .12, hi * .01, .5); lo -= pad; hi += pad;
    const X = (t) => (t - x0) / (x1 - x0) * 100, Y = (v) => (hi - v) / (hi - lo) * 100;
    const path = pts.map((p, i) => `${i ? 'L' : 'M'}${X(xs[i]).toFixed(2)},${Y(p[1]).toFixed(2)}`).join(' ');
    const last = pts[pts.length - 1], span = (x1 - x0) / 864e5, long = span > 330;
    const ticks = [0, 1, 2, 3].map((i) => label(x0 + (x1 - x0) * i / 3, long)).filter((t, i, a) => a.indexOf(t) === i);
    const tag = (v, t, c) => `<span style="position:absolute;right:0;top:${Y(v)}%;transform:translateY(${Y(v) < 12 ? '3px' : 'calc(-100% - 3px)'});font-size:12px;color:${c}">${t}</span>`;
    const mark = (p, size, c, op) => `<span style="position:absolute;left:${X(day(p[0]))}%;top:${Y(p[1])}%;width:${size}px;height:${size}px;margin:-${size / 2}px;border-radius:50%;background:${c};opacity:${op}"></span>`;
    return `<div style="height:${o.height || '100%'};display:flex;flex-direction:column;min-height:0" aria-hidden="true"><div style="flex:1;min-height:0;position:relative;margin-right:4px">
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" style="position:absolute;inset:0;width:100%;height:100%;overflow:visible"><defs><linearGradient id="${id}" x2="0" y2="1"><stop stop-color="${ACC}" stop-opacity=".28" style="stop-color:${ACC}"/><stop offset="1" style="stop-color:${ACC}" stop-opacity="0"/></linearGradient></defs>
        ${pts.length > 1 ? `<path d="${path} L100,100 L0,100Z" fill="url(#${id})"/><path d="${path}" fill="none" style="stroke:${ACC}" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>` : ''}
        ${o.goal != null ? `<path d="M0,${Y(o.goal)} L100,${Y(o.goal)}" style="stroke:var(--sub)" stroke-width="1" stroke-dasharray="5 5" vector-effect="non-scaling-stroke"/>` : ''}</svg>
      ${dots.map((p) => mark(p, 4, 'var(--sub)', .45)).join('')}${pts.length <= 40 && !dots.length ? pts.slice(0, -1).map((p) => mark(p, 5, ACC, .8)).join('') : ''}${mark(last, 10, ACC, 1)}
      ${o.goal != null ? tag(o.goal, `goal ${num(o.goal)}`, 'var(--sub)') : ''}</div>
      <div style="display:flex;justify-content:space-between;font-size:12px;color:var(--muted);padding-top:6px">${ticks.map((t) => `<span>${t}</span>`).join('')}</div></div>`;
  }
  const RANGES = [['1M', 31], ['3M', 92], ['1Y', 366], ['All', 1e5]];
  function inRange(pts, key) {  // back from the newest point, so an older export still shows something
    const days = (RANGES.find((r) => r[0] === key) || RANGES[3])[1], end = pts.length ? day(pts[pts.length - 1][0]) : 0;
    return pts.filter((p) => end - day(p[0]) <= days * 864e5);
  }
  const prBadge = '<span style="flex:none;font-size:11px;font-weight:700;padding:3px 8px;border-radius:999px;background:rgba(251,146,60,.18);color:var(--warn)">PR</span>';
  const signed = (v, unit) => v == null ? '' : Math.abs(v) < .05 ? 'no change' : `${v > 0 ? '▲' : '▼'} ${num(Math.abs(v))}${unit ? ' ' + unit : ''}`;
  const sessionFacts = (s, unit) => {  // [big, small] pairs for the last session
    const g = s.garmin, out = [];
    if (g && g.minutes) out.push([`${g.minutes} min`, [`${s.sets} sets`, s.volume ? `${num(s.volume, 0)} ${unit}` : ''].filter(Boolean).join(' · ')]);
    else out.push([`${s.sets} sets`, s.volume ? `${num(s.volume, 0)} ${unit} moved` : '']);
    if (g && g.hr) out.push([String(g.hr), 'avg HR']);
    if (g && g.calories) out.push([num(g.calories, 0), 'calories']); else if (g && g.load) out.push([String(g.load), 'training load']);
    return out;
  };
  const program = (A) => !A ? '' : `<div style="display:flex;flex-wrap:wrap;gap:6px" aria-label="Program exercises done that week">${A.workouts.map((w) => `<span style="font-size:12px;padding:4px 10px;border-radius:999px;background:var(--card2);color:${w.done ? 'var(--text)' : 'var(--muted)'}">${esc(w.name)} <b>${w.done}/${w.total}</b></span>`).join('')}</div>`;
  const emptyText = `<b>In MacroFactor:</b> More → Data Export, choose all data and all time.<br><b>In Strongsplit:</b> Settings → Data.<br>Then share the file with Send to Homebase, or pick it in Settings → Workouts on your phone.`;
  return { load, figures, legend, volume, line, inRange, RANGES, prBadge, signed, sessionFacts, program, emptyText, num };
})();
