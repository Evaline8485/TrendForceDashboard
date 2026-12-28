"""
Tests for generate_summaries.summarize_hot_news (the Daily Summaries items
that replaced the topic-gap ones on 2026-12-01), the bullet points every
summary carries (2026-12-28), the taxonomy topics the sentiment and
engagement ones name (2026-12-28), and the cards' source label. Run from the repo
root:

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
        'sources': [{'url': 'https://www.cnbc.com/a', 'title': 'Nvidia names new compliance chief',
                     'title_zh': '輝達任命新的合規主管', 'outlet': 'CNBC', 'broker': '', 'broker_zh': '',
                     'published_utc': '2026-12-01T02:39:40+00:00', 'precision': 'exact', 'earlier': False,
                     'pages': ['CNBC｜Tech']},
                    {'url': 'https://www.ft.com/b', 'title': 'Nvidia hires compliance chief', 'outlet': 'Financial Times',
                     'published_utc': '2026-12-01T01:00:00+00:00', 'precision': 'exact'}],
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

    def test_text_is_exactly_as_before(self):
        # Written by the generator as it was before 'points' (2026-12-28).
        [s] = self.run_with({'events': [event()]})
        self.assertEqual(s['text'], '今日熱門新聞第1名：「輝達任命新的合規主管，向黃仁勳報告工作」。2家媒體共2篇報導（CNBC、Financial Times）。'
                                    '重點：輝達表示，其新任首席合規官將直接向執行長黃仁勳彙報。主題為AI 晶片, 屬政策/監管, 最新報導於12/01 10:39。'
                                    '建議評估從AI 晶片角度跟進, 補上TrendForce觀點。')

    def test_points_are_the_clauses_of_the_text(self):
        [s] = self.run_with({'events': [event()]})
        self.assertEqual(s['points'][:2], ['今日熱門新聞第1名：「輝達任命新的合規主管，向黃仁勳報告工作」',
                                           '2家媒體共2篇報導（CNBC、Financial Times）'])
        self.assertEqual('。'.join(s['points']) + '。', s['text'])

    def test_ref_keeps_coverage_and_sources_for_the_menu(self):
        [s] = self.run_with({'events': [event(more_sources=3)]})
        ref = s['ref']
        self.assertEqual(ref['coverage'], '2家媒體共2篇報導（CNBC、Financial Times）')
        self.assertEqual(ref['more_sources'], 3)
        self.assertEqual([src['url'] for src in ref['sources']], ['https://www.cnbc.com/a', 'https://www.ft.com/b'])
        self.assertEqual(set(ref['sources'][0]), {'title', 'title_zh', 'url', 'outlet', 'published_utc', 'precision'})

    def test_top_five_only(self):
        out = self.run_with({'events': [event(rank=i) for i in range(1, 9)]})
        self.assertEqual([s['ref']['event_id'] for s in out], [f'https://example.com/{i}' for i in range(1, 6)])


class ComposeSummaryTests(unittest.TestCase):
    def test_text_is_unchanged_and_points_follow_it(self):
        clauses = ['甲' * 60, '乙' * 120, '丙' * 20]  # 乙 does not fit after 甲; 丙 does
        text, points = gs.compose_summary(clauses)
        # the old build_summary's output, padded to MIN_LEN with the first note
        self.assertEqual(text, '甲' * 60 + '。' + '丙' * 20 + '。建議持續追蹤後續發展, 適時調整報導與互動策略。')
        self.assertEqual(text, gs.build_summary(clauses))
        self.assertEqual(points, ['甲' * 60, '丙' * 20, '建議持續追蹤後續發展, 適時調整報導與互動策略'])
        self.assertEqual(text, '。'.join(points) + '。')

    def test_an_overlong_first_clause_is_cut_in_text_only(self):
        text, points = gs.compose_summary(['甲' * 200, '乙' * 10])
        self.assertEqual(text, '甲' * 170)
        self.assertEqual(points, ['甲' * 200])

    def test_points_for_other_kinds(self):
        [s] = gs.summarize_engagement([
            {'topic_id': 'A', 'label': 'HBM', 'total_engagement': 1545, 'post_count': 2,
             'top_account': 'FT', 'top_account_engagement': 1545, 'top_account_platform': 'X'}])
        self.assertEqual(s['points'][:3], ['互動最高議題為「HBM」', '累計互動1,545, 發文2篇',
                                           'FT（X）貢獻其中100%互動, 為該議題主要聲量來源'])


# The K-Means labels the summaries used to repeat, from the 2026-12-28 run.
KEYWORD_CLUSTER_LABELS = ('日至', '個月', '年前', '人死亡')
TAXONOMY = [
    {'code': 'D', 'name': 'CSP / 資料中心', 'keywords': ['資料中心', 'Meta']},
    {'code': 'F', 'name': '晶圓代工 / 先進製程', 'keywords': ['台積電']},
    {'code': 'K', 'name': 'AI 模型 / 應用', 'keywords': ['OpenAI']},
    {'code': 'M', 'name': '台股市場', 'keywords': ['台股']},
]
ACCOUNTS = {'Facebook': {'own': ['technewsinside'], 'competitors': ['yutinghaosfinance']},
            'X': {'own': [], 'competitors': ['FT', 'technewsinside']}}
DASHBOARD = {
    'generated_at': '2026-12-28T12:00:00+08:00',
    'window': {'start_utc': '2026-12-27T12:00:00+08:00', 'end_utc': '2026-12-28T12:00:00+08:00'},
    'widgets': {
        'sentiment_overview': {'total_posts': 6, 'sentiment_share': {'positive': 0.5, 'neutral': 0.3, 'negative': 0.2}},
        'sentiment_trend_curve': [{'positive': 1, 'neutral': 1, 'negative': 1}, {'positive': 2, 'neutral': 1, 'negative': 0}],
        'temperature_bar': [{'topic_id': 19, 'label': '個月 / 年前', 'heat': 90.0}],
        'top_engagement_ranking': [
            {'topic_id': 7, 'label': '日至', 'total_engagement': 1545, 'post_count': 2, 'top_account': 'yutinghaosfinance',
             'top_account_platform': 'Facebook', 'top_account_engagement': 1545},
            {'topic_id': 17, 'label': '人死亡', 'total_engagement': 340, 'post_count': 2, 'top_account': 'yutinghaosfinance',
             'top_account_platform': 'Facebook', 'top_account_engagement': 246}],
    },
}


def post(text, interaction=100, platform='Facebook', handle='yutinghaosfinance', ts='2026-12-28T10:00:00+08:00',
         raw=None):
    # text is the cleaned copy load_posts makes; raw_text, what was posted.
    return {'platform': platform, 'handle': handle, 'timestamp': ts, 'text': text, 'raw_text': raw or text,
            'interaction': interaction}


def ranked(code, label, engagement, handle, platform='Facebook', share=1.0, posts=2):
    return {'topic_id': code, 'label': label, 'total_engagement': engagement, 'post_count': posts,
            'top_account': handle, 'top_account_platform': platform, 'top_account_engagement': round(engagement * share)}


class TaxonomyTopicTests(unittest.TestCase):
    """The sentiment and engagement summaries name the fixed FR-01 topics,
    not nlp_sentiment's K-Means clusters, whose labels are just frequent
    words of a pair of posts ("日至", "個月 / 年前")."""

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def setUp(self):
        self.patch(gs.cluster_topics, 'load_topic_taxonomy', lambda: TAXONOMY)
        self.patch(gs.cluster_topics, 'PLATFORM_ACCOUNTS', ACCOUNTS)

    def test_posts_are_grouped_by_topic_within_the_dashboard_window(self):
        self.patch(gs.cluster_topics, 'load_posts', lambda: [
            post('資料中心 1'), post('台積電蓋資料中心'),          # one post can be in two topics
            post('資料 中心 2', raw='資料中心 2'),                   # topics are matched on the original text
            post('資料中心 太早', ts='2026-12-27T11:59:59+08:00'),
            post('資料中心 太晚', ts='2026-12-28T12:00:01+08:00'),
            post('資料中心 沒有時間', ts=''), post('平常很少聽演唱會', interaction=9999)])
        by_topic, names = gs.taxonomy_topics(DASHBOARD)
        self.assertEqual({code: [p['text'] for p in ps] for code, ps in by_topic.items()},
                         {'D': ['資料中心 1', '台積電蓋資料中心', '資料 中心 2'], 'F': ['台積電蓋資料中心']})
        self.assertEqual(names['D'], 'CSP / 資料中心')

    def test_engagement_is_ranked_and_skips_topics_without_any(self):
        out = gs.summarize_engagement([
            ranked('D', 'CSP / 資料中心', 1847, 'yutinghaosfinance', share=0.81, posts=13),
            ranked('K', 'AI 模型 / 應用', 1048, 'FT', platform='X'),
            ranked('M', '台股市場', 612, 'yutinghaosfinance'),
            ranked('F', '晶圓代工 / 先進製程', 500, 'yutinghaosfinance')])
        self.assertEqual([s['points'][0] for s in out],
                         ['互動最高議題為「CSP / 資料中心」', '互動第2高議題為「AI 模型 / 應用」', '互動第3高議題為「台股市場」'])
        self.assertEqual(out[0]['ref'], {'topic_id': 'D', 'label': 'CSP / 資料中心'})
        self.assertIn('累計互動1,847, 發文13篇', out[0]['points'])
        self.assertIn('建議參考yutinghaosfinance內容方向, 延伸相關報導承接討論熱度', out[0]['points'])
        for s in out:
            self.assertTrue(gs.MIN_LEN <= s['char_count'] <= gs.MAX_LEN, s['text'])
        self.assertEqual(gs.summarize_engagement([ranked('D', 'CSP / 資料中心', 0, 'FT', platform='X')]), [])

    def test_a_topic_led_by_our_own_account_is_not_told_to_copy_it(self):
        own, other = gs.summarize_engagement([
            ranked('F', '晶圓代工 / 先進製程', 1202, 'technewsinside', share=0.95),
            ranked('D', 'CSP / 資料中心', 900, 'technewsinside', platform='X')])  # same name, not our account
        self.assertIn('自家帳號technewsinside（Facebook）貢獻其中95%互動, 為該議題主要聲量來源', own['points'])
        self.assertIn('建議延續此議題報導, 維持自家聲量優勢', own['points'])
        self.assertNotIn('參考technewsinside', own['text'])
        self.assertIn('technewsinside（X）貢獻其中100%互動, 為該議題主要聲量來源', other['points'])
        self.assertIn('建議參考technewsinside內容方向, 延伸相關報導承接討論熱度', other['points'])

    def test_sentiment_names_the_topic_it_is_given(self):
        [s] = gs.summarize_sentiment(DASHBOARD, {'label': 'CSP / 資料中心', 'heat': 90.0})
        self.assertIn('最高熱度議題為「CSP / 資料中心」, 熱度評分90.0', s['points'])
        self.assertIn('建議延伸「CSP / 資料中心」正面討論, 強化品牌聲量', s['points'])
        [quiet] = gs.summarize_sentiment(DASHBOARD, None)
        self.assertNotIn('最高熱度議題', quiet['text'])

    def test_main_writes_taxonomy_topics_only(self):
        self.patch(gs.cluster_topics, 'load_posts', lambda: [
            post('日至 日至 資料中心', 900), post('資料中心', 300, platform='X', handle='FT'),
            post('台積電熊本廠', 700, handle='technewsinside'), post('個月 年前 OpenAI', 400),
            post('平常很少聽演唱會', 5000), post('人死亡 人死亡', 3000)])
        ranges = []
        self.patch(gs.nlp_sentiment, 'main', lambda time_range=None: ranges.append(time_range))
        with tempfile.TemporaryDirectory() as tmp:
            dash = os.path.join(tmp, 'sentiment_dashboard_1d.json')
            with open(dash, 'w', encoding='utf-8') as f:
                json.dump(DASHBOARD, f, ensure_ascii=False)
            self.patch(gs.nlp_sentiment, 'range_out_file', lambda range_key: ranges.append(range_key) or dash)
            self.patch(gs, 'HOT_NEWS_FILE', os.path.join(tmp, 'none.json'))
            self.patch(gs, 'FUZZY_TRENDS_FILE', os.path.join(tmp, 'none.json'))
            self.patch(gs, 'OUT_FILE', os.path.join(tmp, 'daily_summaries.json'))
            gs.main()
            with open(gs.OUT_FILE, encoding='utf-8') as f:
                summaries = json.load(f)['summaries']
        self.assertEqual(ranges, ['1d', '1d'])  # the daily dashboard is rebuilt, then read
        self.assertEqual([s['id'] for s in summaries], ['sentiment-0', 'engagement-1', 'engagement-2', 'engagement-3'])
        self.assertEqual([s['points'][0] for s in summaries[1:]],
                         ['互動最高議題為「CSP / 資料中心」', '互動第2高議題為「晶圓代工 / 先進製程」', '互動第3高議題為「AI 模型 / 應用」'])
        self.assertIn('最高熱度議題為「CSP / 資料中心」', summaries[0]['text'])
        for s in summaries:
            for label in KEYWORD_CLUSTER_LABELS:
                self.assertNotIn(label, s['text'])


class SummaryCardLabelTests(unittest.TestCase):
    """The Daily Summaries card's top-right label (daily_summaries_view,
    moved from generate_dashboard on 2026-12-28)."""

    def setUp(self):
        import daily_summaries_view
        import generate_dashboard
        self.view = daily_summaries_view
        self.gd = generate_dashboard

    def test_hot_news_shows_source_count(self):
        label = self.view.summary_source_count(
            {'category': 'hot_news', 'ref': {'n_articles': 4, 'n_outlets': 2, 'n_brokers': 0}})
        self.assertIn('4 篇來源 · 2 家媒體', label)
        brokers = self.view.summary_source_count(
            {'category': 'hot_news', 'ref': {'n_articles': 13, 'n_outlets': 1, 'n_brokers': 13}})
        self.assertIn('13 篇來源 · 13 家券商', brokers)

    def test_other_kinds_and_old_records_show_nothing(self):
        self.assertEqual(self.view.summary_source_count({'category': 'sentiment', 'ref': {}}), '')
        self.assertEqual(self.view.summary_source_count({'category': 'hot_news', 'ref': {'event_id': 'x'}}), '')

    def test_no_chars_label_on_cards(self):
        html = self.gd.render_summaries({'generated_at': '2026-12-03T00:00:00+00:00', 'summaries': [
            {'category': 'hot_news', 'text': 't', 'char_count': 120, 'ref': {'n_articles': 3, 'n_outlets': 3}},
            {'category': 'sentiment', 'text': 's', 'char_count': 110, 'ref': {}}]})
        self.assertNotIn('chars', html)
        self.assertIn('3 篇來源 · 3 家媒體', html)


if __name__ == '__main__':
    unittest.main()
