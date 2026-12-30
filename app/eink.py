"""Sleep screen for an Xteink / CrossPoint e-reader: a 480x800, 4-grey BMP served at /sleep.bmp.

The screen changes with the time of day:
  morning  (your alarm until noon)       readiness, sleep, today's calendar, weather, quote
  day      (noon until the evening)      your plant and streak, habits this week, steps, energy
  evening  (evening until your alarm)    bedtime, alarm, caffeine, tomorrow's forecast
  cover    (Mondays / first days of a month, daytime)   last week's recap or the month's Wrapped
Add ?view=morning|day|evening|cover|wrapped to force one, and ?png=1 to preview it in a browser.
The reader draws its own reading-stats card over roughly y=690-785, so content stays above y=680.
"""
import datetime as dt
import io
import os
import struct
import threading

core = None  # set by homebase.wire_modules()
W, H = 480, 800
SAFE_BOTTOM = 680
BLACK, DARK, LIGHT, WHITE = 0, 85, 170, 255
FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
_fonts = {}
_lock = threading.Lock()


def font(name, size):
    key = (name, size)
    if key not in _fonts:
        from PIL import ImageFont
        files = {"regular": "Inter-Regular.otf", "semi": "Inter-SemiBold.otf", "bold": "Inter-Bold.otf",
                 "serif": "CrimsonText-Regular.ttf", "serif_i": "CrimsonText-Italic.ttf", "serif_b": "CrimsonText-SemiBold.ttf"}
        _fonts[key] = ImageFont.truetype(os.path.join(FONT_DIR, files[name]), size)
    return _fonts[key]


# ---------------------------------------------------------------- BMP
def to_bmp4(img):
    """8-bit grey PIL image -> 4bpp BMP with the 4-shade palette CrossNext renders cleanest."""
    px = img.load()
    stride = W // 2  # 240 bytes, already a multiple of 4
    palette = b"".join(struct.pack("<BBBB", v, v, v, 0) for v in (0, 85, 170, 255)) + b"\0" * 4 * 12
    rows = bytearray()
    lut = [0 if v < 43 else 1 if v < 128 else 2 if v < 213 else 3 for v in range(256)]
    for y in range(H - 1, -1, -1):  # bottom-up
        for x in range(0, W, 2):
            rows.append((lut[px[x, y]] << 4) | lut[px[x + 1, y]])
    offset = 14 + 40 + len(palette)
    header = struct.pack("<2sIHHI", b"BM", offset + len(rows), 0, 0, offset)
    info = struct.pack("<IiiHHIIiiII", 40, W, H, 1, 4, 0, len(rows), 2835, 2835, 16, 0)
    return header + info + palette + bytes(rows)


# ---------------------------------------------------------------- drawing helpers
class Page:
    def __init__(self):
        from PIL import Image, ImageDraw
        self.img = Image.new("L", (W, H), WHITE)
        self.d = ImageDraw.Draw(self.img)
        self.x0, self.x1 = 30, W - 30

    def text(self, xy, s, f, fill=BLACK, anchor="la"):
        self.d.text(xy, str(s), font=f, fill=fill, anchor=anchor)

    def width(self, s, f):
        return self.d.textlength(str(s), font=f)

    def rule(self, y, w=2):
        self.d.rectangle([self.x0, y, self.x1, y + w - 1], fill=BLACK)

    def header(self, left, right):
        f = font("semi", 15)
        self.text((self.x0, 30), left.upper(), f)
        self.text((self.x1, 30), right.upper(), f, anchor="ra")
        self.rule(56)

    def label(self, xy, s):
        self.text(xy, s.upper(), font("semi", 13), fill=DARK)

    def wrap(self, s, f, maxw):
        lines, cur = [], ""
        for w in str(s).split():
            t = (cur + " " + w).strip()
            if self.width(t, f) <= maxw:
                cur = t
            else:
                if cur:
                    lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        return lines

    def para(self, xy, s, f, maxw, lh, fill=BLACK, max_lines=9):
        x, y = xy
        for line in self.wrap(s, f, maxw)[:max_lines]:
            self.text((x, y), line, f, fill)
            y += lh
        return y

    def fit(self, s, name, size, maxw, min_size=14):
        while size > min_size and self.width(s, font(name, size)) > maxw:
            size -= 2
        return font(name, size)

    def stat(self, x, y, w, label, value, sub=""):
        self.label((x, y), label)
        self.text((x, y + 18), value, self.fit(value, "bold", 34, w))
        if sub:
            f = font("regular", 14)
            if self.width(sub, f) <= w:
                self.text((x, y + 60), sub, f, fill=DARK)
            else:  # two lines rather than tiny type
                f = font("regular", 13)
                for i, line in enumerate(self.wrap(sub, f, w)[:2]):
                    self.text((x, y + 59 + i * 16), line, f, fill=DARK)

    def stats(self, y, items):
        n = len(items)
        w = (self.x1 - self.x0 - 16 * (n - 1)) / n
        for i, it in enumerate(items):
            self.stat(self.x0 + i * (w + 16), y, w - 4, *it)

    def bmp(self):
        return to_bmp4(self.img)

    def png(self):
        b = io.BytesIO()
        self.img.save(b, "PNG")
        return b.getvalue()


def plant(p, cx, base, size, kind="bonsai", stage=4):
    """Line-art plant in a pot. stage 0-5 (seed .. in bloom) adds growth."""
    d = p.d
    s = size / 120
    X = lambda v: cx + (v - 60) * s  # noqa: E731
    Y = lambda v: base + (v - 112) * s  # noqa: E731
    lw = max(2, round(2.4 * s))
    # pot
    d.polygon([(X(34), Y(98)), (X(86), Y(98)), (X(80), Y(112)), (X(40), Y(112))], fill=LIGHT, outline=BLACK)
    d.line([(X(30), Y(98)), (X(90), Y(98))], fill=BLACK, width=lw)
    if stage <= 0:
        d.ellipse([X(56), Y(92), X(64), Y(98)], fill=BLACK)  # a seed in the soil
        return

    def pad(x, y, rx, ry, shade):
        d.ellipse([X(x - rx), Y(y - ry), X(x + rx), Y(y + ry)], fill=shade, outline=BLACK, width=lw)

    if kind == "succulent":
        n = 3 + stage * 2
        import math
        for i in range(n):
            a = math.pi + i * math.pi / (n - 1)
            r = 14 + stage * 3
            x, y = 60 + math.cos(a) * r * 0.9, 92 + math.sin(a) * r * 0.7
            d.line([(X(60), Y(96)), (X(x), Y(y))], fill=BLACK, width=lw)
            pad(x, y, 6 + stage, 4 + stage * 0.6, LIGHT)
        pad(60, 88, 7, 6, DARK)
        return
    if kind == "mushroom":
        for i in range(min(stage, 4)):
            x = [60, 44, 76, 52][i]
            h = [34, 22, 26, 16][i]
            d.rectangle([X(x - 3), Y(98 - h), X(x + 3), Y(98)], fill=WHITE, outline=BLACK, width=lw)
            d.pieslice([X(x - 14 + i), Y(98 - h - 12), X(x + 14 - i), Y(98 - h + 10)], 180, 360, fill=LIGHT if i % 2 else DARK, outline=BLACK, width=lw)
        return
    if kind == "sprout":
        top = 98 - 12 - stage * 9
        d.line([(X(60), Y(98)), (X(60), Y(top))], fill=BLACK, width=lw)
        for i in range(stage):
            y = 92 - i * 9
            side = -1 if i % 2 else 1
            pad(60 + side * 10, y, 9, 4, LIGHT)
        return
    # bonsai / cherry: trunk and foliage pads that appear with each stage
    d.line([(X(60), Y(98)), (X(58), Y(84)), (X(62), Y(72)), (X(54), Y(58)), (X(48), Y(50))], fill=BLACK, width=lw + 1, joint="curve")
    d.line([(X(59), Y(78)), (X(76), Y(68))], fill=BLACK, width=lw)
    d.line([(X(55), Y(60)), (X(36), Y(56))], fill=BLACK, width=lw)
    pads = [(48, 44, 16, 11, LIGHT), (78, 62, 15, 10, LIGHT), (32, 52, 13, 9, LIGHT), (60, 32, 14, 9, DARK), (90, 50, 10, 7, LIGHT)]
    for x, y, rx, ry, sh in pads[:max(1, stage)]:
        pad(x, y, rx, ry, sh)
    if kind == "cherry" and stage >= 3:
        for x, y in [(44, 40), (52, 46), (74, 58), (82, 64), (30, 50), (62, 30), (88, 48)][: stage + 2]:
            d.ellipse([X(x - 2.4), Y(y - 2.4), X(x + 2.4), Y(y + 2.4)], fill=WHITE, outline=BLACK)


def dots(p, x, y, states, r=8, gap=7):
    for i, v in enumerate(states):
        cx = x + i * (2 * r + gap)
        box = [cx, y, cx + 2 * r, y + 2 * r]
        if v == 1:
            p.d.ellipse(box, fill=BLACK)
        elif v == 0:
            p.d.ellipse(box, outline=BLACK, width=2)
        else:
            p.d.ellipse(box, outline=LIGHT, width=2)


# ---------------------------------------------------------------- data
def _safe(fn, default=None):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        core.log(f"eink: {getattr(fn, '__name__', 'data')} failed ({e})")
        return default


def _now():
    return dt.datetime.now(core.TZ)


def _header_date(t):
    return f"{t.strftime('%A')} · {t.strftime('%b')} {t.day}"


def _hm(t):
    return t.strftime("%-I:%M %p")


def pick_view(t=None):
    import hub
    t = t or _now()
    wh, wm = hub.parse_hhmm(hub.wake_hhmm(t.date()))
    wake = t.replace(hour=wh, minute=wm, second=0, microsecond=0)
    eh, em = hub.parse_hhmm(hub.EVENING_START if hasattr(hub, "EVENING_START") else "20:30")
    evening = t.replace(hour=eh, minute=em, second=0, microsecond=0)
    if wake <= t < t.replace(hour=12, minute=0, second=0, microsecond=0):
        return "morning"
    if t.hour >= 12 and t < evening:
        if t.day <= 3:
            return "wrapped"
        if t.weekday() == 0:
            return "cover"
        return "day"
    return "evening"


def _supps_left(H_, when):
    sp = H_.get("supps") or {}
    left = [s["name"].split(" ")[0] for s in sp.get("items", []) if s["id"] not in sp.get("taken", {}) and s["when"] in (when, "any")]
    return left


def _join(names):
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def render(view=None):
    import hub
    t = _now()
    view = view or pick_view(t)
    H_ = _safe(hub.hub_payload, {}) or {}
    p = Page()
    fn = {"morning": _morning, "day": _day, "evening": _evening, "cover": _cover, "wrapped": _wrapped}.get(view, _day)
    try:
        fn(p, t, H_)
    except Exception as e:  # noqa: BLE001
        core.log(f"eink: {view} screen failed ({e}); drawing the simple one")
        p = Page()
        _simple(p, t, H_)
    return p


def _morning(p, t, H_):
    import quotes
    T = H_.get("today") or {}
    p.header(_header_date(t), _hm(t))
    p.label((p.x0, 76), "Readiness")
    r = T.get("readiness") or {}
    score = r.get("score")
    p.text((p.x0 - 4, 92), score if score is not None else "--", font("bold", 112))
    sw = p.width(score if score is not None else "--", font("bold", 112))
    verdict = r.get("verdict") or "Waiting for your watch to sync."
    p.para((p.x0 + sw + 14, 124), verdict, font("serif", 30), p.x1 - p.x0 - sw - 14, 32, max_lines=3)
    p.rule(226, 1)
    sl, hrv, bb = T.get("sleep") or {}, T.get("hrv") or {}, T.get("body_battery") or {}
    hv = hrv.get("value")
    pct = hrv.get("pct_vs_avg")
    p.stats(244, [("Sleep", sl.get("label") or "--", f"score {sl['score']}" if sl.get("score") else ""),
                  ("HRV", f"{hv} ms" if hv else "--", (f"{abs(pct)}% {'above' if pct > 0 else 'below'} usual" if pct else "about usual") if hv else ""),
                  ("Body batt.", bb.get("wake") if bb.get("wake") is not None else "--", "at wake")])
    p.rule(336, 1)
    p.label((p.x0, 354), "Today")
    cal = (H_.get("calendar") or {}).get("today") or []
    y = 376
    fb, fr = font("bold", 18), font("regular", 18)
    shown = [e for e in cal if not e.get("past")][:4]
    if shown:
        for e in shown:
            tm = "All day" if e.get("all_day") else e.get("time", "").replace(":00 ", " ").replace(" AM", "a").replace(" PM", "p")
            p.text((p.x0, y), tm, fb)
            p.text((p.x0 + 76, y), p.wrap(e.get("title", ""), fr, p.x1 - p.x0 - 76)[0] if e.get("title") else "", fr)
            y += 29
    else:
        p.text((p.x0, y), "Nothing on the calendar.", fr, fill=DARK)
        y += 29
    bits = []
    w = H_.get("weather") or {}
    if w:
        unit = "°"
        bits.append(f"{w.get('now', w.get('hi'))}{unit} {w.get('sky', '')}, high {w.get('hi')}{unit}".strip())
    left = _supps_left(H_, "am")
    if left:
        bits.append(f"Supplements: {len(left)} to take")
    if bits:
        p.para((p.x0, y + 6), " · ".join(bits), font("regular", 15), p.x1 - p.x0, 20, fill=BLACK, max_lines=2)
    q = _safe(lambda: quotes.quote_for(t.date()), None)
    if q:
        f = font("serif_i", 21)
        lines = p.wrap(f"“{q['text']}”", f, p.x1 - p.x0)
        if len(lines) > 4:
            f = font("serif_i", 18)
            lines = p.wrap(f"“{q['text']}”", f, p.x1 - p.x0)[:5]
        lh = int(f.size * 1.25)
        top = SAFE_BOTTOM - 22 - lh * len(lines)
        p.rule(top - 16, 1)
        for i, line in enumerate(lines):
            p.text((p.x0, top + i * lh), line, f)
        p.text((p.x0, SAFE_BOTTOM - 18), f"— {q['author']}", font("regular", 14), fill=DARK)


def _day(p, t, H_):
    import life
    import settings
    import trends
    p.header(_header_date(t), _hm(t))
    pet = _safe(lambda: trends.cached("pet", 600, trends.pet_view), {}) or {}
    kind = (settings.get() or {}).get("pet_kind", "bonsai")
    plant(p, W // 2, 300, 230, kind, int(pet.get("stage", 3)))
    pts, nxt = pet.get("points"), pet.get("next_at")
    import hardcover
    rs = hardcover.streak() if hardcover.enabled() else None
    book = (hardcover.current() or [None])[0] if hardcover.enabled() else None
    if rs:
        title = f"{rs}-day reading streak"
    else:
        title = f"{pts}-day streak" if pts else "Your plant"
    p.text((W // 2, 320), title, font("serif", 32), anchor="ma")
    if book:
        sub = f"Reading {book['title']}" + (f" · {book['pct']}%" if book.get("pct") is not None else "")
        sub = p.wrap(sub, font("regular", 15), p.x1 - p.x0)[0]
    elif nxt and pts is not None:
        sub = f"{pet.get('stage_name', '')} · grows again in {nxt - pts} day{'s' if nxt - pts != 1 else ''}"
    else:
        sub = pet.get("stage_name") or "Keep your streaks going and it grows"
    p.text((W // 2, 360), sub, font("regular", 15), fill=DARK, anchor="ma")
    p.rule(394, 1)
    p.label((p.x0, 410), "This week")
    wk = _safe(lambda: trends.cached("life_week", 300, life.week_view), {}) or {}
    y = 434
    fr = font("regular", 17)
    habits = wk.get("habits") or []
    habits = [h for h in habits if h["key"] == "reading"] + [h for h in habits if h["key"] != "reading"]
    for h in habits[:5]:
        p.text((p.x0, y), h["name"], fr)
        dots(p, p.x1 - 52 - 7 * 23 + 7, y + 1, h["dots"])
        p.text((p.x1, y), f"{h['done']}/{h['target']}", font("bold", 17), anchor="ra")
        y += 31
    T = H_.get("today") or {}
    st = T.get("steps") or {}
    L = H_.get("logs") or {}
    en = L.get("energy")
    import hub
    p.stats(SAFE_BOTTOM - 84, [("Steps", f"{st['today']:,}" if st.get("today") is not None else "--", f"of {st.get('goal', 10000):,}"),
                               ("Energy", f"{hub.scale_word('energy', en)} · {en}" if en is not None else "Not logged", "today")])


def _evening(p, t, H_):
    import hub
    b = H_.get("bedtime") or {}
    p.header(_header_date(t), _hm(t))
    bed = dt.datetime.fromisoformat(b["iso"]) if b.get("iso") else None
    after_bed = bed is not None and t >= bed
    p.label((p.x0, 76), "Bed by" if not after_bed else "Alarm")
    big = (b.get("label") or "--").replace(" PM", "").replace(" AM", "") if not after_bed else (b.get("wake_label") or "--").replace(" AM", "").replace(" PM", "")
    p.text((p.x0 - 4, 92), big, font("bold", 100))
    if bed and not after_bed:
        mins = int((bed - t).total_seconds() // 60)
        sub = f"{mins // 60} hour{'s' if mins // 60 != 1 else ''} {mins % 60} minutes from now" if mins >= 60 else f"{mins} minutes from now"
    elif after_bed:
        wake = dt.datetime.fromisoformat(b["wake_iso"])
        mins = max(0, int((wake - t).total_seconds() // 60))
        sub = f"Sleep well. {mins // 60}h {mins % 60:02d}m until your alarm"
    else:
        sub = ""
    p.text((p.x0, 208), sub, font("serif", 26))
    p.rule(252, 1)
    c = H_.get("caffeine") or {}
    hatch = H_.get("hatch") or {}
    bmg = c.get("bedtime_mg")
    p.stats(270, [("Alarm" if not after_bed else "Bedtime was", (b.get("wake_label") if not after_bed else b.get("label")) or "--",
                   ("from your " + (hatch.get("device") or "Hatch")) if hatch.get("enabled") and not after_bed else ""),
                  ("Caffeine", f"{bmg} mg" if bmg is not None else "--", "at bedtime · " + ("ok" if bmg is not None and bmg <= (c.get("limit_mg") or 50) else "high"))])
    p.rule(362, 1)
    f = _safe(lambda: hub.cached("forecast", 120, hub.forecast), {}) or {}
    p.label((p.x0, 380), "Tomorrow")
    if f.get("score") is not None:
        p.text((p.x0, 398), f["score"], font("bold", 58))
        p.text((p.x0, 466), "readiness, if you're in bed on time", font("regular", 14), fill=DARK)
    else:
        p.para((p.x0, 404), "A forecast appears after a week of data.", font("regular", 16), 210, 21, fill=DARK, max_lines=3)
    # night scene
    d = p.d
    sx, sy = 260, 384
    d.ellipse([sx + 120, sy + 8, sx + 152, sy + 40], outline=BLACK, width=3)
    for x, y in [(sx + 10, sy + 10), (sx + 44, sy + 32), (sx + 80, sy + 6), (sx + 176, sy + 14), (sx + 104, sy + 46)]:
        d.ellipse([x - 2, y - 2, x + 2, y + 2], fill=BLACK)
    d.polygon([(sx, sy + 92), (sx + 40, sy + 72), (sx + 90, sy + 88), (sx + 140, sy + 70), (sx + 190, sy + 84), (sx + 190, sy + 110), (sx, sy + 110)], fill=LIGHT)
    d.polygon([(sx, sy + 102), (sx + 70, sy + 88), (sx + 130, sy + 100), (sx + 190, sy + 94), (sx + 190, sy + 110), (sx, sy + 110)], fill=DARK)
    left = _supps_left(H_, "pm")
    y = 510
    import hardcover
    book = (hardcover.current() or [None])[0] if hardcover.enabled() else None
    if book and not after_bed:
        line = f"Tonight's book: {book['title']}" + (f" · {book['pct']}%" if book.get("pct") is not None else "")
        p.para((p.x0, y), line, font("serif_i", 20), p.x1 - p.x0, 24, max_lines=2)
        y += 56
    if left and not after_bed and y < SAFE_BOTTOM - 140:
        p.para((p.x0, y), f"Still to take tonight: {_join(left)}", font("regular", 16), p.x1 - p.x0, 22, max_lines=1)
        y += 30
    # plant and streak, small
    import settings
    import trends
    pet = _safe(lambda: trends.cached("pet", 600, trends.pet_view), {}) or {}
    p.rule(SAFE_BOTTOM - 100, 1)
    plant(p, p.x0 + 44, SAFE_BOTTOM - 6, 88, (settings.get() or {}).get("pet_kind", "bonsai"), int(pet.get("stage", 3)))
    rs = hardcover.streak() if hardcover.enabled() else None
    p.label((p.x0 + 106, SAFE_BOTTOM - 80), "Reading streak" if rs is not None else "Your streak")
    n = rs if rs is not None else pet.get("points", 0)
    p.text((p.x0 + 106, SAFE_BOTTOM - 62), f"{n} day{'s' if n != 1 else ''}", font("bold", 30))
    p.text((p.x0 + 106, SAFE_BOTTOM - 24), ("Read tonight to keep it going" if rs and t.hour >= 12 else pet.get("stage_name") or ""),
           font("regular", 14), fill=DARK)


def _cover_grid(p, y):
    import life
    import trends
    Y = _safe(lambda: trends.cached("life_year", 900, life.year_view), {}) or {}
    weeks = Y.get("weeks") or []
    if not weeks:
        return
    cols = -(-len(weeks) // 4)
    cw = (p.x1 - p.x0 + 4) / cols
    for i, w in enumerate(weeks):
        x = p.x0 + (i % cols) * cw
        yy = y + (i // cols) * 17
        e = w.get("energy")
        shade = WHITE if w.get("future") or e is None else BLACK if e >= 75 else DARK if e >= 55 else LIGHT
        edge = BLACK if w.get("now") else LIGHT if shade == WHITE else None
        p.d.rounded_rectangle([x, yy, x + cw - 4, yy + 12], radius=2, fill=shade, outline=edge, width=2 if w.get("now") else 1)
    p.text((p.x0, y + 74), "Your year in weeks, darker = more energy", font("regular", 13), fill=DARK)


def _cover(p, t, H_):
    import trends
    R = _safe(lambda: trends.cached("recap", 1800, trends.recap_view), {}) or {}
    p.header(f"Week of {R.get('label', '')}", "Recap")
    y = p.para((p.x0, 78), R.get("headline") or "Your week in review.", font("serif", 56), p.x1 - p.x0, 54, max_lines=3)
    order = ["sleep", "reading", "strength", "steps", "hrv"]
    tiles = sorted([x for x in (R.get("tiles") or []) if x["key"] in order], key=lambda x: order.index(x["key"]))[:4]
    p.rule(y + 22, 1)
    y0 = y + 42
    half = (p.x1 - p.x0 - 18) / 2
    for i, x in enumerate(tiles):
        p.stat(p.x0 + (i % 2) * (half + 18), y0 + (i // 2) * 100, half, x["label"], x["value"], x.get("note", ""))
    p.rule(SAFE_BOTTOM - 112, 1)
    _cover_grid(p, SAFE_BOTTOM - 94)


def _wrapped(p, t, H_):
    import life
    import trends
    ym = (t.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")
    R = _safe(lambda: trends.cached(f"wrapped_{ym}", 3600, lambda: life.wrapped_view(ym)), {}) or {}
    if not R or R.get("empty"):
        return _day(p, t, H_)
    p.header(f"{R['name']} {R.get('year', '')}", "Wrapped")
    y = p.para((p.x0, 78), f"Your {R['name']}.", font("serif", 56), p.x1 - p.x0, 54, max_lines=2) + 18
    for c in [c for c in R["cards"] if c["kind"] not in ("music", "money")][:4]:
        p.rule(y, 1)
        p.label((p.x0, y + 14), c["kicker"])
        p.text((p.x0, y + 32), c["big"], p.fit(c["big"], "bold", 32, p.x1 - p.x0))
        y = p.para((p.x0, y + 72), c["sub"], font("regular", 15), p.x1 - p.x0, 19, fill=DARK, max_lines=2) + 12
        if y > SAFE_BOTTOM - 60:
            break


def _simple(p, t, H_):
    b = H_.get("bedtime") or {}
    p.header(_header_date(t), _hm(t))
    p.text((W // 2, 300), (b.get("wake_label") or ""), font("bold", 64), anchor="ma")
    p.text((W // 2, 380), "Homebase", font("serif", 28), fill=DARK, anchor="ma")


# ---------------------------------------------------------------- cache
_cache = {"key": None, "bmp": None}


def sleep_bmp():
    """Re-drawn at most once a minute (the reader asks every time it sleeps)."""
    t = _now()
    key = (pick_view(t), t.strftime("%Y-%m-%d %H:%M"))
    with _lock:
        if _cache["key"] != key:
            _cache["bmp"] = render(key[0]).bmp()
            _cache["key"] = key
        return _cache["bmp"]
