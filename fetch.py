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

def names(x):
    return sorted({k for _, o in walk(x) for k in o if k.isidentifier()})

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
    maxhr = {}
    for d in days:
        heart = call(g.get_daily_heart_rate, d)
        top = series(heart, "maxHeartRate")
        if top:
            maxhr[d.isoformat()] = max(top.values())
        r = series(heart, "restingHeartRate")
        if r:
            rhr[d.isoformat()] = max(r.values())
    found = call(g.search_activities, start_date=start, end_date=today, limit=200)

runs = [o for _, o in walk(found)
        if "running" in str((o.get("activityType") or {}) if isinstance(o.get("activityType"), dict) else "")]
lifts = [o for _, o in walk(found) if isinstance(o.get("activityType"), dict)
         and "strength" in str(o["activityType"])]
weeks = []
for n in range(8):
    wd = [(start + timedelta(days=7 * n + i)).isoformat() for i in range(7)]
    wr = [r for r in runs if str(r.get("startTimeLocal", ""))[:10] in wd]
    dist = sum(r.get("distance") or 0 for r in wr) / 1000
    secs = sum(r.get("duration") or 0 for r in wr)
    weeks.append({"pace": round(secs / dist) if dist and secs else None,
                  "week": wd[0], "runs": len(wr),
                  "lifts": sum(str(x.get("startTimeLocal", ""))[:10] in wd for x in lifts),
                  "km": round(sum(r.get("distance") or 0 for r in wr) / 1000, 1),
                  "sleep": mean(sleep, wd, 1), "hrv": mean(hrv, wd),
                  "rhr": mean(rhr, wd),
                  "maxhr": max((maxhr[d] for d in wd if d in maxhr), default=None), "stress": mean(stress, wd)})

# Next-run guide: last 28 days only.
since = (today - timedelta(days=27)).isoformat()
recent = [r for r in runs if str(r.get("startTimeLocal", ""))[:10] >= since
          and (r.get("distance") or 0) >= 1000]
easy = sorted(r["duration"] / (r["distance"] / 1000) for r in recent
              if r.get("duration") and 0 < (r.get("averageHR") or 0) <= 146)
plan = {"longest": round(max((r["distance"] for r in recent), default=0) / 1000, 1),
        "easyPace": round(easy[len(easy) // 2]) if easy else None}
print("easy pace", "ok" if easy else "EMPTY")

# Latest runs: date, distance, time and average heart rate only.
latest = sorted(runs, key=lambda r: str(r.get("startTimeLocal", "")), reverse=True)[:10]
runs_list = [{"date": str(r.get("startTimeLocal", ""))[:10],
              "km": round((r.get("distance") or 0) / 1000, 1),
              "sec": round(r.get("duration") or 0), "hr": r.get("averageHR"),
              "vo2": r.get("vO2MaxValue")} for r in latest]

# Extra boxes. A failing endpoint leaves its own box empty, not the whole page.
def safe(fn, *args):
    try:
        return call(fn, *args)
    except Exception as e:
        print(fn.__name__, "unavailable:", type(e).__name__)
        return {}

yday = today - timedelta(days=1)
with GarminPersonalApiClient(token.access_token) as g:
    steps_raw = [safe(g.get_daily_steps, days[i], days[min(i + 27, len(days) - 1)]) for i in range(0, len(days), 28)]
    bb_raw = safe(g.get_daily_body_battery, today - timedelta(days=6), today)
    vo2_raw = [safe(g.get_daily_vo2_max, days[i], days[min(i + 27, len(days) - 1)]) for i in range(0, len(days), 28)]
    age_raw = safe(g.get_fitness_age, today)
    hr_raw = safe(g.get_daily_heart_rate, yday)
    night_raw = safe(g.get_daily_sleep, today)

def last(payload, key):
    v = series(payload, key)
    return v[max(v)] if v else None

steps_v, goal_v = series(steps_raw, "totalSteps"), series(steps_raw, "stepGoal")
steps = [{"date": d, "steps": steps_v[d], "goal": goal_v.get(d)} for d in sorted(steps_v)]
battery = []
for _, o in walk(bb_raw):
    pts = [p[1] if isinstance(p[1], (int, float)) else p[2]
           for p in o.get("bodyBatteryValuesArray") or [] if len(p) > 1]
    pts = [p for p in pts if isinstance(p, (int, float))]
    if pts:
        battery.append({"date": o.get("date") or o.get("calendarDate"), "high": max(pts), "low": min(pts)})
vo2 = series(vo2_raw, "vo2MaxValue")
for i, wk in enumerate(weeks):
    wd = [(start + timedelta(days=7 * i + n)).isoformat() for n in range(7)]
    wk["vo2"] = mean(vo2, wd)
    wk["load"] = round(sum(r.get("activityTrainingLoad") or 0 for _, r in walk(found)
                           if str(r.get("startTimeLocal", ""))[:10] in wd))
buckets = [[] for _ in range(48)]
for _, o in walk(hr_raw):
    for p in o.get("heartRateValues") or []:
        if p[1]:
            buckets[int((p[0] / 1000 + 7 * 3600) % 86400 // 1800)].append(p[1])
night = {}
for _, o in walk(night_raw):
    if o.get("deepSleepSeconds") is not None:
        night = {k: round((o.get(k + "SleepSeconds") or 0) / 3600, 1) for k in ["deep", "light", "rem"]}
        night["awake"] = round((o.get("awakeSleepSeconds") or 0) / 3600, 1)
        night["score"] = ((o.get("sleepScores") or {}).get("overall") or {}).get("value")
        break
extra = {"steps": steps[-7:], "battery": battery[-7:], "night": night,
         "fitnessAge": next((round(o["fitnessAge"]) for _, o in walk(age_raw) if o.get("fitnessAge")), None),
         "hr": {"date": yday.isoformat(), "values": [round(sum(b) / len(b)) if b else None for b in buckets]},
         "nights": [{"date": d.isoformat(), "h": round(sleep[d.isoformat()], 1)} for d in days[-7:] if d.isoformat() in sleep]}
for name, v in [("steps", steps), ("body battery", battery), ("VO2 max", vo2), ("fitness age", extra["fitnessAge"]),
                ("heart timeline", any(buckets)), ("sleep stages", night)]:
    print(name, "ok" if v else "EMPTY")
for name, raw, v in [("steps", steps_raw, steps), ("battery", bb_raw, battery), ("vo2", vo2_raw, vo2)]:
    if not v:
        print(name, "fields:", names(raw))

# One record per day, for the date search on the page.
daily = {}
for d in (x.isoformat() for x in days):
    day_runs = [r for r in runs if str(r.get("startTimeLocal", ""))[:10] == d]
    rec = {"sleep": round(sleep[d], 1) if d in sleep else None, "hrv": hrv.get(d),
           "rhr": rhr.get(d), "maxhr": maxhr.get(d), "stress": stress.get(d),
           "steps": steps_v.get(d),
           "battery": next((b["high"] for b in battery if b["date"] == d), None),
           "lifts": sum(str(x.get("startTimeLocal", ""))[:10] == d for x in lifts) or None,
           "load": round(sum(r.get("activityTrainingLoad") or 0 for _, r in walk(found)
                             if str(r.get("startTimeLocal", ""))[:10] == d)) or None,
           "runs": [{"km": round((r.get("distance") or 0) / 1000, 1),
                     "sec": round(r.get("duration") or 0), "hr": r.get("averageHR")}
                    for r in day_runs] or None}
    daily[d] = {k: v for k, v in rec.items() if v is not None}
extra["daily"] = daily

def first(payload, key):
    return next((o[key] for _, o in walk(payload) if o.get(key) is not None), None)

with GarminPersonalApiClient(token.access_token) as g:
    hrv_day = safe(g.get_daily_hrv, today)
nap, need = first(night_raw, "napTimeSeconds"), first(night_raw, "sleepNeed")
extra["status"] = {"hrv": first(hrv_day.get("hrvSummary") if isinstance(hrv_day, dict) else {}, "status"),
                   "resp": first(night_raw, "averageRespirationValue"),
                   "nap": round(nap / 60) if nap is not None else None,
                   "need": need.get("actual") if isinstance(need, dict) else None}
for wk in weeks:
    wd = [(date.fromisoformat(wk["week"]) + timedelta(days=n)).isoformat() for n in range(7)]
    wk["kcal"] = round(sum(r.get("calories") or 0 for _, r in walk(found)
                           if str(r.get("startTimeLocal", ""))[:10] in wd))
for name, v in extra["status"].items():
    print("status", name, "ok" if v is not None else "EMPTY")

# Latest run and latest strength session for the Home page.
def route_of(activity_id):
    """Shape of the route only: no coordinates, first and last 300 m removed."""
    try:
        import io, math, subprocess, sys, zipfile
        try:
            import fitdecode
        except ImportError:
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", "fitdecode==0.10.0"], check=True)
            import fitdecode
        with GarminPersonalApiClient(token.access_token) as g:
            data = call(g.download_activity, activity_id)
        if data[:2] == b"PK":
            z = zipfile.ZipFile(io.BytesIO(data))
            data = z.read(next(n for n in z.namelist() if n.lower().endswith(".fit")))
        pts = []
        with fitdecode.FitReader(io.BytesIO(data)) as fit:
            for m in fit:
                if isinstance(m, fitdecode.FitDataMessage) and m.name == "record":
                    p = [m.get_value(k, fallback=None) for k in ("position_lat", "position_long", "distance")]
                    if None not in p:
                        pts.append(p)
        total = max((p[2] for p in pts), default=0)
        pts = [p for p in pts if 300 <= p[2] <= total - 300]
        if len(pts) < 10:
            return []
        k = math.cos(math.radians(pts[0][0] * 180 / 2 ** 31))
        xs, ys = [p[1] * k for p in pts], [-p[0] for p in pts]
        size = max(max(xs) - min(xs), max(ys) - min(ys)) or 1
        step = max(1, len(pts) // 150)
        return [[round((x - min(xs)) / size * 100, 1), round((y - min(ys)) / size * 100, 1)]
                for x, y in zip(xs[::step], ys[::step])]
    except Exception as e:
        print("route unavailable:", type(e).__name__)
        return []

def session(a):
    return {"date": str(a.get("startTimeLocal", ""))[:10], "sec": round(a.get("duration") or 0),
            "hr": a.get("averageHR"), "maxhr": a.get("maxHR"), "kcal": a.get("calories")}

if latest:
    a = latest[0]
    extra["lastRun"] = {**session(a), "km": round((a.get("distance") or 0) / 1000, 2),
                        "cadence": a.get("averageRunningCadenceInStepsPerMinute"),
                        "climb": a.get("elevationGain"),
                        "route": route_of(a["activityId"]) if a.get("activityId") else []}
if lifts:
    a = max(lifts, key=lambda r: str(r.get("startTimeLocal", "")))
    cats = {str(s.get("category")) for s in a.get("summarizedExerciseSets") or []}
    upper = cats & {"PULL_UP", "PUSH_UP", "ROW", "CURL", "BENCH_PRESS", "SHOULDER_PRESS", "LATERAL_RAISE", "TRICEPS_EXTENSION"}
    lower = cats & {"SQUAT", "LUNGE", "DEADLIFT", "CALF_RAISE", "HIP_RAISE"}
    extra["lastLift"] = {**session(a), "sets": a.get("totalSets"), "reps": a.get("totalReps"),
                         "focus": "Full body" if upper and lower else "Upper body" if upper
                         else "Lower body" if lower else None,
                         "moves": sorted(c.replace("_", " ").title() for c in upper | lower)}
print("route", "ok" if extra.get("lastRun", {}).get("route") else "EMPTY")
print("strength session", "ok" if extra.get("lastLift") else "EMPTY")

# Seconds in each heart rate zone, runs and strength, last 28 days.
since = (today - timedelta(days=27)).isoformat()
extra["zones"] = [round(sum(x.get(f"hrTimeInZone_{z}") or 0 for x in runs + lifts
                            if str(x.get("startTimeLocal", ""))[:10] >= since)) for z in range(1, 6)]
print("heart zones", "ok" if any(extra["zones"]) else "EMPTY")

# Logs of a public repo are public: print names only, never values.
for name, v in [("sleep", sleep), ("hrv", hrv), ("resting HR", rhr), ("stress", stress), ("max HR", maxhr), ("runs", runs)]:
    print(name, "ok" if v else "EMPTY")
# If something is still missing, list the field names Garmin sent (names only).
if not rhr:
    print("heart fields:", names(heart))
if not stress:
    print("stress fields:", names(daily_stress))
if not (sleep or hrv or rhr or stress or runs):
    raise SystemExit("No data read; keeping the last published page.")
with open("data.json", "w") as f:
    json.dump({"updated": today.isoformat(), "weeks": weeks, "plan": plan, "runsList": runs_list, **extra}, f)
