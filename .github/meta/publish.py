#!/usr/bin/env python3
"""Notification Sonore: publish to the Facebook Page and Instagram with the Meta Graph API.

Run by .github/workflows/meta-publish.yml for every job in .github/meta/jobs/*.json
that has no result yet in .github/meta/results/.
Secret (GitHub Actions): META_PUBLISH_TOKEN_NS, app "Channel Publisher". Never print it.
- Long-lived USER token shared by the 5 brands (preferred): the tool calls
  GET /me/accounts, takes the entry of the Notification Sonore Page (PAGE_ID)
  and uses its Page token for every Facebook and Instagram call.
- A Page token still works as before (no /me/accounts on a Page token).

Facebook schedules natively (10 min to 29 days ahead): the job is sent as soon as
it is seen. Instagram has no scheduling in the API: the job waits until its time;
the workflow runs a few minutes before each posting slot and publishes on time.

Job file (JSON):
{
  "network": "facebook" | "instagram",
  "type": "reel" | "photo" | "carousel" | "check",
  "media_url": "https://...mp4",           reel (public URL)
  "image_urls": ["https://...jpg", ...],   photo (1) / carousel (2-20 on IG, JPEG on IG)
  "caption": "...",                        text of the post (FB: description of the reel / message)
  "title": "...",                          FB reel only, optional
  "publish_at": "2026-12-10T17:00:00Z",    UTC; omit = now
  "fb_state": "DRAFT",                     FB reel only, optional: DRAFT = not visible (test)
  "cover_url": "https://...jpg",           IG reel only, optional
  "thumb_offset": 1500,                    IG reel only, optional (ms)
  "share_to_feed": true,                   IG reel only, default true
  "first_comment": "..."                   IG only, optional comment posted right after
}

Comment moderation job (handled at once, publish_at ignored):
{
  "network": "instagram" | "facebook",
  "type": "comments",
  "actions": [
    {"id": "<comment id>", "do": "hide"},            hide (IG: hide=true, FB: is_hidden=true)
    {"id": "<comment id>", "do": "unhide"},
    {"id": "<comment id>", "do": "reply", "message": "..."}
  ]
}
Each action gets its own line in the result (ok or error); one failure does not stop the others.
"""
import json, os, sys, time, pathlib, datetime as dt
import requests

GRAPH = "https://graph.facebook.com/v26.0"
IG_USERNAME = "notification_sonore"
PAGE_ID = "788565991007676"  # Facebook Page "Notification-Sonore"
SECRETS = []  # every token seen, redacted from all messages
ROOT = pathlib.Path(os.environ.get("PUBLISH_DIR") or pathlib.Path(__file__).resolve().parent)
JOBS, RESULTS = ROOT / "jobs", ROOT / "results"
IG_LEAD = int(os.environ.get("IG_LEAD_MIN", "40"))  # IG jobs due within this many minutes are handled now
FB_MIN, FB_MAX = 11 * 60, 29 * 86400               # FB scheduling window (seconds ahead)
NOW = lambda: dt.datetime.now(dt.timezone.utc)


class GraphError(RuntimeError):
    pass


def redact(text):
    for t in SECRETS:
        if t:
            text = text.replace(t, "***")
    return text


def call(method, path, token, **params):
    url = path if path.startswith("http") else f"{GRAPH}/{path}"
    for attempt in range(4):
        r = requests.request(method, url, params={**params, "access_token": token} if method == "GET" else {"access_token": token},
                             data=None if method == "GET" else params, timeout=120)
        try:
            body = r.json()
        except ValueError:
            body = {"raw": r.text[:300]}
        if r.status_code < 400:
            return body
        err = body.get("error", {}) if isinstance(body, dict) else {}
        if r.status_code >= 500 or err.get("is_transient"):
            time.sleep(5 * (attempt + 1)); continue
        msg = f"HTTP {r.status_code} {err.get('type', '')} code {err.get('code', '')}/{err.get('error_subcode', '')}: {err.get('message', body)}"
        raise GraphError(redact(msg))
    raise GraphError(f"HTTP {r.status_code} after retries")


def page_token(secret):
    """Return (Page token, token kind). User token -> Page token of PAGE_ID via /me/accounts;
    Page token -> itself (compatibility)."""
    try:
        accounts, url = [], "me/accounts"
        params = {"fields": "id,name,access_token,instagram_business_account{id,username}", "limit": "100"}
        while url:
            body = call("GET", url, secret, **params)
            accounts += body.get("data", [])
            url, params = (body.get("paging") or {}).get("next"), {}
    except GraphError as e:
        if "accounts" in str(e) and ("nonexisting field" in str(e) or "code 100/" in str(e)):
            return secret, "page"  # a Page token has no /me/accounts
        raise
    for a in accounts:
        if a.get("id") == PAGE_ID:
            if not a.get("access_token"):
                raise GraphError(f"page {PAGE_ID} found in /me/accounts but without a Page token (missing permission?)")
            SECRETS.append(a["access_token"])
            return a["access_token"], "user"
    raise GraphError(f"page {PAGE_ID} not in /me/accounts of this user token ({len(accounts)} pages visible)")


def identity(token):
    page = call("GET", "me", token, fields="id,name,instagram_business_account{id,username}")
    if page.get("id") != PAGE_ID:
        raise GraphError(f"token page {page.get('name')!r} ({page.get('id')}) is not the Notification Sonore page {PAGE_ID}")
    ig = page.get("instagram_business_account") or {}
    if ig.get("username") != IG_USERNAME:
        raise GraphError(f"token page {page.get('name')!r} is not linked to @{IG_USERNAME} (got {ig.get('username')!r})")
    return page["id"], page["name"], ig["id"]


def when(job):
    t = job.get("publish_at")
    return dt.datetime.fromisoformat(t.replace("Z", "+00:00")) if t else None


# ---------------- Facebook ----------------
def fb_reel(token, page_id, job, at):
    start = call("POST", f"{page_id}/video_reels", token, upload_phase="start")
    vid = start["video_id"]
    r = requests.post(f"https://rupload.facebook.com/video-upload/v26.0/{vid}", timeout=600,
                      headers={"Authorization": f"OAuth {token}", "file_url": job["media_url"]})
    if r.status_code >= 400 or not r.json().get("success"):
        raise GraphError(redact(f"reel upload failed: HTTP {r.status_code} {r.text[:300]}"))
    for _ in range(60):  # wait until Facebook has the file
        st = call("GET", vid, token, fields="status").get("status", {})
        up = (st.get("uploading_phase") or {}).get("status")
        if up == "complete":
            break
        if up == "error" or st.get("video_status") == "error":
            raise GraphError(f"reel upload error: {st}")
        time.sleep(5)
    fin = {"upload_phase": "finish", "video_id": vid, "description": job.get("caption", "")}
    if job.get("title"):
        fin["title"] = job["title"]
    if job.get("fb_state") == "DRAFT":
        fin["video_state"] = "DRAFT"
    elif at:
        fin.update(video_state="SCHEDULED", scheduled_publish_time=str(int(at.timestamp())))
    else:
        fin["video_state"] = "PUBLISHED"
    call("POST", f"{page_id}/video_reels", token, **fin)
    return {"fb_video_id": vid, "url": f"https://www.facebook.com/reel/{vid}", "state": fin["video_state"]}


def fb_photos(token, page_id, job, at):
    ids = []
    for u in job["image_urls"]:
        p = {"url": u, "published": "false"}
        if at:
            p["temporary"] = "true"
        ids.append(call("POST", f"{page_id}/photos", token, **p)["id"])
    feed = {"message": job.get("caption", "")}
    for i, x in enumerate(ids):
        feed[f"attached_media[{i}]"] = json.dumps({"media_fbid": x})
    if at:
        feed.update(published="false", scheduled_publish_time=str(int(at.timestamp())))
    post = call("POST", f"{page_id}/feed", token, **feed)
    return {"fb_post_id": post["id"], "url": f"https://www.facebook.com/{post['id']}", "state": "SCHEDULED" if at else "PUBLISHED"}


# ---------------- Instagram ----------------
def ig_wait(token, cid):
    for _ in range(90):
        s = call("GET", cid, token, fields="status_code,status").get("status_code")
        if s == "FINISHED":
            return
        if s in ("ERROR", "EXPIRED"):
            raise GraphError(f"instagram container {s}: {call('GET', cid, token, fields='status').get('status')}")
        time.sleep(10)
    raise GraphError("instagram container not ready after 15 min")


def ig_publish(token, ig_id, job, at):
    t = job["type"]
    if t == "reel":
        p = {"media_type": "REELS", "video_url": job["media_url"], "caption": job.get("caption", ""),
             "share_to_feed": str(job.get("share_to_feed", True)).lower()}
        if job.get("cover_url"):
            p["cover_url"] = job["cover_url"]
        if job.get("thumb_offset") is not None:
            p["thumb_offset"] = str(job["thumb_offset"])
        cid = call("POST", f"{ig_id}/media", token, **p)["id"]
    elif t == "photo":
        cid = call("POST", f"{ig_id}/media", token, image_url=job["image_urls"][0], caption=job.get("caption", ""))["id"]
    elif t == "carousel":
        kids = [call("POST", f"{ig_id}/media", token, image_url=u, is_carousel_item="true")["id"] for u in job["image_urls"]]
        for k in kids:
            ig_wait(token, k)
        cid = call("POST", f"{ig_id}/media", token, media_type="CAROUSEL", children=",".join(kids), caption=job.get("caption", ""))["id"]
    else:
        raise GraphError(f"unknown type {t}")
    ig_wait(token, cid)
    if at:  # Instagram cannot schedule: wait for the exact time
        delay = (at - NOW()).total_seconds()
        if delay > 0:
            print(f"  waiting {int(delay)} s until {at.isoformat()}", flush=True)
            time.sleep(delay)
    mid = call("POST", f"{ig_id}/media_publish", token, creation_id=cid)["id"]
    out = {"ig_media_id": mid, "state": "PUBLISHED",
           "published": NOW().strftime("%Y-%m-%dT%H:%M:%SZ")}
    try:
        out["url"] = call("GET", mid, token, fields="permalink").get("permalink")
    except GraphError as e:
        out["url_error"] = str(e)
    if job.get("first_comment"):
        try:
            out["first_comment_id"] = call("POST", f"{mid}/comments", token, message=job["first_comment"])["id"]
        except GraphError as e:
            out["first_comment_error"] = str(e)
    return out


# ---------------- driver ----------------
def due(job):
    """True if the job must be handled in this run."""
    at = when(job)
    if job.get("type") in ("check", "comments") or at is None:
        return True
    ahead = (at - NOW()).total_seconds()
    if job["network"] == "facebook":
        return ahead <= FB_MAX
    return ahead <= IG_LEAD * 60


def token_info(secret, kind):
    """Permissions and expiry of the secret, never the token itself."""
    out = {"secret_kind": kind + " token"}
    try:
        d = call("GET", "debug_token", secret, input_token=secret).get("data", {})
        ts = lambda v: "never" if not v else dt.datetime.fromtimestamp(v, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        out.update(valid=d.get("is_valid"), type=d.get("type"), app=d.get("application"), app_id=d.get("app_id"),
                   expires=ts(d.get("expires_at")), data_access_expires=ts(d.get("data_access_expires_at")),
                   scopes=d.get("scopes"))
    except GraphError as e:
        out["debug_token_error"] = str(e)
    return out


def moderate(token, job):
    """Hide / unhide / reply to comments of our own posts. Never deletes anything."""
    ig = job["network"] == "instagram"
    out, errors = [], 0
    for a in job.get("actions", []):
        cid, do = str(a["id"]), a.get("do")
        line = {"id": cid, "do": do}
        try:
            if do in ("hide", "unhide"):
                flag = "true" if do == "hide" else "false"
                call("POST", cid, token, **({"hide": flag} if ig else {"is_hidden": flag}))
            elif do == "reply":
                edge = "replies" if ig else "comments"
                line["reply_id"] = call("POST", f"{cid}/{edge}", token, message=a["message"])["id"]
            else:
                raise GraphError(f"unknown action {do!r}")
            line["status"] = "ok"
        except GraphError as e:
            line["status"], line["error"] = "error", str(e)[:400]
            errors += 1
        out.append(line)
        time.sleep(1)
    # no exception on failures: a job in error is re-run when its result is deleted, which would
    # post the replies that already worked a second time. Failed lines are listed instead.
    return {"actions": out, "failed": errors}


def run(job_path, token, ident, info=None):
    job = json.loads(job_path.read_text())
    res = {"job": job_path.name, "network": job.get("network"), "type": job.get("type"),
           "publish_at": job.get("publish_at"), "started": NOW().strftime("%Y-%m-%dT%H:%M:%SZ")}
    try:
        if isinstance(ident, Exception):
            raise ident
        page_id, page_name, ig_id = ident
        res["page"], res["instagram"] = page_name, "@" + IG_USERNAME
        at = when(job)
        if job["type"] == "comments":
            res.update(moderate(token, job))
        elif job["type"] == "check":
            lim = call("GET", f"{ig_id}/content_publishing_limit", token, fields="quota_usage,config")
            res.update(page_id=page_id, ig_user_id=ig_id, ig_quota=lim.get("data"), token=info or {})
        elif job["network"] == "facebook":
            if at and (at - NOW()).total_seconds() < FB_MIN:
                at = None  # too close (or past): publish now
            res.update(fb_reel(token, page_id, job, at) if job["type"] == "reel" else fb_photos(token, page_id, job, at))
        elif job["network"] == "instagram":
            if at and at < NOW():
                res["late_by_s"] = int((NOW() - at).total_seconds())
                at = None
            res.update(ig_publish(token, ig_id, job, at))
        else:
            raise GraphError(f"unknown network {job.get('network')}")
        res["status"] = "ok"
    except Exception as e:  # noqa: BLE001 - a result file must always be written
        res["status"] = "error"
        res["error"] = redact(str(e))[:1500]
    res["finished"] = NOW().strftime("%Y-%m-%dT%H:%M:%SZ")
    return res


def main():
    RESULTS.mkdir(exist_ok=True)
    todo = []
    for jp in sorted(JOBS.glob("*.json")):
        if (RESULTS / jp.name).exists():
            continue
        job = json.loads(jp.read_text())
        if due(job):
            todo.append(((job.get("network") == "instagram" and job.get("type") not in ("check", "comments")), when(job) or NOW(), jp.name, jp))
        else:
            print(f"later: {jp.name} ({job.get('publish_at')})")
    if not todo:
        print("nothing due"); return
    secret = os.environ.get("META_PUBLISH_TOKEN_NS", "").strip()
    if not secret:  # write no result: the job is retried once the secret exists
        print("ERROR: secret META_PUBLISH_TOKEN_NS is missing or empty"); sys.exit(1)
    SECRETS.append(secret)
    token, kind, info = secret, "unknown", None
    try:
        token, kind = page_token(secret)
        ident = identity(token)
    except Exception as e:  # noqa: BLE001
        ident = GraphError(redact(str(e)))
    if any(json.loads(t[-1].read_text()).get("type") == "check" for t in todo):
        info = token_info(secret, kind)
    failed = False
    for *_, jp in sorted(todo):  # Facebook and checks first, then Instagram by time
        print(f"job {jp.name}", flush=True)
        res = run(jp, token, ident, info)
        (RESULTS / jp.name).write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
        print(json.dumps({k: v for k, v in res.items() if k != "error"}, ensure_ascii=False), flush=True)
        if res["status"] != "ok":
            print("ERROR: " + res.get("error", ""), flush=True)
            failed = True
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
