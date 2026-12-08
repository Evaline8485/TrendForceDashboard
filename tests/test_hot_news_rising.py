"""
Tests for the Hot News tab's per-source "rising topic" table
(hot_news_rising.py + its part of hot_news.py / hot_news_render.py).
No network: translation is stubbed. Run from the repo root:

    python3 -m unittest tests.test_hot_news_rising -v
"""
import json
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

import hot_news  # noqa: E402
import hot_news_classify as classify  # noqa: E402
import hot_news_render as render  # noqa: E402
import hot_news_rising as rising  # noqa: E402
import hot_news_sources as sources  # noqa: E402
import hot_news_translate as translate  # noqa: E402

UTC = timezone.utc
T0 = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
DAY = (T0 - timedelta(hours=24), T0)

TOPICS = [{'code': 'A', 'label': '記憶體 / HBM', 'score': 90.0},
          {'code': 'B', 'label': 'GPU / AI 加速器', 'score': 50.0}]
MATCHERS = {'A': re.compile(r'HBM|DRAM|記憶體|SK海力士', re.I),
            'B': re.compile(r'Nvidia|GPU|輝達', re.I)}
SOURCE_KEYS = [s['key'] for s in sources.SOURCES]


def article(url, title, hours_ago, pages=('cnbc_tech',), outlet='CNBC', lang='en', title_zh='', **extra):
    a = {'url': url, 'title': title, 'summary': '', 'outlet': outlet, 'pages': list(pages), 'lang': lang,
         'published_utc': (T0 - timedelta(hours=hours_ago)).isoformat(), 'precision': 'exact',
         'section': '', 'extra': extra}
    if title_zh:
        a['title_zh'] = title_zh
    a['relevance'] = classify.relevance(a)
    return a


def fuzzy_file(folder, range_key, platforms, generated_at='2026-12-01T08:00:00+08:00'):
    """platforms: {'X': [('A', '記憶體 / HBM', 90.0), ...]}"""
    data = {'generated_at': generated_at, 'range': range_key, 'platforms': {
        p: {'top_rising_topics': [{'topic_id': c, 'label': l, 'rising_score': s} for c, l, s in rows]}
        for p, rows in platforms.items()}}
    with open(os.path.join(folder, f'fuzzy_trends_{range_key}.json'), 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False)


def pick(articles, topics=TOPICS, window=DAY, **kw):
    return rising.pick_by_source(articles, rising.keyword_hits(articles, MATCHERS), SOURCE_KEYS,
                                 window[0], window[1], topics, **kw)


class LoadRisingTopicsTests(unittest.TestCase):
    def test_best_score_per_topic_across_platforms(self):
        with tempfile.TemporaryDirectory() as tmp:
            fuzzy_file(tmp, '1d', {'X': [('A', '記憶體 / HBM', 40.0), ('B', 'GPU / AI 加速器', 50.0)],
                                   'Facebook': [('A', '記憶體 / HBM', 90.0), ('C', 'ASIC / 自研晶片', 50.0)]})
            got = rising.load_rising_topics('1d', tmp)
        self.assertEqual(got['range'], '1d')
        self.assertEqual(got['generated_at'], '2026-12-01T08:00:00+08:00')
        self.assertEqual(got['topics'], [{'code': 'A', 'label': '記憶體 / HBM', 'score': 90.0},
                                         {'code': 'B', 'label': 'GPU / AI 加速器', 'score': 50.0},
                                         {'code': 'C', 'label': 'ASIC / 自研晶片', 'score': 50.0}])

    def test_a_range_uses_its_own_fr02_file_when_there_is_one(self):
        # Rising Trends shows Last hour and Last month since 2026-12-09: same topics in both tabs
        with tempfile.TemporaryDirectory() as tmp:
            for key, code in (('1h', 'A'), ('4h', 'B'), ('1mo', 'C'), ('1q', 'D')):
                fuzzy_file(tmp, key, {'X': [(code, f'topic {code}', 90.0)]})
            hour, month = rising.load_rising_topics('1h', tmp), rising.load_rising_topics('1mo', tmp)
        self.assertEqual((hour['range'], hour['topics'][0]['code']), ('1h', 'A'))
        self.assertEqual((month['range'], month['topics'][0]['code']), ('1mo', 'C'))

    def test_own_file_left_behind_by_fr02_gives_way_to_the_fresh_longer_range(self):
        # 2026-12-09: Last hour had too few posts, so its file still said 12:28 while 4h said 21:01
        one = {'X': [('A', 'topic A', 90.0)]}
        with tempfile.TemporaryDirectory() as tmp:
            fuzzy_file(tmp, '1h', one, generated_at='2026-12-08T12:28:11+08:00')
            fuzzy_file(tmp, '4h', one, generated_at='2026-12-08T21:01:01.947000+08:00')
            self.assertEqual(rising.load_rising_topics('1h', tmp)['range'], '4h')
            # less than the range's own length behind is still current enough
            fuzzy_file(tmp, '4h', one, generated_at='2026-12-08T13:10:00+08:00')
            self.assertEqual(rising.load_rising_topics('1h', tmp)['range'], '1h')
            # a month needs to be more than a month behind
            fuzzy_file(tmp, '1mo', one, generated_at='2026-12-01T12:00:00+08:00')
            fuzzy_file(tmp, '1q', one, generated_at='2026-12-08T21:01:01+08:00')
            self.assertEqual(rising.load_rising_topics('1mo', tmp)['range'], '1mo')

    def test_own_file_is_kept_when_its_age_cannot_be_judged(self):
        one = {'X': [('A', 'topic A', 90.0)]}
        with tempfile.TemporaryDirectory() as tmp:
            fuzzy_file(tmp, '1h', one, generated_at=None)
            fuzzy_file(tmp, '4h', one, generated_at='2026-12-08T21:01:01+08:00')
            self.assertEqual(rising.load_rising_topics('1h', tmp)['range'], '1h')
            fuzzy_file(tmp, '1h', one, generated_at='2026-12-08T12:28:11')  # no UTC offset
            self.assertEqual(rising.load_rising_topics('1h', tmp)['range'], '1h')

    def test_ranges_without_fr02_data_borrow_the_next_longer_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            fuzzy_file(tmp, '4h', {'X': [('A', '記憶體 / HBM', 90.0)]})
            fuzzy_file(tmp, '1q', {'X': [('B', 'GPU / AI 加速器', 70.0)]})
            self.assertEqual(rising.load_rising_topics('1h', tmp)['range'], '4h')
            self.assertEqual(rising.load_rising_topics('1mo', tmp)['range'], '1q')
            self.assertEqual(rising.load_rising_topics('4h', tmp)['range'], '4h')

    def test_missing_broken_or_empty_file_gives_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(rising.load_rising_topics('1d', tmp))
            with open(os.path.join(tmp, 'fuzzy_trends_1d.json'), 'w') as f:
                f.write('{broken')
            self.assertIsNone(rising.load_rising_topics('1d', tmp))
            fuzzy_file(tmp, '1w', {})
            self.assertIsNone(rising.load_rising_topics('1w', tmp))
            with open(os.path.join(tmp, 'fuzzy_trends_8h.json'), 'w') as f:
                f.write('[1, 2]')
            self.assertIsNone(rising.load_rising_topics('8h', tmp))


class KeywordHitTests(unittest.TestCase):
    def test_headline_and_lede_are_matched(self):
        a = article('u1', 'SK hynix ships HBM4 samples', 2)
        b = dict(article('u2', 'Chipmaker reports record quarter', 2), summary='Driven by Nvidia GPU demand')
        hits = rising.keyword_hits([a, b], MATCHERS)
        self.assertEqual(hits['u1'], {'A': 'HBM'})
        self.assertEqual(hits['u2'], {'B': 'Nvidia'})

    def test_translated_headline_is_matched_without_its_spacing(self):
        # the translator writes "SK 海力士"; the taxonomy keyword is "SK海力士"
        a = article('k1', '[SK하이닉스] 실적 상향', 2, pages=('naver_company',), outlet='Naver 研報', lang='ko',
                    title_zh='[SK 海力士] 業績上修')
        self.assertEqual(rising.keyword_hits([a], MATCHERS), {'k1': {'A': 'SK海力士'}})

    def test_unrelated_article_has_no_entry(self):
        self.assertEqual(rising.keyword_hits([article('u1', 'Foxconn expands in Mexico', 2)], MATCHERS), {})

    def test_taxonomy_matchers_are_the_dashboards_own(self):
        matchers = rising.taxonomy_matchers({'A', 'B', 'no-such-code'})
        self.assertEqual(set(matchers), {'A', 'B'})
        self.assertTrue(matchers['B'].search('NVIDIA unveils Rubin'))
        self.assertTrue(matchers['A'].search('SK海力士擴產'))
        self.assertFalse(matchers['A'].search('Foxconn expands in Mexico'))


class PickBySourceTests(unittest.TestCase):
    def test_five_best_by_rising_score_then_newest(self):
        arts = ([article(f'gpu{i}', f'Nvidia GPU story {i}', hours_ago=i + 1) for i in range(4)]
                + [article(f'mem{i}', f'DRAM price story {i}', hours_ago=10 + i) for i in range(3)]
                + [article('off', 'Foxconn expands in Mexico', 1)])
        got = pick(arts)['cnbc_tech']
        self.assertEqual(got['n_related'], 7)
        # 記憶體 / HBM (90) outranks GPU (50) however old; newest first inside a score
        self.assertEqual([a['url'] for a, _ in got['articles']], ['mem0', 'mem1', 'mem2', 'gpu0', 'gpu1'])
        _, related = got['articles'][0]
        self.assertEqual(related, [{'code': 'A', 'label': '記憶體 / HBM', 'score': 90.0, 'keyword': 'DRAM'}])

    def test_more_rising_topics_matched_breaks_a_score_tie(self):
        arts = [article('one', 'DRAM prices rise', 1), article('two', 'Nvidia GPU makers want more DRAM', 5)]
        got = pick(arts)['cnbc_tech']['articles']
        self.assertEqual([a['url'] for a, _ in got], ['two', 'one'])
        self.assertEqual([t['code'] for t in got[0][1]], ['A', 'B'])

    def test_only_articles_inside_the_window(self):
        arts = [article('in', 'DRAM price story', 2), article('old', 'DRAM price story', 30)]
        got = pick(arts)['cnbc_tech']
        self.assertEqual(([a['url'] for a, _ in got['articles']], got['n_related']), (['in'], 1))

    def test_only_topics_rising_in_this_range_count(self):
        arts = [article('mem', 'DRAM price story', 2), article('gpu', 'Nvidia GPU story', 2)]
        got = pick(arts, topics=[TOPICS[1]])['cnbc_tech']
        self.assertEqual([a['url'] for a, _ in got['articles']], ['gpu'])

    def test_every_source_is_listed_even_with_nothing_related(self):
        got = pick([article('off', 'Foxconn expands in Mexico', 1)])
        self.assertEqual(list(got), SOURCE_KEYS)
        self.assertEqual(got['cnbc_tech'], {'n_related': 0, 'articles': []})

    def _register(self, n_only_all):
        both = [article(f'st{i}', f'DRAM storage story {i}', i + 1, pages=('register_all', 'register_storage'),
                        outlet='The Register') for i in range(2)]
        only_all = [article(f'all{i}', f'Nvidia GPU story {i}', i + 1, pages=('register_all',),
                            outlet='The Register') for i in range(n_only_all)]
        return pick(both + only_all)

    def test_page_prefers_news_not_already_listed_under_a_narrower_page(self):
        got = self._register(n_only_all=5)
        self.assertEqual([a['url'] for a, _ in got['register_storage']['articles']], ['st0', 'st1'])
        # 綜合 lists its five others, though the two Storage stories score higher
        self.assertEqual([a['url'] for a, _ in got['register_all']['articles']],
                         ['all0', 'all1', 'all2', 'all3', 'all4'])
        # the count is what the page itself has, shared articles included
        self.assertEqual((got['register_storage']['n_related'], got['register_all']['n_related']), (2, 7))

    def test_page_repeats_news_only_when_it_has_too_few_others(self):
        got = self._register(n_only_all=1)
        self.assertEqual([a['url'] for a, _ in got['register_all']['articles']], ['st0', 'st1', 'all0'])

    def test_a_page_with_related_news_is_never_left_empty(self):
        # 2026-12-09, Last 4 hours: every related story of Tom's｜Tech Industry was also on Tom's｜News
        shared = [article('t1', 'DRAM price story', 1, pages=('toms_news', 'toms_industry'), outlet="Tom's Hardware")]
        got = pick(shared)
        self.assertEqual([a['url'] for a, _ in got['toms_news']['articles']], ['t1'])
        self.assertEqual([a['url'] for a, _ in got['toms_industry']['articles']], ['t1'])

    def test_per_source_limit(self):
        arts = [article(f'm{i}', f'DRAM price story {i}', i + 1) for i in range(4)]
        self.assertEqual(len(pick(arts, per_source=2)['cnbc_tech']['articles']), 2)


class BuildOutputsTests(unittest.TestCase):
    def _store(self):
        arts = [article('m1', 'DRAM prices jump on HBM demand', 3),
                article('g1', 'Nvidia GPU export rules tighten', 2, pages=('ft_technology',),
                        outlet='Financial Times'),
                article('k1', '[SK하이닉스] 실적 상향', 4, pages=('naver_company',), outlet='Naver 研報', lang='ko',
                        item='SK하이닉스', write_date='2026-11-30', broker='하나증권')]
        return {'articles': {a['url']: a for a in arts}, 'sources': {}, 'last_fetch_utc': T0.isoformat(),
                'broker_zh': {'하나증권': '韓亞證券'}}

    def _build(self, tmp, store, translations=None, matchers=MATCHERS):
        fake = translations or {}
        with mock.patch.object(translate, 'translate_many',
                               side_effect=lambda s, texts, *a: {t: fake[t] for t in texts if t in fake}), \
                mock.patch.object(rising, 'taxonomy_matchers',
                                  side_effect=matchers if callable(matchers) else lambda codes: matchers):
            return hot_news.build_outputs(store, T0, tmp)

    def test_each_range_gets_the_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            fuzzy_file(tmp, '1d', {'X': [('A', '記憶體 / HBM', 90.0), ('B', 'GPU / AI 加速器', 50.0)]})
            outputs = self._build(tmp, self._store(), {'[SK하이닉스] 실적 상향': '[SK 海力士] 業績上修',
                                                        'DRAM prices jump on HBM demand': 'DRAM 價格上漲'})
        table = outputs['1d']['rising_by_source']
        self.assertEqual((table['rising_range'], table['rising_label']), ('1d', 'Last day'))
        self.assertEqual(table['rising_generated_at'], '2026-12-01T08:00:00+08:00')
        self.assertEqual([t['code'] for t in table['topics']], ['A', 'B'])
        self.assertEqual([s['key'] for s in table['sources']], SOURCE_KEYS)
        by_key = {s['key']: s for s in table['sources']}
        self.assertEqual(by_key['cnbc_tech']['label'], 'CNBC｜Technology')
        [row] = by_key['cnbc_tech']['articles']
        self.assertEqual((row['url'], row['title'], row['title_zh']),
                         ('m1', 'DRAM prices jump on HBM demand', 'DRAM 價格上漲'))
        self.assertEqual(row['topics'], [{'code': 'A', 'label': '記憶體 / HBM', 'keyword': 'DRAM'}])
        # the Korean headline is translated first, so the Chinese keywords can find it
        [naver] = by_key['naver_company']['articles']
        self.assertEqual((naver['title_zh'], naver['broker_zh']), ('[SK 海力士] 業績上修', '韓亞證券'))
        self.assertEqual(naver['topics'][0]['keyword'], 'SK海力士')
        self.assertEqual(by_key['nikkei_tech'], {'key': 'nikkei_tech', 'label': 'Nikkei Asia｜Tech',
                                                 'url': sources.SOURCE_BY_KEY['nikkei_tech']['url'],
                                                 'n_related': 0, 'articles': []})
        # no FR-02 file for 8h (nor a longer one to borrow for it)
        self.assertIsNone(outputs['8h']['rising_by_source'])

    def test_no_analysis_dir_or_no_fr02_files_means_no_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(self._build(tmp, self._store())['1d']['rising_by_source'])
        with mock.patch.object(translate, 'translate_many', return_value={}):
            self.assertIsNone(hot_news.build_outputs(self._store(), T0)['1d']['rising_by_source'])

    def test_unreadable_taxonomy_drops_the_table_not_the_tab(self):
        def boom(codes):
            raise RuntimeError('topic_taxonomy.json missing')
        with tempfile.TemporaryDirectory() as tmp:
            fuzzy_file(tmp, '1d', {'X': [('A', '記憶體 / HBM', 90.0)]})
            outputs = self._build(tmp, self._store(), matchers=boom)
        self.assertIsNone(outputs['1d']['rising_by_source'])
        self.assertEqual(len(outputs['1d']['events']), 3)


class FailureTests(unittest.TestCase):
    """The table is an extra: whatever goes wrong in it, the Hot News tab is still built."""

    def test_any_error_in_the_table_drops_it_not_the_tab(self):
        store = BuildOutputsTests()._store()
        with tempfile.TemporaryDirectory() as tmp:
            fuzzy_file(tmp, '1d', {'X': [('A', '記憶體 / HBM', 90.0)]})
            with mock.patch.object(translate, 'translate_many', return_value={}), \
                    mock.patch.object(rising, 'taxonomy_matchers', return_value=MATCHERS), \
                    mock.patch.object(rising, 'pick_by_source', side_effect=KeyError('published_utc')):
                outputs = hot_news.build_outputs(store, T0, tmp)
        self.assertIsNone(outputs['1d']['rising_by_source'])
        self.assertEqual(len(outputs['1d']['events']), 3)

    def test_translator_remembers_it_was_cut_short(self):
        session = mock.Mock()
        session.post.return_value = mock.Mock(status_code=429)
        translate.reset_stopped()
        self.assertFalse(translate.stopped())
        self.assertEqual(translate.translate_many(session, ['Nvidia GPU'], 'en'), {})
        self.assertTrue(translate.stopped())
        translate.reset_stopped()
        self.assertFalse(translate.stopped())

    def test_unexpected_reply_shape_also_stops_quietly(self):
        session = mock.Mock()
        session.post.return_value = mock.Mock(status_code=200, json=lambda: {'error': 'quota'})
        translate.reset_stopped()
        self.assertEqual(translate.translate_many(session, ['Nvidia GPU'], 'en'), {})
        self.assertTrue(translate.stopped())
        translate.reset_stopped()

    def test_extra_passes_skip_a_translator_that_already_failed_this_run(self):
        store = BuildOutputsTests()._store()
        arts = list(store['articles'].values())
        with mock.patch.object(translate, 'stopped', return_value=True), \
                mock.patch.object(translate, 'translate_many') as many:
            hot_news.translate_titles(store, arts, 5)
            hot_news.translate_brokers(store, arts)
        many.assert_not_called()

    def test_each_build_starts_with_a_clean_slate(self):
        # a failure in one run (or an earlier test) must not silence the next run's passes
        store = BuildOutputsTests()._store()
        with tempfile.TemporaryDirectory() as tmp:
            fuzzy_file(tmp, '1d', {'X': [('A', '記憶體 / HBM', 90.0)]})
            session = mock.Mock()
            session.post.return_value = mock.Mock(status_code=429)
            translate.translate_many(session, ['x'], 'en')
            self.assertTrue(translate.stopped())
            outputs = BuildOutputsTests()._build(tmp, store, {'[SK하이닉스] 실적 상향': '[SK 海力士] 業績上修'})
        by_key = {s['key']: s for s in outputs['1d']['rising_by_source']['sources']}
        self.assertEqual(len(by_key['naver_company']['articles']), 1)

    def test_newest_headlines_are_translated_first(self):
        # a backlog larger than one run's request budget must not leave today's reports for last
        store = {'articles': {}, 'sources': {}}
        arts = [article('old', '가 오래된 리포트', 50, lang='ko'), article('new', '하 최신 리포트', 1, lang='ko'),
                article('mid', '나 중간 리포트', 10, lang='ko')]
        with mock.patch.object(translate, 'translate_many', return_value={}) as many:
            translate.reset_stopped()
            hot_news.translate_titles(store, arts, 5)
        self.assertEqual(many.call_args.args[1], ['하 최신 리포트', '나 중간 리포트', '가 오래된 리포트'])


class RisingTabRangesTests(unittest.TestCase):
    def test_rising_trends_offers_every_range(self):
        # 2026-12-09: they asked for Last hour and Last month on Rising Trends too
        import generate_dashboard
        from time_ranges import RANGE_ORDER
        self.assertEqual(generate_dashboard.RISING_RANGES, RANGE_ORDER)
        self.assertIn('1h', generate_dashboard.RISING_RANGES)
        self.assertIn('1mo', generate_dashboard.RISING_RANGES)


class RenderTests(unittest.TestCase):
    def table(self, **kw):
        t = {'rising_range': '1d', 'rising_label': 'Last day', 'rising_generated_at': '2026-12-01T08:00:00+08:00',
             'topics': [{'code': 'A', 'label': '記憶體 / HBM', 'score': 90.0},
                        {'code': 'B', 'label': 'GPU <AI>', 'score': 53.9}],
             'sources': [
                 {'key': 'cnbc_tech', 'label': 'CNBC｜Technology', 'url': 'https://cnbc/tech', 'n_related': 6,
                  'articles': [{'url': 'https://a', 'title': 'DRAM <prices> jump', 'title_zh': 'DRAM 價格上漲',
                                'published_utc': '2026-11-30T21:00:00+00:00', 'precision': 'exact',
                                'broker': '', 'broker_zh': '',
                                'topics': [{'code': 'A', 'label': '記憶體 / HBM', 'keyword': 'DRAM'}]}]},
                 {'key': 'naver_company', 'label': 'Naver 研報｜個股', 'url': 'https://naver', 'n_related': 1,
                  'articles': [{'url': 'https://k', 'title': '[SK하이닉스] 실적', 'title_zh': '',
                                'published_utc': '2026-11-29T23:00:00+00:00', 'precision': 'date',
                                'broker': '하나증권', 'broker_zh': '韓亞證券',
                                'topics': [{'code': 'A', 'label': '記憶體 / HBM', 'keyword': 'SK海力士'},
                                           {'code': 'B', 'label': 'GPU <AI>', 'keyword': 'GPU'}]}]},
                 {'key': 'nikkei_tech', 'label': 'Nikkei Asia｜Tech', 'url': 'https://nikkei', 'n_related': 0,
                  'articles': []}]}
        t.update(kw)
        return t

    def page(self, **kw):
        data = {'range': '1d', 'label': 'Last day', 'events': [], 'coverage_notes': [],
                'source_check': [{'label': 'CNBC｜Technology', 'url': 'https://cnbc', 'last_status': 'ok',
                                  'in_window': 3, 'used': 1, 'last_ok_utc': None}],
                'rising_by_source': self.table()}
        data.update(kw)
        return render.render_hot_news(data)

    def test_table_sits_between_the_cards_and_the_source_check(self):
        html = self.page()
        self.assertLess(html.index('沒有符合'), html.index('各來源的 Rising Topic 相關新聞'))
        self.assertLess(html.index('各來源的 Rising Topic 相關新聞'), html.index('來源檢查紀錄'))

    def test_rows(self):
        html = self.page()
        self.assertIn('<a href="https://cnbc/tech" target="_blank" rel="noopener noreferrer">CNBC｜Technology</a>',
                      html)
        self.assertIn('相關 6 篇', html)
        self.assertIn('DRAM 價格上漲（DRAM &lt;prices&gt; jump）', html)
        self.assertIn('12/01 05:00', html)
        self.assertIn('關鍵字 DRAM', html)
        self.assertIn('<span class="badge cat">記憶體 / HBM</span>', html)
        self.assertIn('韓亞證券 · 11/30', html)
        self.assertIn('關鍵字 SK海力士、GPU', html)
        self.assertIn('GPU &lt;AI&gt;', html)  # escaped
        self.assertIn('這個區間內沒有相關新聞', html)

    def test_rising_topics_are_listed_with_their_scores(self):
        html = self.page()
        self.assertIn('<span class="chip">記憶體 / HBM <b>90</b></span>', html)
        self.assertIn('<b>53.9</b>', html)
        self.assertIn('12/01 08:00', html)  # when FR-02 computed them
        self.assertNotIn('沒有最新資料，這裡用', html)

    def test_borrowed_range_is_said_out_loud(self):
        html = self.page(range='1h', label='Last hour',
                         rising_by_source=self.table(rising_range='4h', rising_label='Last 4 hours'))
        self.assertIn('「Last hour」沒有最新資料，這裡用「Last 4 hours」', html)

    def test_no_table_without_data(self):
        self.assertNotIn('Rising Topic 相關新聞', self.page(rising_by_source=None))
        data = {'events': [], 'source_check': []}  # a file written before this feature
        self.assertNotIn('Rising Topic 相關新聞', render.render_hot_news(data))

    def test_adds_no_colours(self):
        html = render.render_rising_by_source({'range': '1d', 'label': 'Last day', 'rising_by_source': self.table()})
        self.assertNotIn('style=', html)
        for rule in re.findall(r'\.hn-rising[^{]*\{[^}]*\}', render.HOT_NEWS_CSS):
            self.assertNotRegex(rule, r'color|background|#[0-9a-fA-F]{3}')


if __name__ == '__main__':
    unittest.main()
