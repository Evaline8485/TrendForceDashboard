"""
X's likes, reposts and replies (2026-12-29): X changed the label they are read
from, and for two weeks every post was stored with 0 of everything. These
tests cover what the dashboard does about it: a post that was never read is
not mistaken for one nobody liked, in the rising topics and in the X Video
Ranking, which ranks by likes or reposts now that X hides views. Run from the
repo root:

    python3 -m unittest tests.test_x_counts -v
"""
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest import mock

BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, BASE)

import cluster_topics  # noqa: E402
import fuzzy_trend  # noqa: E402
import video_ranking  # noqa: E402

NODE = shutil.which('node')
UTC = timezone.utc
FIX = cluster_topics.X_COUNTS_FIXED_AT
NOW = FIX + timedelta(hours=12)


def row(at, views='0', likes='0', retweets='0', replies='0', **extra):
    return {'timestamp': at.isoformat(), 'views': views, 'likes': likes, 'retweets': retweets, 'replies': replies, **extra}


class CountsRead(unittest.TestCase):
    def test_before_the_fix_nothing_at_all_means_not_read(self):
        before = FIX - timedelta(days=1)
        self.assertFalse(cluster_topics.x_counts_read(row(before)))
        self.assertFalse(cluster_topics.x_counts_read(row(before, views='', likes='')))
        for column in ('views', 'likes', 'retweets', 'replies'):
            self.assertTrue(cluster_topics.x_counts_read(row(before, **{column: '3'})), column)

    def test_from_the_fix_on_zero_is_zero(self):
        self.assertTrue(cluster_topics.x_counts_read(row(FIX)))
        # the CSVs hold Taiwan time; the same moment, one second either side
        taiwan = timezone(timedelta(hours=8))
        self.assertTrue(cluster_topics.x_counts_read(row((FIX + timedelta(seconds=1)).astimezone(taiwan))))
        self.assertFalse(cluster_topics.x_counts_read(row((FIX - timedelta(seconds=1)).astimezone(taiwan))))

    def test_a_time_that_cannot_be_placed_counts_as_before(self):
        for stamp in ('', 'soon', '2026-12-30T10:00:00'):
            self.assertFalse(cluster_topics.x_counts_read({'timestamp': stamp}), stamp)
            self.assertTrue(cluster_topics.x_counts_read({'timestamp': stamp, 'likes': '2'}), stamp)

    def test_loaded_posts_carry_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'a.csv')
            rows = [row(FIX - timedelta(days=2), text='never read', tweetUrl='u1'),
                    row(FIX - timedelta(days=2), likes='5', text='was read', tweetUrl='u2'),
                    row(NOW, text='nobody liked it', tweetUrl='u3')]
            with open(path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            posts = cluster_topics.load_x_posts('a', path)
        self.assertEqual([p['counts_read'] for p in posts], [False, True, True])
        self.assertEqual([p['interaction'] for p in posts], [0, 5, 0])


class RisingTopics(unittest.TestCase):
    def posts(self, hours_ago, interactions, read=True):
        return [{'handle': f'h{i}', 'ts': NOW - timedelta(hours=hours_ago), 'interaction': n, 'counts_read': read}
                for i, n in enumerate(interactions)]

    def accel(self, posts, hours=24):
        return fuzzy_trend.compute_entity_metrics({'t': posts}, NOW, hours)[1]['t']

    def test_counts_coming_back_are_not_a_surge(self):
        self.assertIsNone(self.accel(self.posts(2, [40, 60]) + self.posts(30, [0, 0, 0], read=False)))

    def test_counts_going_missing_are_not_a_slump(self):
        self.assertIsNone(self.accel(self.posts(2, [0, 0], read=False) + self.posts(30, [40, 60])))

    def test_two_readable_periods_compare_as_before(self):
        self.assertAlmostEqual(self.accel(self.posts(2, [40, 60]) + self.posts(30, [20, 30])), 1.0)
        # a real zero counts, and a topic that is new still jumps
        self.assertAlmostEqual(self.accel(self.posts(2, [50, 0]) + self.posts(30, [50])), -0.5)
        self.assertAlmostEqual(self.accel(self.posts(2, [8, 12])), 10.0)

    def test_a_partly_read_period_goes_by_the_posts_that_were_read(self):
        prior = self.posts(30, [20, 30]) + self.posts(31, [0], read=False)
        self.assertAlmostEqual(self.accel(self.posts(2, [50]) + prior), 1.0)
        mostly_unread = self.posts(30, [20]) + self.posts(31, [0, 0], read=False)
        self.assertIsNone(self.accel(self.posts(2, [50]) + mostly_unread))

    def test_what_cannot_be_compared_scores_like_no_change_but_is_not_called_one(self):
        flat = self.posts(2, [50]) + self.posts(30, [50])
        unread = self.posts(2, [40]) + self.posts(30, [0], read=False)
        up = self.posts(2, [90]) + self.posts(30, [30])
        ranked = fuzzy_trend.rank_entities({'flat': flat, 'unread': unread, 'up': up}, NOW, 24,
                                           lambda *a: fuzzy_trend.topic_rationale(*a, '1d'))
        by_key = {r['key']: r for r in ranked}
        self.assertEqual(ranked[0]['key'], 'up')
        self.assertEqual(by_key['unread']['rising_score'], by_key['flat']['rising_score'])
        self.assertIsNone(by_key['unread']['engagement_acceleration'])
        self.assertEqual(by_key['unread']['rationale'], 'volume +0% vs prior 1d, 1 account(s) posting')
        self.assertEqual(by_key['flat']['rationale'], 'volume +0% vs prior 1d, engagement rate +0%, 1 account(s) posting')
        self.assertEqual(fuzzy_trend.kol_rationale(0.5, None, 1, '1d'), 'posts +50% vs prior 1d')
        self.assertEqual(fuzzy_trend.kol_rationale(0.5, -0.25, 1, '1d'), 'posts +50%, engagement -25% vs prior 1d')

    def test_other_platforms_have_no_such_mark(self):
        posts = [{k: v for k, v in p.items() if k != 'counts_read'} for p in self.posts(2, [30]) + self.posts(30, [10])]
        self.assertAlmostEqual(self.accel(posts), 2.0)


class VideoRanking(unittest.TestCase):
    def video(self, name, likes=0, retweets=0, hours_ago=1.0):
        return {'handle': name, 'likes': likes, 'retweets': retweets, '_ts': NOW - timedelta(hours=hours_ago)}

    def names(self, posts):
        return [p['handle'] for p in posts]

    def test_likes_first_then_reposts_then_the_newer_one(self):
        posts = [self.video('old', 5, 1, 9), self.video('few', 2, 90), self.video('new', 5, 1, 1), self.video('shared', 5, 4, 20)]
        self.assertEqual(self.names(video_ranking.pick_top(posts)), ['shared', 'new', 'old', 'few'])

    def test_the_top_by_reposts_is_shipped_too(self):
        posts = [self.video(f'liked{i}', 100 - i) for i in range(10)] + [self.video('reposted', 0, 50)]
        top = video_ranking.pick_top(posts, limit=3)
        self.assertEqual(self.names(top), ['liked0', 'liked1', 'liked2', 'reposted'])

    def test_run_leaves_out_what_was_never_read_and_says_how_many(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.mkdir(os.path.join(tmp, 'x'))
            rows = [{**row(at, likes=likes), 'handle': f'@{name}', 'tweetUrl': f'https://x.com/{name}/status/1',
                     'text': 'HBM chip line', 'topic': ''}
                    for name, at, likes in (('hit', NOW, '9'), ('quiet', NOW - timedelta(hours=1), '0'),
                                            ('unread', FIX - timedelta(hours=1), '0'), ('earlier', FIX - timedelta(days=3), '4'))]
            with open(os.path.join(tmp, 'x', 'video_discovery.csv'), 'w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            out = os.path.join(tmp, 'analysis', 'video_ranking.json')
            os.mkdir(os.path.dirname(out))
            with mock.patch.multiple(video_ranking, OUT_FILE=out, RISING_TOPICS_FILE=os.path.join(tmp, 'none.json'),
                                     ACCOUNT_LOCATIONS_FILE=os.path.join(tmp, 'none.json'),
                                     PLATFORM_ACCOUNTS={'X': {'dir': os.path.join(tmp, 'x'), 'own': [], 'competitors': []}}), \
                    redirect_stdout(io.StringIO()):
                video_ranking.main()
            with open(out, encoding='utf-8') as f:
                result = json.load(f)
        self.assertEqual(self.names(result['1d']), ['hit', 'quiet'])
        self.assertEqual(self.names(result['1w']), ['hit', 'earlier', 'quiet'])
        self.assertEqual((result['_unread']['4h'], result['_unread']['1d'], result['_unread']['1w']), (0, 1, 1))
        self.assertNotIn('counts_read', result['1d'][0])
        self.assertNotIn('_ts', result['1d'][0])


class BuiltPage(unittest.TestCase):
    """docs/index.html, the file GitHub Pages serves."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(BASE, 'docs', 'index.html'), encoding='utf-8') as f:
            cls.page = f.read()

    def const(self, name):
        start = self.page.index(f'const {name} = ') + len(f'const {name} = ')
        return json.JSONDecoder().raw_decode(self.page, start)[0]

    def test_the_menu_offers_likes_and_reposts(self):
        menu = re.search(r'<select id="video-metric-select">(.*?)</select>', self.page, re.S).group(1)
        self.assertEqual(re.findall(r'value="(\w+)"( selected)?', menu), [('likes', ' selected'), ('retweets', '')])
        self.assertNotIn('<th>Views</th>', self.page)

    def test_every_range_comes_in_likes_order(self):
        ranking = self.const('VIDEO_RANKING')
        self.assertEqual(set(ranking), set(video_ranking.RANGES))
        self.assertEqual(set(self.const('VIDEO_UNREAD')), set(video_ranking.RANGES))
        for range_key, posts in ranking.items():
            likes = [p['likes'] for p in posts]
            self.assertEqual(likes, sorted(likes, reverse=True), range_key)

    @unittest.skipUnless(NODE, 'needs node')
    def test_the_page_script_ranks_by_either_and_says_what_is_left_out(self):
        script = self.page[self.page.index('  const MAX_VIDEO_RESULTS = '):]
        script = script[:script.index("  document.addEventListener('input'")]
        post = lambda name, likes, retweets: {'handle': name, 'likes': likes, 'retweets': retweets, 'text': '<b>x</b>', 'topic': 'DRAM',
                                              'region': None, 'url': 'https://x.com/a/status/1'}
        stub = '''
            const VIDEO_RANKING = %s, VIDEO_UNREAD = {'1d': 1234, '1h': 0, '4h': 1};
            const box = {innerHTML: ''}, menu = {value: 'likes'};
            const document = {getElementById: (id) => id === 'video-ranking-content' ? box : menu,
                              querySelectorAll: () => [{value: ''}]};
            const escapeHtml = (s) => String(s).replace(/</g, '&lt;'), escapeAttr = escapeHtml;
            const show = (range, metric) => { menu.value = metric; renderVideoRanking(range); return box.innerHTML; };
        ''' % json.dumps({'1d': [post('a', 9, 1), post('b', 5, 7), post('c', 5, 1)], '1h': [post('a', 9, 1)], '4h': []})
        done = subprocess.run([NODE, '-e', stub + script + '''
            console.log(JSON.stringify([show('1d', 'likes'), show('1d', 'retweets'), show('1h', 'likes'), show('4h', 'likes')]))'''],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        likes, reposts, nothing_left_out, nothing_to_rank = json.loads(done.stdout)
        order = lambda html: re.findall(r'cell-primary">(\w+)<', html)
        self.assertEqual((order(likes), order(reposts)), (['a', 'b', 'c'], ['b', 'a', 'c']))
        self.assertIn('Not ranked: 1,234 older videos with no likes', likes)
        self.assertIn('&lt;b>x', likes)
        self.assertNotIn('Not ranked', nothing_left_out)
        self.assertIn('No video posts to rank', nothing_to_rank)
        self.assertIn('Not ranked: 1 older video with', nothing_to_rank)


if __name__ == '__main__':
    unittest.main()
