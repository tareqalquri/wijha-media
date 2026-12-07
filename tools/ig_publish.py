#!/usr/bin/env python3
"""WIJHA Instagram publisher (Instagram API with Instagram Login, graph.instagram.com).

Free route: a Meta app in Standard Access, a long-lived token for @wijhaom_ in
INSTAGRAM_ACCESS_TOKEN, and media served from a PUBLIC GitHub Pages repo
(Instagram fetches image_url / video_url itself; images must be JPEG).

Commands
  check                         token + account sanity check, publishing quota
  stage   <plan> <day> <slot>   convert + copy the slot's files into the media repo, push
  publish <plan> <day> <slot>   create containers, wait, publish, add first comment
  run     <plan> <day> <slot>   stage then publish (what a scheduled run calls)
  refresh                       refresh the long-lived token (prints the new one's expiry only)

Slots: carousel | reel | story | story2 (carousel teaser story). Idempotent: a slot already in published.json is skipped.

Env
  INSTAGRAM_ACCESS_TOKEN   required for API calls
  IG_MEDIA_REPO            local checkout of the public media repo (default ~/wijha-media)
  IG_MEDIA_BASE            public base URL of the media repo (default: raw.githubusercontent.com, main branch)
  IG_API_VERSION           default v24.0
  IG_DRY_RUN=1             print what would be sent, call nothing that writes
"""
import glob, json, os, subprocess, sys, time, urllib.parse, urllib.request, urllib.error
from datetime import datetime, timezone

TOKEN = os.environ.get("INSTAGRAM_ACCESS_TOKEN", "").strip()
# Instagram-login tokens (IG...) use graph.instagram.com; Facebook/system-user tokens (EAA...) use graph.facebook.com
API_HOST = os.environ.get("IG_API_HOST") or ("graph.instagram.com" if TOKEN.startswith("IG") else "graph.facebook.com")
API = f"https://{API_HOST}/" + os.environ.get("IG_API_VERSION", "v24.0")
IG_USER_ID = os.environ.get("IG_USER_ID", "17841416913515711")  # @wijhaom_
MEDIA_REPO = os.path.expanduser(os.environ.get("IG_MEDIA_REPO", "~/wijha-media"))
# raw.githubusercontent serves JPEG as image/jpeg; MP4 comes back as octet-stream, so if Meta
# refuses a video from raw, switch this to the repo's GitHub Pages URL.
MEDIA_BASE = os.environ.get("IG_MEDIA_BASE", "https://raw.githubusercontent.com/tareqalquri/wijha-media/main").rstrip("/")
DRY = os.environ.get("IG_DRY_RUN") == "1"


def die(msg):
    print("ERROR:", msg, file=sys.stderr)
    sys.exit(1)


def api(method, path, **params):
    if not TOKEN:
        die("INSTAGRAM_ACCESS_TOKEN is not set")
    params["access_token"] = TOKEN
    data = urllib.parse.urlencode(params).encode()
    url = f"{API}/{path}"
    if method == "GET":
        req = urllib.request.Request(url + "?" + data.decode())
    else:
        req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace").replace(TOKEN, "***")
        die(f"{method} {path} -> HTTP {e.code}: {body}")


# ---------- plan + state ----------
def load_plan(p):
    with open(p) as f:
        return json.load(f)


def load_json(p):
    try:
        with open(p) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_json(p, d):
    with open(p, "w") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)


def state_path():
    return os.path.join(MEDIA_REPO, "published.json")


def load_state():
    try:
        with open(state_path()) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_state(st):
    with open(state_path(), "w") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)


def git(*args):
    subprocess.run(["git", "-C", MEDIA_REPO, *args], check=True)


def push(msg, fatal=True):
    git("add", "-A")
    if subprocess.run(["git", "-C", MEDIA_REPO, "diff", "--cached", "--quiet"]).returncode == 0:
        return
    git("commit", "-q", "-m", msg)
    for i in range(4):
        if subprocess.run(["git", "-C", MEDIA_REPO, "push", "-q", "origin", "HEAD"]).returncode == 0:
            return
        time.sleep(2 ** (i + 1))
    if fatal:
        die("git push to media repo failed")
    print("WARNING: git push to media repo failed; published.json is only local", file=sys.stderr)


# ---------- staging ----------
def to_jpeg(src, dst):
    from PIL import Image
    im = Image.open(src).convert("RGB")
    im.save(dst, "JPEG", quality=92, optimize=True, progressive=False)


def slot_files(plan, day, slot):
    """Return [(src, public_name)] for the slot."""
    root = plan["campaign_dir"]
    s = plan["days"][day][slot]
    tag = f"{day}_{slot}"
    if slot == "carousel":
        srcs = sorted(glob.glob(os.path.join(root, s["dir"], s["glob"])))
        if not 2 <= len(srcs) <= 10:
            die(f"carousel needs 2-10 slides, found {len(srcs)}")
        return [(p, f"{tag}_{i+1:02d}.jpg") for i, p in enumerate(srcs)]
    if slot == "reel":
        return [(os.path.join(root, s["video"]), f"{tag}.mp4"), (os.path.join(root, s["cover"]), f"{tag}_cover.jpg")]
    if slot.startswith("story"):
        src = os.path.join(root, s["file"])
        ext = ".mp4" if src.endswith(".mp4") else ".jpg"
        return [(src, f"{tag}{ext}")]
    die("unknown slot " + slot)


def stage(plan, day, slot):
    if not os.path.isdir(os.path.join(MEDIA_REPO, ".git")):
        die(f"media repo not found at {MEDIA_REPO}")
    os.makedirs(os.path.join(MEDIA_REPO, "m"), exist_ok=True)
    urls = []
    for src, name in slot_files(plan, day, slot):
        if not os.path.exists(src):
            die("missing source file " + src)
        dst = os.path.join(MEDIA_REPO, "m", name)
        if name.endswith(".jpg"):
            to_jpeg(src, dst)
        else:
            # remux with the moov atom first (Meta recommends faststart); no re-encode
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-c", "copy", "-movflags", "+faststart", dst], check=True)
        urls.append(f"{MEDIA_BASE}/m/{name}")
    man = load_json(os.path.join(MEDIA_REPO, "staged.json"))
    man[f"{day}:{slot}"] = urls
    save_json(os.path.join(MEDIA_REPO, "staged.json"), man)
    if not DRY:
        push(f"stage {day} {slot}")
    return urls


def cleanup(day, slot):
    """Remove the slot's files from the public repo after publishing."""
    # Delete exactly the files staged for this key (never a prefix match:
    # "story" must not catch story2/story3).
    urls = load_json(os.path.join(MEDIA_REPO, "staged.json")).get(f"{day}:{slot}") or []
    for u in urls:
        p = os.path.join(MEDIA_REPO, "m", u.rsplit("/", 1)[-1])
        if os.path.exists(p):
            os.remove(p)


# ---------- publishing ----------
def wait_ready(cid, label, timeout=900):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = api("GET", cid, fields="status_code,status")
        sc = r.get("status_code")
        if sc == "FINISHED":
            return
        if sc in ("ERROR", "EXPIRED"):
            die(f"{label} container {cid} {sc}: {r.get('status')}")
        time.sleep(10)
    die(f"{label} container {cid} not ready after {timeout}s")


def create(me, **params):
    if DRY:
        print("DRY create", {k: (v[:60] + "…" if isinstance(v, str) and len(v) > 60 else v) for k, v in params.items()})
        return "dry"
    return api("POST", f"{me}/media", **params)["id"]


def publish(plan, day, slot, urls=None):
    st = load_state()
    key = f"{day}:{slot}"
    if key in st:
        print(f"already published {key}: {st[key]}")
        return
    s = plan["days"][day][slot]
    if urls is None:
        urls = load_json(os.path.join(MEDIA_REPO, "staged.json")).get(key)
        if not urls:
            die(f"{key} is not staged in the media repo")
    me = "me" if DRY else IG_USER_ID

    if slot == "carousel":
        kids = []
        for u in urls:
            cid = create(me, image_url=u, is_carousel_item="true")
            if not DRY:
                wait_ready(cid, "slide")
            kids.append(cid)
        cid = create(me, media_type="CAROUSEL", children=",".join(kids), caption=s["caption"])
        comment = plan.get("carousel_comment")
    elif slot == "reel":
        cid = create(me, media_type="REELS", video_url=urls[0], cover_url=urls[1],
                     caption=s["caption"], share_to_feed="true")
        comment = s.get("comment")
    else:
        u = urls[0]
        cid = create(me, media_type="STORIES", **({"video_url": u} if u.endswith(".mp4") else {"image_url": u}))
        comment = None

    if DRY:
        print("DRY publish", key, "comment:", comment)
        return
    wait_ready(cid, slot)
    mid = api("POST", f"{me}/media_publish", creation_id=cid)["id"]
    info = api("GET", mid, fields="permalink,timestamp")
    if comment:
        api("POST", f"{mid}/comments", message=comment)
    st[key] = {"media_id": mid, "permalink": info.get("permalink"), "at": info.get("timestamp"), "id": s.get("id")}
    save_state(st)
    cleanup(day, slot)
    man = load_json(os.path.join(MEDIA_REPO, "staged.json")); man.pop(key, None)
    save_json(os.path.join(MEDIA_REPO, "staged.json"), man)
    push(f"published {key}", fatal=False)
    print("PUBLISHED", key, info.get("permalink"))


def check():
    print("API host:", API_HOST)
    r = api("GET", IG_USER_ID, fields="username,media_count")
    print(json.dumps(r, ensure_ascii=False))
    q = api("GET", f"{IG_USER_ID}/content_publishing_limit", fields="quota_usage,config")
    print(json.dumps(q))


def refresh():
    r = api("GET", "refresh_access_token", grant_type="ig_refresh_token")
    print("refreshed; expires_in seconds:", r.get("expires_in"))
    print("NEW TOKEN MUST BE SAVED BY THE OWNER; not printed here.")


def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__); return
    cmd = a[0]
    if cmd == "check":
        return check()
    if cmd == "refresh":
        return refresh()
    if cmd in ("stage", "publish", "run"):
        if len(a) != 4:
            die(f"usage: {cmd} <plan.json> <YYYY-MM-DD> <carousel|reel|story>")
        plan, day, slot = load_plan(a[1]), a[2], a[3]
        if day not in plan["days"] or slot not in plan["days"][day]:
            die(f"no {slot} planned for {day}")
        if not MEDIA_BASE and not DRY:
            die("IG_MEDIA_BASE is not set")
        if cmd == "stage":
            print("\n".join(stage(plan, day, slot)))
        elif cmd == "publish":
            publish(plan, day, slot)
        else:
            if f"{day}:{slot}" in load_state():
                print("already published"); return
            urls = stage(plan, day, slot)
            if not DRY:
                time.sleep(60)  # give GitHub Pages time to deploy
            publish(plan, day, slot, urls)
        return
    die("unknown command " + cmd)


if __name__ == "__main__":
    main()
