# -*- coding: utf-8 -*-
"""Daily cloud render: every lesson with audio + frame and no video in the ready folder.
A video reaches the ready folder only after a duration/frames/audio check.
A failed lesson is written to _cloud_render_report.json in Drive and is not uploaded."""
import json, os, re, subprocess, sys, time, urllib.error, urllib.parse, urllib.request

ROOT = "הרב אבשלום שניידר - קול הלשון"
READY = "מוכן להעלאה ליוטיוב"
FRAMES = "פריימים מוכנים לעריכה מקומית"
STYLES = "_רקעים_לפי_סגנון"
LAYERS = "_רקעי_כיתוב_קטגוריה"
DEFAULT_BG = "_רקע_קבוע_ללולאה.mp4"
TRIAL = "_ניסיון רינדור בענן (לא להעלאה)"
REPORT = "_cloud_render_report.json"
HELD_PREFIX = "הוחזק"  # finished videos kept back on purpose
SKIP_CATEGORY = "קצר ולענין"
API = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
FOLDER = "application/vnd.google-apps.folder"
TRIM, TAIL, FPS = 4.0, 0.5, 15
MAX_ATTEMPTS = 2
WAITS = [15, 35, 70]  # at most 120s of waiting per request


class MissingAsset(Exception):
    pass


class BadOutput(Exception):
    pass


class DriveBusy(Exception):
    pass


def safe(name):
    return re.sub(r'[\\/:*?"<>|]', "_", name)[:80]


# same map as render_local.py, keys normalised with safe() so names with gershayim match
STYLE_BY_CATEGORY = {safe(k): v for k, v in {
    'ספר דעת תבונות לרמח"ל': 'sunset', 'ועדים במצוות הבטחון': 'sky', 'י"ג עיקרי האמונה': 'clouds',
    'ועדים עבודת התפילה': 'beach', 'אורחות צדיקים': 'ocean', 'בין המיצרים - כללי': 'mountains',
    'דרך השם': 'nature', 'בנין דעת חיבור פנימי לתורה ומצוות': 'desert', 'ראש  השנה': 'stars',
    'הכנה לחג הפסח': 'sunset', 'מ"ח קניני תורה ועדים תשפ"ו': 'sky', 'הכנה לחג השבועות': 'clouds',
    'אלול': 'beach', 'להב מפיו יצא חיזוקים יומיים קצרים': 'ocean',
    'ועדים יקרת התורה בעקבתא דמשיחא': 'mountains', 'שיעורי נשים ונערות': 'nature', 'פורים': 'desert',
    "לשם שבו ואחלמה-הקדמות ושערים שער א'": 'stars', 'מסילת ישרים': 'sunset', 'שיחות חיזוק': 'sky',
    'בגלות הערב רב תשפ"ו': 'clouds', 'יום הכפורים': 'beach', 'ועדים והשבות אל לבבך': 'ocean',
    'דורשי יחודך מילים וניגונים': 'mountains', 'בטחון למעשה ממש - נסיון הפרנסה לאברכים': 'nature',
    'תשובה בלי מיתוסים למעיישה ממש': 'desert', 'פרשת השבוע': 'stars', 'חנוכה': 'sunset',
    'ל"ג בעומר': 'sky', 'כללי': 'clouds'}.items()}

# categories that never had a moving layer or a style of their own (checked in Drive 27/12/2026)
PLAIN = {safe(k) for k in (
    'שמונה פרקים לרמב"ם', 'וישח איש פרקים להבנת ירידת הדורות ועצות נפלאות להתמודד', 'נפש החיים',
    'להיות בן של אדם', 'לא רק להגיד תהלים', "סוכות-הו''ר-שמח''ת", 'ספר הכוזרי',
    'לימוד המוסר גישמעק הדרכה למעשה', 'שעורים בספרי רמח"ל', 'מועדי השנה',
    'הרב אבשלום שניידר - מכון להב מפיו יצא')}


def resolve_assets(category, movs, bgs):
    """(background file, layer file or None). Raises when something that should exist is missing."""
    key = safe(category)
    if key in PLAIN:
        return DEFAULT_BG, (key + ".mov" if key in movs else None)
    if key not in STYLE_BY_CATEGORY:
        raise MissingAsset("new category without a background and layer decision")
    if key not in movs:
        raise MissingAsset("moving title layer is missing")
    bg = STYLE_BY_CATEGORY[key] + ".mp4"
    if bg not in bgs:
        raise MissingAsset("background %s is missing" % bg)
    return bg, key + ".mov"


def plan(frames, done, report, limit):
    by_lesson, skip = {}, set()
    for f in frames:
        key = safe(f["category"])
        if SKIP_CATEGORY in key:
            skip.add(f["lesson"])
        old = by_lesson.get(f["lesson"])
        # old lessons have a frame in two folders: prefer the one with its own style
        if old is None or (safe(old["category"]) not in STYLE_BY_CATEGORY and key in STYLE_BY_CATEGORY):
            by_lesson[f["lesson"]] = f

    def gave_up(i):
        if report.get(i, {}).get("status") == "hold":  # waits for a person's decision
            return True
        return report.get(i, {}).get("attempts", 0) >= MAX_ATTEMPTS and report[i].get("status") == "failed"
    return [f for i, f in by_lesson.items() if i not in skip and i not in done and not gave_up(i)][:limit]


def check_output(seconds, frames, width, height, has_sound, expected):
    if abs(seconds - expected) > 0.5:
        raise BadOutput("duration %.2f, expected %.2f" % (seconds, expected))
    if abs(frames - expected * FPS) > 5:
        raise BadOutput("frames %d, expected %d" % (frames, round(expected * FPS)))
    if (width, height) != (1600, 900):
        raise BadOutput("size %dx%d" % (width, height))
    if not has_sound:
        raise BadOutput("no sound")


def ulopen(req, timeout=300, opener=urllib.request.urlopen, sleep=time.sleep):
    for attempt in range(len(WAITS) + 1):
        try:
            return opener(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            body = e.read()
            if not (e.code == 429 or (e.code == 403 and b"ateLimitExceeded" in body)):
                raise
            if attempt == len(WAITS):
                raise DriveBusy("Drive rate limit, gave up after %d tries" % (attempt + 1))
            print("drive rate limit (HTTP %d), waiting %ds" % (e.code, WAITS[attempt]), flush=True)
            sleep(WAITS[attempt])


class Drive:
    def __init__(self):
        body = urllib.parse.urlencode({"client_id": os.environ["DCID"], "client_secret": os.environ["DCSEC"],
                                       "refresh_token": os.environ["DRTOK"], "grant_type": "refresh_token"}).encode()
        self.body, self.born = body, 0

    def head(self, **more):
        if time.time() - self.born > 2400:  # token lives 60 minutes, a run can be longer
            r = json.load(ulopen(urllib.request.Request("https://oauth2.googleapis.com/token", self.body)))
            self.token, self.born = r["access_token"], time.time()
        return dict({"Authorization": "Bearer " + self.token}, **more)

    def query(self, q):
        out, tok = [], None
        while True:
            p = {"q": q + " and trashed=false", "pageSize": "1000", "fields": "nextPageToken,files(id,name,mimeType,size,parents)"}
            if tok:
                p["pageToken"] = tok
            r = json.load(ulopen(urllib.request.Request(API + "?" + urllib.parse.urlencode(p), headers=self.head())))
            out += r["files"]
            tok = r.get("nextPageToken")
            if not tok:
                return out

    def kids(self, *ids):
        """children of many folders in few calls (one call per folder is what hit the rate limit)"""
        out = []
        for i in range(0, len(ids), 15):
            out += self.query("(" + " or ".join("'%s' in parents" % x for x in ids[i:i + 15]) + ")")
        return out

    def read_json(self, f):
        return json.load(ulopen(urllib.request.Request("%s/%s?alt=media" % (API, f["id"]), headers=self.head()))) if f else {}

    def get(self, f, path):
        with ulopen(urllib.request.Request("%s/%s?alt=media" % (API, f["id"]), headers=self.head())) as r, open(path, "wb") as o:
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                o.write(b)
        if os.path.getsize(path) != int(f["size"]):
            raise BadOutput("incomplete download")

    def session(self, url, meta, method):
        return ulopen(urllib.request.Request(url, json.dumps(meta).encode(), self.head(
            **{"Content-Type": "application/json; charset=UTF-8"}), method=method)).headers["Location"]

    def put(self, name, parent, path):
        """the file appears in the folder only when the whole upload is complete"""
        size = os.path.getsize(path)
        s = self.session(UPLOAD + "?uploadType=resumable&fields=id,size", {"name": name, "parents": [parent]}, "POST")
        with open(path, "rb") as fh:
            r = json.load(urllib.request.urlopen(urllib.request.Request(
                s, fh, {"Content-Length": str(size)}, method="PUT"), timeout=900))
        if int(r["size"]) != size:
            raise BadOutput("uploaded size differs")

    def save_report(self, f, root, data):
        body = json.dumps(data, ensure_ascii=False, indent=1).encode()
        s = (self.session("%s/%s?uploadType=resumable" % (UPLOAD, f["id"]), {}, "PATCH") if f else
             self.session(UPLOAD + "?uploadType=resumable", {"name": REPORT, "parents": [root]}, "POST"))
        return json.load(urllib.request.urlopen(urllib.request.Request(s, body, method="PUT"), timeout=120))


def lesson_id(name):
    m = re.search(r"\[(\d+)\]\.\w+$", name)
    return m.group(1) if m else None


def finished_folders(top):
    return [f["id"] for f in top if f["mimeType"] == FOLDER and (f["name"] == READY or f["name"].startswith(HELD_PREFIX))]


def one(files, name):
    f = next((x for x in files if x["name"] == name), None)
    if not f:
        raise MissingAsset("missing in Drive: " + name)
    return f


def probe(path):
    r = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
                                            "format=duration:stream=codec_type,width,height,nb_frames", "-of", "json", path]))
    v = next((s for s in r["streams"] if s["codec_type"] == "video"), {})
    return (float(r["format"]["duration"]), int(v.get("nb_frames", 0)), v.get("width", 0), v.get("height", 0),
            any(s["codec_type"] == "audio" for s in r["streams"]))


def ffmpeg(*a):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-nostdin", *a], check=True, timeout=7200)


def encode(layer, out):
    seconds = probe("a.mp3")[0] - TRIM + TAIL
    ffmpeg("-stream_loop", "-1", "-i", "bg.mp4", "-t", "%.1f" % (seconds + 5), "-an", "-c", "copy", "bgl.mp4")
    if layer:
        graph = ("[0:v]scale=1600:900,setsar=1,fps=15[bg];[2:v]format=rgba[catov];"
                 "[bg][catov]overlay=x=0:y='5*sin(2*PI*t/7)':format=auto[bg2];[1:v]format=rgba[datepill];"
                 "[bg2][datepill]overlay=0:0:format=auto[v]")
        extra = ["-stream_loop", "-1", "-i", "c.mov"]
    else:
        graph, extra = "[0:v]scale=1600:900,setsar=1,fps=15[bg];[bg][1:v]overlay=0:0[v]", []
    ffmpeg("-i", "bgl.mp4", "-loop", "1", "-i", "f.png", *extra, "-ss", "%.3f" % TRIM, "-i", "a.mp3",
           "-filter_complex", graph, "-map", "[v]", "-map", "%d:a" % (3 if layer else 2),
           "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
           "-t", "%.3f" % seconds, out)
    check_output(*probe(out), seconds)


def main():
    limit, dry = int(os.environ.get("LIMIT") or 5), os.environ.get("DRY_RUN") == "true"
    t0, d = time.time(), Drive()
    root = d.query("name='%s' and mimeType='%s'" % (ROOT, FOLDER))[0]["id"]
    top = d.kids(root)
    ready = one(top, READY)["id"]
    cats = {f["id"]: f["name"] for f in d.kids(one(top, FRAMES)["id"]) if f["mimeType"] == FOLDER}
    mp3s = {lesson_id(f["name"]): f for f in top if f["name"].lower().endswith(".mp3")}
    frames = [{"lesson": lesson_id(f["name"]), "category": cats[f["parents"][0]], "png": f}
              for f in d.kids(*cats) if f["name"].lower().endswith(".png") and lesson_id(f["name"]) in mp3s]
    frames = [f for f in frames if f["lesson"]]
    styles, layers = d.kids(one(top, STYLES)["id"]), d.kids(one(top, LAYERS)["id"])
    done = {lesson_id(f["name"]) for f in d.kids(*finished_folders(top))}
    rep_file = next((f for f in top if f["name"] == REPORT), None)
    report = d.read_json(rep_file)
    trial, dest = os.environ.get("TRIAL_LESSON") or "", ready
    if trial:  # full run of one lesson into the trial folder, never into the ready folder
        dest, todo = one(top, TRIAL)["id"], plan([f for f in frames if f["lesson"] == trial], set(), {}, 1)
    else:
        todo = plan(frames, done, report, limit)
    print("lessons with frame=%d, ready=%d, to render this run=%d, listing took %.0fs" % (
        len({f["lesson"] for f in frames}), len(done), len(todo), time.time() - t0), flush=True)
    ok = failed = 0
    for f in todo:
        i, t1 = f["lesson"], time.time()
        try:
            bg, layer = resolve_assets(f["category"], {x["name"][:-4] for x in layers if x["name"].endswith(".mov")},
                                       {x["name"] for x in styles})
            print("lesson %s: background=%s layer=%s" % (i, bg if bg != DEFAULT_BG else "default", bool(layer)), flush=True)
            if dry:
                continue
            d.get(mp3s[i], "a.mp3")
            d.get(f["png"], "f.png")
            d.get(one(top if bg == DEFAULT_BG else styles, bg), "bg.mp4")
            if layer:
                d.get(one(layers, layer), "c.mov")
            encode(layer, "out.mp4")
            if i in {lesson_id(x["name"]) for x in d.kids(dest)}:
                print("  already in the target folder, not uploading a second copy", flush=True)
            else:
                d.put(mp3s[i]["name"].rsplit(".", 1)[0] + ".mp4", dest, "out.mp4")
            if not trial:
                report[i] = {"status": "ok", "minutes": round((time.time() - t1) / 60, 1), "at": time.strftime("%Y-%m-%d %H:%M")}
            ok += 1
        except DriveBusy:
            print("RESULT " + json.dumps({"ok": ok, "failed": failed, "deferred": len(todo) - ok - failed}), flush=True)
            raise
        except Exception as e:
            why = str(e)[:200] if isinstance(e, (MissingAsset, BadOutput)) else type(e).__name__
            print("lesson %s FAILED: %s" % (i, why), flush=True)
            if dry or trial:
                failed += 1
                continue
            report[i] = {"status": "failed", "reason": why, "attempts": report.get(i, {}).get("attempts", 0) + 1,
                         "at": time.strftime("%Y-%m-%d %H:%M")}
            failed += 1
        rep_file = d.save_report(rep_file, root, report)
    print("RESULT " + json.dumps({"ok": ok, "failed": failed, "dry_run": dry, "minutes": round((time.time() - t0) / 60, 1)}))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
