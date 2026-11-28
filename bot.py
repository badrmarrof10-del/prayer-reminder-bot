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


ADHAN_BASE = "https://archive.org/download/adhanclock-qurancube/Adhan%20Clock%20-%20Quran%20Cube%20-%20Final/"
MUEZZINS = {  # key: (Arabic name, normal adhan file, fajr adhan file or None)
    "mishary": ("مشاري العفاسي", "Adhan%203%20-%20Mishary%20Al%20Afasy.mp3", "Fajr%201%20-%20Mishary%20.mp3"),
    "makkah": ("الحرم المكي (الشيخ علي ملا)", "Adhan%201%20-%20Makkah%20-%20Sheikh%20Ali%20Mulla%20-%20High%20Q.mp3", "Fajr%203%20-%20Makkah%20QC.mp3"),
    "madina": ("الحرم المدني", "Adhan%2010%20-%20Madina%20.mp3", None),
    "shahat": ("حسين شحات", "Adhan%2013%20-%20Hussain%20shahat.mp3", None),
    "khoja": ("أحمد خوجة", "Adhan%2014%20-%20Ahmad%20Khoja.mp3", None),
}
DEFAULT_MUEZZIN = "mishary"
QURAN_API = os.environ.get("QURAN_API", "https://api.alquran.cloud")
QURAN_AUDIO = "https://cdn.islamic.network/quran/audio-surah/128/ar.alafasy/{n}.mp3"
MAX_URL_FILE = 20 * 1024 * 1024
ADHKAR_WINDOW_MIN = 90
ATTRIB = "المصدر: قاعدة بيانات أذكار الصباح والمساء (Seen-Arabic، رخصة MIT) المأخوذة من حصن المسلم."
HERE = os.path.dirname(os.path.abspath(__file__))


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


def head_size(url):
    try:
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=20) as r:
            return int(r.headers.get("Content-Length", "0"))
    except Exception:
        return 0


def send_audio(s, chat, key, url, caption="", title="", performer=""):
    """Send audio by cached file_id, else by URL (Telegram fetches), else download and upload."""
    files = s.setdefault("files", {})
    params = dict(chat_id=chat, caption=caption, title=title, performer=performer)
    for src in ([files[key]] if key in files else []) + [url]:
        r = tg("sendAudio", audio=src, **params)
        if r and r.get("ok"):
            fid = (r["result"].get("audio") or {}).get("file_id")
            if fid:
                files[key] = fid
            return True
    # fallback: download and upload (max 50 MB)
    try:
        with urllib.request.urlopen(url, timeout=60) as resp:
            blob = resp.read(50 * 1024 * 1024)
        b = "----pbot"
        parts = []
        for k, v in params.items():
            parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="audio"; filename="audio.mp3"\r\nContent-Type: audio/mpeg\r\n\r\n'.encode() + blob + f"\r\n--{b}--\r\n".encode())
        req = urllib.request.Request(f"{TG}/sendAudio", data=b"".join(parts), headers={"Content-Type": f"multipart/form-data; boundary={b}"})
        with urllib.request.urlopen(req, timeout=120) as r2:
            res = json.loads(r2.read().decode())
        if res.get("ok"):
            fid = (res["result"].get("audio") or {}).get("file_id")
            if fid:
                files[key] = fid
            return True
    except Exception as e:
        print("upload fallback failed", type(e).__name__, file=sys.stderr)
    return False


def load_adhkar():
    with open(os.path.join(HERE, "adhkar.json"), encoding="utf-8") as f:
        return json.load(f)


AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
COUNT_WORDS = {2: "مرتان", 3: "ثلاث مرات", 4: "أربع مرات", 7: "سبع مرات", 10: "عشر مرات", 100: "مائة مرة"}


def adhkar_messages(kind):
    """kind: 'm' morning or 'e' evening. Returns HTML messages (<=3500 chars each)."""
    import html
    head = "🌅 <b>أذكار الصباح</b>" if kind == "m" else "🌙 <b>أذكار المساء</b>"
    sep = "━━━━━━━━━━━━"
    want = (0, 1) if kind == "m" else (0, 2)
    items = [i for i in load_adhkar() if i["t"] in want]
    blocks = []
    for n, i in enumerate(items, 1):
        txt = html.escape(i["c"].strip())
        c = i["n"]
        rep = "🔁 <i>التكرار: " + (COUNT_WORDS.get(c, f"{c} مرة".translate(AR_DIGITS)) if c > 1 else "مرة واحدة") + "</i>"
        blocks.append(f"<b>({str(n).translate(AR_DIGITS)})</b>\n{txt}\n\n{rep}")
    msgs, cur = [], head + f"\n{sep}\n\n"
    for blk in blocks:
        piece = blk + f"\n\n{sep}\n\n"
        if len(cur) + len(piece) > 3500:
            msgs.append(cur.rstrip()); cur = ""
        cur += piece
    cur += "<i>" + html.escape(ATTRIB) + "</i>\n🤲 تقبل الله منا ومنكم"
    msgs.append(cur)
    return msgs


def surahs(s):
    if "surahs" not in s["cache"]:
        try:
            d = http(f"{QURAN_API}/v1/surah")["data"]
            s["cache"]["surahs"] = [[x["number"], x["name"], x["numberOfAyahs"]] for x in d]
        except Exception:
            return None
    return s["cache"]["surahs"]


def surah_kb(s, page):
    L = surahs(s)
    if not L:
        return None
    per = 18
    chunk = L[page * per:(page + 1) * per]
    rows = [[{"text": f"{n}. {name.replace('سُورَةُ', '').strip()}", "callback_data": f"qs:{n}"} for n, name, _ in chunk[i:i + 2]] for i in range(0, len(chunk), 2)]
    nav = []
    if page > 0:
        nav.append({"text": "◀ السابق", "callback_data": f"ql:{page - 1}"})
    if (page + 1) * per < len(L):
        nav.append({"text": "التالي ▶", "callback_data": f"ql:{page + 1}"})
    if nav:
        rows.append(nav)
    return {"inline_keyboard": rows}


def surah_chunks(s, n):
    """Split a surah's text into <=3500 char messages. Cached per run in memory only."""
    mem = s.setdefault("_mem", {})
    if n in mem:
        return mem[n]
    d = http(f"{QURAN_API}/v1/surah/{n}/quran-uthmani")["data"]
    out, cur = [], f"{d['name']}\n\n"
    for a in d["ayahs"]:
        t = a["text"].lstrip("\ufeff")
        if a["numberInSurah"] == 1 and n not in (1, 9) and t.startswith("بِسْمِ ٱللَّهِ"):
            t = t.replace("بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ", "", 1).strip()
            cur += "بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ\n"
        piece = f"{t} ﴿{a['numberInSurah']}﴾ "
        if len(cur) + len(piece) > 3500:
            out.append(cur.strip()); cur = ""
        cur += piece
    out.append(cur.strip())
    mem[n] = out
    return out


def load():
    try:
        with open(STATE) as f:
            s = json.load(f)
    except Exception:
        s = {}
    s.setdefault("offset", 0); s.setdefault("users", {}); s.setdefault("cache", {}); s.setdefault("files", {})
    return s


def save(s):
    tmp = STATE + ".tmp"
    s = {k: v for k, v in s.items() if not k.startswith("_")}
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
    s["cache"] = {k: v for k, v in s["cache"].items() if k.endswith(f"{day:%Y-%m-%d}") or k == "surahs"}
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


SUPPORT_URL = "https://t.me/fshgsshsshs"
OWNER_ID = int(os.environ.get("OWNER_ID", "6484574044"))
MAX_OWNER_MSGS = 5  # per user per day


def who(frm):
    name = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x) or "بدون اسم"
    return f"{name}" + (f" (@{frm['username']})" if frm.get("username") else "") + f" [id {frm['id']}]"

HELP = ("أهلاً بيك! 🌙 أنا بفكرك بمواعيد الصلاة في وقتها، وبعتلك الأذان والأذكار، وفيه القرآن كامل.\n\n"
        "/start القائمة الرئيسية\n/city غيّر المدينة\n/times مواعيد النهارده\n/adhkar أذكار الصباح والمساء\n"
        "/quran القرآن الكريم (قراءة وسماع)\n/settings الأذان والأذكار تشغيل وإيقاف\n/stop وقّف التذكيرات")


def menu_kb():
    return {"inline_keyboard": [
        [{"text": "🕌 مواعيد النهارده", "callback_data": "m:times"}, {"text": "📍 المدينة", "callback_data": "m:city"}],
        [{"text": "📿 الأذكار", "callback_data": "m:adhkar"}, {"text": "📖 القرآن", "callback_data": "m:quran"}],
        [{"text": "⚙ الإعدادات", "callback_data": "m:settings"}, {"text": "✉ رسالة لصاحب البوت", "callback_data": "m:owner"}],
        [{"text": "🤝 دعم صاحب البوت (تواصل)", "url": SUPPORT_URL}],
    ]}


def new_user():
    return {"city": DEFAULT_CITY, "active": True, "sent": {}, "adhan": True, "adhkar": True, "muezzin": DEFAULT_MUEZZIN}


def settings_kb(u):
    on = lambda v: "✅" if v else "❌"
    return {"inline_keyboard": [
        [{"text": f"{on(u.get('active'))} التذكير بالصلاة", "callback_data": "set:active"}],
        [{"text": f"{on(u.get('adhan', True))} صوت الأذان", "callback_data": "set:adhan"}],
        [{"text": f"{on(u.get('adhkar', True))} أذكار الصباح والمساء تلقائي", "callback_data": "set:adhkar"}],
        [{"text": "🔔 المؤذن: " + MUEZZINS.get(u.get("muezzin", DEFAULT_MUEZZIN), MUEZZINS[DEFAULT_MUEZZIN])[0], "callback_data": "m:muezzin"}],
    ]}


def muezzin_kb(cur):
    return {"inline_keyboard": [[{"text": ("✅ " if k == cur else "") + v[0], "callback_data": "mu:" + k}] for k, v in MUEZZINS.items()]}


def adhan_url(u, prayer):
    key = u.get("muezzin", DEFAULT_MUEZZIN)
    if key not in MUEZZINS:
        key = DEFAULT_MUEZZIN
    name, normal, fajr = MUEZZINS[key]
    f = fajr if (prayer == "Fajr" and fajr) else normal
    cache = f"adhan_{key}_{'fajr' if (prayer == 'Fajr' and fajr) else 'std'}"
    return ADHAN_BASE + f, cache, name


def adhkar_kb():
    return {"inline_keyboard": [[{"text": "🌅 أذكار الصباح", "callback_data": "ad:m"}, {"text": "🌙 أذكار المساء", "callback_data": "ad:e"}]]}


def send_adhkar(chat, kind, s):
    for t in adhkar_messages(kind):
        tg("sendMessage", chat_id=chat, text=t, parse_mode="HTML")


def quran_menu(chat, s, page=0, edit=None):
    kb = surah_kb(s, page)
    if not kb:
        tg("sendMessage", chat_id=chat, text="مش قادر أجيب قائمة السور دلوقتي، جرب كمان شوية.")
        return
    text = "📖 القرآن الكريم، اختار السورة:"
    if edit:
        tg("editMessageReplyMarkup", chat_id=chat, message_id=edit, reply_markup=kb)
    else:
        tg("sendMessage", chat_id=chat, text=text, reply_markup=kb)


def surah_actions(chat, s, n):
    L = surahs(s) or []
    name = next((x[1] for x in L if x[0] == n), f"سورة {n}")
    kb = {"inline_keyboard": [[{"text": "📖 قراءة", "callback_data": f"qt:{n}:0"}, {"text": "🎧 سماع (مشاري العفاسي)", "callback_data": f"qa:{n}"}],
                              [{"text": "◀ قائمة السور", "callback_data": "ql:0"}]]}
    tg("sendMessage", chat_id=chat, text=f"{name}\nتحب تقرأ ولا تسمع؟", reply_markup=kb)


def quran_read(chat, s, n, i):
    try:
        ch = surah_chunks(s, n)
    except Exception:
        tg("sendMessage", chat_id=chat, text="مش قادر أجيب نص السورة دلوقتي، جرب كمان شوية.")
        return
    i = max(0, min(i, len(ch) - 1))
    kb = None
    if i + 1 < len(ch):
        kb = {"inline_keyboard": [[{"text": f"التالي ▶ ({i + 2}/{len(ch)})", "callback_data": f"qt:{n}:{i + 1}"}]]}
    else:
        kb = {"inline_keyboard": [[{"text": "◀ قائمة السور", "callback_data": "ql:0"}]]}
    tg("sendMessage", chat_id=chat, text=ch[i] + ("\n\nالنص: القرآن الكريم برواية حفص (api.alquran.cloud)" if i == 0 else ""), reply_markup=kb)


def quran_listen(chat, s, n):
    url = QURAN_AUDIO.format(n=n)
    size = head_size(url)
    L = surahs(s) or []
    name = next((x[1] for x in L if x[0] == n), f"سورة {n}")
    if 0 < size <= MAX_URL_FILE:
        if send_audio(s, chat, f"q{n}", url, caption="تلاوة مشاري العفاسي (cdn.islamic.network)", title=name, performer="مشاري العفاسي"):
            return
    kb = {"inline_keyboard": [[{"text": "🎧 افتح التلاوة", "url": url}]]}
    tg("sendMessage", chat_id=chat, text=f"{name}\nالسورة طويلة والتليجرام مبيرفعش ملفات كبيرة من بوت، افتحها من الزر:", reply_markup=kb)


def handle(s, upd, now):
    if "callback_query" in upd:
        q = upd["callback_query"]; uid = str(q["from"]["id"]); data = q.get("data", "")
        tg("answerCallbackQuery", callback_query_id=q["id"])
        chat = q["message"]["chat"]["id"]; mid = q["message"]["message_id"]
        u = s["users"].get(uid)
        if data.startswith("city:") and data[5:] in CITIES:
            u = s["users"].setdefault(uid, new_user())
            u["city"] = data[5:]; u["active"] = True
            tg("sendMessage", chat_id=chat, text=f"تمام ✅ المدينة: {CITIES[u['city']][0]}. هفكرك بكل صلاة في ميعادها.\n\n" + day_text(s, u["city"], now), reply_markup=menu_kb())
        elif data == "m:times":
            tg("sendMessage", chat_id=chat, text=day_text(s, (u or {}).get("city", DEFAULT_CITY), now))
        elif data == "m:city":
            tg("sendMessage", chat_id=chat, text="اختار مدينتك:", reply_markup=city_kb())
        elif data == "m:adhkar":
            tg("sendMessage", chat_id=chat, text="اختار:", reply_markup=adhkar_kb())
        elif data == "m:quran":
            quran_menu(chat, s)
        elif data == "m:owner":
            u = s["users"].setdefault(uid, new_user())
            u["await_msg"] = True
            tg("sendMessage", chat_id=chat, text="✉ اكتب رسالتك دلوقتي وهوصلها لصاحب البوت. (لو غيرت رأيك ابعت /cancel)")
        elif data == "m:muezzin":
            u = s["users"].setdefault(uid, new_user())
            tg("sendMessage", chat_id=chat, text="🔔 اختار المؤذن (هتسمع عينة قصيرة):", reply_markup=muezzin_kb(u.get("muezzin", DEFAULT_MUEZZIN)))
        elif data.startswith("mu:") and data[3:] in MUEZZINS:
            u = s["users"].setdefault(uid, new_user())
            u["muezzin"] = data[3:]
            tg("editMessageReplyMarkup", chat_id=chat, message_id=mid, reply_markup=muezzin_kb(u["muezzin"]))
            url, ck, name = adhan_url(u, "Dhuhr")
            send_audio(s, chat, ck, url, caption=f"تمام ✅ المؤذن: {name}", title="أذان " + name, performer=name)
        elif data == "m:settings":
            u = s["users"].setdefault(uid, new_user())
            tg("sendMessage", chat_id=chat, text="⚙ الإعدادات:", reply_markup=settings_kb(u))
        elif data.startswith("set:") and data[4:] in ("active", "adhan", "adhkar"):
            u = s["users"].setdefault(uid, new_user())
            k = data[4:]; u[k] = not u.get(k, True)
            tg("editMessageReplyMarkup", chat_id=chat, message_id=mid, reply_markup=settings_kb(u))
        elif data in ("ad:m", "ad:e"):
            send_adhkar(chat, data[3], s)
        elif data.startswith("ql:") and data[3:].isdigit():
            quran_menu(chat, s, int(data[3:]), edit=mid)
        elif data.startswith("qs:") and data[3:].isdigit() and 1 <= int(data[3:]) <= 114:
            surah_actions(chat, s, int(data[3:]))
        elif data.startswith("qt:"):
            try:
                _, n, i = data.split(":"); n = int(n); i = int(i)
                if 1 <= n <= 114:
                    quran_read(chat, s, n, i)
            except ValueError:
                pass
        elif data.startswith("qa:") and data[3:].isdigit() and 1 <= int(data[3:]) <= 114:
            quran_listen(chat, s, int(data[3:]))
        return
    m = upd.get("message")
    if not m or "text" not in m:
        return
    chat = m["chat"]["id"]; uid = str(m["from"]["id"]); cmd = m["text"].strip().split()[0].split("@")[0].lower()
    u = s["users"].get(uid)
    if u and u.get("await_msg") and not m["text"].startswith("/"):
        u["await_msg"] = False
        today = f"{now:%Y-%m-%d}"
        cnt = u.get("owner_msgs", {})
        n = cnt.get(today, 0) if isinstance(cnt, dict) else 0
        if n >= MAX_OWNER_MSGS:
            tg("sendMessage", chat_id=chat, text="وصلت للحد اليومي للرسائل، جرب بكرة 🤍")
        else:
            u["owner_msgs"] = {today: n + 1}
            tg("sendMessage", chat_id=OWNER_ID, text="📩 رسالة من " + who(m["from"]) + ":\n\n" + m["text"][:3000])
            tg("sendMessage", chat_id=chat, text="وصلت رسالتك لصاحب البوت ✅")
        return
    if cmd == "/cancel":
        if u:
            u["await_msg"] = False
        tg("sendMessage", chat_id=chat, text="تمام، اتلغت.")
    elif cmd == "/start":
        if not u:
            u = s["users"][uid] = new_user()
            if int(uid) != OWNER_ID:
                tg("sendMessage", chat_id=OWNER_ID, text="🔔 مشترك جديد في بوت الصلاة: " + who(m["from"]) + f"\nإجمالي المشتركين: {len(s['users'])}")
        u["active"] = True
        tg("sendMessage", chat_id=chat, text=HELP + f"\n\nالمدينة دلوقتي: {CITIES[u['city']][0]} (تقدر تغيرها بـ /city)\n\n" + day_text(s, u["city"], now), reply_markup=menu_kb())
    elif cmd == "/city":
        tg("sendMessage", chat_id=chat, text="اختار مدينتك:", reply_markup=city_kb())
    elif cmd == "/times":
        tg("sendMessage", chat_id=chat, text=day_text(s, (u or {}).get("city", DEFAULT_CITY), now))
    elif cmd == "/adhkar":
        tg("sendMessage", chat_id=chat, text="اختار:", reply_markup=adhkar_kb())
    elif cmd == "/quran":
        quran_menu(chat, s)
    elif cmd == "/settings":
        u = s["users"].setdefault(uid, new_user())
        tg("sendMessage", chat_id=chat, text="⚙ الإعدادات:", reply_markup=settings_kb(u))
    elif cmd == "/stop" :
        if u:
            u["active"] = False
        tg("sendMessage", chat_id=chat, text="وقفت التذكيرات. ابعت /start لما تحب ترجع. 🤍")
    else:
        tg("sendMessage", chat_id=chat, text=HELP, reply_markup=menu_kb())


def remind(s, now):
    today = f"{now:%Y-%m-%d}"
    for uid, u in s["users"].items():
        if not u.get("active"):
            continue
        t = timings(s, u["city"], now)
        if not t:
            continue
        u["sent"] = {k: v for k, v in u.get("sent", {}).items() if k.startswith(today)}
        city_ar = CITIES[u["city"]][0]
        for p, ar in PRAYERS:
            k = f"{today}|{p}"
            if k in u["sent"]:
                continue
            h, mi = map(int, t[p].split(":"))
            at = now.replace(hour=h, minute=mi, second=0, microsecond=0)
            if at <= now <= at + timedelta(minutes=GRACE_MIN):
                r = tg("sendMessage", chat_id=int(uid), text=f"🕌 حان الآن موعد صلاة {ar} ({t[p]}) في {city_ar}.\nقوم صلّي وربنا يتقبل منك 🤍")
                if r and r.get("ok"):
                    u["sent"][k] = 1
                    if u.get("adhan", True):
                        url, ck, mname = adhan_url(u, p)
                        send_audio(s, int(uid), ck, url, caption=f"الأذان ({mname})", title="أذان " + ar, performer=mname)
        if u.get("adhkar", True):
            for kind, base, tag in (("m", "Fajr", "adhkar_m"), ("e", "Asr", "adhkar_e")):
                k = f"{today}|{tag}"
                if k in u["sent"]:
                    continue
                h, mi = map(int, t[base].split(":"))
                at = now.replace(hour=h, minute=mi, second=0, microsecond=0) + timedelta(minutes=30 if kind == "m" else 10)
                if at <= now <= at + timedelta(minutes=ADHKAR_WINDOW_MIN):
                    u["sent"][k] = 1
                    send_adhkar(int(uid), kind, s)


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
