import json, os, time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from garmin_personal_api import GarminPersonalApiClient, PersonalApiAuthenticator

def call(fn, *args, **kwargs):
    # Garmin allows about 100 requests in a short window; wait, then continue.
    for attempt in range(4):
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            if "HTTP 429" not in str(e) or attempt == 3:
                raise
            print("Garmin limit reached, waiting a minute")
            time.sleep(65)

def walk(x, day=None):
    if isinstance(x, dict):
        day = x.get("calendarDate") or day
        yield day, x
        x = list(x.values())
    if isinstance(x, list):
        for item in x:
            yield from walk(item, day)

def series(payload, key):
    return {d: o[key] for d, o in walk(payload)
            if d and isinstance(o.get(key), (int, float)) and o[key] > 0}

def mean(values, days, digits=0):
    v = [values[d] for d in days if d in values]
    return round(sum(v) / len(v), digits) if v else None

today = datetime.now(ZoneInfo("Asia/Jakarta")).date()
start = today - timedelta(days=today.weekday() + 49)
days = [start + timedelta(days=i) for i in range((today - start).days + 1)]

with PersonalApiAuthenticator() as auth:
    token = auth.obtain_token(os.environ["GARMIN_PERSONAL_API_KEY"])
sleep, hrv, rhr, stress = {}, {}, {}, {}
with GarminPersonalApiClient(token.access_token) as g:
    for i in range(0, len(days), 28):
        a, b = days[i], days[min(i + 27, len(days) - 1)]
        summary = call(g.get_daily_summaries, a, b)
        rhr.update(series(summary, "restingHeartRate"))
        stress.update(series(summary, "averageStressLevel"))
        daily_stress = call(g.get_daily_stress, a, b)
        stress.update(series(daily_stress, "overallStressLevel"))
        hrv.update(series(call(g.get_daily_hrv_summaries, a, b), "lastNightAvg"))
    for d in days:
        s = series(call(g.get_daily_sleep, d), "sleepTimeSeconds")
        if s:
            sleep[d.isoformat()] = max(s.values()) / 3600
    heart = {}
    for d in days:
        heart = call(g.get_daily_heart_rate, d)
        r = series(heart, "restingHeartRate")
        if r:
            rhr[d.isoformat()] = max(r.values())
    found = call(g.search_activities, start_date=start, end_date=today, limit=200)

runs = [o for _, o in walk(found)
        if "running" in str((o.get("activityType") or {}) if isinstance(o.get("activityType"), dict) else "")]
weeks = []
for n in range(8):
    wd = [(start + timedelta(days=7 * n + i)).isoformat() for i in range(7)]
    wr = [r for r in runs if str(r.get("startTimeLocal", ""))[:10] in wd]
    weeks.append({"week": wd[0], "runs": len(wr),
                  "km": round(sum(r.get("distance") or 0 for r in wr) / 1000, 1),
                  "sleep": mean(sleep, wd, 1), "hrv": mean(hrv, wd),
                  "rhr": mean(rhr, wd), "stress": mean(stress, wd)})

# Logs of a public repo are public: print names only, never values.
for name, v in [("sleep", sleep), ("hrv", hrv), ("resting HR", rhr), ("stress", stress), ("runs", runs)]:
    print(name, "ok" if v else "EMPTY")
# If something is still missing, list the field names Garmin sent (names only).
def names(x):
    return sorted({k for _, o in walk(x) for k in o if k.isidentifier()})
if not rhr:
    print("heart fields:", names(heart))
if not stress:
    print("stress fields:", names(daily_stress))
if not (sleep or hrv or rhr or stress or runs):
    raise SystemExit("No data read; keeping the last published page.")
with open("data.json", "w") as f:
    json.dump({"updated": today.isoformat(), "weeks": weeks}, f)
