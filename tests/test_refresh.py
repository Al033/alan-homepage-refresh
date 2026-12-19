"""Run offline with python3 -m unittest discover -s tests."""

import io
import json
import os
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from textwrap import dedent
from unittest.mock import Mock, patch

# Exercise the exact inline Python step without adding checkout or YAML dependencies.
workflow = Path(__file__).resolve().parents[1] / ".github/workflows/refresh.yml"
source = workflow.read_text().split("shell: python3 {0}", 1)[1].split("run: |\n", 1)[1]
step = compile(dedent(source), str(workflow), "exec")
status_path = "/api/publication-refresh-status"
refresh_path = "/api/refresh-publications"
feed_path = "/api/home-feed"


def response(code, data, etag=None):
    result = Mock(status=code)
    result.read.return_value = data if isinstance(data, bytes) else json.dumps(data).encode()
    result.getheader.return_value = etag
    return result


class RefreshTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.posts = {
            "status": "rate-limited",
            "verifiedAt": (self.now - timedelta(hours=39)).isoformat(),
            "retryAt": int((self.now + timedelta(minutes=30)).timestamp() * 1000),
        }
        self.edition = {"status": "ok", "verifiedAt": self.now.isoformat()}
        self.saved = {
            "posts": [{"url": "https://x.com/AlanBoulhimez/status/12345", "text": "Post", "date": "2026-12-06"}],
            "edition": {"url": "https://www.linkedin.com/pulse/newsletter"},
        }

        self.expected = dict(self.saved["posts"][0], confirmedAt=self.now.isoformat())

    def result(self, status=503, state="retry", started=None):
        return response(status, {
            "state": state, "started": started or self.now.isoformat(), "finished": self.now.isoformat(),
            "checks": {"posts": self.posts, "edition": self.edition},
        })

    def run_step(self, *responses, event="push", etag='"stored"'):
        output = io.StringIO()
        with patch("http.client.HTTPSConnection") as connect, patch("time.sleep"), \
                patch.dict(os.environ, GITHUB_EVENT_NAME=event), redirect_stdout(output):
            conn = connect.return_value
            site = iter([*responses, response(200, self.saved, etag)])
            def endpoint():
                path = conn.request.call_args.args[1]
                if path.endswith("/latest-post.json"):
                    self.assertEqual(connect.call_args.args[0], "raw.githubusercontent.com")
                    return response(200, self.expected)
                item = next(site)
                if isinstance(item, BaseException):
                    raise item
                return item
            conn.getresponse.side_effect = endpoint
            try:
                exec(step, {})
            except SystemExit as exit_status:
                if exit_status.code != 0:
                    return "fail"
            except (ValueError, KeyError, TypeError, IndexError, OSError):
                return "fail"
            finally:
                self.paths = [call.args[1] for call in conn.request.call_args_list if call.args[1].startswith('/api/')]
                self.assertLessEqual(self.paths.count(refresh_path), 1)
            return "warn" if "::warning::" in output.getvalue() else "pass"

    def test_throttled_with_a_saved_post(self):
        self.assertEqual(self.run_step(self.result()), "warn")
        self.assertEqual(self.paths, [refresh_path, feed_path])
        self.posts["verifiedAt"] = (self.now - timedelta(hours=3)).isoformat()
        self.assertEqual(self.run_step(self.result(202, "deferred")), "warn")
        self.assertEqual(self.run_step(self.result()), "fail")  # unexplained 503

    def test_storage_failures(self):
        self.assertEqual(self.run_step(self.result(), etag='"home-seed-v1"'), "fail")
        self.assertEqual(self.run_step(self.result(), etag=None), "fail")
        self.assertEqual(self.run_step(self.result(), response(503, {})), "fail")
        stale = (self.now - timedelta(minutes=5)).isoformat()
        self.assertEqual(self.run_step(self.result(started=stale)), "fail")
        self.saved["posts"] = []
        self.assertEqual(self.run_step(self.result()), "fail")

    def test_bad_or_expired_verification(self):
        self.posts["verifiedAt"] = (self.now - timedelta(hours=48)).isoformat()
        self.assertEqual(self.run_step(self.result()), "fail")
        self.assertEqual(self.run_step(self.result(202, "deferred")), "fail")
        del self.posts["verifiedAt"]
        self.assertEqual(self.run_step(self.result()), "fail")

    def test_bad_deadlines(self):
        for delta in (-1, 25):
            self.posts["retryAt"] = (self.now + timedelta(hours=delta)).timestamp() * 1000
            self.assertEqual(self.run_step(self.result()), "fail")

    def test_unrelated_failures(self):
        self.assertEqual(self.run_step(TimeoutError()), "fail")
        self.assertEqual(self.run_step(self.result(502)), "fail")
        self.assertEqual(self.run_step(response(503, b"not JSON")), "fail")
        self.assertEqual(self.run_step(self.result(503, "current")), "fail")
        self.edition["status"] = "error"
        self.assertEqual(self.run_step(self.result()), "fail")

    def test_scheduled_run_reuses_recent_work(self):
        self.assertEqual(self.run_step(self.result(), event="schedule"), "warn")
        self.assertEqual(self.paths, [status_path, feed_path])
        self.posts = {"status": "ok", "verifiedAt": self.now.isoformat()}
        self.assertEqual(self.run_step(self.result(200, "current"), event="schedule"), "pass")
        self.assertEqual(self.paths, [status_path, feed_path])

    def test_retry_is_due(self):
        self.posts["retryAt"] = (self.now - timedelta(seconds=10)).timestamp() * 1000
        before = self.result()
        self.posts = {"status": "ok", "verifiedAt": self.now.isoformat()}
        self.assertEqual(self.run_step(before, self.result(200, "current"), event="schedule"), "pass")
        self.assertEqual(self.paths, [status_path, refresh_path, feed_path])

    def test_concurrent_refresh(self):
        busy = self.result(200, "checking")
        self.posts = {"status": "ok", "verifiedAt": self.now.isoformat()}
        self.assertEqual(self.run_step(busy, self.result(200, "current")), "pass")
        self.assertEqual(self.paths, [refresh_path, status_path, feed_path])
        self.assertEqual(self.run_step(*[busy] * 5), "fail")

    def test_success_requires_persisted_content(self):
        self.posts = {"status":"ok", "verifiedAt":self.now.isoformat()}
        self.assertEqual(self.run_step(self.result(200,"current"), etag='"home-seed-v1"'), "fail")
        self.expected["url"] = "https://x.com/AlanBoulhimez/status/2134193392796012647"
        self.assertEqual(self.run_step(self.result(200,"current")), "warn")
        self.expected["confirmedAt"] = (self.now - timedelta(hours=25)).isoformat()
        self.assertEqual(self.run_step(self.result(200,"current")), "fail")
        self.saved["posts"][0]["url"] = self.expected["url"]
        self.assertEqual(self.run_step(self.result(200,"current")), "pass")

    def test_lagging_requires_owner_confirmation(self):
        self.posts.update(status="lagging",verifiedAt=self.now.isoformat())
        self.assertEqual(self.run_step(self.result(202,"deferred")), "fail")
        self.posts["source"] = "owner"
        self.assertEqual(self.run_step(self.result(202,"deferred")), "warn")
        self.posts["writeError"] = "storage unavailable"
        self.assertEqual(self.run_step(self.result(202,"deferred")), "fail")
