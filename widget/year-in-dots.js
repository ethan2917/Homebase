// Year in Dots, a Homebase widget for Scriptable (iPhone), in the Aurora look
// One dot for each day of the year, colored by that day's readiness score.
// Reads the same data as Homebase's "Year in pixels". Tailscale must be connected on this iPhone.
// Sizes: small, medium, large, and all three lock screen sizes.

const PI = "YOUR-PI-ADDRESS";                 // your Pi's Tailscale IP or name, as in homebase-widget.js
const PREVIEW = "medium";                     // what you see when you run it in the app: small, medium or large

const BASE = `http://${PI}:8095`;
const FEED = `${BASE}/api/trends/year?metric=readiness`;
const TAP_URL = `${BASE}/m`;                  // opens the Homebase phone app when tapped
const CACHE = "homebase-year-in-dots.json";
const PAD = 14;

// Optional: Homebase's own fonts. iPhone widgets can only use fonts installed on the phone, so first
// install Inter and Space Grotesk with a font installer app (steps in docs/SETUP.md), then set this to true.
const AURORA_FONTS = false;

const C = {
  text: new Color("#f4f6ff"),
  sub: new Color("#c3c7dd"),
  muted: new Color("#a1a6c0"),
  accent: new Color("#5eead4"),
  noData: new Color("#ffffff", 0.24),
  future: new Color("#ffffff", 0.24),
};
// The same cut-offs as Homebase's verdicts: Go hard, Train as planned, Keep it easy, Recovery day
const LEVELS = [
  [80, new Color("#5eead4")],
  [65, new Color("#2fa197")],
  [50, new Color("#2a6a78")],
  [-Infinity, new Color("#8a5fc2")],
];
const dotColor = (score) => LEVELS.find(([from]) => score >= from)[1];

// ---------- dates ----------
// Days are counted in UTC from the phone's own calendar date, so clock changes can't shift a dot.
const DAY = 86400000;
const pad2 = (n) => String(n).padStart(2, "0");
const daysInMonth = (year, month) => new Date(Date.UTC(year, month + 1, 0)).getUTCDate();   // month: 0 to 11

function calendarOf(now) {
  const year = now.getFullYear();
  const total = (Date.UTC(year + 1, 0, 1) - Date.UTC(year, 0, 1)) / DAY;
  const today = (Date.UTC(year, now.getMonth(), now.getDate()) - Date.UTC(year, 0, 1)) / DAY;   // 0 is January 1
  const dots = [];
  for (let month = 0; month < 12; month++) {
    for (let day = 1; day <= daysInMonth(year, month); day++) {
      dots.push({ month, day, key: `${year}-${pad2(month + 1)}-${pad2(day)}`, i: dots.length });
    }
  }
  return { year, total, today, left: total - today - 1, dots };
}

function leftLabel(cal) {
  return cal.left === 0 ? "Last day" : cal.left === 1 ? "1 day left" : `${cal.left} days left`;
}

// ---------- data ----------
async function load() {
  const fm = FileManager.local();
  const path = fm.joinPath(fm.cacheDirectory(), CACHE);
  try {
    const req = new Request(FEED);
    req.timeoutInterval = 8;
    const data = await req.loadJSON();
    if (!data || typeof data.days !== "object" || data.days === null) throw new Error("Unexpected reply");
    fm.writeString(path, JSON.stringify(data));
    return { data, offline: false };
  } catch (e) {
    console.log(`Year in Dots: ${e}`);
    try {
      if (fm.fileExists(path)) return { data: JSON.parse(fm.readString(path)), offline: true };
    } catch (e2) {
      console.log(`Year in Dots cache: ${e2}`);
    }
    return { data: null, offline: true };
  }
}

// The scores of this year only. On January 1 a saved copy still holds last year.
function viewOf(result, cal) {
  const fits = result.data && Number(result.data.year) === cal.year;
  const days = fits ? result.data.days : {};
  const scoreOf = (key) => {
    const v = days[key] ? days[key].v : null;
    return typeof v === "number" ? v : null;
  };
  return {
    offline: result.offline,
    scoreOf,
    todayScore: scoreOf(cal.dots[cal.today].key),
    stats: fits && Array.isArray(result.data.stats) ? result.data.stats : [],
  };
}

// ---------- drawing ----------
function auroraBackground(w) {
  const g = new LinearGradient();
  g.colors = [new Color("#0f4a45"), new Color("#0b0d26"), new Color("#07081a"), new Color("#2a1a5c")];
  g.locations = [0, 0.38, 0.62, 1];
  g.startPoint = new Point(0, 0);
  g.endPoint = new Point(1, 1);
  w.backgroundGradient = g;
}

function canvas(width, height) {
  const ctx = new DrawContext();
  ctx.size = new Size(width, height);
  ctx.opaque = false;
  ctx.respectScreenScale = true;
  return ctx;
}

function drawDot(ctx, x, y, cell, dot, cal, view) {
  const isToday = dot.i === cal.today;
  const score = view.scoreOf(dot.key);
  const d = cell * (isToday ? 0.56 : 0.74);
  const box = new Rect(x - d / 2, y - d / 2, d, d);
  if (dot.i > cal.today) {
    ctx.setStrokeColor(C.future);
    ctx.setLineWidth(0.7);
    ctx.strokeEllipse(new Rect(box.x + 0.35, box.y + 0.35, d - 0.7, d - 0.7));
    return;
  }
  ctx.setFillColor(score === null ? C.noData : dotColor(score));
  ctx.fillEllipse(box);
  if (isToday) {
    const r = cell * 0.98;
    ctx.setStrokeColor(new Color("#ffffff"));
    ctx.setLineWidth(1.1);
    ctx.strokeEllipse(new Rect(x - r / 2 + 0.55, y - r / 2 + 0.55, r - 1.1, r - 1.1));
  }
}

// All days in reading order, in the grid that gives the largest dots
function yearGrid(width, height, cal, view) {
  let cols = 1, cell = 0;
  for (let n = 7; n <= 73; n++) {
    const size = Math.min(width / n, height / Math.ceil(cal.total / n));
    if (size > cell) { cell = size; cols = n; }
  }
  const rows = Math.ceil(cal.total / cols), stepX = width / cols, stepY = Math.min(height / rows, cell * 1.15);
  const ctx = canvas(width, height), top = (height - rows * stepY) / 2;
  for (const dot of cal.dots) {
    drawDot(ctx, ((dot.i % cols) + 0.5) * stepX, top + (Math.floor(dot.i / cols) + 0.5) * stepY, cell, dot, cal, view);
  }
  return ctx.getImage();
}

// One row for each month, with its name
function monthGrid(width, height, cal, view) {
  const label = 30, stepX = (width - label) / 31, stepY = height / 12, cell = Math.min(stepX, stepY);
  const ctx = canvas(width, height);
  const names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  ctx.setFont(font("medium", 10));
  ctx.setTextAlignedLeft();
  const thisMonth = cal.dots[cal.today].month;
  names.forEach((name, m) => {
    ctx.setTextColor(m === thisMonth ? C.text : C.muted);
    ctx.drawTextInRect(name, new Rect(0, (m + 0.5) * stepY - 6.5, label, 13));
  });
  for (const dot of cal.dots) {
    drawDot(ctx, label + (dot.day - 0.5) * stepX, (dot.month + 0.5) * stepY, cell, dot, cal, view);
  }
  return ctx.getImage();
}

function yearBar(width, height, share) {
  const ctx = canvas(width, height);
  const part = (w, color) => {
    const p = new Path();
    p.addRoundedRect(new Rect(0, 0, w, height), height / 2, height / 2);
    ctx.addPath(p);
    ctx.setFillColor(color);
    ctx.fillPath();
  };
  part(width, new Color("#ffffff", 0.3));
  part(Math.max(height, width * share), new Color("#ffffff"));
  return ctx.getImage();
}

// ---------- layout ----------
// Home Screen widget sizes in points: [screen height, small, medium width, large height]
const SIZES = [
  [926, 170, 364, 382], [896, 169, 360, 379], [844, 158, 338, 354], [812, 155, 329, 345],
  [736, 157, 348, 351], [667, 148, 321, 324], [0, 141, 292, 311],
];
function widgetSize(family) {
  const s = Device.screenSize();
  if (Device.isPad()) return family === "small" ? [141, 141] : family === "medium" ? [305, 141] : [305, 305];
  const [, small, wide, tall] = SIZES.find(([from]) => Math.max(s.width, s.height) >= from);
  return family === "small" ? [small, small] : family === "medium" ? [wide, small] : [wide, tall];
}

// kind: regular, medium, semibold, bold, or number (big figures)
function font(kind, size) {
  if (AURORA_FONTS) {
    return new Font(kind === "number" ? "SpaceGrotesk-Bold" : kind === "bold" ? "Inter-Bold" : kind === "regular" ? "Inter-Regular" : "Inter-SemiBold", size);
  }
  return kind === "number" ? Font.boldSystemFont(size)
    : kind === "bold" ? Font.boldSystemFont(size)
    : kind === "semibold" ? Font.semiboldSystemFont(size)
    : kind === "medium" ? Font.mediumSystemFont(size)
    : Font.systemFont(size);
}

function txt(stack, s, size, color, weight = "regular") {
  const t = stack.addText(String(s));
  t.font = font(weight, size);
  t.textColor = color;
  t.lineLimit = 1;
  t.minimumScaleFactor = 0.7;
  return t;
}

function addImage(stack, image, width, height) {
  const im = stack.addImage(image);
  im.imageSize = new Size(width, height);
}

function line(w, height) {
  const s = w.addStack();
  s.size = new Size(0, height);
  s.centerAlignContent();
  return s;
}

const scoreLabel = (view) => (view.todayScore === null ? "–" : String(view.todayScore));

function header(w, cal, view, height, big) {
  const h = line(w, height);
  txt(h, cal.year, big ? 17 : 14, C.text, "semibold");
  h.addSpacer(8);
  txt(h, "Today", big ? 13 : 11, C.muted);
  h.addSpacer(4);
  txt(h, scoreLabel(view), big ? 13 : 11, C.accent, "semibold");
  h.addSpacer();
  if (view.offline) { txt(h, "Offline", big ? 11 : 10, C.muted); h.addSpacer(8); }
  txt(h, leftLabel(cal), big ? 13 : 11, C.sub);
}

function smallWidget(w, cal, view, width, height) {
  const foot = 15, gap = 6, gridH = height - foot - gap;
  addImage(w, yearGrid(width, gridH, cal, view), width, gridH);
  w.addSpacer(gap);
  const f = line(w, foot);
  txt(f, leftLabel(cal), 11, C.sub);
  f.addSpacer();
  if (view.offline) txt(f, "Offline", 10, C.muted);
  else txt(f, scoreLabel(view), 11, C.accent, "semibold");
}

function mediumWidget(w, cal, view, width, height) {
  const head = 18, gap = 8, gridH = height - head - gap;
  header(w, cal, view, head, false);
  w.addSpacer(gap);
  addImage(w, yearGrid(width, gridH, cal, view), width, gridH);
}

function largeWidget(w, cal, view, width, height) {
  const head = 22, gap = 10, foot = 34, gridH = height - head - foot - gap * 2;
  header(w, cal, view, head, true);
  w.addSpacer(gap);
  addImage(w, monthGrid(width, gridH, cal, view), width, gridH);
  w.addSpacer(gap);
  const f = line(w, foot);
  const stat = (label) => (view.stats.find((s) => s.label === label) || {}).value || "–";
  ["Year average", "Best month", "Go-hard days"].forEach((label, i) => {
    if (i) f.addSpacer();
    const c = f.addStack();
    c.layoutVertically();
    txt(c, stat(label), 14, C.text, "semibold");
    c.addSpacer(2);
    txt(c, label, 10, C.muted);
  });
}

function lockWidget(w, family, cal, view) {
  const share = (cal.today + 1) / cal.total;
  if (family === "accessoryInline") {
    w.addText(`${leftLabel(cal)} in ${cal.year}`.replace("Last day in", "Last day of"));
  } else if (family === "accessoryCircular") {
    w.addAccessoryWidgetBackground = true;
    w.addSpacer();
    const t = w.addText(String(cal.left));
    t.font = font("number", 18);
    t.centerAlignText();
    const l = w.addText("LEFT");
    l.font = font("regular", 8);
    l.centerAlignText();
    w.addSpacer();
  } else {
    const t = w.addText(`${cal.year} · ${leftLabel(cal)}`);
    t.font = font("semibold", 13);
    t.lineLimit = 1;
    t.minimumScaleFactor = 0.7;
    w.addSpacer(5);
    addImage(w, yearBar(140, 6, share), 140, 6);
    w.addSpacer(5);
    const r = w.addText(view.offline ? "Homebase offline" : `Readiness ${scoreLabel(view)}`);
    r.font = font("regular", 12);
    r.lineLimit = 1;
  }
}

async function build(family) {
  const now = new Date();
  const cal = calendarOf(now);
  const view = viewOf(await load(), cal);
  const w = new ListWidget();
  w.url = TAP_URL;
  // Again in 30 minutes, or just after midnight if that comes first
  const midnight = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1, 0, 1);
  w.refreshAfterDate = new Date(Math.min(now.getTime() + 30 * 60000, midnight.getTime()));
  if (family.startsWith("accessory")) {
    lockWidget(w, family, cal, view);
    return w;
  }
  const kind = family === "small" || family === "medium" ? family : "large";
  const [W, H] = widgetSize(kind);
  auroraBackground(w);
  w.setPadding(PAD, PAD, PAD, PAD);
  const draw = { small: smallWidget, medium: mediumWidget, large: largeWidget }[kind];
  draw(w, cal, view, W - PAD * 2, H - PAD * 2);
  return w;
}

const widget = await build(config.widgetFamily || PREVIEW);
if (config.runsInWidget || config.runsInAccessoryWidget) {
  Script.setWidget(widget);
} else if (PREVIEW === "small") {
  await widget.presentSmall();
} else if (PREVIEW === "large") {
  await widget.presentLarge();
} else {
  await widget.presentMedium();
}
Script.complete();
