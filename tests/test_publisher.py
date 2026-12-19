"""Offline checks for the optional timeline reader. No secrets or network needed."""

import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import publisher


AUTHOR = "1643621101694582791"
PREFIX = "https://x.com/AlanBoulhimez/status/"
TOKEN = "offline-test-only"
NOW = datetime(2026, 12, 19, 8, 33, 8, tzinfo=timezone.utc)
# Freeze the original latest-post.json example. The live record will change.
ID = 2134193392796012647
SINCE = ID - 3
TEXT = "What did investors buy in 2026?\n\nI tracked net flows across 5 large US listings."
CREDITS = {"free_balance": 100, "prepaid_balance": 0, "total_balance": 100}


def row(**overrides):
    return {
        "id": str(ID), "author_id": AUTHOR, "text": TEXT,
        "created_at": "2026-12-19T07:45:30.895Z", **overrides,
    }


def page(*rows):
    return {"meta": {"result_count": len(rows)}, "data": list(rows)}


class TimelineTest(unittest.TestCase):
    def setUp(self):
        transport = patch.object(publisher, "x_get")
        self.get = transport.start()
        self.addCleanup(transport.stop)

    def read(self, timeline):
        self.get.side_effect = [{"data": CREDITS.copy()}, timeline]
        return publisher.timeline(TOKEN, SINCE, NOW)

    def test_credit_check_then_fixed_account_and_exact_cursor(self):
        self.assertEqual(self.read(page(row())), [{
            "url": PREFIX + str(ID), "date": "2026-12-19", "text": TEXT,
        }])
        self.assertEqual(self.get.call_count, 2)
        credits, timeline = self.get.call_args_list
        self.assertEqual(credits.args, ("/2/usage/credits", TOKEN))
        path, token = timeline.args
        self.assertEqual(token, TOKEN)
        self.assertNotIn(TOKEN, path)
        url = urlsplit(path)
        self.assertFalse(url.netloc or url.scheme)
        self.assertEqual(url.path, f"/2/users/{AUTHOR}/tweets")
        query = parse_qs(url.query)
        self.assertEqual(query["since_id"], [str(SINCE)])
        self.assertEqual(set(query["exclude"][0].split(",")), {"replies", "retweets"})
        self.assertEqual(query["max_results"], ["5"])

    def test_quoted_note_and_two_newest_originals_in_order(self):
        rows = page(
            row(id=str(ID - 2), text="Third"),
            row(text="Short…", note_tweet={"text": "Full post"},
                referenced_tweets=[{"type": "quoted", "id": "2129608701254263176"}]),
            row(id=str(ID - 1), text="Second"),
        )
        self.assertEqual(self.read(rows), [
            {"url": PREFIX + str(ID), "date": "2026-12-19", "text": "Full post"},
            {"url": PREFIX + str(ID - 1), "date": "2026-12-19", "text": "Second"},
        ])

    def test_valid_empty_timeline(self):
        for payload in (page(), {"meta": {"result_count": 0}}):
            with self.subTest(payload=payload):
                self.assertEqual(self.read(payload), [])

    def test_rejects_partial_or_malformed_results(self):
        for payload in (
            {}, {"data": [row()]}, {"meta": {"result_count": 1}},
            {**page(row()), "errors": [{"detail": "incomplete"}]},
            {"meta": {"result_count": 2}, "data": [row()]},
            {"meta": {"result_count": 0}, "data": None},
            page(row(), row()), page(None),
        ):
            with self.subTest(payload=payload), self.assertRaises(publisher.PublishError):
                self.read(payload)

    def test_rejects_untrusted_rows_even_alongside_a_valid_post(self):
        for change in (
            {"author_id": "123"}, {"id": str(SINCE)}, {"id": str(SINCE - 1)},
            {"id": ID - 1}, {"id": "000123"}, {"id": "123/other"},
            {"text": "  "}, {"text": None}, {"created_at": "2026-02-31T07:45:30Z"},
            {"created_at": "2026-12-18T07:45:30Z"}, {"in_reply_to_user_id": AUTHOR},
            {"referenced_tweets": [{"type": "replied_to", "id": "123"}]},
            {"referenced_tweets": [{"type": "retweeted", "id": "123"}]},
            {"referenced_tweets": [{"type": "unknown", "id": "123"}]},
        ):
            other = row(**{"id": str(ID - 1), **change})
            with self.subTest(change=change), self.assertRaises(publisher.PublishError):
                self.read(page(row(), other))

    def test_no_timeline_request_on_invalid_or_nonfree_credit(self):
        for balances in (
            {}, {"free_balance": 100},
            {"free_balance": 0, "prepaid_balance": 0, "total_balance": 0},
            {"free_balance": 0, "prepaid_balance": 100, "total_balance": 100},
            {**CREDITS, "prepaid_balance": 1, "total_balance": 101},
            {**CREDITS, "free_balance": -1}, {**CREDITS, "free_balance": None},
        ):
            self.get.reset_mock()
            self.get.side_effect = [{"data": balances}]
            with self.subTest(balances=balances):
                with self.assertRaises(publisher.PublishError):
                    publisher.timeline(TOKEN, SINCE, NOW)
                self.get.assert_called_once_with("/2/usage/credits", TOKEN)

    def test_deadline_stops_all_api_requests(self):
        for day in (27, 28):
            expired = datetime(2027, 9, day, tzinfo=timezone.utc)
            with self.subTest(expired=expired), self.assertRaises(publisher.PublishError):
                publisher.timeline(TOKEN, SINCE, expired)
        self.get.assert_not_called()


class PublishTest(unittest.TestCase):
    def setUp(self):
        self.before = {"posts": [{"url": PREFIX + str(SINCE), "text": "old", "date": "2026-12-19"}],
                       "edition": {"url": "https://www.linkedin.com/pulse/example", "title": "one"}}
        self.new = {"url": PREFIX + str(ID), "text": TEXT, "date": "2026-12-19"}
        self.after = dict(self.before, posts=[self.new, self.before["posts"][0]])

    @patch.object(publisher, "put")
    def test_conflict_preserves_concurrent_newsletter(self, put):
        put.side_effect = [412, 200]
        first = dict(self.before, edition=dict(self.before["edition"], title="newest"))
        second = dict(self.after, edition=first["edition"])
        responses = iter([(200, first, '"new"'), (200, second, '"final"')])
        self.assertEqual(publisher.publish(TOKEN, self.before, '"one"', [self.new], lambda path: next(responses)), second)
        self.assertEqual(put.call_args_list[-1].args, (TOKEN, '"new"', second))

    @patch.object(publisher, "put")
    def test_no_rewrite_or_downgrade(self, put):
        for changes in ([], [self.new], self.before["posts"]):
            self.assertEqual(publisher.publish(TOKEN, self.after, '"one"', changes, None), self.after)
        put.assert_not_called()

    @patch.object(publisher, "put")
    def test_must_read_back_and_never_follow_redirects(self, put):
        for code in (412, 301, 401, 200, None, 503):
            put.reset_mock()
            put.return_value = code
            with self.assertRaises(publisher.PublishError):
                publisher.publish(TOKEN, self.before, '"one"', [self.new], lambda path: (200, self.before, '"one"'))
            self.assertEqual(put.call_count, 3 if code == 412 else 1)

    @patch.object(publisher, "put", return_value=None)
    def test_lost_response_does_not_repeat_put(self, put):
        self.assertEqual(publisher.publish(TOKEN, self.before, '"one"', [self.new],
                                           lambda path: (200, self.after, '"two"')), self.after)
        put.assert_called_once()

    @patch.object(publisher, "HTTPSConnection")
    def test_secret_scope(self, connection):
        connection.return_value.getresponse.return_value.status = 200
        publisher.put(TOKEN, '"one"', self.after)
        self.assertEqual(connection.call_args.args[0], "alanboulhimez.com")
        args, kwargs = connection.return_value.request.call_args
        self.assertEqual(args, ("PUT", "/api/home-feed"))
        self.assertEqual(kwargs["headers"]["X-Homepage-Feed-Key"], TOKEN)
        self.assertEqual(kwargs["headers"]["If-Match"], '"one"')
        self.assertNotIn(TOKEN.encode(), kwargs["body"])

    @patch.object(publisher, "put", return_value=200)
    def test_only_confirmed_media_suffix_can_be_removed(self, put):
        url = "https://t.co/a12B"
        old = {**self.new, "text": TEXT + " " + url}
        media = row(attachments={"media_keys": ["123"]}, entities={"urls": [
            {"url": url, "expanded_url": PREFIX + str(ID) + "/video/1"}]})
        self.assertEqual(publisher.visible_text(media, old["text"]), TEXT)
        self.assertEqual(publisher.visible_text(row(), old["text"]), old["text"])
        before = dict(self.after, posts=[old, self.before["posts"][0]])
        result = publisher.publish(TOKEN, before, '"one"', [self.new], lambda path: (200, self.after, '"two"'))
        self.assertEqual(result, self.after)
        self.assertEqual(publisher.publish(TOKEN, self.after, '"two"', [old], None), self.after)
        put.assert_called_once()
