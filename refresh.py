import json
import os
import publisher
from publisher import post_id, PublishError
import time
from datetime import datetime, timedelta, timezone
from http.client import HTTPSConnection

hour = timedelta(hours=1)
status_path = "/api/publication-refresh-status"
refresh_path = "/api/refresh-publications"

def fail(reason):
    raise SystemExit(f"::error::{reason}")

def get(path, host="alanboulhimez.com"):
    conn = HTTPSConnection(host, timeout=80 if path == refresh_path else 10)
    try:
        conn.request("GET", path, headers={"Accept": "application/json", "User-Agent": "alan-homepage-refresh"})
        response = conn.getresponse()
        print(f"{path} HTTP {response.status}")
        return response.status, json.loads(response.read(100_000)), response.getheader("ETag")
    finally:
        conn.close()

def instant(value):
    if not isinstance(value, str):
        fail("Missing feed verification timestamp.")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))

def deadline(posts):
    return datetime.fromtimestamp(posts["retryAt"] / 1000, tz=timezone.utc)

def reusable(status, data):
    # Homepage visitors already trigger refreshes. Don't consume another
    # timeline request when both sources were just checked or X must wait.
    checks = data.get("checks") or {}
    posts, edition = checks.get("posts") or {}, checks.get("edition") or {}
    start = data.get("started")
    if not start or not data.get("finished") or edition.get("status") != "ok" or edition.get("verifiedAt") != start:
        return False
    now = datetime.now(timezone.utc)
    if not timedelta(0) <= now - instant(start) < hour:
        return False
    if status == 200 and data["state"] == "current":
        return posts.get("status") == "ok" and posts.get("verifiedAt") == start
    return (status, data["state"]) in ((200, "deferred"), (503, "retry")) and (
        posts.get("status") in ("rate-limited", "lagging") and deadline(posts) > now
    )

def refresh():
    if os.getenv("GITHUB_EVENT_NAME") == "schedule":
        status, data, _ = get(status_path)
        if reusable(status, data) or (status == 200 and data["state"] == "checking"):
            return status, data
    status, data, _ = get(refresh_path)
    return status, data

status, data = refresh()
# A live lease carries results from the previous attempt. Wait for its owner.
for delay in (2, 4, 8, 12):
    if status != 200 or data["state"] != "checking":
        break
    time.sleep(delay)
    status, data, _ = get(status_path)

state, checks = data["state"], data.get("checks") or {}
print(json.dumps({"state": state, "checks": checks}, separators=(",", ":")))
if state == "checking":
    fail("Concurrent refresh did not finish.")
posts, edition = checks["posts"], checks["edition"]
now = datetime.now(timezone.utc)
start = data["started"]
# A storage error can return previous checks with a new start time.
if (edition["status"] != "ok" or edition["verifiedAt"] != start or
        not timedelta(0) <= now - instant(start) < hour):
    fail("Newsletter check failed or the result belongs to an earlier refresh.")

# The site can serve built-in examples on read errors. Check storage
# even when both providers report success.
code, saved, etag = get("/api/home-feed")
if code != 200 or not etag or etag.strip('"') == "home-seed-v1":
    fail("No persisted publication feed is available.")

latest = saved["posts"][0]
published_id = post_id(latest)
if not saved["edition"]["url"].startswith("https://www.linkedin.com/pulse/"):
    fail("Stored newsletter missing.")
print(f"Latest persisted post {latest['url']}")

# After checkout, compare the record on main to the pinned revision before an
# owner fallback. An old rerun cannot reintroduce an updated or withdrawn post.
from pathlib import Path
expected = json.loads(Path(__file__).with_name("latest-post.json").read_text())
expected_id = post_id(expected)
confirmed = instant(expected["confirmedAt"])
elapsed = now - confirmed
if elapsed < timedelta(0):
    fail("Post confirmation is in the future.")
key = os.getenv("HOMEPAGE_FEED_KEY")
token = os.getenv("HOMEPAGE_X_API_TOKEN")
official = owner = False
api_issue = None
if token or key:
    try:
        publisher.check_snapshot(saved, etag)
        updates = []
        if token:
            try:
                updates = publisher.timeline(token, published_id, now)
                official = True
                print(f"Official X timeline checked. {len(updates)} new original(s) selected.")
                for item in updates:
                    print("X returned " + item["url"])
            except PublishError as error:
                api_issue = str(error)
                print(f"::warning::{api_issue}")
        if key and elapsed < 48 * hour and not official and published_id <= expected_id:
            code, current, _ = get("/Al033/alan-homepage-refresh/main/latest-post.json", "raw.githubusercontent.com")
            if (code == 200 and current == expected and publisher.created(expected_id) <= confirmed
                    and publisher.created(expected_id).date().isoformat() == expected["date"]
                    and len(expected["text"]) <= 2500):
                updates = [{k: expected[k] for k in ("url", "date", "text")}]
                owner = True
        saved = publisher.publish(key, saved, etag, updates, get)
        published_id = post_id(saved["posts"][0])
        if owner:
            owner = saved["posts"][0] == updates[0]
        publisher.verify_page(saved)
        print("Verified live lead " + saved["posts"][0]["url"])
    except PublishError as error:
        fail(str(error))
behind = published_id < expected_id and elapsed < 48 * hour
if official and not behind:
    if posts.get("writeError") or status not in (200, 202, 503) or state not in ("current", "deferred", "retry"):
        fail("Unexpected site refresh or storage error.")
    if posts["status"] != "ok":
        print("Syndication unavailable. Verified independently through X.")
    print("Official X timeline, public homepage, saved feed and newsletter checked.")
    raise SystemExit(0)
if owner and posts["status"] == "rate-limited" and not posts.get("writeError"):
    if (state in ("retry", "deferred") and status in (200, 202, 503)
            and now < deadline(posts) <= now + 24 * hour):
        print("::warning::Verified a recent owner-confirmed post. The syndication feed is rate limited.")
        raise SystemExit(0)
if behind:
    print(f"::warning::Homepage is behind confirmed post {expected['url']}.")
elif published_id >= expected_id:
    print("Saved feed includes the confirmed post or a newer one.")

if status == 200 and state == "current" and posts["status"] == "ok" and posts["verifiedAt"] == start:
    if behind and elapsed >= 24 * hour:
        fail("Provider reports success but the confirmed post is still missing after one day.")
    if not behind:
        print("Both providers and saved feed verified.")
    raise SystemExit(0)

# A provider may defer recovery beyond the site's 24-hour grace period.
# Bound the exception and require a stored feed and a live retry deadline.
verified = instant(posts["verifiedAt"])
age = now - verified
deferred = status in (200, 202) and state == "deferred"
expired = status == 503 and state == "retry" and age >= 24 * hour
throttled = posts["status"] == "rate-limited"
lagging = posts["status"] == "lagging" and posts.get("source") == "owner"
if not (deferred or expired) or not (throttled or lagging) or posts.get("writeError"):
    fail("Unexpected homepage or X refresh failure.")
if not timedelta(0) <= age < 48 * hour:
    fail("X has no valid verification within 48 hours.")
retry = deadline(posts)
if not now < retry <= now + 24 * hour:
    fail("X cooldown is expired or exceeds one day.")
reason = "rate limited" if throttled else "behind confirmed content"
print(f"::warning::X provider {reason}. Verified {verified.isoformat()}. "
      f"Retry after {retry.isoformat()}. Newsletter OK.")
