// Homebase widget for Scriptable (iPhone)
// Shows morning readiness, sleep, HRV, Body Battery, steps, water and budget left
// from your Raspberry Pi. Tailscale must be connected on this iPhone.
// Works as a small or medium home screen widget, or a lock screen widget.

const FEED = "http://YOUR-PI-ADDRESS:8095/today.json"; // your Pi's Tailscale IP or name
const TAP_URL = "http://YOUR-PI-ADDRESS:3000";         // opens Grafana when tapped

const C = {
  bg: Color.dynamic(new Color("#fcfcfb"), new Color("#1a1a19")),
  text: Color.dynamic(new Color("#0b0b0b"), new Color("#f0efec")),
  sub: Color.dynamic(new Color("#52514e"), new Color("#c3c2b7")),
  muted: Color.dynamic(new Color("#7a7974"), new Color("#8f8e86")),
};
const VERDICT_COLOR = {
  "Go hard": "#0ca30c",
  "Train as planned": "#3987e5",
  "Keep it easy": "#e09a00",
  "Recovery day": "#d03b3b",
};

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

function txt(stack, s, size, color, weight = "regular") {
  const t = stack.addText(s);
  t.font =
    weight === "bold" ? Font.boldSystemFont(size)
    : weight === "semibold" ? Font.semiboldSystemFont(size)
    : Font.systemFont(size);
  t.textColor = color;
  t.lineLimit = 1;
  t.minimumScaleFactor = 0.7;
  return t;
}

function readinessBlock(stack, d, big) {
  const r = d.readiness;
  txt(stack, "READINESS", 10, C.muted, "semibold");
  if (!r) {
    txt(stack, "--", big, C.text, "bold");
    txt(stack, "Waiting for data", 12, C.sub);
    return;
  }
  txt(stack, String(r.score), big, C.text, "bold");
  const v = stack.addStack();
  v.centerAlignContent();
  const dot = v.addText("● ");
  dot.font = Font.systemFont(10);
  dot.textColor = new Color(VERDICT_COLOR[r.verdict] || "#3987e5");
  txt(v, r.verdict, 12, C.text, "semibold");
  if (!r.is_today) txt(stack, "from " + r.date.slice(5).replace("-", "/"), 10, C.muted);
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
  ctx.setFillColor(new Color("#8f8e86", 0.3));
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
  readinessBlock(w, d, 38);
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
  left.size = new Size(110, 0);
  readinessBlock(left, d, 44);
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

function largeWidget(w, d) {
  mediumWidget(w, d);
  w.addSpacer(14);
  const g = w.addStack();
  g.layoutVertically();
  txt(g, "TODAY'S GOALS", 10, C.muted, "semibold");
  g.addSpacer(6);
  const goals = [];
  if (d.steps?.today != null && d.steps.goal) goals.push(["Steps", stepsVal(d), d.steps.today / d.steps.goal * 100, "#3987e5"]);
  if (d.water) goals.push(["Water", waterVal(d), d.water.pct, "#7fb0ea"]);
  if (d.money?.spent_pct != null) goals.push([`${d.money.month} spending`, `${d.money.spent_pct}% · month ${d.money.pace_pct}%`, d.money.spent_pct,
    d.money.spent_pct > d.money.pace_pct + 5 ? "#e09a00" : "#3987e5"]);
  for (const [label, val, pct, color] of goals) {
    const s = g.addStack();
    s.centerAlignContent();
    txt(s, label, 12, C.sub);
    s.addSpacer();
    txt(s, val, 12, C.text, "semibold");
    g.addSpacer(3);
    bar(g, pct, color);
    g.addSpacer(8);
  }
  w.addSpacer();
}

function lockRect(w, d) {
  const r = d.readiness;
  const t1 = w.addText(r ? `Readiness ${r.score} · ${r.verdict}` : "Readiness --");
  t1.font = Font.semiboldSystemFont(13);
  const bits = [];
  if (d.sleep?.label) bits.push(`Sleep ${d.sleep.label}`);
  if (d.steps?.today != null) bits.push(`${k(d.steps.today)} steps`);
  if (d.water) bits.push(`${d.water.oz} oz`);
  const t2 = w.addText(bits.join(" · ") || " ");
  t2.font = Font.systemFont(12);
}

function lockCircle(w, d) {
  w.addSpacer();
  const t = w.addText(d.readiness ? String(d.readiness.score) : "--");
  t.font = Font.boldSystemFont(20);
  t.centerAlignText();
  const l = w.addText("READY");
  l.font = Font.systemFont(8);
  l.centerAlignText();
  w.addSpacer();
}

async function build() {
  const d = await load();
  const w = new ListWidget();
  const family = config.widgetFamily || "medium";
  const isLock = family.startsWith("accessory");
  if (!isLock) {
    w.backgroundColor = C.bg;
    w.setPadding(14, 14, 12, 14);
  }
  w.url = TAP_URL;
  w.refreshAfterDate = new Date(Date.now() + 15 * 60 * 1000);

  if (!d) {
    const t = w.addText(isLock ? "Pi offline" : "Can't reach your Pi.\nIs Tailscale on?");
    t.font = Font.systemFont(12);
    if (!isLock) t.textColor = C.sub;
    return w;
  }
  if (family === "small") smallWidget(w, d);
  else if (family === "accessoryRectangular") lockRect(w, d);
  else if (family === "accessoryCircular") lockCircle(w, d);
  else if (family === "large") largeWidget(w, d);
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
