"""
Tests for the topics nlp_sentiment.py's Sentiment-tab widgets name: FR-01's
fixed taxonomy since 2026-12-28, instead of a K-Means clustering of each
window labelled with the clusters' most frequent words ("日至",
"個月 / 年前"). Run from the repo root:

    python3 -m unittest tests.test_nlp_sentiment_topics -v
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

import nlp_sentiment as ns  # noqa: E402

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone(timedelta(hours=8)))
TAXONOMY = [
    {'code': 'D', 'name': 'CSP / 資料中心', 'keywords': ['資料中心', 'Meta']},
    {'code': 'F', 'name': '晶圓代工 / 先進製程', 'keywords': ['台積電']},
    {'code': 'K', 'name': 'AI 模型 / 應用', 'keywords': ['OpenAI']},
    {'code': 'M', 'name': '台股市場', 'keywords': ['台股']},
]
NAMES = {t['code']: t['name'] for t in TAXONOMY}


def post(text, hours_ago=1.0, interaction=10, sentiment='neutral', platform='Facebook', handle='yutinghaosfinance',
         raw=None):
    """A post as load_dashboard_posts returns it: text is the cleaned copy,
    raw_text what was posted."""
    ts = NOW - timedelta(hours=hours_ago)
    return {'platform': platform, 'handle': handle, 'timestamp': ts.isoformat(), 'ts': ts, 'text': text,
            'raw_text': raw or text, 'url': f'https://example.com/{hash((text, hours_ago))}', 'interaction': interaction,
            'likes': interaction, 'replies': 0, 'sentiment': sentiment, 'sentiment_score': 0.0, 'entities': []}


POSTS = [
    post('資料中心 擴建', interaction=900),
    post('資料中心 缺電', hours_ago=3, interaction=300, sentiment='negative'),
    post('台積電 蓋 資料中心', hours_ago=5, interaction=50, sentiment='positive'),  # two topics
    post('台積電 熊本 起薪', hours_ago=7, interaction=700, handle='technewsinside'),
    post('台股 盤中', hours_ago=2, interaction=20, handle='ctee.fans'),
    post('日至 日至 演唱會', hours_ago=4, interaction=5000),                          # no topic
    post('個月 年前 人死亡', hours_ago=6, interaction=40, handle='clubhousetechjob'),  # no topic
]


def labels_in(dashboard):
    """Every topic label the dashboard shows, as {widget: [labels]}."""
    w = dashboard['widgets']
    return {
        'temperature_bar': [b['label'] for b in w['temperature_bar']],
        'top_engagement': [r['label'] for r in w['top_engagement_ranking']],
        'heatmap': [r['label'] for r in w['topic_sentiment_heatmap']],
        'trend': [t['label'] for b in w['sentiment_trend_curve'] for t in b['top_topics']],
        'coverage': [r['top_topic_label'] for r in w['coverage_focus_ranking']],
    }


class SentimentTopicTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(ns, 'load_topic_taxonomy', lambda: TAXONOMY)
        patcher.start()
        self.addCleanup(patcher.stop)

    def dashboard(self, posts, time_range='1d'):
        names, tagged = ns.tag_topics(posts)
        return ns.build_dashboard(tagged, time_range, NOW, names)

    def test_every_widget_names_taxonomy_topics(self):
        catchall = '其他（未歸類，2 篇）'
        labels = labels_in(self.dashboard(POSTS))
        self.assertEqual(labels['temperature_bar'][-1], catchall)
        self.assertEqual(labels['top_engagement'][-1], catchall)
        for widget, found in labels.items():
            allowed = set(NAMES.values()) | ({catchall} if widget in ('temperature_bar', 'top_engagement') else set())
            if widget == 'coverage':
                allowed.add(ns.NO_TOPIC_LABEL)
            self.assertTrue(found, widget)
            self.assertLessEqual(set(found), allowed, widget)

    def test_a_post_counts_for_every_topic_it_matches(self):
        w = self.dashboard(POSTS)['widgets']
        eng = {r['topic_id']: (r['total_engagement'], r['post_count']) for r in w['top_engagement_ranking']}
        self.assertEqual(eng['D'], (1250, 3))
        self.assertEqual(eng['F'], (750, 2))
        self.assertEqual([r['label'] for r in w['top_engagement_ranking']][:2], ['CSP / 資料中心', '晶圓代工 / 先進製程'])
        volumes = {r['label']: sum(c['volume'] for c in r['cells']) for r in w['topic_sentiment_heatmap']}
        self.assertEqual(volumes, {'CSP / 資料中心': 3, '晶圓代工 / 先進製程': 2, '台股市場': 1})
        in_trend = [t['topic_id'] for b in w['sentiment_trend_curve'] for t in b['top_topics']]
        self.assertEqual(sorted(in_trend), ['D', 'D', 'D', 'F', 'F', 'M'])

    def test_heat_and_sentiment_leave_the_unmatched_posts_out(self):
        w = self.dashboard(POSTS)['widgets']
        heat = {b['topic_id']: b for b in w['temperature_bar']}
        self.assertEqual((heat['D']['volume'], heat['D']['engagement']), (3, 1250))
        self.assertEqual((heat['other']['volume'], heat['other']['engagement']), (2, 5040))
        # 資料中心 leads every real topic on volume and engagement, so it is
        # the hottest one; scaled by the unmatched posts it would not be.
        self.assertEqual(heat['D']['heat'], ns.fuzzy_fuse(1.0, 1.0))
        self.assertEqual(w['temperature_bar'][0]['topic_id'], 'D')
        net = {r['topic_id']: [c['net_sentiment'] for c in r['cells'] if c['volume']] for r in w['topic_sentiment_heatmap']}
        self.assertEqual(net['D'], [100.0, -100.0, 0.0])  # oldest first: +, -, neutral
        self.assertEqual(net['F'], [0.0, 100.0])

    def test_no_unmatched_posts_means_no_catch_all_row(self):
        w = self.dashboard([p for p in POSTS if '資料中心' in p['text'] or '台' in p['text']])['widgets']
        self.assertFalse(any(b['is_catchall'] for b in w['temperature_bar'] + w['top_engagement_ranking']))
        self.assertNotIn('其他', json.dumps(labels_in({'widgets': w}), ensure_ascii=False))

    def test_coverage_focus_is_a_share_of_all_the_accounts_posts(self):
        ranking = self.dashboard(POSTS + [post('台股 又漲', handle='ctee.fans')])['widgets']['coverage_focus_ranking']
        self.assertEqual([(r['handle'], r['top_topic_label'], r['focus_share'], r['post_count'], r['unclustered_posts'])
                          for r in ranking], [
            ('ctee.fans', '台股市場', 1.0, 2, 0),       # ties: more posts first
            ('technewsinside', '晶圓代工 / 先進製程', 1.0, 1, 0),
            ('yutinghaosfinance', 'CSP / 資料中心', 0.75, 4, 1),  # 3 of its 4 posts
            ('clubhousetechjob', '其他（未歸類）', 0.0, 1, 1)])   # none on any topic: last

    def test_topics_come_from_the_original_text(self):
        before = post('meta 擴建', raw='Meta 擴建')  # cleaning can lose what a keyword needs
        names, [tagged] = ns.tag_topics([before])
        self.assertEqual(tagged['topics'], ['D'])
        self.assertNotIn('topics', before)  # the loaded post is left as it was
        self.assertEqual(names, NAMES)

    def test_main_writes_taxonomy_topics(self):
        with tempfile.TemporaryDirectory() as tmp:
            for target, name, value in (
                    (ns, 'load_dashboard_posts', lambda: POSTS),
                    (ns, 'range_out_file', lambda rng: os.path.join(tmp, f'sentiment_dashboard_{rng}.json')),
                    (ns, 'OUT_FILE', os.path.join(tmp, 'sentiment_dashboard.json')),
                    (ns, 'KEYWORD_INDEX_FILE', os.path.join(tmp, 'keyword_index.json'))):
                patcher = mock.patch.object(target, name, value)
                patcher.start()
                self.addCleanup(patcher.stop)
            ns.main(time_range='1d', now=NOW)
            with open(os.path.join(tmp, 'sentiment_dashboard_1d.json'), encoding='utf-8') as f:
                labels = labels_in(json.load(f))
        self.assertEqual(labels['top_engagement'][:3], ['CSP / 資料中心', '晶圓代工 / 先進製程', '台股市場'])
        self.assertLessEqual(set(labels['heatmap'] + labels['trend']), set(NAMES.values()))


if __name__ == '__main__':
    unittest.main()
