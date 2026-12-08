#!/usr/bin/env python3
"""Notification Sonore: upload videos (long + Shorts) to YouTube with the Data API.

Run by .github/workflows/youtube-publish.yml for every job file in
.github/publish/jobs/*.json that has no result yet in .github/publish/results/.
Secrets (GitHub Actions): YT_UPLOAD_CLIENT_ID, YT_UPLOAD_CLIENT_SECRET,
YT_UPLOAD_REFRESH_TOKEN (token of the @Notification-Sonore channel). Never print them.

Job file (JSON):
{
  "media_url": "https://...mp4",            required unless "check_only" / "update_video_id"
                                            (static.metricool.com/... or raw.githubusercontent.com/... of this repo)
  "thumbnail_url": "https://...jpg",        optional
  "title": "...", "description": "...", "tags": ["..."],
  "category_id": "10",                      10 = Music (default), 27 = Education
  "language": "fr",                         default "fr"
  "publish_at": "2026-12-09T17:15:00Z",     scheduled (UTC, Paris 18:15 in winter): uploaded as private
                                            + publishAt. Must be at least 10 min in the future.
                                            Omit or null = public now (or "privacy")
  "privacy": "private",                     optional override (e.g. test upload); ignored when publish_at is set
  "playlist_id": "PL...",                   optional
  "notify_subscribers": true,               default true
  "metricool_id": 451084186,                optional, for the record only (duplicate to delete)
  "check_only": false,                      true = only check access to the channel
  "update_video_id": "abc123"               change an existing video instead of uploading:
                                            sets publish_at (or privacy), title/description/tags if given
}
"""
import datetime, json, os, sys, time, pathlib, tempfile, urllib.parse
import requests

CHANNEL_ID = "UCBBUNdaxdPyJMYjhb1Pds1Q"  # @Notification-Sonore (main channel, not the Topic one)
API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3"
ROOT = pathlib.Path(os.environ.get("PUBLISH_DIR") or pathlib.Path(__file__).resolve().parent)
JOBS, RESULTS = ROOT / "jobs", ROOT / "results"


def token():
    for k in ("YT_UPLOAD_CLIENT_ID", "YT_UPLOAD_CLIENT_SECRET", "YT_UPLOAD_REFRESH_TOKEN"):
        if not os.environ.get(k):
            raise RuntimeError(f"secret {k} is missing in the repository (Settings > Secrets > Actions)")
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": os.environ["YT_UPLOAD_CLIENT_ID"],
        "client_secret": os.environ["YT_UPLOAD_CLIENT_SECRET"],
        "refresh_token": os.environ["YT_UPLOAD_REFRESH_TOKEN"],
        "grant_type": "refresh_token"}, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"token refresh failed: HTTP {r.status_code} {r.json().get('error', '')} {r.json().get('error_description', '')}")
    return r.json()["access_token"]


def check_channel(h):
    r = requests.get(f"{API}/channels", params={"part": "id,snippet", "mine": "true"}, headers=h, timeout=60)
    r.raise_for_status()
    items = r.json().get("items", [])
    ids = [i["id"] for i in items]
    if CHANNEL_ID not in ids:
        raise RuntimeError(f"token is not for @Notification-Sonore ({CHANNEL_ID}): channels {ids}")
    return items[0]["snippet"]["title"]


def download(url, dest):
    with requests.get(url, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(8 << 20):
                f.write(chunk)
    return dest


def upload_video(h, job, path):
    status = {"selfDeclaredMadeForKids": False, "containsSyntheticMedia": False,
              "embeddable": True, "license": "youtube", "publicStatsViewable": True}
    if job.get("publish_at"):
        status.update(privacyStatus="private", publishAt=job["publish_at"])
    else:
        status["privacyStatus"] = job.get("privacy", "public")
    lang = job.get("language", "fr")
    body = {"snippet": {"title": job["title"], "description": job.get("description", ""),
                        "tags": job.get("tags", []), "categoryId": str(job.get("category_id", "10")),
                        "defaultLanguage": lang, "defaultAudioLanguage": lang},
            "status": status}
    size = os.path.getsize(path)
    params = {"uploadType": "resumable", "part": "snippet,status",
              "notifySubscribers": str(job.get("notify_subscribers", True)).lower()}
    r = requests.post(f"{UPLOAD}/videos?" + urllib.parse.urlencode(params), json=body, timeout=60,
                      headers={**h, "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/*"})
    if r.status_code != 200:
        raise RuntimeError(f"upload init failed: HTTP {r.status_code} {r.text[:500]}")
    loc = r.headers["Location"]
    sent, chunk = 0, 64 << 20
    with open(path, "rb") as f:
        for attempt in range(60):
            f.seek(sent)
            data = f.read(chunk)
            end = sent + len(data) - 1
            try:
                r = requests.put(loc, data=data, timeout=600, headers={
                    **h, "Content-Length": str(len(data)), "Content-Range": f"bytes {sent}-{end}/{size}"})
            except requests.RequestException as e:
                print(f"  network error {e}, retrying", flush=True); time.sleep(min(60, 2 ** attempt % 64)); r = None
            if r is not None and r.status_code in (200, 201):
                return r.json()
            if r is not None and r.status_code == 308:
                rng = r.headers.get("Range")
                sent = int(rng.split("-")[1]) + 1 if rng else 0
                print(f"  {sent * 100 // size}% sent", flush=True)
                continue
            if r is not None and r.status_code < 500:
                raise RuntimeError(f"upload failed: HTTP {r.status_code} {r.text[:500]}")
            # 5xx or network: ask where we are
            time.sleep(min(60, 2 ** min(attempt, 6)))
            q = requests.put(loc, headers={**h, "Content-Range": f"bytes */{size}"}, timeout=60)
            if q.status_code in (200, 201):
                return q.json()
            rng = q.headers.get("Range")
            sent = int(rng.split("-")[1]) + 1 if rng else 0
    raise RuntimeError("upload failed after retries")


def update_existing(h, job):
    vid = job["update_video_id"]
    r = requests.get(f"{API}/videos", params={"part": "snippet,status", "id": vid}, headers=h, timeout=60)
    r.raise_for_status()
    items = r.json().get("items", [])
    if not items:
        raise RuntimeError(f"video {vid} not found on the channel")
    v = items[0]
    snip, st = v["snippet"], v["status"]
    for k_job, k_api in (("title", "title"), ("description", "description"), ("tags", "tags")):
        if k_job in job:
            snip[k_api] = job[k_job]
    if job.get("publish_at"):
        st["privacyStatus"] = "private"
        st["publishAt"] = job["publish_at"]
    elif job.get("privacy"):
        st["privacyStatus"] = job["privacy"]
        st.pop("publishAt", None)
    body = {"id": vid, "snippet": {k: snip[k] for k in ("title", "description", "tags", "categoryId", "defaultLanguage", "defaultAudioLanguage") if k in snip},
            "status": {k: st[k] for k in ("privacyStatus", "publishAt", "selfDeclaredMadeForKids", "containsSyntheticMedia", "embeddable", "license", "publicStatsViewable") if k in st}}
    r = requests.put(f"{API}/videos", params={"part": "snippet,status"}, json=body, headers=h, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"update failed: HTTP {r.status_code} {r.text[:500]}")
    out = r.json()
    return {"video_id": vid, "url": f"https://youtu.be/{vid}", "privacy": out["status"].get("privacyStatus"),
            "publish_at": out["status"].get("publishAt")}


def set_thumbnail(h, vid, path):
    ctype = "image/png" if path.endswith(".png") else "image/jpeg"
    with open(path, "rb") as f:
        r = requests.post(f"{UPLOAD}/thumbnails/set", params={"videoId": vid, "uploadType": "media"},
                          data=f.read(), headers={**h, "Content-Type": ctype}, timeout=300)
    if r.status_code != 200:
        return f"thumbnail failed: HTTP {r.status_code} {r.text[:300]}"
    return "ok"


def add_to_playlist(h, vid, pl):
    r = requests.post(f"{API}/playlistItems", params={"part": "snippet"}, headers=h, timeout=60,
                      json={"snippet": {"playlistId": pl, "resourceId": {"kind": "youtube#video", "videoId": vid}}})
    return "ok" if r.status_code == 200 else f"playlist failed: HTTP {r.status_code} {r.text[:300]}"


def check_publish_at(job):
    pa = job.get("publish_at")
    if not pa:
        return
    t = datetime.datetime.fromisoformat(pa.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise RuntimeError(f"publish_at {pa} has no time zone (use ...Z, UTC)")
    if t < datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=10):
        raise RuntimeError(f"publish_at {pa} is in the past or too close: nothing sent")


def run(job_path):
    job = json.loads(job_path.read_text())
    res = {"job": job_path.name, "metricool_id": job.get("metricool_id"), "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    try:
        check_publish_at(job)
        h = {"Authorization": f"Bearer {token()}"}
        res["channel"] = check_channel(h)
        if job.get("check_only"):
            res["status"] = "ok"
            return res
        if job.get("update_video_id"):
            res.update(update_existing(h, job))
            res["status"] = "ok"
            return res
        with tempfile.TemporaryDirectory() as td:
            ext = pathlib.Path(urllib.parse.urlparse(job["media_url"]).path).suffix or ".mp4"
            video = download(job["media_url"], os.path.join(td, "video" + ext))
            res["bytes"] = os.path.getsize(video)
            out = upload_video(h, job, video)
            vid = out["id"]
            res.update(video_id=vid, url=f"https://youtu.be/{vid}",
                       privacy=out["status"].get("privacyStatus"), publish_at=out["status"].get("publishAt"),
                       upload_status=out["status"].get("uploadStatus"))
            if job.get("thumbnail_url"):
                tp = download(job["thumbnail_url"], os.path.join(td, "thumb" + (pathlib.Path(urllib.parse.urlparse(job["thumbnail_url"]).path).suffix or ".jpg")))
                res["thumbnail"] = set_thumbnail(h, vid, tp)
            if job.get("playlist_id"):
                res["playlist"] = add_to_playlist(h, vid, job["playlist_id"])
        res["status"] = "ok"
    except Exception as e:  # noqa: BLE001 - result file must always be written
        res["status"] = "error"
        res["error"] = str(e)[:1500]
    res["finished"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return res


def main():
    RESULTS.mkdir(exist_ok=True)
    failed = False
    for jp in sorted(JOBS.glob("*.json")):
        rp = RESULTS / jp.name
        if rp.exists():
            continue
        print(f"job {jp.name}", flush=True)
        res = run(jp)
        rp.write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
        print(json.dumps({k: v for k, v in res.items() if k != "error"}), flush=True)
        if res["status"] != "ok":
            print("ERROR: " + res.get("error", ""), flush=True)
            failed = True
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
