# Homebase

A self-hosted bedside hub for a Raspberry Pi with a small touch screen. It brings your Garmin health data, daily habits, music, budget and car maintenance together on one screen, with a phone page and push notifications to match. Everything runs on your own Pi.

![Home screen](docs/screenshots/home.png)

Want to connect an assistant, Shortcut or script? See [docs/API.md](docs/API.md).

## What it does

- **Readiness at a glance.** A big, readable-from-bed score built from your sleep, HRV, resting heart rate and Body Battery, with a plain-language call such as "Train as planned". Tap for the detail: sleep, HRV trend, the last 24 hours of Body Battery and stress, and your calendar.
- **Quick logging.** One tap for caffeine (with a drink picker), alcohol, late meals, supplements, meditation and water, plus mood and energy sliders (a face that smiles as you slide, and a glowing energy orb that shows your Body Battery for comparison). A caffeine model shows how much will still be in your system at bedtime. Log from the screen, the phone page, Siri or the iPhone Action Button.
- **Trends.** A year heatmap, sleep and effort charts, monthly goals, habit insights that show how things like late caffeine relate to your sleep, weight from Apple Health, and a personal records wall.
- **Training.** Send a MacroFactor export, or a Strongsplit or other per-set CSV, and the Train tab shows a glowing muscle map, weekly sets per muscle against your targets, your last session with heart rate from your watch, estimated-max charts, new records, program progress and your weight trend. It's empty until you send a file.
- **Fitness numbers.** VO2 max, training load (with a too-much / too-little read), race predictions, endurance score, SpO2 and breathing rate, whichever your watch records.
- **Reading from Hardcover.** Books finished toward your yearly goal, a reading habit and streak, and what you're reading on the e-reader.
- **Hatch Restore alarms.** Optionally follow your Restore's alarm times (read-only).
- **Tomorrow forecast.** A guess at tomorrow's readiness from your recent scores, today's effort, alcohol and caffeine. Slide tonight's bedtime to see how it changes.
- **This week and your year.** Habit dots with weekly targets (strength, supplements, meditation, water, no alcohol, steps, bed on time), your energy through the week, year-to-date numbers, the year's weeks colored by energy, and yearly goals.
- **Supplements.** Add your own (name, dose, morning or evening, and a pill, capsule, softgel, gummy, powder or drops icon) and tick each one off.
- **E-reader sleep screen.** A 4-grey sleep screen for Xteink / CrossPoint readers that changes through the day.
- **Monthly Wrapped.** Your month as swipeable cards: sleep, energy, training, steps, top artist and spending.
- **Weekly recap.** Every Monday, a card of last week's sleep, steps, HRV, strength days, top artist and spending, which you can save or share as an image.
- **A streak plant.** A little potted plant (sprout, bonsai, cherry blossom, mushroom or succulent) grows with your streaks and droops when they lapse. Strength training counts by the week, so rest days never break it.
- **Music.** Spotify now playing and controls, plus listening stats built from your full Spotify streaming history.
- **Money.** Your Actual Budget month and categories, automatic daily bank sync through SimpleFIN, and Wallos subscriptions with renewal reminders.
- **Vehicle.** Next service due, mileage and fuel economy from LubeLogger.
- **Bedroom friendly.** A warm evening screen, a dim night clock from bedtime until your alarm that turns into a 20-minute sunrise before it goes off, an optional Spotify wake-up playlist that fades in, nine themes (six dark, three light), and °F or °C.
- **A phone app.** Add the phone page to your Home Screen for tabs you can swipe between, pull to refresh, an offline copy when the Pi is unreachable, and quick-log links.
- **Notifications** straight from Homebase to the phone app (Web Push), through [ntfy](https://ntfy.sh), or both: a morning readiness brief, water and steps pace, evening log prompt, budget and renewal warnings, service reminders and Pi health alerts. Each can be turned off.
- **Reports.** A weekly report every Sunday, a monthly report on the 1st and a year-in-review.

| | |
|---|---|
| ![Today](docs/screenshots/today.png) | ![Log](docs/screenshots/log.png) |
| ![This week](docs/screenshots/trends.png) | ![Your year](docs/screenshots/year.png) |
| ![Sleep](docs/screenshots/sleep.png) | ![Records](docs/screenshots/records.png) |
| ![Music stats](docs/screenshots/music.png) | ![Money](docs/screenshots/money.png) |
| ![Settings](docs/screenshots/settings.png) | ![Nine themes](docs/screenshots/themes.png) |

The phone app:

![Phone app: Today, Log, Music and Money](docs/screenshots/phone.png)

Your streaks grow a plant, and you pick which one:

![Streak plants](docs/screenshots/plants.png)

_All screenshots use made-up sample data._

## What you need

- A **Raspberry Pi 4 or 5** (4 GB or more recommended) running Raspberry Pi OS with Docker.
- A **touch screen** (built for 1024×600, and it scales to other sizes). Optional: the phone page works on its own.
- A **Garmin watch** and [Garmin-Grafana](https://github.com/arpanghosh8453/garmin-grafana) already running on the Pi. Homebase reads its InfluxDB.
- Optional: [Tailscale](https://tailscale.com) to reach it from your phone away from home (the Actual Budget and Your Spotify installers use it for HTTPS), an ntfy app for notifications, Spotify Premium, [Actual Budget](https://actualbudget.org), [Wallos](https://github.com/ellite/Wallos), [LubeLogger](https://lubelogger.com) and [Your Spotify](https://github.com/Yooooomi/your_spotify).

## Quick start

```bash
git clone https://github.com/ethan2917/Homebase ~/homebase
cd ~/homebase
cp .env.example .env
nano .env          # set your time zone, InfluxDB login and ntfy topic
docker compose up -d
```

The first start takes about a minute while it installs a few small libraries. Then open `http://<your-pi>:8095/hub` for the touch screen or `http://<your-pi>:8095/m` on your phone.

Full setup, including kiosk mode, the iPhone shortcuts and every optional integration, is in **[docs/SETUP.md](docs/SETUP.md)**.

## Security

Homebase has **no login**. Anyone who can reach port 8095 can see your data and log entries. Keep it on your home network or behind Tailscale, and don't forward the port to the internet. Your settings, logs, tokens and reports stay in `data/`, which git ignores.

## Updating

To update automatically, add the self-updater to cron. Every 5 minutes it checks GitHub, installs anything new (including new Python packages), restarts Homebase if needed and checks it still answers. If it doesn't, it puts the previous version back. Open screens reload themselves.

```bash
(crontab -l 2>/dev/null; echo "*/5 * * * * sh $HOME/homebase/scripts/self-update.sh") | crontab -
```

It logs to `~/homebase-update.log`.

For your other apps, `scripts/check-updates.py` checks weekly for new Docker image versions and Pi system updates, and shows them on the System screen with the command to apply each one. It never restarts anything itself:

```bash
(crontab -l 2>/dev/null; echo "17 10 * * 0 python3 $HOME/homebase/scripts/check-updates.py") | crontab -
```

To update by hand instead:

1. On the Pi, run:

   ```bash
   cd ~/homebase && git pull && sudo rm -rf app/.deps && docker compose up -d --force-recreate
   ```

2. Wait about a minute while Homebase reinstalls its Python packages.
3. Open `http://<your-pi>:8095/hub` to check it's back. If it isn't, run `docker logs --tail 50 homebase`.

Unlike the self-updater, this doesn't go back to the previous version if something breaks.

Settings of your own can go in `.env`, or in `app/local.env` (same `KEY=value` format), which updates never touch.

## Contributing

Issues and pull requests are welcome. The backend is plain Python (`app/homebase.py` plus one module per feature) and the screens are single HTML files (`app/hub.html` for the touch screen, `app/m.html` for the phone), with no build step. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE). Homebase isn't affiliated with Garmin, Spotify or any of the apps it connects to.

The body drawing on the Train tab comes from [react-native-body-highlighter](https://github.com/HichamELBSI/react-native-body-highlighter), Copyright (c) 2022 ELABBASSI Hicham, [MIT](app/body-LICENSE).
