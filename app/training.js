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
  // ---------- fresh and overdue muscles ----------
  const STATUS = { worked: ['#a78bfa', 'Just trained'], fresh: ['#5eead4', 'Fresh'], due: ['#fbb048', 'Overdue'] };
  function statusFigure(map, side) {
    if (!body) return '';
    const id = `hbt${++uid}`, B = body[side];
    let base = '', lit = '';
    B.parts.forEach((p) => {
      const d = p.d.join(' '), st = STATUS[map[p.slug] || map[`${p.slug}-${side}`]];
      base += `<path d="${d}" fill="#1a1f42" stroke="#5b6390" stroke-width="3" stroke-opacity=".4"/>`;
      if (st && !SKIN.includes(p.slug)) lit += `<path d="${d}" fill="${st[0]}"/>`;
    });
    return `<svg viewBox="${B.box}" style="flex:1 1 0;min-width:0;height:100%;display:block;overflow:visible" aria-hidden="true"><defs><filter id="${id}" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="14"/></filter></defs>
      ${base}<g filter="url(#${id})" opacity=".55">${lit}</g><g opacity=".82">${lit}</g></svg>`;
  }
  function status(map, h) {
    const n = (k) => Object.values(map).filter((v) => v === k).length;
    return `<div role="img" aria-label="Muscles: ${n('fresh')} areas fresh, ${n('due')} overdue, ${n('worked')} just trained" style="display:flex;justify-content:space-evenly;height:${h};min-height:0">${statusFigure(map, 'front')}${statusFigure(map, 'back')}</div>`;
  }
  const statusLegend = () => `<div style="display:flex;flex-wrap:wrap;justify-content:center;gap:4px 14px;font-size:12px;color:var(--sub)">${Object.values(STATUS).map(([c, t]) => `<span style="white-space:nowrap"><i style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${c};margin-right:6px"></i>${t}</span>`).join('')}</div>`;

  // ---------- next workout, recovery ----------
  const nextTitle = (N) => N.done_today ? 'UP NEXT' : 'NEXT WORKOUT';
  const nextList = (N, o = {}) => N.exercises.map((x) => `<div style="display:flex;align-items:center;gap:12px;padding:${o.pad || 8}px 0;border-top:1px solid var(--divider, var(--line))"><div style="flex:1;min-width:0"><div style="font-size:${o.font || 16}px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(x.name)}</div><div style="font-size:12px;color:var(--muted)">${x.reps ? `${esc(x.reps)} reps` : ''}</div></div>
      <div style="flex:none;text-align:right"><b class="num" style="font-size:${(o.font || 16) + 1}px;color:${x.beat ? ACC : 'var(--sub)'}">${esc(x.beat || 'First time')}</b><div style="font-size:12px;color:var(--muted)">${x.when ? esc(x.when) : ''}</div></div></div>`).join('');
  const patterns = (list) => list.map((r) => `<div style="padding:10px 0;border-top:1px solid var(--divider, var(--line))"><div style="display:flex;justify-content:space-between;align-items:baseline;gap:10px"><b style="font-size:15px">${esc(r.title)}</b><span style="font-size:12px;color:var(--muted);flex:none">${r.nights ? `${r.nights} nights` : ''}</span></div>
      <div style="font-size:15px;margin-top:3px;color:${r.tone === 'good' ? ACC : r.tone === 'bad' ? 'var(--warn)' : 'var(--sub)'}">${esc(r.text)}</div><div style="font-size:12px;color:var(--muted);margin-top:2px">${esc(r.versus)}</div></div>`).join('');
  // the training part of the weekly recap
  const recap = (R) => `<div style="display:flex;flex-wrap:wrap;gap:2px 16px;align-items:baseline;font-size:14px"><b style="font-size:15px">Training</b><span>${R.sessions} session${R.sessions === 1 ? '' : 's'} · ${num(R.sets)} sets</span>${R.program ? `<span>${R.program.done} of ${R.program.total} program exercises</span>` : ''}<span style="color:${R.prs.length ? '#fbb048' : 'var(--sub)'}">${R.prs.length ? `${R.prs.length} PR${R.prs.length === 1 ? '' : 's'}: ${esc(R.prs.slice(0, 2).join(', '))}${R.prs.length > 2 ? ` +${R.prs.length - 2}` : ''}` : 'No new PRs'}</span></div>
    <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:8px">${R.muscles.slice(0, 9).map((g) => `<span style="font-size:12px;padding:3px 9px;border-radius:999px;background:${g.ok ? 'rgba(94,234,212,.16)' : 'rgba(255,255,255,.07)'};color:${g.ok ? '#5eead4' : 'var(--sub)'}">${esc(g.name)} <b>${num(g.sets)}</b></span>`).join('')}</div>`;
  const patternNote = 'The night after, over the last 6 months. These are patterns, not proof of a cause.';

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
  // pts: [[date, value]], o: { height (CSS), goal, dots: [[date, value]], dashed: [{ pts, color }] }
  function line(pts, o = {}) {
    if (!pts.length) return '<div style="padding:18px 0;color:var(--muted)">Nothing in this range.</div>';
    const id = `hbt${++uid}`, xs = pts.map((p) => day(p[0])), x0 = xs[0], dashed = o.dashed || [], x1 = Math.max(xs[xs.length - 1], x0 + 864e5, ...dashed.flatMap((l) => l.pts.map((p) => day(p[0]))));
    const dots = (o.dots || []).filter((p) => p[1] != null), all = pts.concat(dots, ...dashed.map((l) => l.pts)).map((p) => p[1]).concat(o.goal != null ? [o.goal] : []);
    let lo = Math.min(...all), hi = Math.max(...all); const pad = Math.max((hi - lo) * .12, hi * .01, .5); lo -= pad; hi += pad;
    const X = (t) => (t - x0) / (x1 - x0) * 100, Y = (v) => (hi - v) / (hi - lo) * 100;
    const path = pts.map((p, i) => `${i ? 'L' : 'M'}${X(xs[i]).toFixed(2)},${Y(p[1]).toFixed(2)}`).join(' ');
    const lx = X(xs[xs.length - 1]).toFixed(2), last = pts[pts.length - 1], span = (x1 - x0) / 864e5, long = span > 330;
    const ticks = [0, 1, 2, 3].map((i) => label(x0 + (x1 - x0) * i / 3, long)).filter((t, i, a) => a.indexOf(t) === i);
    const tag = (v, t, c) => `<span style="position:absolute;${dashed.length ? 'left' : 'right'}:0;top:${Y(v)}%;transform:translateY(${Y(v) < 12 ? '3px' : 'calc(-100% - 3px)'});font-size:12px;color:${c}">${t}</span>`;
    const mark = (p, size, c, op) => `<span style="position:absolute;left:${X(day(p[0]))}%;top:${Y(p[1])}%;width:${size}px;height:${size}px;margin:-${size / 2}px;border-radius:50%;background:${c};opacity:${op}"></span>`;
    return `<div style="height:${o.height || '100%'};display:flex;flex-direction:column;min-height:0" aria-hidden="true"><div style="flex:1;min-height:0;position:relative;margin-right:4px">
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" style="position:absolute;inset:0;width:100%;height:100%;overflow:visible"><defs><linearGradient id="${id}" x2="0" y2="1"><stop stop-color="${ACC}" stop-opacity=".28" style="stop-color:${ACC}"/><stop offset="1" style="stop-color:${ACC}" stop-opacity="0"/></linearGradient></defs>
        ${pts.length > 1 ? `<path d="${path} L${lx},100 L0,100Z" fill="url(#${id})"/><path d="${path}" fill="none" style="stroke:${ACC}" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>` : ''}
        ${o.goal != null ? `<path d="M0,${Y(o.goal)} L100,${Y(o.goal)}" style="stroke:var(--sub)" stroke-width="1" stroke-dasharray="5 5" vector-effect="non-scaling-stroke"/>` : ''}
        ${dashed.map((l) => `<path d="${l.pts.map((p, i) => `${i ? 'L' : 'M'}${X(day(p[0])).toFixed(2)},${Y(p[1]).toFixed(2)}`).join(' ')}" fill="none" style="stroke:${l.color}" stroke-width="2" stroke-linecap="round" stroke-dasharray="2 6" vector-effect="non-scaling-stroke"/>`).join('')}</svg>
      ${dots.map((p) => mark(p, 4, 'var(--sub)', .45)).join('')}${pts.length <= 40 && !dots.length ? pts.slice(0, -1).map((p) => mark(p, 5, ACC, .8)).join('') : ''}${mark(last, 10, ACC, 1)}
      ${o.goal != null ? tag(o.goal, `goal ${num(o.goal)}`, 'var(--sub)') : ''}</div>
      <div style="display:flex;justify-content:space-between;font-size:12px;color:var(--muted);padding-top:6px">${ticks.map((t) => `<span>${t}</span>`).join('')}</div></div>`;
  }
  const PLAN = '#a78bfa';
  function cut(C, height) {  // trend weight, the planned line, and where the trend is heading
    const end = C.points[C.points.length - 1], dashed = [];
    if (C.plan_date) dashed.push({ pts: [[C.start, C.start_weight], [C.plan_date, C.goal]], color: PLAN });
    if (C.date) dashed.push({ pts: [end, [C.date, C.goal]], color: ACC });
    return line(C.points, { height, goal: C.goal, dashed });
  }
  const cutLegend = (C) => `<div style="display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12px;color:var(--sub)">${[[ACC, 'Your trend, dotted where it\'s heading'], ...(C.plan_date ? [[PLAN, 'Planned pace']] : [])].map(([c, t]) => `<span><i style="display:inline-block;width:14px;height:3px;border-radius:2px;background:${c};margin-right:6px;vertical-align:middle"></i>${t}</span>`).join('')}</div>`;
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
  return { load, figures, legend, volume, line, inRange, RANGES, status, statusLegend, nextTitle, nextList, patterns, patternNote, recap, cut, cutLegend, prBadge, signed, sessionFacts, program, emptyText, num };
})();
