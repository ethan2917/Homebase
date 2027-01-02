"""Weight, body fat, calories and protein from Apple Health, sent by an iPhone Shortcut (POST /api/body).

The Shortcut sends plain text: a label on its own line, then one line per sample.

  weight          172.4                 weight dates    Jan 1, 2027 at 7:12 AM
  fat             18.5                  fat dates       ...
  calories        420                   calories dates  ...
  protein         31                    protein dates   ...

It sends the last 7 days each time, so a missed day fills itself in. A day's food is replaced,
never added to what's saved. Weigh-ins are kept in weight.json; the rest is in apple-health.json.
fill() lends these days to the Train tab where the workout app's export has none, so a day that
is in both counts once.
"""
import datetime as dt
import json
import os
import re
import threading
import time

core = None  # set by homebase.wire_modules()
KINDS = ("weight", "fat", "calories", "protein")
LABELS = {f"{k}{end}": (k, bool(end)) for k in KINDS for end in ("", " dates")}
SAVED = {"calories": "kcal", "protein": "protein"}
FULL_DAYS = 5  # days back that a 7-day sync is sure to hold in full
MAX_BYTES = 2 * 1024 * 1024
_lock = threading.Lock()


def _path():
    return os.path.join(core.REPORT_DIR, "apple-health.json")


def _load():
    try:
        with open(_path()) as f:
            return json.load(f)
    except FileNotFoundError:
        return {"fat": {}, "food": {}, "at": None}


def _number(s):
    m = re.search(r"\d+(?:\.\d+)?", s.replace(",", ""))
    if not m:
        raise ValueError(f"couldn't read a number from '{s[:40]}'")
    return float(m.group())


def parse(text):
    """{kind: [(local time, number)]}"""
    import weight
    parts, at = {}, None
    for line in text.replace("\u202f", " ").replace("\u00a0", " ").splitlines():
        line = line.strip()
        label = LABELS.get(line.lower().rstrip(":").strip())
        if label:
            at = parts.setdefault(label, [])
        elif line and at is not None:
            at.append(line)
    if not parts:
        raise ValueError("Nothing readable arrived. In the Shortcut, set Request Body to File and pick the Text.")
    out = {}
    for k in KINDS:
        values, dates = parts.get((k, False), []), parts.get((k, True), [])
        if len(values) != len(dates):
            raise ValueError(f"{k}: got {len(values)} values but {len(dates)} dates. Check that both use the same Health Samples, "
                             "one set to Value and one to Start Date.")
        out[k] = [(weight._parse_date(d).astimezone(core.TZ), _number(v)) for v, d in zip(values, dates)]
    return out


def add(text):
    import training
    import weight
    got = parse(text)
    if not any(got.values()):
        raise ValueError("Apple Health sent no samples. Allow Shortcuts to read them in Settings > Privacy & Security > Health.")
    today = dt.datetime.now(core.TZ).date()
    fat = {}
    for t, v in sorted(got["fat"]):
        v = v * 100 if v < 1 else v  # 0.185 and 18.5 both mean 18.5%
        if not 2 <= v <= 75:
            raise ValueError(f"{v:g}% doesn't look like body fat")
        fat.setdefault(t.date().isoformat(), round(v, 1))  # the first of the day, like weigh-ins
    food = {}
    for k, name in SAVED.items():
        days = {}
        for t, v in got[k]:
            if t.date() <= today:
                days[t.date()] = days.get(t.date(), 0) + v
        # "the last 7 days" can start partway through its first day, so that day's total may be short
        if days and min(days) < today - dt.timedelta(days=FULL_DAYS):
            del days[min(days)]
        for day, v in days.items():
            food.setdefault(day.isoformat(), {})[name] = round(v)
    new = 0
    if got["weight"]:
        new = weight.add({"samples": [{"value": v, "date": t.isoformat()} for t, v in got["weight"]]})["added"]
    with _lock:
        d = _load()
        d["fat"].update(fat)
        for day, f in food.items():
            d["food"][day] = {**d["food"].get(day, {}), **f}
        d["at"] = int(time.time())
        os.makedirs(core.REPORT_DIR, exist_ok=True)
        with open(_path() + ".tmp", "w") as f:
            json.dump(d, f, separators=(",", ":"))
        os.replace(_path() + ".tmp", _path())
    training._drop_cache()
    s = lambda n, what: f"{n} {what}{'' if n == 1 else 's'}"  # noqa: E731
    return {"ok": True, "weigh_ins": new, "fat_days": len(fat), "food_days": len(food),
            "toast": f"Apple Health synced: {s(new, 'new weigh-in')}, {s(len(food), 'day')} of food"}


def synced():
    """When the phone last sent something, for Settings. None if it never has."""
    at = _load()["at"]
    if not at:
        return None
    t = dt.datetime.fromtimestamp(at, core.TZ)
    return f"{t:%b} {t.day}, {t:%-I:%M %p}"


def fill(d):
    """The Train tab's data with Apple Health added, one value per day. The export wins, except for food
    on its newest day and later: that day was usually only half logged when you exported.
    food_through is the last day whose food is complete."""
    import training
    import weight
    h = _load()
    scale, food = {k: list(v) for k, v in d["weight"].items()}, dict(d["food"])
    last = max([*scale, *d["trend"]], default="")
    for day, kg in weight.daily().items():
        k = day.isoformat()
        if k > last:
            scale[k] = [round(training._convert(kg, "kg", d["unit"]), 2), None]
    for k, v in h["fat"].items():
        if k in scale and not scale[k][1]:
            scale[k][1] = v
    newest = max(food, default="")
    for k, v in h["food"].items():
        if k not in food or k >= newest:
            food[k] = {**food.get(k, {}), **v}
    through = max(food, default=None)
    if through and (through not in h["food"] or through >= dt.datetime.now(core.TZ).date().isoformat()):
        through = (dt.date.fromisoformat(through) - dt.timedelta(days=1)).isoformat()
    return {**d, "weight": dict(sorted(scale.items())), "food": dict(sorted(food.items())), "food_through": through}
