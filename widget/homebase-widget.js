// Homebase widget for Scriptable (iPhone), in the Aurora look
// Shows morning readiness, sleep, HRV, Body Battery, steps, water and budget left
// from your Raspberry Pi. Tailscale must be connected on this iPhone.
// For your next workout instead, add a medium or small widget and set its Parameter to: workout
// Works as a small, medium or large home screen widget, or a lock screen widget.

const PI = "YOUR-PI-ADDRESS";                 // your Pi's Tailscale IP or name
const FEED = `http://${PI}:8095/today.json`;
const TAP_URL = `http://${PI}:8095/m`;        // opens the Homebase phone app when tapped

// Optional: Homebase's own fonts. iPhone widgets can only use fonts installed on the phone, so first
// install Inter and Space Grotesk with a font installer app (steps in docs/SETUP.md), then set this to true.
const AURORA_FONTS = false;

const C = {
  text: new Color("#f4f6ff"),
  sub: new Color("#c3c7dd"),
  muted: new Color("#a1a6c0"),
  accent: "#5eead4",
  warn: "#fbbf24",
};
const VERDICT_COLOR = {
  "Go hard": "#5eead4",
  "Train as planned": "#5eead4",
  "Keep it easy": "#fbbf24",
  "Recovery day": "#fb7185",
};

// near-black indigo with teal light top-left and violet bottom-right
function auroraBackground(w) {
  const g = new LinearGradient();
  g.colors = [new Color("#0f4a45"), new Color("#0b0d26"), new Color("#07081a"), new Color("#2a1a5c")];
  g.locations = [0, 0.38, 0.62, 1];
  g.startPoint = new Point(0, 0);
  g.endPoint = new Point(1, 1);
  w.backgroundGradient = g;
}

// readiness ring with tick marks, like the touch screen
function ring(score, px, color) {
  const S = 120, ctx = new DrawContext();
  ctx.size = new Size(S, S);
  ctx.opaque = false;
  ctx.respectScreenScale = true;
  const cx = S / 2, cy = S / 2, frac = score == null ? 0 : Math.max(0, Math.min(1, score / 100));
  for (let i = 0; i < 60; i++) {
    const a = (i / 60) * Math.PI * 2 - Math.PI / 2, r1 = 52, r2 = i % 5 === 0 ? 58 : 56;
    const p = new Path();
    p.move(new Point(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1));
    p.addLine(new Point(cx + Math.cos(a) * r2, cy + Math.sin(a) * r2));
    ctx.addPath(p);
    ctx.setStrokeColor(new Color("#ffffff", i / 60 < frac ? 0.85 : 0.2));
    ctx.setLineWidth(1.6);
    ctx.strokePath();
  }
  if (frac > 0) {
    const p = new Path(), steps = Math.max(2, Math.round(frac * 90));
    for (let i = 0; i <= steps; i++) {
      const a = -Math.PI / 2 + (i / steps) * frac * Math.PI * 2, pt = new Point(cx + Math.cos(a) * 46, cy + Math.sin(a) * 46);
      i === 0 ? p.move(pt) : p.addLine(pt);
    }
    ctx.addPath(p);
    ctx.setStrokeColor(new Color(color));
    ctx.setLineWidth(4);
    ctx.strokePath();
  }
  ctx.setTextAlignedCenter();
  ctx.setFont(font("number", score == null ? 30 : 40));
  ctx.setTextColor(C.text);
  ctx.drawTextInRect(score == null ? "--" : String(score), new Rect(0, cy - 26, S, 46));
  const img = ctx.getImage();
  return [img, new Size(px, px)];
}

async function load() {
  const fm = FileManager.local();
  const cache = fm.joinPath(fm.cacheDirectory(), "homebase-today.json");
  try {
    const req = new Request(FEED);
    req.timeoutInterval = 8;
    const data = await req.loadJSON();
    fm.writeString(cache, JSON.stringify(data));
    data._offline = false;
    return data;
  } catch (e) {
    if (fm.fileExists(cache)) {
      const data = JSON.parse(fm.readString(cache));
      data._offline = true;
      return data;
    }
    return null;
  }
}

function signed(n, suffix = "") {
  if (n === null || n === undefined) return "";
  return (n > 0 ? "+" : "") + n + suffix;
}

// kind: regular, medium, semibold, bold, or number (big figures)
function font(kind, size) {
  if (AURORA_FONTS) {
    return new Font(kind === "number" ? "SpaceGrotesk-Bold" : kind === "bold" ? "Inter-Bold" : kind === "regular" ? "Inter-Regular" : "Inter-SemiBold", size);
  }
  return kind === "number" ? Font.boldRoundedSystemFont(size)
    : kind === "bold" ? Font.boldSystemFont(size)
    : kind === "semibold" ? Font.semiboldSystemFont(size)
    : kind === "medium" ? Font.mediumSystemFont(size)
    : Font.systemFont(size);
}

function txt(stack, s, size, color, weight = "regular") {
  const t = stack.addText(s);
  t.font = font(weight, size);
  t.textColor = color;
  t.lineLimit = 1;
  t.minimumScaleFactor = 0.7;
  return t;
}

function readinessBlock(stack, d, big) {
  const r = d.readiness;
  const color = r ? (VERDICT_COLOR[r.verdict] || C.accent) : C.accent;
  const [img, size] = ring(r ? r.score : null, big, color);
  const im = stack.addImage(img);
  im.imageSize = size;
  stack.addSpacer(4);
  txt(stack, r ? r.verdict : "Waiting for data", 12, r ? C.text : C.sub, "semibold");
  if (r && !r.is_today) txt(stack, "from " + r.date.slice(5).replace("-", "/"), 10, C.muted);
}

function row(stack, label, value, extra) {
  const s = stack.addStack();
  s.centerAlignContent();
  txt(s, label, 12, C.sub);
  s.addSpacer();
  txt(s, value ?? "-", 13, C.text, "semibold");
  if (extra) {
    s.addSpacer(4);
    txt(s, extra, 11, C.muted);
  }
}

function k(n) {
  return n >= 1000 ? (n / 1000).toFixed(n % 1000 === 0 ? 0 : 1) + "k" : String(n);
}
function stepsVal(d) {
  const s = d.steps;
  if (s?.today == null) return null;
  return s.goal ? `${s.today.toLocaleString()} / ${k(s.goal)}` : s.today.toLocaleString();
}
function waterVal(d) {
  return d.water ? `${d.water.oz} / ${d.water.goal_oz} oz` : null;
}
function budgetVal(d) {
  const m = d.money;
  if (!m) return null;
  return m.left >= 0 ? `$${m.left.toLocaleString()} left` : `$${(-m.left).toLocaleString()} over`;
}
function bar(stack, pct, color) {
  // thin progress bar drawn as an image, 100 x 4
  const ctx = new DrawContext();
  ctx.size = new Size(100, 4);
  ctx.opaque = false;
  ctx.respectScreenScale = true;
  const track = new Path();
  track.addRoundedRect(new Rect(0, 0, 100, 4), 2, 2);
  ctx.addPath(track);
  ctx.setFillColor(new Color("#ffffff", 0.16));
  ctx.fillPath();
  const fill = new Path();
  fill.addRoundedRect(new Rect(0, 0, Math.max(4, Math.min(100, pct || 0)), 4), 2, 2);
  ctx.addPath(fill);
  ctx.setFillColor(new Color(color));
  ctx.fillPath();
  const img = stack.addImage(ctx.getImage());
  img.imageSize = new Size(100, 4);
}

function footer(stack, d) {
  const label = (d._offline ? "Offline · " : "Updated ") + (d.updated_label || "");
  txt(stack, label, 9, C.muted);
}

function smallWidget(w, d) {
  readinessBlock(w, d, 70);
  w.addSpacer();
  if (d.sleep?.label) txt(w, `Sleep ${d.sleep.label}`, 12, C.sub);
  if (stepsVal(d)) txt(w, `Steps ${stepsVal(d)}`, 12, C.sub);
  if (d.water) txt(w, `Water ${d.water.oz}/${d.water.goal_oz} oz`, 12, C.sub);
  w.addSpacer(4);
  footer(w, d);
}

function mediumWidget(w, d) {
  const main = w.addStack();
  const left = main.addStack();
  left.layoutVertically();
  left.size = new Size(104, 0);
  readinessBlock(left, d, 84);
  left.addSpacer();
  footer(left, d);

  main.addSpacer(12);
  const right = main.addStack();
  right.layoutVertically();
  const gap = 3;
  row(right, "Sleep", d.sleep?.label, d.sleep?.score ? `score ${d.sleep.score}` : null);
  right.addSpacer(gap);
  row(right, "HRV", d.hrv?.value ? `${d.hrv.value} ms` : null, signed(d.hrv?.pct_vs_avg, "%"));
  right.addSpacer(gap);
  row(right, "Body Battery", d.body_battery?.now != null ? `${d.body_battery.now}` : null);
  right.addSpacer(gap);
  row(right, "Steps", stepsVal(d));
  right.addSpacer(gap);
  row(right, "Water", waterVal(d));
  if (d.money) {
    right.addSpacer(gap);
    row(right, d.money.month.slice(0, 3) + " budget", budgetVal(d));
  }
}

function section(stack, title) {
  txt(stack, title, 10, C.muted, "semibold");
  stack.addSpacer(6);
}

function goalBars(g, d, size, gapAfter = 8) {
  const goals = [];
  if (d.steps?.today != null && d.steps.goal) goals.push(["Steps", stepsVal(d), d.steps.today / d.steps.goal * 100, "#5eead4"]);
  if (d.water) goals.push(["Water", waterVal(d), d.water.pct, "#99f6e4"]);
  if (d.money?.spent_pct != null) goals.push([`${d.money.month} spending`, `${budgetVal(d)} · ${d.money.spent_pct}%`, d.money.spent_pct,
    d.money.spent_pct > d.money.pace_pct + 5 ? "#fbbf24" : "#a78bfa"]);
  for (const [label, val, pct, color] of goals) {
    const s = g.addStack();
    s.centerAlignContent();
    txt(s, label, size, C.sub);
    s.addSpacer();
    txt(s, val, size, C.text, "semibold");
    g.addSpacer(4);
    bar(g, pct, color);
    g.addSpacer(gapAfter);
  }
}

function infoCard(row, label, value, note, warn, compact) {
  const c = row.addStack();
  c.layoutVertically();
  c.backgroundColor = new Color("#ffffff", 0.07);
  c.cornerRadius = compact ? 12 : 14;
  if (compact) c.setPadding(7, 10, 7, 10); else c.setPadding(10, 12, 10, 12);
  txt(c, label, compact ? 10 : 11, C.muted, "semibold");
  c.addSpacer(compact ? 2 : 3);
  txt(c, value || "-", compact ? 14 : 15, warn ? new Color(C.warn) : C.text, "semibold");
  if (note) { c.addSpacer(compact ? 1 : 2); txt(c, note, compact ? 10 : 11, C.sub); }
  c.addSpacer();
  const h = c.addStack(); h.addSpacer();   // stretch to fill the row
}

function extraCards(w, d, compact) {
  // Large widget: caffeine and bedtime are already up top, so the cards are next event,
  // reading or streak plant, and the vehicle. Your next workout takes the event's place when nothing
  // is scheduled, or else the vehicle's place unless service is due.
  const row = w.addStack();
  row.spacing = 8;
  const cf = d.caffeine;
  if (!compact && cf && cf.bedtime_mg != null) infoCard(row, "Caffeine at bedtime", `${cf.bedtime_mg} mg`, cf.bedtime ? `Bed by ${cf.bedtime}` : null, cf.bedtime_mg > (cf.limit_mg || 50));
  const ev = d.next_event;
  const n = compact && d.training && d.training.next;
  const workout = () => infoCard(row, n.done_today ? "Up next" : "Next workout", n.name, n.lifts[0]?.beat ? `${n.lifts[0].name} ${n.lifts[0].beat}` : null, false, true);
  if (n && !ev) workout();
  else infoCard(row, "Next up", ev ? ev.title : "Nothing scheduled", ev ? `${ev.day === "Tomorrow" ? "Tomorrow " : ""}${ev.time || ""}` : null, false, compact);
  const st = d.streaks, v = d.vehicle, rd = d.reading;
  if (compact) {  // one row: next up, reading (or the plant), vehicle
    if (rd) infoCard(row, "Reading", rd.title, rd.pct != null ? `${rd.pct}%${rd.streak ? ` · ${rd.streak}d streak` : ""}` : null, false, true);
    else if (st) infoCard(row, "Streak plant", `${st.plant || "Seed"}`, `${st.points ?? 0} pts`, false, true);
    if (n && ev && !(v && v.urgency >= 2)) workout();
    else if (v) infoCard(row, v.name ? v.name.replace(/^\d{4}\s+/, "") : "Vehicle", v.what, v.when, v.urgency >= 2, true);
    return;
  }
  if (!st && !v) return;
  w.addSpacer(8);
  const row2 = w.addStack();
  row2.spacing = 8;
  if (st) {
    const best = (st.list || []).filter((x) => x.value > 0).map((x) => `${x.label} ${x.value}`).slice(0, 2).join(" · ");
    infoCard(row2, "Streak plant", `${st.plant || "Seed"} · ${st.points ?? 0} pts`, best || "Start a streak today");
  }
  if (v) infoCard(row2, v.name || "Vehicle", v.what, v.when, v.urgency >= 2);
}

function largeWidget(w, d) {
  // Top: a big readiness dial beside the overnight numbers (no steps/water/budget here:
  // they're in Today's goals below, so nothing shows twice)
  const top = w.addStack();
  top.centerAlignContent();
  const left = top.addStack();
  left.layoutVertically();
  left.size = new Size(128, 0);
  readinessBlock(left, d, 120);
  top.addSpacer(12);
  const right = top.addStack();
  right.layoutVertically();
  const gap = 6;
  row(right, "Sleep", d.sleep?.label, d.sleep?.score ? `score ${d.sleep.score}` : null);
  right.addSpacer(gap);
  row(right, "HRV", d.hrv?.value ? `${d.hrv.value} ms` : null, signed(d.hrv?.pct_vs_avg, "%"));
  right.addSpacer(gap);
  row(right, "Body Battery", d.body_battery?.now != null ? `${d.body_battery.now}` : null);
  const cf = d.caffeine;
  if (cf && cf.bedtime_mg != null) {
    right.addSpacer(gap);
    row(right, "Caffeine at bed", `${cf.bedtime_mg} mg`);
  }
  if (cf && cf.bedtime) {
    right.addSpacer(gap);
    row(right, "Bed by", cf.bedtime);
  }
  right.addSpacer(gap + 2);
  footer(right, d);

  w.addSpacer(10);
  const g = w.addStack();
  g.layoutVertically();
  section(g, "TODAY'S GOALS");
  goalBars(g, d, 12, 6);
  w.addSpacer();
  extraCards(w, d, true);
}

// Parameter "workout": the next workout with last time's best sets to beat, or the muscles that are due
function workoutWidget(w, d, small) {
  const t = d.training, n = t && t.next;
  txt(w, n && n.done_today ? "UP NEXT" : "NEXT WORKOUT", 10, C.muted, "semibold");
  w.addSpacer(3);
  if (!n) {
    txt(w, t ? (t.due_text || "Nothing is overdue") : "No workouts yet", small ? 14 : 17, t && t.due_text ? new Color(C.warn) : C.text, "semibold").lineLimit = 3;
    w.addSpacer();
    return footer(w, d);
  }
  txt(w, n.name, small ? 16 : 19, C.text, "semibold");
  w.addSpacer(6);
  for (const x of n.lifts.slice(0, small ? 3 : 4)) {
    if (small) { txt(w, x.name, 10, C.sub); txt(w, x.beat || "First time", 12, new Color(C.accent), "semibold"); }
    else {
      const s = w.addStack();
      s.centerAlignContent();
      txt(s, x.name, 13, C.sub);
      s.addSpacer();
      txt(s, x.beat || "First time", 13, new Color(C.accent), "semibold");
      w.addSpacer(3);
    }
  }
  w.addSpacer();
  if (t.due_text && !small) txt(w, t.due_text, 11, new Color(C.warn));
  else footer(w, d);
}

function lockRect(w, d) {
  const r = d.readiness;
  const t1 = w.addText(r ? `Readiness ${r.score} · ${r.verdict}` : "Readiness --");
  t1.font = font("semibold", 13);
  const bits = [];
  if (d.sleep?.label) bits.push(`Sleep ${d.sleep.label}`);
  if (d.steps?.today != null) bits.push(`${k(d.steps.today)} steps`);
  if (d.water) bits.push(`${d.water.oz} oz`);
  const t2 = w.addText(bits.join(" · ") || " ");
  t2.font = font("regular", 12);
}

function lockCircle(w, d) {
  w.addSpacer();
  const t = w.addText(d.readiness ? String(d.readiness.score) : "--");
  t.font = font("bold", 20);
  t.centerAlignText();
  const l = w.addText("READY");
  l.font = font("regular", 8);
  l.centerAlignText();
  w.addSpacer();
}

async function build() {
  const d = await load();
  const w = new ListWidget();
  const family = config.widgetFamily || "medium";
  const isLock = family.startsWith("accessory");
  if (!isLock) {
    auroraBackground(w);
    w.setPadding(14, 14, 12, 14);
  }
  w.url = TAP_URL;
  w.refreshAfterDate = new Date(Date.now() + 15 * 60 * 1000);

  if (!d) {
    const t = w.addText(isLock ? "Pi offline" : "Can't reach your Pi.\nIs Tailscale on?");
    t.font = font("regular", 12);
    if (!isLock) t.textColor = C.sub;
    return w;
  }
  if (/workout/i.test(args.widgetParameter || "") && !isLock && !/arge/.test(family)) workoutWidget(w, d, family === "small");
  else if (family === "small") smallWidget(w, d);
  else if (family === "accessoryRectangular") lockRect(w, d);
  else if (family === "accessoryCircular") lockCircle(w, d);
  else if (family === "large" || family === "extraLarge") largeWidget(w, d);
  else if (family === "accessoryInline") {
    w.addText(d.readiness ? `Ready ${d.readiness.score} · ${d.readiness.verdict}` : "Readiness --");
  } else mediumWidget(w, d);
  return w;
}

const widget = await build();
if (config.runsInWidget) {
  Script.setWidget(widget);
} else {
  await widget.presentMedium();
}
Script.complete();
