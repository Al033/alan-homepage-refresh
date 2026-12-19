"""Run offline with python3 -m unittest discover -s tests."""

import io
import json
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
post = b'<a href="https://x.com/AlanBoulhimez/status/12345">View original post</a>'


class RefreshTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.posts = {
            "status": "rate-limited",
            "verifiedAt": (self.now - timedelta(hours=39)).isoformat(),
            "retryAt": int((self.now + timedelta(minutes=30)).timestamp() * 1000),
        }
        self.edition = {"status": "ok", "verifiedAt": self.now.isoformat()}

    def run_step(self, status=503, state="retry", page=post, raw=None):
        checks = {"posts": self.posts, "edition": self.edition}
        body = json.dumps({"state": state, "checks": checks}).encode() if raw is None else raw
        api, home = Mock(status=status), Mock(status=200)
        api.read.return_value, home.read.return_value = body, page
        output = io.StringIO()
        with patch("http.client.HTTPSConnection") as connect, redirect_stdout(output):
            conn = connect.return_value
            conn.getresponse.side_effect = [api, home]
            try:
                exec(step, {})
            except SystemExit as exit_status:
                if exit_status.code != 0:
                    return "fail"
            except (ValueError, KeyError, TypeError):
                return "fail"
            paths = [call.args[1] for call in conn.request.call_args_list]
            self.assertEqual(paths.count("/api/refresh-publications"), 1)
            if "::warning::" in output.getvalue():
                self.assertEqual(paths, ["/api/refresh-publications", "/"])
                return "warn"
            return "pass"

    def test_throttled_with_a_public_post(self):
        self.assertEqual(self.run_step(), "warn")
        self.assertEqual(self.run_step(202, "deferred"), "warn")

    def test_no_usable_cache(self):
        self.assertEqual(self.run_step(page=b"no posts"), "fail")
        del self.posts["verifiedAt"]
        self.assertEqual(self.run_step(), "fail")

    def test_staleness_limit_applies_to_both_responses(self):
        self.posts["verifiedAt"] = (self.now - timedelta(hours=48)).isoformat()
        self.assertEqual(self.run_step(), "fail")
        self.assertEqual(self.run_step(202, "deferred"), "fail")

    def test_bad_deadlines(self):
        for delta in (-1, 25):
            self.posts["retryAt"] = (self.now + timedelta(hours=delta)).timestamp() * 1000
            self.assertEqual(self.run_step(), "fail")

    def test_unrelated_failures(self):
        self.assertEqual(self.run_step(502), "fail")
        self.assertEqual(self.run_step(raw=b"not JSON"), "fail")
        self.assertEqual(self.run_step(503, "current"), "fail")
        self.edition["status"] = "error"
        self.assertEqual(self.run_step(), "fail")

    def test_recovery(self):
        self.posts = {"status": "ok", "verifiedAt": self.now.isoformat()}
        self.assertEqual(self.run_step(200, "current"), "pass")
