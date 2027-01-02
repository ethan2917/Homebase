# Homebase setup

This guide assumes a Raspberry Pi with Raspberry Pi OS, Docker, and [Garmin-Grafana](https://github.com/arpanghosh8453/garmin-grafana) already running. Commands run on the Pi, over SSH or in its terminal. Replace `YOUR-PI` with your Pi's address: its local IP, or its Tailscale IP or name.

## 1. Install

```bash
git clone https://github.com/ethan2917/Homebase ~/homebase
cd ~/homebase
cp .env.example .env
nano .env
```

In `.env`, set at least:

- `TZ`: your time zone, such as `America/Chicago`.
- `INFLUX_*`: your Garmin-Grafana InfluxDB login. The defaults match Garmin-Grafana's own.
- `GARMIN_NETWORK`: the Docker network Garmin-Grafana created. Check with `docker network ls`; it's usually `garmin-grafana_default`.
- `NTFY_TOPIC`: a long, hard-to-guess topic name. Install the ntfy app on your phone and subscribe to the same topic.
- `REPORT_URL`: the address your phone uses to reach the Pi, such as `http://100.x.y.z:8095`. Notification buttons open it.

Then start it:

```bash
docker compose up -d
docker logs -f homebase
```

The first start installs a few libraries, which takes about a minute. To check it can read your Garmin data:

```bash
docker exec homebase python /app/homebase.py --discover
```

Weather is in °F by default. Set `TEMP_UNIT=C` in `.env`, or switch it in Settings → General. Most settings in `.env` are only starting values. Change them on the touch screen (gear icon), where they save instantly to `data/settings.json`.

## 2. Touch screen kiosk mode

This opens Homebase full screen when the Pi starts, and waits for it to be ready so the screen never comes up blank after a power cut:

```bash
cat > ~/kiosk.sh <<'EOF'
#!/bin/bash
for i in $(seq 90); do curl -sf -o /dev/null http://localhost:8095/hub && break; sleep 2; done
P=~/.config/chromium/Default/Preferences
[ -f "$P" ] && sed -i 's/"exited_cleanly":false/"exited_cleanly":true/; s/"exit_type":"Crashed"/"exit_type":"Normal"/' "$P"
sleep 10
B=$(command -v chromium || command -v chromium-browser)
exec "$B" --kiosk --noerrdialogs --disable-infobars --disable-session-crashed-bubble --touch-events=enabled --overscroll-history-navigation=0 --password-store=basic http://localhost:8095/hub
EOF
chmod +x ~/kiosk.sh
mkdir -p ~/.config/labwc
echo "bash ~/kiosk.sh &" >> ~/.config/labwc/autostart
```

Turn off screen blanking with `sudo raspi-config` → Display Options → Screen Blanking → No, then reboot.

- **Touch not working:** many small HDMI screens need a second USB cable from the screen's touch port to the Pi.
- **Exit kiosk mode:** plug in a keyboard and press Alt+F4.
- **Make Docker apps restart after a power cut:** `docker update --restart unless-stopped $(docker ps -aq)`.

## 3. Phone

Open `http://YOUR-PI:8095/m` in Safari, then tap Share → Add to Home Screen. It has tabs for Today, Log, Music, Trends, Train and Money. Swipe left and right to move between them, and pull down to refresh. If the Pi can't be reached, it shows the last numbers it saved.

**Notifications from the app (optional).** iPhone only allows web notifications from a Home Screen app opened over HTTPS. Tailscale can give the Pi an HTTPS address:

1. In the Tailscale admin console, open DNS and turn on MagicDNS and HTTPS Certificates.
2. On the Pi, run `sudo tailscale serve --bg 8095`. It prints an address like `https://homebase.your-tailnet.ts.net`.
3. On your phone, open that address followed by `/m` in Safari and add it to your Home Screen (remove the old icon first).
4. Open the new icon, go to Settings (the gear), and turn on **This phone** under Notifications from the app. Tap Test to check it.

Under **Send alerts through** you can choose the app, ntfy or both. Set `REPORT_URL` in `.env` to the https address so notification links open in the app. Buttons on notifications (such as "+250 ml") work on Android and desktop. On iPhone, tapping a notification opens the app.

**Quick-log links.** Opening `/m?do=water` or `/m?do=coffee` logs it and shows the Log tab. `/m#trends` or `/m#music` opens that tab. On Android and desktop these are also in the app icon's long-press menu. iPhone doesn't support that menu for web apps, so use them in a Shortcuts "Open URL" action or on the Action Button instead.

**Shortcuts and Siri.** Create a shortcut with **Get Contents of URL**:
- URL: `http://YOUR-PI:8095/api/log`
- Method: POST
- Request Body: JSON with `item` set to `caffeine`, `alcohol`, `late_meal`, `supplements` or `meditation`.

For caffeine you can also send `drink` (`coffee`, `espresso`, `tea`, `energy_small`, `energy` or `preworkout`), or a custom `mg` as a Number. For water, POST an empty JSON body to `/api/water`. To log mood or energy, POST `{"scale": "mood", "value": 70}` to `/api/rate` (0 to 100). Name a shortcut "Log caffeine" and you can say "Hey Siri, log caffeine", or put it on the iPhone Action Button.

**Hatch Restore alarms (optional).** If you use a Hatch Restore, Homebase can follow its alarm times instead of the ones in Settings, so bedtime, night mode, the sunrise and wake-up music line up with it. In the phone app, open Settings → Hatch Restore and sign in with your Hatch account (or set `HATCH_EMAIL` and `HATCH_PASSWORD` in `.env`). Homebase reads the alarms every 30 minutes and never changes anything on the Restore. On days with no Hatch alarm, the Settings times are used. This uses Hatch's app servers unofficially, so a Hatch update could break it.

**Reading from Hardcover (optional).** If you track books in [Hardcover](https://hardcover.app), Homebase can read them. In the phone app, open Settings → Hardcover and paste your API token from hardcover.app/account/api (or set `HARDCOVER_TOKEN` in `.env`). Your yearly Books goal then counts books you've finished, a Reading habit appears on the Week tab (days with a progress update), and the e-reader screens show what you're reading and your reading streak. Homebase only reads from Hardcover, every 30 minutes.

**Sunrise and wake-up music.** For the 20 minutes before your alarm, the night clock warms from red to teal. Turn it off under Settings → Display. In the same place, **Wake-up music** picks a Spotify playlist that starts quietly at your alarm and fades up over two minutes, on whichever device Spotify last used.

**Night and morning modes.** Add a Sleep Focus automation: when it turns on, POST `{"mode": "night"}` to `/api/mode`; when it turns off, POST `{"mode": "auto"}`. In an alarm-stopped automation, POST `{"mode": "morning"}`.

**Weight and food from Apple Health.** An iPhone Shortcut sends weight, body fat, calories and protein. Open `http://<pi>:8095/shortcut/health` on your phone for the steps, with your address filled in and labels to copy. It sends the last 7 days each time MacroFactor (or whichever app you log in) closes, so a missed day fills itself in.

Use the "app is closed" automation, not a time of day: iPhones don't let Shortcuts read health data while the phone is locked. Calories, protein and body fat show in the Train tab, so they need a first workout import. Days that are also in your export count once.

**Workouts (Train tab).** Exercises, sets and weights come from a file you export. Your watch only adds heart rate, calories and training load.
- MacroFactor: More → Data Export, all data, all time. It makes an `.xlsx` file.
- Strongsplit: Settings → Data. This is not yet tested with a real Strongsplit file. Any CSV or JSON with a date, exercise, weight and reps for each set should work.

To send it from the phone app, open Settings → Workouts → Choose file. You can send the whole export every time; nothing is counted twice.

To send it straight from the share sheet, open `http://<pi>:8095/shortcut/training` on your phone for the steps with your address filled in:
1. Make a shortcut named **Send to Homebase** and turn on Show in Share Sheet, receiving Files only.
2. Add **Get Contents of URL** with `http://<pi>:8095/api/training/import`, Method POST, Request Body File, and File set to Shortcut Input.
3. Add **Get Dictionary Value** for `toast`, then **Show Notification** with that value.

After your first import, Homebase reminds you to send the file when a strength workout syncs from your watch. Turn it off with **Send your workout** in Settings. Weekly set targets are in Settings → Goals & alerts on the touch screen.

**Home-screen widget.** Install [Scriptable](https://scriptable.app) and paste in `widget/homebase-widget.js`. Set `FEED` at the top to your Pi's address. It works in small, medium, large and lock-screen sizes. To see your next workout with the sets to beat, add another small or medium one, touch and hold it, choose Edit Widget, and set Parameter to `workout`.

*Matching fonts (optional, not yet tested on an iPhone).* A widget can't load fonts from the Pi; it can only name fonts installed on the phone.
1. Download `Inter-Regular.otf`, `Inter-SemiBold.otf` and `Inter-Bold.otf` from `app/fonts` in this repo, and Space Grotesk from [Google Fonts](https://fonts.google.com/specimen/Space+Grotesk). You need `SpaceGrotesk-Bold.ttf` from its `static` folder.
2. Install all four with a font installer app that adds a profile, such as [iFont](https://apps.apple.com/app/id1173222289).
3. In Scriptable, set `AURORA_FONTS = true` near the top of the widget. If the text looks wrong, set it back to `false`.

## 4. Optional integrations

Each integration is one script. Run it again any time to repair or update that integration. The scripts join Garmin-Grafana's Docker network, using the `GARMIN_NETWORK` you set in `.env`.

Actual Budget and Your Spotify need HTTPS addresses. The scripts set those up through [Tailscale](https://tailscale.com) automatically: turn on MagicDNS and HTTPS Certificates in the Tailscale admin's DNS page once. Without Tailscale, Actual still starts on port 5006, but browsers only allow it from the Pi itself. For Your Spotify, put ports 3010 and 3011 behind your own HTTPS reverse proxy and pass the addresses: `YS_WEB_URL=https://... YS_API_URL=https://... bash scripts/setup-yourspotify.sh`.

### Calendar
Put one or more secret iCal addresses in `GCAL_ICS_URLS`. For Google Calendar, go to Settings → your calendar → Integrate calendar → Secret address in iCal format. Treat these like passwords.

### Spotify (Music tab)
1. Create an app at [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard) with the Web API and the redirect URI `http://127.0.0.1:8095/spotify/callback`.
2. Put the Client ID and secret in `.env`, then run `docker compose up -d`.
3. On the touch screen, open Music → Sign in to Spotify. A keyboard helps for this one-time sign-in.

Playback controls need Spotify Premium.

### Garmin water sync
This lets water logged in Homebase sync to Garmin Connect. Sign in to Garmin once:

```bash
docker exec -it homebase python /app/homebase.py --garmin-login
```

Only a login token is saved, in `data/garmin-tokens`.

### Listening stats (Your Spotify)
```bash
bash ~/homebase/scripts/setup-yourspotify.sh
```
This reuses your Spotify app and asks you to add one redirect URI that it prints. For your full history, request **Extended streaming history** at spotify.com/account/privacy. When the zip arrives, copy it as-is to `~/homebase/data/spotify-history/`, and the Music tab reads it directly.

Don't use Your Spotify's own Import. Since February 2026, Spotify blocks the bulk lookups it needs for personal apps. Log in to Your Spotify from a computer or a private browser tab, because some phone home-screen apps open the login twice.

### Budget (Actual Budget + SimpleFIN)
```bash
bash ~/homebase/scripts/setup-actual.sh   # installs Actual Budget, served over Tailscale HTTPS
bash ~/homebase/scripts/setup-money.sh    # connects the Money tab
```
Link your banks inside Actual with [SimpleFIN](https://beta-bridge.simplefin.org). Homebase then runs a bank sync every morning and alerts you if a bank needs you to sign in again. If you run [Wallos](https://github.com/ellite/Wallos) in `~/wallos`, your subscriptions appear on the Money tab too.

The `actual-api` helper sometimes gets stuck and the Money tab shows "500: Unknown error while interacting with Actual Api", even though Actual itself works. To have it restarted automatically, add the watchdog to cron:
```bash
(crontab -l 2>/dev/null; echo "* * * * * sh $HOME/homebase/scripts/actual-watchdog.sh") | crontab -
```

### Vehicle (LubeLogger)
```bash
bash ~/homebase/scripts/setup-lubelogger.sh
```
Add your vehicle and service reminders in LubeLogger, at port 8085. Create an API key under Settings and put it in `data/truck.json` as `api_key`. The Today screen then shows the next service due, mileage and fuel economy.

## 5. Keeping it running

- **Backups:** `scripts/backup.sh` saves InfluxDB, Grafana, Homebase's data and the optional apps, then uploads them with rclone. Run it nightly with cron, for example: `30 3 * * * /home/YOU/homebase/scripts/backup.sh >> /home/YOU/homebase/backup.log 2>&1`
- **Monthly app updates:** `sudo bash ~/homebase/scripts/update-apps.sh --install` updates your Docker apps on the first Sunday of each month. Use `--check` to see what would update.
- **Handy commands:**
  ```bash
  docker exec homebase python /app/homebase.py --brief       # the spoken morning brief
  docker exec homebase python /app/homebase.py --data-age    # how fresh the Garmin data is
  docker exec homebase python /app/homebase.py --monthly-now 2026-11
  ```

## Troubleshooting

- **White screen after boot:** press F5, or wait. The page reloads itself once Homebase answers. Make sure you used the `kiosk.sh` startup script.
- **"Waiting for data":** Garmin-Grafana hasn't fetched today yet, or `INFLUX_*` is wrong. Run `--discover` to check.
- **No notifications:** check `NTFY_TOPIC`, and that your phone is subscribed to the same topic.


## E-reader sleep screen (optional)

Homebase draws a sleep screen for an Xteink or other CrossPoint/CrossNext e-reader at `http://YOUR-PI:8095/sleep.bmp`: a 480 × 800, 4-grey BMP that changes with the time of day (morning readiness and calendar, a daytime plant and habits, an evening bedtime screen, and a Monday recap or monthly Wrapped cover). Point the reader's sleep-screen plugin at that address. The reader can't use Tailscale, so use the Pi's home-network address. To preview a screen in a browser, open `/api/eink?view=morning` (or `day`, `evening`, `cover`, `wrapped`). Content stays above the bottom 110 pixels, where CrossNext draws its reading-stats card.

If your reader already asks a different port, `scripts/eink-proxy.py` passes requests on that port through to Homebase.
