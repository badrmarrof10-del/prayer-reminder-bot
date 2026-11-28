#!/usr/bin/env python3
"""Prayer-time reminder Telegram bot. Stateless runner: state lives in state.json.
Run by GitHub Actions on a schedule. Needs env BOT_TOKEN. Optional: TG_API, ALADHAN_API, RUN_SECONDS."""
import json, os, sys, time, urllib.request, urllib.parse
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TOKEN = os.environ.get("BOT_TOKEN", "")
TG = os.environ.get("TG_API", "https://api.telegram.org") + "/bot" + TOKEN
ALADHAN = os.environ.get("ALADHAN_API", "https://api.aladhan.com")
RUN_SECONDS = int(os.environ.get("RUN_SECONDS", "270"))
STATE = os.environ.get("STATE_FILE", "state.json")
METHOD = 5  # Egyptian General Authority of Survey
GRACE_MIN = 20  # send a missed reminder if it is at most this late
PRAYERS = [("Fajr", "الفجر"), ("Dhuhr", "الظهر"), ("Asr", "العصر"), ("Maghrib", "المغرب"), ("Isha", "العشاء")]
CITIES = {  # key: (Arabic, Aladhan city, country)
    "cairo": ("القاهرة", "Cairo", "Egypt"), "giza": ("الجيزة", "Giza", "Egypt"),
    "alex": ("الإسكندرية", "Alexandria", "Egypt"), "tanta": ("طنطا", "Tanta", "Egypt"),
    "mansoura": ("المنصورة", "Mansoura", "Egypt"), "portsaid": ("بورسعيد", "Port Said", "Egypt"),
    "suez": ("السويس", "Suez", "Egypt"), "ismailia": ("الإسماعيلية", "Ismailia", "Egypt"),
    "zagazig": ("الزقازيق", "Zagazig", "Egypt"), "fayoum": ("الفيوم", "Faiyum", "Egypt"),
    "minya": ("المنيا", "Minya", "Egypt"), "asyut": ("أسيوط", "Asyut", "Egypt"),
    "luxor": ("الأقصر", "Luxor", "Egypt"), "aswan": ("أسوان", "Aswan", "Egypt"),
    "hurghada": ("الغردقة", "Hurghada", "Egypt"), "mecca": ("مكة", "Mecca", "Saudi Arabia"),
}
DEFAULT_CITY = "cairo"
TZ = ZoneInfo("Africa/Cairo")


def http(url, data=None, timeout=40):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def tg(method, **params):
    try:
        return http(f"{TG}/{method}", params, timeout=params.get("timeout", 0) + 20)
    except Exception as e:
        print("telegram error", method, type(e).__name__, str(e)[:100].replace(TOKEN, "***"), file=sys.stderr)
        return None


def load():
    try:
        with open(STATE) as f:
            s = json.load(f)
    except Exception:
        s = {}
    s.setdefault("offset", 0); s.setdefault("users", {}); s.setdefault("cache", {})
    return s


def save(s):
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, STATE)


def timings(s, city, day):
    key = f"{city}|{day:%Y-%m-%d}"
    if key in s["cache"]:
        return s["cache"][key]
    _, name, country = CITIES[city]
    url = f"{ALADHAN}/v1/timingsByCity/{day:%d-%m-%Y}?" + urllib.parse.urlencode(
        {"city": name, "country": country, "method": METHOD})
    try:
        t = http(url)["data"]["timings"]
    except Exception as e:
        print("aladhan error", type(e).__name__, file=sys.stderr)
        return None
    res = {p: t[p][:5] for p, _ in PRAYERS}
    s["cache"] = {k: v for k, v in s["cache"].items() if k.endswith(f"{day:%Y-%m-%d}")}
    s["cache"][key] = res
    return res


def city_kb():
    keys = list(CITIES)
    rows = [[{"text": CITIES[k][0], "callback_data": "city:" + k} for k in keys[i:i + 3]] for i in range(0, len(keys), 3)]
    return {"inline_keyboard": rows}


def day_text(s, city, now):
    t = timings(s, city, now)
    if not t:
        return "مش قادر أجيب المواعيد دلوقتي، جرب كمان شوية."
    lines = [f"🕌 مواعيد الصلاة النهارده في {CITIES[city][0]}:"]
    lines += [f"{ar}: {t[p]}" for p, ar in PRAYERS]
    return "\n".join(lines)


HELP = ("أهلاً بيك! 🌙 أنا بفكرك بمواعيد الصلاة في وقتها.\n\n"
        "/start اشترك في التذكيرات\n/city غيّر المدينة\n/times مواعيد النهارده\n/stop وقّف التذكيرات")


def handle(s, upd, now):
    if "callback_query" in upd:
        q = upd["callback_query"]; uid = str(q["from"]["id"]); data = q.get("data", "")
        tg("answerCallbackQuery", callback_query_id=q["id"])
        if data.startswith("city:") and data[5:] in CITIES:
            u = s["users"].setdefault(uid, {"city": DEFAULT_CITY, "active": True, "sent": {}})
            u["city"] = data[5:]; u["active"] = True
            tg("sendMessage", chat_id=q["message"]["chat"]["id"],
               text=f"تمام ✅ المدينة: {CITIES[u['city']][0]}. هفكرك بكل صلاة في ميعادها.\n\n" + day_text(s, u["city"], now))
        return
    m = upd.get("message")
    if not m or "text" not in m:
        return
    chat = m["chat"]["id"]; uid = str(m["from"]["id"]); cmd = m["text"].strip().split()[0].split("@")[0].lower()
    u = s["users"].get(uid)
    if cmd == "/start":
        if not u:
            u = s["users"][uid] = {"city": DEFAULT_CITY, "active": True, "sent": {}}
        u["active"] = True
        tg("sendMessage", chat_id=chat, text=HELP + f"\n\nالمدينة دلوقتي: {CITIES[u['city']][0]} (تقدر تغيرها بـ /city)\n\n" + day_text(s, u["city"], now))
    elif cmd == "/city":
        tg("sendMessage", chat_id=chat, text="اختار مدينتك:", reply_markup=city_kb())
    elif cmd == "/times":
        tg("sendMessage", chat_id=chat, text=day_text(s, (u or {}).get("city", DEFAULT_CITY), now))
    elif cmd == "/stop":
        if u:
            u["active"] = False
        tg("sendMessage", chat_id=chat, text="وقفت التذكيرات. ابعت /start لما تحب ترجع. 🤍")
    else:
        tg("sendMessage", chat_id=chat, text=HELP)


def remind(s, now):
    today = f"{now:%Y-%m-%d}"
    for uid, u in s["users"].items():
        if not u.get("active"):
            continue
        t = timings(s, u["city"], now)
        if not t:
            continue
        u["sent"] = {k: v for k, v in u.get("sent", {}).items() if k.startswith(today)}
        for p, ar in PRAYERS:
            k = f"{today}|{p}"
            if k in u["sent"]:
                continue
            h, mi = map(int, t[p].split(":"))
            at = now.replace(hour=h, minute=mi, second=0, microsecond=0)
            if at <= now <= at + timedelta(minutes=GRACE_MIN):
                r = tg("sendMessage", chat_id=int(uid), text=f"🕌 حان الآن موعد صلاة {ar} ({t[p]}) في {CITIES[u['city']][0]}.\nقوم صلّي وربنا يتقبل منك 🤍")
                if r and r.get("ok"):
                    u["sent"][k] = 1
                # on failure, retry on next loop while inside the grace window


def now_cairo():
    f = os.environ.get("FAKE_NOW")
    return datetime.fromisoformat(f).replace(tzinfo=TZ) if f else datetime.now(TZ)


def main():
    if not TOKEN:
        sys.exit("BOT_TOKEN missing")
    s = load(); end = time.time() + RUN_SECONDS; last_save = time.time()
    while True:
        now = now_cairo()
        wait = max(0, min(25, int(end - time.time())))
        r = tg("getUpdates", offset=s["offset"], timeout=wait, allowed_updates=["message", "callback_query"])
        now = now_cairo()
        for upd in (r or {}).get("result", []):
            s["offset"] = upd["update_id"] + 1
            try:
                handle(s, upd, now)
            except Exception as e:
                print("handle error", type(e).__name__, file=sys.stderr)
        remind(s, now)
        if time.time() - last_save > 60:
            save(s); last_save = time.time()
        if time.time() >= end:
            break
    save(s)


if __name__ == "__main__":
    main()
