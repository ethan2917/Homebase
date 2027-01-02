"""Workouts from a MacroFactor or Strongsplit export, for the Train tab.

Neither app has an API, so you export a file and send it here (POST
/api/training/import, from the phone page or the "Send to Homebase"
Shortcut). Each format has a small parser that returns the same model:

  unit      "lb" or "kg"
  days      {date: {"muscles": {muscle: sets}, "est": True if the muscles were guessed from
                    exercise names, "ex": {exercise: {sets, reps, top, best_reps, best_vol, vol, e1rm}}}}
  weight    {date: [scale weight, body fat % or None]}      trend  {date: weight}
  food      {date: {kcal, protein, carbs, fat}}             burn   {date: kcal}
  goal      {weight, start, start_weight, rate (% a week), days (planned)} or None
  programs  [{name, workouts: [{name, exercises: [{name, reps}]}]}]

It's merged by date into reports/training.json: a newer file wins for the
dates it has, and everything else stays. Your Garmin adds time, heart rate
and calories to the matching session.
"""
import csv
import datetime as dt
import io
import json
import os
import re
import threading
import time
import zipfile

core = None  # set by homebase.wire_modules()
MAX_BYTES = 30 * 1024 * 1024
MAX_UNPACKED = 400 * 1024 * 1024
LB_PER_KG = 2.2046226
DUE_DAYS = 7
MAPS = ("weight", "trend", "food", "burn")
_lock = threading.Lock()
_mem = {"mtime": None, "data": None}

# Volume bars: name, muscles that count toward it, and which target range applies
GROUPS = [
    ("Chest", ["Chest"], "big"), ("Back", ["Upper Back", "Lats"], "big"),
    ("Shoulders", ["Front Delts", "Side Delts", "Rear Delts"], "big"),
    ("Quads", ["Quads"], "big"), ("Hamstrings", ["Hamstrings"], "big"), ("Glutes", ["Glutes", "Abductors"], "big"),
    ("Biceps", ["Biceps"], "small"), ("Triceps", ["Triceps"], "small"), ("Calves", ["Calves", "Tibialis"], "small"),
    ("Abs", ["Abs", "Obliques"], "small"), ("Traps", ["Upper Traps"], "small"),
    ("Forearms", ["Forearms"], "small"), ("Lower back", ["Lower Back"], "small"),
]
# Body drawing: region -> (muscles, target range). Shoulders differ between the front and back view.
REGIONS = {
    "chest": (["Chest"], "big"), "deltoids-front": (["Front Delts", "Side Delts"], "big"),
    "deltoids-back": (["Rear Delts", "Side Delts"], "big"), "biceps": (["Biceps"], "small"),
    "triceps": (["Triceps"], "small"), "forearm": (["Forearms"], "small"), "abs": (["Abs"], "small"),
    "obliques": (["Obliques", "Serratus"], "small"), "trapezius": (["Upper Traps"], "small"),
    "upper-back": (["Upper Back", "Lats"], "big"), "lower-back": (["Lower Back"], "small"),
    "quadriceps": (["Quads"], "big"), "adductors": (["Adductors"], "small"), "hamstring": (["Hamstrings"], "big"),
    "gluteal": (["Glutes", "Abductors"], "big"), "calves": (["Calves"], "small"), "tibialis": (["Tibialis"], "small"),
    "neck": (["Neck"], "small"),
}

# Files that list sets without muscles: guess from the exercise name. First match wins.
# 1 set counts as 1 for the main muscles and a half for the helpers.
GUESS = [(re.compile(p, re.I), main, helpers) for p, main, helpers in [
    (r"\b(leg|ham\w*) curl|nordic|glute.?ham", ["Hamstrings"], []),
    (r"leg extension|sissy", ["Quads"], []),
    (r"calf|calves", ["Calves"], []),
    (r"tibialis|toe raise", ["Tibialis"], []),
    (r"hip thrust|glute bridge|pull.?through|kickback.*(glute|hip)|(glute|hip).*kickback", ["Glutes"], ["Hamstrings"]),
    (r"abduct", ["Abductors"], ["Glutes"]),
    (r"adduct", ["Adductors"], []),
    (r"romanian|\brdl\b|stiff.?leg|good ?morning", ["Hamstrings", "Glutes"], ["Lower Back"]),
    (r"back extension|hyperextension", ["Lower Back"], ["Glutes", "Hamstrings"]),
    (r"deadlift", ["Glutes", "Hamstrings", "Lower Back"], ["Quads", "Upper Back", "Upper Traps", "Forearms"]),
    (r"squat|leg press|lunge|step.?up", ["Quads"], ["Glutes", "Adductors"]),
    (r"face pull|rear delt|reverse (fly|pec)", ["Rear Delts"], ["Upper Back"]),
    (r"upright row", ["Side Delts"], ["Upper Traps"]),
    (r"lateral raise|side raise|y.?raise", ["Side Delts"], []),
    (r"front raise", ["Front Delts"], []),
    (r"shrug", ["Upper Traps"], []),
    (r"(leg|knee) raise|crunch|sit.?up|plank|dragon flag|ab wheel|rollout|hollow", ["Abs"], []),
    (r"oblique|russian twist|woodchop|\bchop\b|side bend", ["Obliques"], ["Abs"]),
    (r"wrist|forearm|farmer|pinch|\bgrip (trainer|hold)", ["Forearms"], []),
    (r"triceps?|push.?down|skull|kickback|close.?grip bench", ["Triceps"], []),
    (r"\bdips?\b", ["Triceps", "Chest"], ["Front Delts"]),
    (r"overhead press|shoulder press|military|\bohp\b|arnold|push press", ["Front Delts"], ["Side Delts", "Triceps"]),
    (r"pull.?over", ["Lats"], []),
    (r"pull.?down|pull.?up|chin.?up", ["Lats"], ["Upper Back", "Biceps"]),
    (r"\brows?\b|rowing|t.?bar", ["Upper Back"], ["Lats", "Biceps", "Rear Delts"]),
    (r"curl", ["Biceps"], ["Forearms"]),
    (r"fly|flye|pec deck|crossover", ["Chest"], []),
    (r"bench|chest press|push.?up|incline.*press|decline.*press", ["Chest"], ["Front Delts", "Triceps"]),
]]


# --------------------------------------------------------------------------
# Reading files
# --------------------------------------------------------------------------
def _model(unit="lb"):
    return {"unit": unit, "days": {}, "weight": {}, "trend": {}, "food": {}, "burn": {}, "goal": None, "programs": []}


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) if v == v and abs(v) != float("inf") else None
    m = re.search(r"-?\d+(?:\.\d+)?", str(v).replace(",", ""))
    return float(m.group()) if m else None


_DATE_FORMATS = ["%m/%d/%Y", "%m/%d/%y", "%d.%m.%Y", "%Y/%m/%d", "%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y"]


def _date(v):
    """A local date from a date, a timestamp or text. None if it isn't one."""
    if isinstance(v, dt.datetime):
        return v.astimezone(core.TZ).date() if v.tzinfo else v.date()
    if isinstance(v, dt.date):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if 1e9 < v < 1e11 or 1e12 < v < 1e14:
            return dt.datetime.fromtimestamp(v / (1000 if v > 1e11 else 1), core.TZ).date()
        return None
    s = str(v or "").strip()
    if not s:
        return None
    if re.fullmatch(r"\d{10}|\d{13}", s):
        return _date(int(s))
    try:
        return _date(dt.datetime.fromisoformat(s.replace("Z", "+00:00")))
    except ValueError:
        pass
    # drop a time of day at the end: "12/21/2026, 7:10 AM", "Dec 21, 2026 at 07:10"
    s = re.sub(r"[,\s]+(at\s+)?\d{1,2}:\d{2}.*$", "", s)
    for f in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(s, f).date()
        except ValueError:
            continue
    return None


def _key(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def e1rm(weight, reps):
    """Estimated one-rep max (Epley). High-rep sets say little about a max, so they don't count."""
    if not weight or not reps or reps < 1 or reps > 15:
        return None
    return weight if reps == 1 else weight * (1 + reps / 30)


def guess_muscles(name):
    for rx, main, helpers in GUESS:
        if rx.search(name):
            return {**{m: 0.5 for m in helpers}, **{m: 1.0 for m in main}}
    return {}


# ---- MacroFactor (.xlsx) ----
EX_SHEETS = {"1-RM": "e1rm", "Total Volume": "vol", "Best Set Volume": "best_vol", "Heaviest Weight": "top",
             "Total Reps": "reps", "Best Set Reps": "best_reps", "Total Sets": "sets"}


def _table(rows):
    """[(date, {header without its unit: value})], unit} from a sheet with a Date column first."""
    if not rows or _key(rows[0][0] if rows[0] else "") != "date":
        return [], None
    heads, unit = [], None
    for h in rows[0]:
        m = re.fullmatch(r"(.*\S)\s*\(([^()]*)\)\s*", str(h or ""))
        heads.append(m.group(1) if m else str(h or "").strip())
        if m and m.group(2).lower() in ("lb", "lbs", "kg"):
            unit = "kg" if m.group(2).lower() == "kg" else "lb"
    out = []
    for r in rows[1:]:
        d = _date(r[0]) if r else None
        if d:
            out.append((d.isoformat(), {heads[i]: v for i, v in enumerate(r) if i and v is not None and i < len(heads)}))
    return out, unit


def _programs(rows):
    """The first cycle of each program in the sheet (later cycles repeat it with small changes)."""
    out, prog, cycle, name_col, reps_col, workout = [], None, 0, 1, None, None
    for r in rows:
        first = str(r[0]).strip() if r and r[0] is not None else ""
        if first.startswith("Program:"):
            prog, cycle, workout = {"name": first[8:].strip(), "workouts": []}, 0, None
            out.append(prog)
            continue
        if prog is None or re.fullmatch(r"(Block \d+|Rest)", first):
            workout = None
            continue
        if re.fullmatch(r"Cycle \d+", first):
            cycle, workout = cycle + 1, None
            heads = [_key(c) for c in r]
            name_col = heads.index("exercise") if "exercise" in heads else 1
            reps_col = heads.index("set1reprange") if "set1reprange" in heads else None
            continue
        ex = str(r[name_col]).strip() if len(r) > name_col and r[name_col] is not None else ""
        if cycle != 1 or not (first or ex):
            continue
        if first:
            workout = {"name": first, "exercises": []}
            prog["workouts"].append(workout)
        if workout is not None and ex:
            reps = r[reps_col] if reps_col is not None and len(r) > reps_col else None
            workout["exercises"].append({"name": ex, "reps": str(reps).strip() if reps is not None else ""})
    for p in out:
        p["workouts"] = [w for w in p["workouts"] if w["exercises"]]
    return [p for p in out if p["workouts"]]


def parse_macrofactor(raw):
    try:
        import openpyxl
    except ImportError:
        raise ValueError("The Pi is missing the openpyxl package. Run: docker exec homebase pip install openpyxl")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
            raise ValueError("That spreadsheet is too big once unpacked")
    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    want = {"Muscle Groups - Sets", "Scale Weight", "Weight Trend", "Weight Goals", "Calories & Macros", "Expenditure",
            "Training Programs", "Workout Log"} | {f"Exercises - {k}" for k in EX_SHEETS}
    sheets = {ws.title: [r for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets if ws.title in want}
    names = [ws.title for ws in wb.worksheets]
    wb.close()
    if not sheets or not any(s.startswith(("Exercises", "Muscle", "Workout Log", "Scale", "Weight", "Calories")) for s in sheets):
        # not a summary export: maybe one sheet with a row per set
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        rows = [r for r in wb.worksheets[0].iter_rows(values_only=True)]
        wb.close()
        try:
            return _from_sets(_records(rows))
        except ValueError:
            raise ValueError("This spreadsheet doesn't look like a MacroFactor export. It has these sheets: " + ", ".join(names[:12]))
    m = _model()
    for title, field in EX_SHEETS.items():
        table, unit = _table(sheets.get(f"Exercises - {title}"))
        if unit:
            m["unit"] = unit
        for d, vals in table:
            for ex, v in vals.items():
                v = _num(v)
                if v is not None and v > 0:
                    day = m["days"].setdefault(d, {"muscles": {}, "ex": {}})
                    day["ex"].setdefault(ex, {})[field] = round(v, 2)
    for d, vals in _table(sheets.get("Muscle Groups - Sets"))[0]:
        got = {k: round(_num(v), 2) for k, v in vals.items() if _num(v)}
        if got:
            m["days"].setdefault(d, {"muscles": {}, "ex": {}})["muscles"] = got
    if sheets.get("Workout Log") and not m["days"]:
        m["days"] = _from_sets(_records(sheets["Workout Log"]))["days"]

    def body(v, unit):  # body weights in the same unit as the lifts
        v = _num(v)
        return None if v is None else round(_convert(v, unit or m["unit"], m["unit"]), 2)
    table, unit = _table(sheets.get("Scale Weight"))
    for d, v in table:
        w, fat = body(v.get("Weight"), unit), _num(v.get("Fat Percent"))
        if w:
            m["weight"][d] = [w, round(fat, 1) if fat else None]
    table, unit = _table(sheets.get("Weight Trend"))
    for d, v in table:
        if body(v.get("Trend Weight"), unit):
            m["trend"][d] = body(v.get("Trend Weight"), unit)
    for d, v in _table(sheets.get("Calories & Macros"))[0]:
        f = {k: round(_num(v[h])) for h, k in (("Calories", "kcal"), ("Protein", "protein"), ("Carbs", "carbs"), ("Fat", "fat"))
             if _num(v.get(h)) is not None}
        if f:
            m["food"][d] = f
    for d, v in _table(sheets.get("Expenditure"))[0]:
        if _num(v.get("Expenditure")):
            m["burn"][d] = round(_num(v["Expenditure"]))
    goals = sheets.get("Weight Goals") or []
    if goals:
        heads = [re.sub(r"\s*\((lb|lbs|kg)\)", "", str(h or "")) for h in goals[0]]
        unit = "kg" if any("(kg)" in str(h or "") for h in goals[0]) else "lb"
        for r in goals[1:]:
            g = dict(zip(heads, r))
            if str(g.get("Status") or "").strip().lower() == "in progress" and body(g.get("Goal Weight"), unit):
                start = _date(g.get("Start Date"))
                m["goal"] = {"weight": body(g["Goal Weight"], unit), "start": start.isoformat() if start else None,
                             "start_weight": body(g.get("Starting Trend Weight") or g.get("Starting Scale Weight"), unit),
                             "rate": _num(g.get("Goal Rate per Week (%)")), "days": _num(g.get("Original ETA (days)"))}
        m["goal_known"] = True
    m["programs"] = _programs(sheets.get("Training Programs") or [])
    return m


# ---- Any file with one row per set (.csv or .json) ----
COLS = {  # field -> header names, most specific first
    "date": ["date", "workoutdate", "sessiondate", "performedat", "completedat", "startedat", "starttime", "timestamp", "datetime", "day", "time", "start"],
    "exercise": ["exercise", "exercisename", "exercisetitle", "movement", "lift", "name"],
    "weight": ["weight", "weightlb", "weightlbs", "weightkg", "load", "loadlb", "loadkg"],
    "reps": ["reps", "repetitions", "repcount", "actualreps", "completedreps"],
    "type": ["settype", "type", "setkind"],
    "unit": ["unit", "units", "weightunit"],
    "sets": ["sets", "setcount", "totalsets"],
}


def _records(rows):
    """A table (first row = headers) as dicts."""
    rows = [r for r in rows if r and any(c not in (None, "") for c in r)]
    if not rows:
        raise ValueError("That file is empty")
    # some exports put a title above the table: start at the first row that names an exercise column
    at = next((i for i, r in enumerate(rows[:10]) if any(_key(c) in COLS["exercise"][:3] for c in r)), 0)
    heads = [str(c or "").strip() for c in rows[at]]
    return [dict(zip(heads, r)) for r in rows[at + 1:]]


def _flatten(node, up=None, out=None, inside=""):
    """JSON: every innermost object, with the plain values of the objects around it."""
    out = [] if out is None else out
    if isinstance(node, list):
        for x in node:
            _flatten(x, up, out, inside)
        return out
    if not isinstance(node, dict):
        return out
    here = dict(up or {})
    kids = {k: v for k, v in node.items() if isinstance(v, (list, dict))}
    for k, v in node.items():
        if k not in kids:
            # a workout's "name" isn't the exercise's: keep the outer one out of the way
            if _key(k) in ("name", "title"):
                for old in [o for o in here if _key(o) in ("name", "title")]:
                    del here[old]
            here[k] = v
    if inside in ("exercises", "movements", "lifts") and not node.get("exercise"):
        title = next((v for k, v in node.items() if k not in kids and _key(k) in ("name", "title", "exercisename")), None)
        if title:
            here["exercise"] = title
    for k, v in kids.items():
        if isinstance(v, dict) and _key(k) == "exercise" and v.get("name"):
            here["exercise"] = v["name"]
    rows = [(k, v) for k, v in kids.items() if isinstance(v, list) and any(isinstance(x, dict) for x in v)]
    for k, v in rows:
        _flatten(v, here, out, _key(k))
    if not rows:
        nested = [v for k, v in kids.items() if isinstance(v, dict) and _key(k) != "exercise"]
        for v in nested:
            _flatten(v, here, out)
        if not nested:
            out.append(here)
    return out


def _from_sets(records):
    heads = list(dict.fromkeys(k for r in records[:200] for k in r if k))
    col = {}
    for field, names in COLS.items():
        by = {}
        for h in heads:
            by.setdefault(_key(h), h)
        col[field] = next((by[n] for n in names if n in by), None)
    missing = [f for f in ("date", "exercise", "reps") if not col[f]]
    if missing:
        raise ValueError(f"Couldn't find {' or '.join(missing)} in that file. Its columns are: " + (", ".join(heads[:20]) or "none"))
    wkey = _key(col["weight"] or "")
    default = "kg" if wkey.endswith("kg") else "lb" if wkey.endswith(("lb", "lbs")) else None
    m, sets, bad = _model(), {}, 0
    units = [str(r.get(col["unit"]) or "").lower() for r in records] if col["unit"] else []
    # one unit for the whole file, the one most rows use
    kg = sum(u.startswith("k") for u in units)
    m["unit"] = ("kg" if kg > len(units) / 2 else "lb") if any(units) else default or _weight_unit()
    for r in records:
        d, ex, reps = _date(r.get(col["date"])), str(r.get(col["exercise"]) or "").strip(), _num(r.get(col["reps"]))
        if not d or not ex:
            bad += 1
            continue
        if not reps or reps < 1 or "warm" in str(r.get(col["type"]) or "").lower():
            continue
        w = _num(r.get(col["weight"])) if col["weight"] else None
        u = str(r.get(col["unit"]) or "").lower() if col["unit"] else ""
        if w and u:
            w = _convert(w, "kg" if u.startswith("k") else "lb", m["unit"])
        n = _num(r.get(col["sets"])) if col["sets"] else None
        sets.setdefault(d.isoformat(), {}).setdefault(ex, []).extend([(w or 0, reps)] * max(1, min(20, int(n or 1))))
    if not sets:
        raise ValueError("No finished sets in that file" + (f" ({bad} rows had no date or exercise)" if bad else ""))
    for d, exs in sets.items():
        day = m["days"][d] = {"muscles": {}, "est": True, "ex": {}}
        for ex, ss in exs.items():
            rms = [x for x in (e1rm(w, n) for w, n in ss) if x]
            top = max(w for w, _ in ss)
            e = {"sets": len(ss), "reps": sum(n for _, n in ss), "best_reps": max(n for w, n in ss if w == top),
                 "best_vol": round(max(w * n for w, n in ss), 2), "vol": round(sum(w * n for w, n in ss), 2)}
            if top:
                e["top"] = round(top, 2)
                e["top_reps"] = e["best_reps"]
            if rms:
                e["e1rm"] = round(max(rms), 1)
            day["ex"][ex] = e
            for mu, share in guess_muscles(ex).items():
                day["muscles"][mu] = round(day["muscles"].get(mu, 0) + share * len(ss), 2)
    return m


def _text(raw):
    for enc in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("Couldn't read that file's text")


def parse_csv(raw):
    text = _text(raw)
    try:
        dialect = csv.Sniffer().sniff(text[:8000], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return _from_sets(_records(list(csv.reader(io.StringIO(text), dialect))))


def parse_json(raw):
    try:
        data = json.loads(_text(raw))
    except ValueError:
        raise ValueError("That JSON file is damaged or incomplete")
    return _from_sets(_flatten(data))


def _is_json(raw):
    return raw.lstrip(b"\xef\xbb\xbf \r\n\t")[:1] in (b"{", b"[")


# To add a format: (name shown in Settings, test on the raw bytes, parser returning the model above)
PARSERS = [
    ("MacroFactor", lambda raw: raw[:4] == b"PK\x03\x04", parse_macrofactor),
    ("JSON", _is_json, parse_json),
    ("CSV", lambda raw: b"\x00" not in raw[:4000] or raw[:2] in (b"\xff\xfe", b"\xfe\xff"), parse_csv),
]


def _source(kind, filename):
    n = (filename or "").lower()
    return "Strongsplit" if "strongsplit" in n.replace(" ", "") or "strong split" in n else "MacroFactor" if "macrofactor" in n else kind


# --------------------------------------------------------------------------
# Storing
# --------------------------------------------------------------------------
def _path():
    return os.path.join(core.REPORT_DIR, "training.json")


def load():
    """Saved data, kept in memory until the file changes. Don't modify it."""
    try:
        mt = os.stat(_path()).st_mtime_ns
    except OSError:
        return None
    if _mem["mtime"] != mt:
        try:
            with open(_path()) as f:
                _mem.update(data=json.load(f), mtime=mt)
        except (OSError, ValueError) as e:
            core.log(f"training.json couldn't be read: {e}")
            return None
    return _mem["data"]


def _convert(v, a, b):
    return v if a == b else v * LB_PER_KG if b == "lb" else v / LB_PER_KG


def _weight_unit():
    import weight
    return "kg" if weight.UNIT == "kg" else "lb"


def _to_unit(m, unit):
    a = m["unit"]
    if a == unit:
        return m
    c = lambda v: round(_convert(v, a, unit), 2)  # noqa: E731
    for day in m["days"].values():
        for e in day["ex"].values():
            for k in ("top", "e1rm", "vol", "best_vol"):
                if k in e:
                    e[k] = c(e[k])
    m["weight"] = {d: [c(w), f] for d, (w, f) in m["weight"].items()}
    m["trend"] = {d: c(w) for d, w in m["trend"].items()}
    if m["goal"]:
        m["goal"] = {**m["goal"], **{k: c(m["goal"][k]) for k in ("weight", "start_weight") if m["goal"].get(k)}}
    m["unit"] = unit
    return m


def merge(old, new):
    """New file on top of what's saved. Muscle sets counted by an app beat ones guessed from names."""
    if not old:
        return new
    new = _to_unit(new, old["unit"])
    days = dict(old["days"])
    for d, day in new["days"].items():
        was = days.get(d)
        if was and not day["ex"]:
            day = {**day, "ex": was["ex"]}
        if was and was["muscles"] and not was.get("est") and (day.get("est") or not day["muscles"]):
            day = {"muscles": was["muscles"], "ex": day["ex"]}
        days[d] = day
    out = {**old, "days": days, **{k: {**old[k], **new[k]} for k in MAPS}}
    if new["goal"] or new.get("goal_known"):
        out["goal"] = new["goal"]
    if new["programs"]:
        out["programs"] = new["programs"]
    return out


def import_file(raw, filename=""):
    if not raw:
        raise ValueError("No file arrived. In the Shortcut, set Request Body to File and pick Shortcut Input.")
    if len(raw) > MAX_BYTES:
        raise ValueError("That file is over 30 MB, which is too big for a workout export")
    for kind, test, parse in PARSERS:
        if test(raw):
            break
    else:
        raise ValueError("Send the .xlsx, .csv or .json file from your workout app's export")
    try:
        new = parse(raw)
    except ValueError:
        raise
    except Exception as e:  # noqa: BLE001
        core.log(f"training import failed: {type(e).__name__}: {e}")
        raise ValueError(f"Couldn't read that {kind} file. It may be damaged, so try exporting it again.")
    if not new["days"] and not new["weight"]:
        raise ValueError("No workouts or weigh-ins in that file. Export all data, for all time.")
    source = _source(kind, filename)
    with _lock:
        old = load()
        fresh = len(set(new["days"]) - set((old or {}).get("days", {})))
        d = merge(old, new)
        d.pop("goal_known", None)
        d["days"] = dict(sorted(d["days"].items()))
        d.update(imported_at=int(time.time()), source=source)
        import coach
        records = coach.new_records(old, d)
        if records:
            d["celebrate"] = {"at": d["imported_at"], "prs": records}
        os.makedirs(core.REPORT_DIR, exist_ok=True)
        with open(_path() + ".tmp", "w") as f:
            json.dump(d, f, separators=(",", ":"), ensure_ascii=False)
        os.replace(_path() + ".tmp", _path())
    _drop_cache()
    n = len(new["days"])
    last = max(new["days"]) if new["days"] else None
    what = (f"{fresh} new workout{'s' if fresh != 1 else ''}" if fresh else "No new workouts") if n else "Weight history"
    msg = f"{what} from {source}" + (f", up to {_short(dt.date.fromisoformat(last))}" if last else "")
    return {"ok": True, "source": source, "workouts": n, "new": fresh, "last": last, "toast": msg}


def _drop_cache():
    try:
        import trends
        for k in ("training", "recap"):
            trends._cache.pop(k, None)
    except (ImportError, AttributeError):
        pass


def upload(headers, rfile):
    """The file from a POST: the raw body (Shortcuts, the phone page) or a multipart form."""
    n = int(headers.get("Content-Length") or 0)
    if n > MAX_BYTES + 4096:
        raise ValueError("That file is over 30 MB, which is too big for a workout export")
    raw = rfile.read(n) if n > 0 else b""
    ctype = headers.get("Content-Type") or ""
    name = ""
    if ctype.lower().startswith("multipart/form-data"):
        import email
        msg = email.message_from_bytes(b"Content-Type: " + ctype.encode("latin-1", "replace") + b"\r\n\r\n" + raw)
        parts = [p for p in (msg.get_payload() if msg.is_multipart() else []) if p.get_filename() or p.get_payload(decode=True)]
        part = next((p for p in parts if p.get_filename()), parts[0] if parts else None)
        raw, name = (part.get_payload(decode=True) or b"", part.get_filename() or "") if part else (b"", "")
    else:
        from urllib.parse import unquote
        name = unquote(headers.get("X-Filename") or "")
    return raw, name


# --------------------------------------------------------------------------
# What the Train tab shows
# --------------------------------------------------------------------------
def _short(d):
    return f"{d:%b} {d.day}"


def _ago(d, today):
    n = (today - d).days
    return "Today" if n == 0 else "Yesterday" if n == 1 else f"{d:%A}" if 1 < n < 7 else _short(d)


def _targets():
    import settings
    s = settings.get()
    return {k: (s[f"train_{k}_min"], max(s[f"train_{k}_min"] + 1, s[f"train_{k}_max"])) for k in ("big", "small")}


def _sum_muscles(days, keys):
    out = {}
    for k in keys:
        for m, v in days[k]["muscles"].items():
            out[m] = out.get(m, 0) + v
    return out


def _nice(v):
    return int(v) if float(v).is_integer() else round(v, 1)


def _group_sets(muscles, names):
    return sum(muscles.get(n, 0) for n in names)


def find_prs(days):
    """{date: {exercise: gain}} for each all-time best e1RM after at least two earlier sessions."""
    best, seen, out = {}, {}, {}
    for d in sorted(days):
        for ex, e in days[d]["ex"].items():
            v = e.get("e1rm")
            if not v:
                continue
            if seen.get(ex, 0) >= 2 and v > best[ex] + 0.05:
                out.setdefault(d, {})[ex] = round(v - best[ex], 1)
            best[ex] = max(best.get(ex, 0), v)
            seen[ex] = seen.get(ex, 0) + 1
    return out


def _top_label(e, unit):
    """"185 lb × 6" only when those reps really were at that weight. MacroFactor lists the heaviest
    weight and the most reps separately, and they can come from different sets."""
    if not e.get("top"):
        return f"{_nice(e['best_reps'])} reps" if e.get("best_reps") else ""
    reps = e.get("top_reps")
    if not reps and e.get("best_reps") and e.get("best_vol") and abs(e["top"] * e["best_reps"] - e["best_vol"]) < max(1, e["best_vol"] * .002):
        reps = e["best_reps"]
    return f"{_nice(e['top'])} {unit}" + (f" × {_nice(reps)}" if reps else "")


def _match_workout(program, names):
    """(workout, how many of its exercises are in names), for the best match."""
    best = (None, 0)
    for w in (program or {}).get("workouts", []):
        n = len({x["name"] for x in w["exercises"]} & names)
        if n > best[1] or (n == best[1] and n and len(w["exercises"]) < len(best[0]["exercises"])):
            best = (w, n)
    return best


def _current_program(d, today):
    """Exports hold every program you've made: pick the one your last month of training fits best."""
    since = (today - dt.timedelta(days=45)).isoformat()
    recent = [set(v["ex"]) for k, v in d["days"].items() if k >= since and v["ex"]] or [set(v["ex"]) for v in list(d["days"].values())[-8:]]
    best, score = None, 0
    for p in d["programs"]:
        n = sum(_match_workout(p, names)[1] for names in recent)
        if n > score:
            best, score = p, n
    return best


def _garmin(day):
    """Your watch's strength activities that day: time, heart rate, calories and load."""
    try:
        import trends
        acts = [(int(k), a) for k, a in trends._activity_rows(day, day).items() if trends._sport(a["type"]) == "strength"]
    except Exception as e:  # noqa: BLE001
        core.log(f"training: couldn't read Garmin activities: {e}")
        return None
    if not acts:
        return None
    secs = sum(a["seconds"] for _, a in acts)
    hr = [(a["hr"], a["seconds"] or 1) for _, a in acts if a.get("hr")]
    cal, loads = [a["calories"] for _, a in acts if a.get("calories")], [a["load"] for _, a in acts if a.get("load")]
    start = dt.datetime.fromtimestamp(min(t for t, _ in acts), core.TZ)
    return {"start": f"{start:%-I:%M %p}", "minutes": round(secs / 60),
            "hr": round(sum(h * s for h, s in hr) / sum(s for _, s in hr)) if hr else None,
            "calories": round(sum(cal)) if cal else None, "load": round(sum(loads)) if loads else None}


def _week(d, today):
    days, start = d["days"], today - dt.timedelta(days=today.weekday())
    trained = [k for k in days if (days[k]["muscles"] or days[k]["ex"]) and k <= today.isoformat()]
    if not trained:
        return None
    current = trained[-1] >= start.isoformat()
    if not current:
        last = dt.date.fromisoformat(trained[-1])
        start = last - dt.timedelta(days=last.weekday())
    end = start + dt.timedelta(days=6)
    keys = [k for k in trained if start.isoformat() <= k <= end.isoformat()]
    mu, tg = _sum_muscles(days, keys), _targets()
    groups = []
    for name, muscles, size in GROUPS:
        lo, hi = tg[size]
        n = _group_sets(mu, muscles)
        groups.append({"name": name, "sets": _nice(n), "min": lo, "max": hi, "ok": n >= lo})
    regions = {r: round(min(1, _group_sets(mu, ms) / tg[size][1]), 3) for r, (ms, size) in REGIONS.items()}
    return {"start": start.isoformat(), "current": current, "sessions": len(keys),
            "label": "This week" if current else f"Week of {_short(start)}",
            "note": "Mon to Sun" if current else "latest in your export",
            "groups": groups, "map": regions, "estimated": any(days[k].get("est") for k in keys)}


def _due(d, today):
    """Muscles you train (in the last 30 days) that haven't been hit for a week."""
    days, last = d["days"], {}
    for k in days:
        when = dt.date.fromisoformat(k)
        if 0 <= (today - when).days <= 30:
            for name, muscles, _ in GROUPS:
                if _group_sets(days[k]["muscles"], muscles) >= 1:
                    last[name] = max(last.get(name, when), when)
    out = [{"name": n, "days": (today - w).days} for n, w in last.items() if (today - w).days >= DUE_DAYS]
    return sorted(out, key=lambda x: -x["days"]), bool(out) and len(out) == len(last)


def _due_text(due, everything, trained, today):
    if everything or (not due and trained and (today - trained[-1]).days >= DUE_DAYS):
        n = (today - trained[-1]).days
        return f"Last workout in your export was {n} days ago"
    if not due:
        return ""
    if len(due) == 1:
        return f"{due[0]['name']} last trained {due[0]['days']} days ago"
    names = [x["name"] if i == 0 else x["name"].lower() for i, x in enumerate(due[:3])]
    more = len(due) - 3
    listed = ", ".join(names) + f" and {more} more" if more > 0 else " and ".join([", ".join(names[:-1]), names[-1]])
    return f"{listed} are due"


def _session(d, prs, program, today):
    days = d["days"]
    keys = [k for k in days if days[k]["ex"] and k <= today.isoformat()]
    if not keys:
        return None
    k = keys[-1]
    day, when, unit = days[k], dt.date.fromisoformat(k), d["unit"]
    ex = []
    for name, e in day["ex"].items():
        bits = [f"{_nice(e['sets'])} set{'s' if e['sets'] != 1 else ''}" if e.get("sets") else "", _top_label(e, unit)]
        ex.append({"name": name, "sets": e.get("sets"), "reps": e.get("reps"), "top": e.get("top"), "e1rm": e.get("e1rm"),
                   "detail": " · ".join(b for b in bits if b), "pr": name in prs.get(k, {})})
    w, n = _match_workout(program, set(day["ex"]))
    if w and n * 2 >= len(day["ex"]):  # list them in the program's order
        order = {x["name"]: i for i, x in enumerate(w["exercises"])}
        ex.sort(key=lambda x: order.get(x["name"], 99))
        label = w["name"]
    else:
        top = sorted(((_group_sets(day["muscles"], ms), g) for g, ms, _ in GROUPS), key=lambda x: -x[0])
        label = " and ".join(g if i == 0 else g.lower() for i, (v, g) in enumerate(top[:2]) if v) or "Workout"
    return {"date": k, "when": _ago(when, today), "label": label, "exercises": ex,
            "sets": _nice(sum(e.get("sets") or 0 for e in day["ex"].values())),
            "volume": round(sum(e.get("vol") or 0 for e in day["ex"].values())),
            "prs": sum(x["pr"] for x in ex), "garmin": _garmin(when)}


def _adherence(d, program, week):
    """For each workout in your program, the most of its exercises done in one day of the week shown."""
    if not program or not week:
        return None
    start = dt.date.fromisoformat(week["start"])
    keys = [(start + dt.timedelta(days=i)).isoformat() for i in range(7)]
    done = {w["name"]: 0 for w in program["workouts"]}
    for k in keys:
        names = set(d["days"].get(k, {}).get("ex", {}))
        w, n = _match_workout(program, names)
        if w:
            done[w["name"]] = max(done[w["name"]], n)
    return {"program": program["name"], "workouts": [
        {"name": w["name"], "done": done[w["name"]], "total": len({x["name"] for x in w["exercises"]})} for w in program["workouts"]]}


def _lifts(d, today):
    series = {}
    for k, day in d["days"].items():
        for ex, e in day["ex"].items():
            if e.get("e1rm"):
                series.setdefault(ex, []).append([k, round(e["e1rm"], 1)])
    out = []
    for name, pts in series.items():
        if len(pts) < 3:
            continue
        cut = (dt.date.fromisoformat(pts[-1][0]) - dt.timedelta(days=90)).isoformat()
        recent = [p for p in pts if p[0] >= cut]
        out.append({"name": name, "now": pts[-1][1], "best": max(p[1] for p in pts), "count": len(pts), "last": pts[-1][0],
                    "change": round(recent[-1][1] - recent[0][1], 1) if len(recent) > 1 else None, "points": pts})
    # lifts you're doing now come first, then whatever you've trained most
    fresh = (today - dt.timedelta(days=60)).isoformat()
    return sorted(out, key=lambda x: (x["last"] < fresh, -x["count"], x["name"]))


def _pr_list(d, prs, today):
    out = []
    for k in sorted(prs, reverse=True):
        for ex, gain in sorted(prs[k].items(), key=lambda x: -x[1]):
            e = d["days"][k]["ex"][ex]
            out.append({"name": ex, "date": k, "when": _ago(dt.date.fromisoformat(k), today), "detail": _top_label(e, d["unit"]),
                        "e1rm": round(e["e1rm"], 1), "gain": gain})
    return out[:8]


def _body(d, today):
    import weight
    unit = d["unit"]
    scale = {k: v[0] for k, v in d["weight"].items()}
    trend = dict(d["trend"])
    # weigh-ins from Apple Health that are newer than the export carry the trend on
    t = trend[max(trend)] if trend else None
    for k in sorted(k for k in scale if not trend or k > max(trend)):
        t = scale[k] if t is None else t + weight.SMOOTH * (scale[k] - t)
        trend[k] = round(t, 2)
    if not trend:
        return None
    end = dt.date.fromisoformat(max(trend))
    back = lambda n: (end - dt.timedelta(days=n)).isoformat()  # noqa: E731
    now = trend[end.isoformat()]

    def at(n):
        ks = [k for k in trend if back(n + 7) <= k <= back(n)]
        return (trend[max(ks)], (end - dt.date.fromisoformat(max(ks))).days) if ks else None
    m = at(28)
    rate = (now - m[0]) / m[1] * 7 if m and m[1] else None
    fats = {k: v[1] for k, v in d["weight"].items() if v[1]}

    def fat_avg(a, b):  # scales jump around by a point or two, so compare two-week averages
        v = [f for k, f in fats.items() if back(a) < k <= back(b)]
        return sum(v) / len(v) if len(v) >= 3 else None
    f_now, f_was = fat_avg(14, 0), fat_avg(44, 28)
    latest_fat = fats[max(fats)] if fats and max(fats) > back(60) else None
    lean = now * (1 - (f_now or latest_fat) / 100) if f_now or latest_fat else None
    lean_ch = lean - m[0] * (1 - f_was / 100) if lean and f_now and f_was and m else None
    out = {"unit": unit, "now": round(now, 1), "date": end.isoformat(), "when": _ago(end, today),
           "stale": (today - end).days > 7, "per_week": round(rate, 1) if rate is not None else None,
           "fat": round(f_now or latest_fat, 1) if f_now or latest_fat else None,
           "fat_note": "2-week average" if f_now else "latest reading",
           "fat_change": round(f_now - f_was, 1) if f_now and f_was else None,
           "lean": round(lean, 1) if lean else None, "lean_change": round(lean_ch, 1) if lean_ch is not None else None,
           "points": [[k, scale.get(k), round(v, 1)] for k, v in sorted(trend.items()) if k > back(180)]}
    g = d["goal"]
    if g:
        left = g["weight"] - now
        goal = {"weight": _nice(g["weight"]), "left": round(abs(left), 1), "reached": False, "date": None, "label": ""}
        was = g.get("start_weight")
        if abs(left) < 0.1 or (was and (was - g["weight"]) * (now - g["weight"]) < 0):
            goal.update(reached=True, label="Goal reached")
        elif rate and left * rate > 0 and abs(rate) >= 0.05 and abs(left / rate) < 104:
            when = end + dt.timedelta(days=round(left / rate * 7))
            goal.update(date=when.isoformat(), label=f"on pace for {_short(when)}" + (f", {when.year}" if when.year != today.year else ""))
        else:
            goal["label"] = "not moving toward your goal right now" if rate is not None else ""
        out["goal"] = goal
    # the last full week of food: today, or an export's newest day, is usually only half logged
    through = d.get("food_through") or ""
    since = (dt.date.fromisoformat(through) - dt.timedelta(days=7)).isoformat() if through else ""
    food = [(k, v) for k, v in d["food"].items() if max(since, back(8)) < k <= through]
    prot, kcal = [v["protein"] for _, v in food if v.get("protein")], [v["kcal"] for _, v in food if v.get("kcal")]
    out["food"] = {"protein": round(sum(prot) / len(prot)) if prot else None, "kcal": round(sum(kcal) / len(kcal)) if kcal else None,
                   "days": len(food)} if prot or kcal else None
    out["summary"] = _summary(out, now - m[0] if m else None, m[1] if m else None)
    return out


def _summary(b, change, days):
    if change is None:
        return "A few weeks of weigh-ins will show which way you're heading."
    unit = b["unit"]
    wt = (f"Down {abs(change):.1f} {unit}" if change <= -0.3 else f"Up {change:.1f} {unit}" if change >= 0.3 else "Weight is holding steady")
    s = f"{wt} over the last {days} days"
    lc = b["lean_change"]
    if lc is None:
        return s + "."
    if abs(lc) < 1:
        s += ", with lean mass about the same."
    else:
        s += f", with lean mass {'up' if lc > 0 else 'down'} about {abs(lc):.1f} {unit}."
    return s + " Scales only estimate body fat, so trust the direction more than the number."


def current():
    """The saved export with newer days from Apple Health. None before the first import."""
    import applehealth
    d = load()
    try:
        return d and applehealth.fill(d)
    except Exception as e:  # noqa: BLE001
        core.log(f"training: couldn't add Apple Health: {e}")
        return d


def info():
    """For Settings: when the last file came in."""
    d = load()
    if not d:
        return {"empty": True}
    t = dt.datetime.fromtimestamp(d["imported_at"], core.TZ)
    return {"empty": False, "source": d["source"], "imported": f"{t:%b} {t.day}, {t:%-I:%M %p}", "workouts": sum(bool(v["ex"]) for v in d["days"].values())}


def view():
    import applehealth
    import coach
    d, synced = current(), None
    try:
        synced = applehealth.synced()
    except Exception as e:  # noqa: BLE001
        core.log(f"training: couldn't read the Apple Health sync time: {e}")
    if not d:
        return {"empty": True, "health_synced": synced}
    today = dt.datetime.now(core.TZ).date()
    prs, program = find_prs(d["days"]), _current_program(d, today)
    week = _week(d, today)
    due, everything = _due(d, today)
    trained = [dt.date.fromisoformat(k) for k, v in d["days"].items() if (v["ex"] or v["muscles"]) and k <= today.isoformat()]
    v = {**info(), "health_synced": synced, "unit": d["unit"], "week": week, "due": due, "due_text": _due_text(due, everything, trained, today),
            "session": _session(d, prs, program, today), "adherence": _adherence(d, program, week),
            "lifts": _lifts(d, today), "prs": _pr_list(d, prs, today), "body": _body(d, today)}
    return coach.extend(v, d, program, today)


# --------------------------------------------------------------------------
# Reminder
# --------------------------------------------------------------------------
def reminder_check():
    """After a strength activity syncs from your watch: send the workout here, if it hasn't arrived yet."""
    import hub
    import trends
    d = load()
    if not d:
        return  # only for people who use the Train tab
    now = dt.datetime.now(core.TZ)
    acts = trends._activity_rows(now.date() - dt.timedelta(days=1), now.date())
    ended = {k: int(k) + a["seconds"] for k, a in acts.items() if trends._sport(a["type"]) == "strength"}
    new = [k for k, end in ended.items() if 0 <= now.timestamp() - end < 12 * 3600 and d["imported_at"] < end]
    if not new:
        return
    with hub._lock:
        logs = hub.load_logs()
        told = logs["meta"].get("workouts_reminded") or []
        fresh = [k for k in new if k not in told]
        if not fresh:
            return
        logs["meta"]["workouts_reminded"] = (told + fresh)[-20:]
        hub.save_logs(logs)
    app = d["source"] if d["source"] in ("MacroFactor", "Strongsplit") else "your workout app"
    core.notify("Workout done. Send it to Homebase?", f"Export from {app}, then pick Send to Homebase in the share sheet.",
                tags=["muscle"], priority=3, kind="workouts", click=f"{core.PUBLIC_URL}/m?do=workouts" if core.PUBLIC_URL else None)
