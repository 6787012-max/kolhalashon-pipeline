# -*- coding: utf-8 -*-
"""One-lesson cloud render trial. Never writes to the ready-for-YouTube folder."""
import io, json, os, subprocess, time, urllib.error, urllib.parse, urllib.request

LESSON, STYLE = os.environ["LESSON_ID"], os.environ["BG_STYLE"]
ROOT = "הרב אבשלום שניידר - קול הלשון"
TRIAL = "_ניסיון רינדור בענן (לא להעלאה)"
API = "https://www.googleapis.com/drive/v3/files"
FOLDER = "application/vnd.google-apps.folder"
TRIM = 4.0
T = {}


def ulopen(req, timeout=300):
    for attempt in range(6):
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            raw = e.read()
            e.fp = io.BytesIO(raw)
            if not (e.code == 429 or (e.code == 403 and b"ateLimitExceeded" in raw)) or attempt == 5:
                raise
            time.sleep(20 * (attempt + 1))


body = urllib.parse.urlencode({"client_id": os.environ["DCID"], "client_secret": os.environ["DCSEC"],
                               "refresh_token": os.environ["DRTOK"], "grant_type": "refresh_token"}).encode()
AUTH = {"Authorization": "Bearer " + json.load(ulopen(urllib.request.Request(
    "https://oauth2.googleapis.com/token", body)))["access_token"]}


def listing(q):
    out, tok = [], None
    while True:
        p = {"q": q + " and trashed=false", "pageSize": "1000", "fields": "nextPageToken,files(id,name,mimeType,size)"}
        if tok:
            p["pageToken"] = tok
        r = json.load(ulopen(urllib.request.Request(API + "?" + urllib.parse.urlencode(p), headers=AUTH)))
        out += r["files"]
        tok = r.get("nextPageToken")
        if not tok:
            return out


def kids(i):
    return listing("'%s' in parents" % i)


def pick(files, name):
    return next(f for f in files if f["name"] == name)


def get(fid, path):
    with ulopen(urllib.request.Request("%s/%s?alt=media" % (API, fid), headers=AUTH)) as r, open(path, "wb") as f:
        while True:
            b = r.read(1 << 20)
            if not b:
                return
            f.write(b)


def dur(p):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p]))


def timed(name, fn, *a):
    s = time.time()
    r = fn(*a)
    T[name] = round(time.time() - s, 1)
    return r


def find():
    root = listing("name='%s' and mimeType='%s'" % (ROOT, FOLDER))[0]["id"]
    rk = kids(root)
    mp3 = next(f for f in rk if f["name"].endswith("[%s].mp3" % LESSON))
    png = cat = None
    for c in kids(pick(rk, "פריימים מוכנים לעריכה מקומית")["id"]):
        if c["mimeType"] == FOLDER:
            png = next((f for f in kids(c["id"]) if f["name"].endswith("[%s].png" % LESSON)), None)
            if png:
                cat = c["name"]
                break
    bg = (pick(rk, "_רקע_קבוע_ללולאה.mp4") if STYLE == "default"
          else pick(kids(pick(rk, "_רקעים_לפי_סגנון")["id"]), STYLE + ".mp4"))
    mov = next((f for f in kids(pick(rk, "_רקעי_כיתוב_קטגוריה")["id"]) if f["name"].rsplit(".", 1)[0] == cat), None)
    return root, rk, mp3, png, bg, mov


root, rk, mp3, png, bg, mov = timed("find", find)


def download():
    get(mp3["id"], "a.mp3")
    get(png["id"], "f.png")
    get(bg["id"], "bg.mp4")
    if mov:
        get(mov["id"], "c.mov")


timed("download", download)
D = dur("a.mp3") - TRIM


def run(cmd):
    subprocess.run(cmd, check=True)


timed("loop", run, ["ffmpeg", "-y", "-v", "error", "-stream_loop", "-1", "-i", "bg.mp4", "-t", "%.1f" % (D + 5), "-an", "-c", "copy", "bgl.mp4"])
if mov:
    filt = ("[0:v]scale=1600:900,setsar=1,fps=15[bg];[2:v]format=rgba[catov];"
            "[bg][catov]overlay=x=0:y='5*sin(2*PI*t/7)':format=auto[bg2];[1:v]format=rgba[datepill];"
            "[bg2][datepill]overlay=0:0:format=auto[v]")
    ins = ["-stream_loop", "-1", "-i", "c.mov"]
else:
    filt, ins = "[0:v]scale=1600:900,setsar=1,fps=15[bg];[bg][1:v]overlay=0:0[v]", []
timed("encode", run, ["ffmpeg", "-y", "-v", "error", "-i", "bgl.mp4", "-loop", "1", "-i", "f.png"] + ins +
      ["-ss", "%.3f" % TRIM, "-i", "a.mp3", "-filter_complex", filt, "-map", "[v]", "-map", "%d:a" % (3 if mov else 2),
       "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
       "-t", "%.3f" % (D + 0.5), "out.mp4"])


def upload():
    f = next((x for x in rk if x["name"] == TRIAL), None)
    hdr = dict(AUTH, **{"Content-Type": "application/json; charset=UTF-8"})
    fid = f["id"] if f else json.load(ulopen(urllib.request.Request(
        API, json.dumps({"name": TRIAL, "mimeType": FOLDER, "parents": [root]}).encode(), hdr)))["id"]
    meta = json.dumps({"name": "cloud-trial-%s.mp4" % LESSON, "parents": [fid]}).encode()
    sess = ulopen(urllib.request.Request("https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable", meta, hdr)).headers["Location"]
    with open("out.mp4", "rb") as fh:
        ulopen(urllib.request.Request(sess, fh.read(), method="PUT"), timeout=900).read()


timed("upload", upload)
print("RESULT " + json.dumps({"cpus": os.cpu_count(), "lesson_seconds": round(D, 1), "out_seconds": round(dur("out.mp4"), 1),
                              "out_mb": round(os.path.getsize("out.mp4") / 1e6, 1), "category_overlay": bool(mov), "seconds": T}))
