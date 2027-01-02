# Homebase API

Homebase serves everything its screens show as plain JSON over HTTP. That makes it easy to connect an assistant, a script, an Apple Shortcut or a home automation tool.

- **Base URL:** `http://YOUR-PI:8095`. Use the Pi's Tailscale address or hostname, or `https://your-pi.your-tailnet.ts.net` if you set up `tailscale serve`.
- **Auth:** none. Keep Homebase reachable only on your home network and tailnet. If an assistant runs somewhere else, put that machine on your tailnet rather than exposing port 8095 to the internet.
- **Format:** reads are `GET` and return JSON. Changes are `POST` with a JSON body and `Content-Type: application/json`.
- **Responses to changes:** usually `{"ok": true, "toast": "…"}`. The `toast` is a short sentence that's safe to read back to the user (for example "Coffee logged · 95 mg").
- **Errors:** `{"ok": false, "error": "…"}`, with HTTP 400 for bad input and 500 when something behind Homebase failed (InfluxDB, Actual Budget, Spotify).
- **Times:** ISO 8601 in your local time zone (for example `2026-12-30T07:00:00-07:00`). Most objects also carry a ready-to-say `label` ("7:00 AM", "7h 13m").

## Quick start

```bash
# Everything on today's dashboard
curl -s http://YOUR-PI:8095/api/hub

# Log a coffee
curl -s -X POST http://YOUR-PI:8095/api/log -H 'Content-Type: application/json' -d '{"item":"caffeine","drink":"coffee"}'

# Log energy 70 of 100
curl -s -X POST http://YOUR-PI:8095/api/rate -H 'Content-Type: application/json' -d '{"scale":"energy","value":70}'
```

---

## Reading

### `GET /api/hub`: today at a glance

This is the main endpoint. One call answers most "how am I doing today?" questions. It's cached for about a minute.

| Field | What it is |
|---|---|
| `now` | Server time |
| `today.readiness` | `{score, verdict, …}`, the morning readiness score (0–100) and a one-line verdict like "Train as planned". Can be `null` before the watch syncs. |
| `today.sleep` | `{seconds, label, score}`, last night's sleep, e.g. `"7h 13m"` with Garmin's sleep score |
| `today.hrv` | `{value, pct_vs_avg}`, overnight HRV in ms and % against your average |
| `today.rhr` | `{value, vs_avg}`, resting heart rate in bpm and difference from average |
| `today.body_battery` | `{now, wake}`, current Body Battery and what you woke at |
| `today.steps` | `{today, goal}` |
| `today.caffeine` | `{now_mg, bedtime_mg, limit_mg, bedtime}`, caffeine in your system now and predicted at bedtime |
| `bedtime` | `{iso, label, wake_iso, wake_label, catchup_min, reason}`, tonight's suggested bedtime and the next alarm (from the Hatch Restore when connected) |
| `caffeine` | Fuller caffeine model: `cutoff` (last time for caffeine that keeps you under the bedtime limit), `past_cutoff`, `mg_today`, `drinks` (the drink list with mg) |
| `logs` | Today's check-in: `counts` per item, `mood` and `energy` (0–100 or `null`), `off` (tags like `"sick"`) |
| `supps` | Supplements: `items` (your list: `id, name, dose, when`), `taken` (`{id: "8:34 AM"}`), `done` |
| `water` | Garmin hydration: `connected`, `value_label`, `goal_label` |
| `calendar` | `today` (events), `next`, `tomorrow_first` |
| `spotify` | `connected` and what's playing |
| `hatch` | `{enabled, device, summary}`, e.g. `"Weekdays 7:00 AM · weekends 8:00 AM"` |
| `items`, `off_tags` | Valid names for `/api/log` and `/api/off` |
| `settings` | Current settings (goals, alarm fallbacks, sleep goal and so on) |
| `training` | Short version of `/api/training`: `next`, `fresh`, `due_text`, `celebrate`, and `deload` when a lighter week makes sense |
| `weather` | Current conditions and forecast, when available |

### Trends

| Endpoint | Returns |
|---|---|
| `GET /api/week` | This week (Mon–Sun): `habits` (each with `name`, `target`, `done`, `dots` per day: `1` done, `0` missed, `null` not yet), `energy` (`days`, `avg`, `last_week`, `best`), `on_track` |
| `GET /api/year` | `numbers` (year-to-date counters with `value` and `label`), `weeks` (average energy per week), `goals` (yearly goals with `value`, `target`, `pct`, `on_track`, `note`) |
| `GET /api/forecast` | Tomorrow's readiness guess: `score`, `bed_iso`, `wake_iso`, `effort.label` ("Steady", "Hard" …), `notes` (what's pulling it down) |
| `GET /api/recap` | Last full week: `headline` and `tiles` (`label`, `value`, `note`) for sleep, steps, HRV, strength, top artist and spending. `training` has that week's sessions, sets, muscles, PRs and program progress when your export covers it. |
| `GET /api/wrapped?month=YYYY-MM` | A month as `cards` (`kicker`, `big`, `sub`). Leave out `month` for last month. |
| `GET /api/trends/sleep` | Sleep history and stages |
| `GET /api/trends/effort` | Training effort and intensity minutes |
| `GET /api/trends/goals` | Monthly goals and progress |
| `GET /api/trends/records` | Personal records |
| `GET /api/trends/fitness` | VO2 max, training load, race predictions, fitness age, SpO2, breathing rate |
| `GET /api/trends/pet` | Streaks and the plant |
| `GET /api/trends/today` | Today's Body Battery and stress curve |
| `GET /api/trends/day?date=YYYY-MM-DD` | One day in detail |
| `GET /api/trends/year?metric=readiness` | Daily values for the year heatmap |
| `GET /api/trends/weight?days=90` | Weight history |
| `GET /api/training` | The Train tab, or `{"empty": true}` before the first import. `week` (sets per muscle against targets), `due` and `due_text` (muscles to train next), `session` (last workout, with watch data when it matches), `lifts` (estimated max over time), `prs`, `adherence` (program progress), `body` (weight trend), `next` (next workout in your program, with last time's best set to `beat`), `fresh` (each muscle area: `worked`, `fresh` or `due`), `deload` (`show`, `text`), `cut` (trend weight against your goal's planned pace, with a likely date), `relative` (strength per pound while cutting), `recovery` (patterns in HRV and sleep), `celebrate` (new records from the last 3 days). Each can be `null` |
| `GET /api/insights` | Habit insights, e.g. how late caffeine relates to your sleep |

### Other

| Endpoint | Returns |
|---|---|
| `GET /api/log/today` | Today's individual log entries with times |
| `GET /api/supplements` | Same as `supps` in `/api/hub` |
| `GET /api/money` | Budget for the month: spent, categories, subscriptions. Add `?force=1` to skip the 5-minute cache. |
| `GET /api/music/stats` | Listening stats from your Spotify history |
| `GET /api/spotify/state` | What's playing right now |
| `GET /api/truck` | Vehicle maintenance: what's next and when |
| `GET /api/hardcover` | Reading from Hardcover: `reading` (title, `pct`), `finished_count` this year, `streak`. `?sync=1` refreshes now. |
| `GET /api/hatch` | Hatch alarm sync status. `?sync=1` re-reads the alarms now. |
| `GET /api/status` | Pi and service health (the System screen) |
| `GET /api/health` | `{"ok": true}` when Homebase and InfluxDB are up. Use it for uptime checks. |
| `GET /sleep.bmp` | The e-reader sleep screen (480×800, 4-grey BMP). `/api/eink?view=morning` previews a screen as PNG. |
| `GET /today.json` | The compact feed the iPhone widget uses |

---

## Logging and actions

All take a JSON body. Each change also returns the updated `logs` object, so you don't need to re-read `/api/hub`.

### Log an item: `POST /api/log`

```json
{"item": "caffeine", "drink": "coffee"}
```

- `item`: one of `caffeine`, `alcohol`, `late_meal`, `supplements`, `meditation`
- **Caffeine:** use `drink`, one of `coffee`, `espresso`, `tea`, `energy_small`, `energy`, `preworkout`. Or send `"mg": 120` for a custom amount (1–600).
- **Undo:** `"undo": true` removes the most recent one of that item today.

### Water: `POST /api/water`

`{}` adds one glass (your glass size from Settings). `{"ml": 500}` adds a specific amount. It writes to Garmin Connect, so it needs Garmin water connected.

### Mood and energy: `POST /api/rate`

```json
{"scale": "mood", "value": 72}
```

`scale` is `mood` or `energy`, and `value` is 0–100. Words for reading it back: energy 0–14 Drained, 15–34 Low, 35–59 Okay, 60–79 Good, 80+ Great. Mood 0–14 Rough, 15–34 Meh, 35–59 Okay, 60–79 Pretty good, 80+ Great.

### Supplements: `POST /api/supplements/take`

```json
{"ids": ["vitamin-d3", "creatine"]}
```

- **IDs:** come from `supps.items` in `/api/hub`.
- **By time of day:** `{"when": "am"}` or `{"when": "pm"}` takes everything due at that time.
- **Undo:** add `"undo": true`.

### Feeling off: `POST /api/off`

`{"tag": "sick"}` toggles a tag for today (`sick`, `sore`, `headache`, `injured`, `travel`). Tagged days are left out of insights. `"on": true` or `"on": false` sets it explicitly.

### Workout effort: `POST /api/rpe`

`{"activity": "<id>", "rpe": 7}` rates a workout 1–10. Pending workouts are in `rpe_pending` in `/api/hub`.

### Weight: `POST /api/weight`

`{"value": 172.8, "unit": "lb"}` (or `"kg"`). Add `"date"` for an older reading.

### Body and food from Apple Health: `POST /api/body`

Plain text: a label on its own line, then one line per sample. Labels are `weight`, `fat`, `calories` and `protein`, each with a matching `weight dates` and so on. Send the last 7 days. Food is added up per day and replaces that day's saved total, so repeats are safe. Weight uses your display unit. The answer has a `toast`; text it can't read returns 400, also with a `toast`.

### Workouts: `POST /api/training/import`

Send a MacroFactor `.xlsx`, or a CSV or JSON with one row per set, as the request body or a form upload. `X-Filename` is optional. The answer has a `toast` to show. A file it can't read returns 400, also with a `toast`. Sending the same file again is safe.

```bash
curl --data-binary @export.xlsx -H "X-Filename: export.xlsx" http://<pi>:8095/api/training/import
```

### Books: `POST /api/books`

`{"delta": 1}` counts a finished book toward the yearly goal (`-1` to undo).

### Screen mode: `POST /api/mode`

`{"mode": "night"}`, `"morning"` or `"auto"` switches the touch screen.

### Spotify: `POST /api/spotify/<action>`

`play`, `pause`, `toggle`, `next`, `previous`, `volume` (`{"volume": 40}`), `shuffle` (`{"on": true}`), `like`. Plays on your active Spotify device.

### Settings: `POST /api/settings`

Send only the keys to change, e.g. `{"goal_steps": 9000}`. The current values and key names are in `settings` in `/api/hub`. Weekly set targets are `train_big_min`, `train_big_max` (chest, back, shoulders and legs), `train_small_min` and `train_small_max` (everything else).

---

## Ideas for an assistant

| You say | Call |
|---|---|
| "How did I sleep?" | `GET /api/hub` → `today.sleep`, `today.readiness` |
| "Should I train today?" | `GET /api/hub` → `today.readiness.verdict`, `today.body_battery`, `today.hrv` |
| "When should I go to bed?" | `GET /api/hub` → `bedtime.label`, `bedtime.reason` |
| "Can I have another coffee?" | `GET /api/hub` → `caffeine.cutoff`, `caffeine.past_cutoff` |
| "Log a coffee" | `POST /api/log` `{"item":"caffeine","drink":"coffee"}` |
| "I took my morning supplements" | `POST /api/supplements/take` `{"when":"am"}` |
| "I'm feeling pretty tired" | `POST /api/rate` `{"scale":"energy","value":25}` |
| "How's my week going?" | `GET /api/week` |
| "Am I on track for my goals?" | `GET /api/year` → `goals` |
| "What should I train today?" | `GET /api/training` → `next`, `due_text` |
| "Do I need a deload?" | `GET /api/training` → `deload.text` |
| "How's my budget?" | `GET /api/money` |
| "What am I reading?" | `GET /api/hardcover` → `reading`, `streak` |
| "How will I feel tomorrow if I sleep at 11?" | `GET /api/forecast`. The score assumes the suggested bedtime. Each hour short of your sleep goal costs about 7 points. |
