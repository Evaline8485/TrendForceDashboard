"""
Tests for generate_summaries.summarize_hot_news (the Daily Summaries items
that replaced the topic-gap ones on 2026-12-01). Run from the repo root:

    python3 -m unittest tests.test_generate_summaries -v
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

import generate_summaries as gs  # noqa: E402


def event(rank=1, **kw):
    ev = {
        'rank': rank, 'id': f'https://example.com/{rank}', 'title': 'Nvidia names new compliance chief',
        'title_zh': '輝達任命新的合規主管，向黃仁勳報告工作', 'n_articles': 2, 'n_outlets': 2, 'n_brokers': 0,
        'outlets': ['CNBC', 'Financial Times'], 'topic': 'AI 晶片', 'category': '政策/監管',
        'latest_utc': '2026-12-01T02:39:40+00:00',
        'summary_zh': '輝達表示，其新任首席合規官將直接向執行長黃仁勳彙報。',
        'sources': [{'url': 'https://www.cnbc.com/a'}],
    }
    ev.update(kw)
    return ev


class SummarizeHotNewsTests(unittest.TestCase):
    def run_with(self, payload):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'hot_news_1d.json')
            if payload is not None:
                with open(path, 'w', encoding='utf-8') as f:
                    json.dump(payload, f, ensure_ascii=False)
            with mock.patch.object(gs, 'HOT_NEWS_FILE', path):
                return gs.summarize_hot_news()

    def test_missing_file_or_no_events(self):
        self.assertEqual(self.run_with(None), [])
        self.assertEqual(self.run_with({'events': []}), [])

    def test_news_story(self):
        [s] = self.run_with({'events': [event()]})
        self.assertEqual(s['category'], 'hot_news')
        self.assertTrue(s['text'].startswith('今日熱門新聞第1名：「輝達任命新的合規主管，向黃仁勳報告工作」'))
        self.assertIn('2家媒體共2篇報導（CNBC、Financial Times）', s['text'])
        self.assertIn('重點：輝達表示', s['text'])
        self.assertTrue(gs.MIN_LEN <= s['char_count'] <= gs.MAX_LEN, s['text'])
        self.assertEqual(s['ref']['url'], 'https://www.cnbc.com/a')
        self.assertEqual((s['ref']['n_articles'], s['ref']['n_outlets'], s['ref']['n_brokers']), (2, 2, 0))

    def test_broker_story_and_untranslated_fallback(self):
        [s] = self.run_with({'events': [event(title_zh='', title='[SK하이닉스] HBM', n_brokers=13, n_outlets=1,
                                              outlets=['Naver 研報'], summary_zh='')]})
        self.assertIn('「[SK하이닉스] HBM」', s['text'])
        self.assertIn('共13家券商發布研報', s['text'])
        self.assertNotIn('重點', s['text'])
        self.assertTrue(gs.MIN_LEN <= s['char_count'] <= gs.MAX_LEN, s['text'])

    def test_single_outlet_and_long_title_stay_in_length(self):
        long_title = '由於 Amodei 呼籲限制 AI，Anthropic 自首次亮相以來首次攀升至 100 美元以上' * 2
        [s] = self.run_with({'events': [event(n_outlets=1, n_articles=1, outlets=['CNBC'], title_zh=long_title)]})
        self.assertIn('CNBC報導', s['text'])
        self.assertLessEqual(s['char_count'], gs.MAX_LEN)

    def test_top_five_only(self):
        out = self.run_with({'events': [event(rank=i) for i in range(1, 9)]})
        self.assertEqual([s['ref']['event_id'] for s in out], [f'https://example.com/{i}' for i in range(1, 6)])


class SummaryCardLabelTests(unittest.TestCase):
    """The Daily Summaries card's top-right label (generate_dashboard)."""

    def setUp(self):
        import generate_dashboard
        self.gd = generate_dashboard

    def test_hot_news_shows_source_count(self):
        label = self.gd.summary_source_count(
            {'category': 'hot_news', 'ref': {'n_articles': 4, 'n_outlets': 2, 'n_brokers': 0}})
        self.assertIn('4 篇來源 · 2 家媒體', label)
        brokers = self.gd.summary_source_count(
            {'category': 'hot_news', 'ref': {'n_articles': 13, 'n_outlets': 1, 'n_brokers': 13}})
        self.assertIn('13 篇來源 · 13 家券商', brokers)

    def test_other_kinds_and_old_records_show_nothing(self):
        self.assertEqual(self.gd.summary_source_count({'category': 'sentiment', 'ref': {}}), '')
        self.assertEqual(self.gd.summary_source_count({'category': 'hot_news', 'ref': {'event_id': 'x'}}), '')

    def test_no_chars_label_on_cards(self):
        html = self.gd.render_summaries({'generated_at': '2026-12-03T00:00:00+00:00', 'summaries': [
            {'category': 'hot_news', 'text': 't', 'char_count': 120, 'ref': {'n_articles': 3, 'n_outlets': 3}},
            {'category': 'sentiment', 'text': 's', 'char_count': 110, 'ref': {}}]})
        self.assertNotIn('chars', html)
        self.assertIn('3 篇來源 · 3 家媒體', html)


if __name__ == '__main__':
    unittest.main()
