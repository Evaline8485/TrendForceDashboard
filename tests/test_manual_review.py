"""The review queue: what it keeps, and that a run cut off while saving does not damage it."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import manual_review as mr

NOW = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)


def post(days_ago, now=NOW, **fields):
    return {'timestamp': (now - timedelta(days=days_ago)).isoformat(), 'automated': {'sentiment': 'neutral'}, **fields}


def made(days_ago):
    """A rising-KOL call or a summary."""
    return {'generated_at': (NOW - timedelta(days=days_ago)).isoformat(), 'automated': {}}


class UpdateQueueTests(unittest.TestCase):
    def test_removes_what_is_older_than_90_days(self):
        queue = {'old': post(90.01), 'recent': post(89.99), 'old call': made(91), 'recent call': made(89)}
        self.assertEqual(mr.update_queue(queue, {}, NOW),
                         ({'recent': queue['recent'], 'recent call': queue['recent call']}, 0, 0, 2))

    def test_dates_as_the_scrapers_write_them(self):
        # 90 days before NOW is 2026-10-04 12:00 UTC
        for written, stays in (('2026-10-04T12:00:00Z', True), ('2026-10-04T11:59:59.999Z', False),
                               ('2026-10-04T20:00:00+08:00', True), ('2026-10-04T19:59:59+08:00', False),
                               ('2026-10-04T12:00:00.000001+00:00', True)):
            with self.subTest(written):
                after, *_ = mr.update_queue({'a': {'timestamp': written, 'automated': {}}}, {}, NOW)
                self.assertEqual('a' in after, stays)

    def test_no_readable_date_counts_as_old(self):
        queue = {'empty': {'timestamp': '', 'automated': {}}, 'odd': {'timestamp': '3 days ago', 'automated': {}},
                 'none': {'automated': {}}}
        self.assertEqual(mr.update_queue(queue, {}, NOW), ({}, 0, 0, 3))

    def test_old_posts_still_in_the_data_do_not_come_back(self):
        after, added, refreshed, removed = mr.update_queue({}, {'old': post(120), 'recent': post(1)}, NOW)
        self.assertEqual((list(after), added, refreshed, removed), (['recent'], 1, 0, 0))

    def test_new_records_start_unreviewed(self):
        after, *_ = mr.update_queue({}, {'a': post(1)}, NOW)
        self.assertEqual(after['a'], {**post(1), 'status': 'pending', 'reviewer': None, 'reviewed_at': None,
                                      'correction': None, 'notes': None})

    def test_a_refresh_keeps_the_review(self):
        reviewed = post(5, status='corrected', reviewer='r', correction={'sentiment': 'positive'}, notes='n')
        found = {'a': post(5, automated={'sentiment': 'negative'})}
        self.assertEqual(mr.update_queue({'a': reviewed}, found, NOW),
                         ({'a': {**reviewed, 'automated': {'sentiment': 'negative'}}}, 0, 1, 0))


class BuildTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = os.path.join(d.name, 'queue.json')
        self.now = datetime.now(timezone.utc)
        self.posts = [{'platform': 'X', 'handle': 'h', 'text': text, 'sentiment': 'neutral', 'sentiment_score': 0.0,
                       'timestamp': post(days, self.now)['timestamp']} for text, days in (('new post', 2), ('old post', 200))]
        patcher = mock.patch.multiple(
            mr, QUEUE_FILE=self.path, FUZZY_TRENDS_FILE=os.path.join(d.name, 'none'),
            DAILY_SUMMARIES_FILE=os.path.join(d.name, 'none'), load_dashboard_posts=lambda: self.posts,
            cluster_posts=lambda posts, n: (None, None, SimpleNamespace(cluster_centers_=[0]), [0, 0]),
            label_cluster=lambda vectorizer, center: ['dram'])
        patcher.start()
        self.addCleanup(patcher.stop)

    def saved(self):
        with open(self.path, encoding='utf-8') as f:
            return f.read()

    def test_saves_the_last_90_days_only(self):
        mr.save_queue({'from August': post(150, self.now), 'from last week': post(7, self.now)})
        for _ in range(2):  # the second run must find the same
            mr.build()
            self.assertEqual([r.get('text_excerpt', '') for r in mr.load_queue().values()], ['', 'new post'])

    def test_no_posts_leaves_the_queue_alone(self):
        mr.save_queue({'from August': post(150, self.now)})
        before, self.posts = self.saved(), []
        mr.build()
        self.assertEqual(self.saved(), before)

    def test_a_damaged_queue_is_not_overwritten(self):
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write('{"a": {"times')
        with self.assertRaises(json.JSONDecodeError):
            mr.build()
        self.assertEqual(self.saved(), '{"a": {"times')


class SaveQueueTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = os.path.join(d.name, 'analysis', 'review_queue.json')
        patcher = mock.patch.object(mr, 'QUEUE_FILE', self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_saves_and_loads(self):
        self.assertEqual(mr.load_queue(), {})
        mr.save_queue({'a': {'status': 'corrected', 'notes': '台積電'}})
        self.assertEqual(mr.load_queue(), {'a': {'status': 'corrected', 'notes': '台積電'}})
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ['review_queue.json'])

    def test_cut_off_while_saving_keeps_the_last_one(self):
        mr.save_queue({'a': 1})
        def half(queue, f, **kw):
            f.write('{"a": 1, "b"')
            raise KeyboardInterrupt
        with mock.patch.object(json, 'dump', half), self.assertRaises(KeyboardInterrupt):
            mr.save_queue({'a': 1, 'b': 2})
        self.assertEqual(mr.load_queue(), {'a': 1})

    def test_removes_what_a_cut_off_save_left_behind(self):
        mr.save_queue({'a': 1})
        other = os.path.join(os.path.dirname(self.path), 'sentiment.json.1.tmp')
        for name in (f'{self.path}.1.tmp', other):  # 1: never this process
            with open(name, 'w', encoding='utf-8') as f:
                f.write('{"a": 1, "b"')
        mr.save_queue({'a': 2})
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.path))), ['review_queue.json', os.path.basename(other)])
        self.assertEqual(mr.load_queue(), {'a': 2})


if __name__ == '__main__':
    unittest.main()
