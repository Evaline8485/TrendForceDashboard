"""
Tests for the Hot News tab (hot_news*.py). No network: parsers get small
hand-written samples shaped like each site's real markup, translation is
stubbed. Run from the repo root:

    python3 -m unittest tests.test_hot_news -v
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

import hot_news  # noqa: E402
import hot_news_classify as classify  # noqa: E402
import hot_news_rank as rank  # noqa: E402
import hot_news_render as render  # noqa: E402
import hot_news_sources as sources  # noqa: E402
import hot_news_topics as topics  # noqa: E402
import hot_news_translate as translate  # noqa: E402

UTC = timezone.utc


def setUpModule():
    # main() hands ANALYSIS_DIR to build_outputs, which reads FR-02's files
    # from it: point it at an empty folder so these tests never read the real one.
    global _analysis_tmp, _analysis_patch
    _analysis_tmp = tempfile.TemporaryDirectory()
    _analysis_patch = mock.patch.object(hot_news, 'ANALYSIS_DIR', _analysis_tmp.name)
    _analysis_patch.start()


def tearDownModule():
    _analysis_patch.stop()
    _analysis_tmp.cleanup()


def article(url, title, published, outlet='CNBC', page='cnbc_tech', summary='', lang='en', **extra):
    a = {'url': url, 'title': title, 'summary': summary, 'outlet': outlet, 'pages': [page],
         'lang': lang, 'published_utc': published.isoformat(), 'precision': 'exact',
         'section': '', 'extra': extra}
    a['relevance'] = classify.relevance(a)
    return a


# --- parsers -------------------------------------------------------------
class ParserTests(unittest.TestCase):
    def test_naver_company_report(self):
        payload = json.dumps({'isSuccess': True, 'result': [
            {'itemName': '삼성전자', 'title': 'HBM4 공급 확대', 'brokerName': '하나증권',
             'writeDate': '2026-12-01', 'readCount': '1,234', 'category': '종목분석',
             'endUrl': 'https://m.stock.naver.com/research/company/1'},
            {'title': 'missing url', 'writeDate': '2026-12-01'},
        ]})
        [a] = sources.parse_naver(payload, 'naver_company')
        self.assertEqual(a['title'], '[삼성전자] HBM4 공급 확대')
        self.assertEqual(a['precision'], 'date')
        self.assertEqual(a['lang'], 'ko')
        self.assertEqual(a['extra']['read_count'], 1234)
        self.assertEqual(a['published_utc'], '2026-11-30T23:00:00+00:00')  # 08:00 KST

    def test_naver_api_error_raises(self):
        with self.assertRaises(ValueError):
            sources.parse_naver(json.dumps({'isSuccess': False, 'message': 'x'}), 'naver_company')

    def test_nikkei_next_data(self):
        data = {'props': {'a': [{'path': '/business/tech/semiconductors/x', 'headline': 'TSMC adds capacity',
                                 'subhead': 'Fab in Kumamoto', 'displayDate': 1796105152},
                                {'path': '/no-date', 'headline': 'skip'}]}}
        html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'
        [a] = sources.parse_nikkei(html)
        self.assertEqual(a['url'], 'https://asia.nikkei.com/business/tech/semiconductors/x')
        self.assertEqual(a['summary'], 'Fab in Kumamoto')
        self.assertEqual(a['section'], 'business/tech')

    def test_nikkei_layout_change_raises(self):
        with self.assertRaises(ValueError):
            sources.parse_nikkei('<html></html>')

    def test_rss_strips_ft_tracking_query(self):
        xml = """<rss><channel><item><title><![CDATA[Chip stocks rally]]></title>
          <link>https://www.ft.com/content/abc?syn-25a6b1a6=1</link>
          <description><![CDATA[<p>Investors &amp; chips</p>]]></description>
          <pubDate>Tue, 01 Dec 2026 05:00:38 GMT</pubDate></item>
          <item><title>no date</title><link>https://x</link></item></channel></rss>"""
        [a] = sources.parse_rss(xml, 'ft_technology')
        self.assertEqual(a['url'], 'https://www.ft.com/content/abc')
        self.assertEqual(a['summary'], 'Investors & chips')
        self.assertEqual(a['outlet'], 'Financial Times')
        self.assertEqual(a['published_utc'], '2026-12-01T05:00:38+00:00')

    def test_atom_feed(self):
        xml = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Nvidia GPU rules</title>
          <link rel="alternate" href="https://www.theregister.com/systems/2026/12/01/x/1"/>
          <updated>2026-12-01T05:51:17Z</updated><summary>Sub</summary></entry></feed>"""
        [a] = sources.parse_rss(xml, 'register_all')
        self.assertEqual(a['url'], 'https://www.theregister.com/systems/2026/12/01/x/1')
        self.assertEqual(a['published_utc'], '2026-12-01T05:51:17+00:00')

    def test_unknown_zone_pubdate_is_utc(self):
        xml = """<rss><channel><item><title>Chips</title><link>https://www.cnbc.com/a</link>
          <pubDate>Tue, 01 Dec 2026 10:00:00 -0000</pubDate></item></channel></rss>"""
        with mock.patch.dict(os.environ, {'TZ': 'America/New_York'}):
            import time as _time
            _time.tzset()
            try:
                [a] = sources.parse_rss(xml, 'cnbc_tech')
            finally:
                os.environ.pop('TZ', None)
                _time.tzset()
        self.assertEqual(a['published_utc'], '2026-12-01T10:00:00+00:00')

    def test_register_section_keeps_only_own_section(self):
        html = """
        <article data-section="systems" data-tag="nvidia"><a href="https://www.theregister.com/systems/2026/12/01/a/1">x</a>
          <time datetime="2026-12-01T02:15:24+01:00"></time><h2>Nvidia GPU news</h2><p class="subtitle">Sub</p></article>
        <article data-section="columnists"><a href="https://www.theregister.com/c/1">x</a>
          <time datetime="2026-12-01T02:15:24+01:00"></time><h2>Column</h2></article>
        <article data-section="systems"><a href="https://www.theregister.com/systems/2026/12/01/sponsored-ad/2">x</a>
          <time datetime="2026-12-01T02:15:24+01:00"></time><h2>Ad</h2></article>"""
        [a] = sources.parse_register_section(html, 'register_systems', 'systems')
        self.assertEqual(a['title'], 'Nvidia GPU news')
        self.assertEqual(a['published_utc'], '2026-12-01T01:15:24+00:00')
        self.assertEqual(a['extra']['tags'], 'nvidia')

    def test_toms_listing_and_widgets(self):
        html = """
        <div class="listingResult"><a class="article-link" href="https://www.tomshardware.com/tech-industry/a">x</a>
          <div class="article-name">TSMC A14 ready</div><time datetime="2026-11-26T13:00:00Z"></time>
          <p class="synopsis">Design kits</p></div>
        <li class="wdn-listv2-item"><a class="wdn-listv2-item-link" href="https://www.tomshardware.com/tech-industry/b">
          <span class="wdn-listv2-item-content-title-label">Data Centers</span>
          <div class="wdn-listv2-item-content-title">Google data center halted</div>
          <time datetime="2026-11-30T13:25:33Z"></time></a></li>
        <li class="wdn-listv2-item"><a class="wdn-listv2-item-link" href="https://www.tomshardware.com/tech-industry/a">
          <div class="wdn-listv2-item-content-title">dup</div><time datetime="2026-11-30T13:25:33Z"></time></a></li>"""
        items = sources.parse_toms_listing(html, 'toms_industry')
        self.assertEqual([a['title'] for a in items], ['TSMC A14 ready', 'Google data center halted'])
        self.assertEqual(items[1]['extra']['label'], 'Data Centers')
        fixed = sources.apply_toms_rss_times(items, {items[0]['url']: '2026-11-26T15:01:00+00:00'})
        self.assertEqual(fixed[0]['published_utc'], '2026-11-26T15:01:00+00:00')

    def test_ked_listing_kst_time(self):
        html = """<a class="link" href="/korean-chipmakers/newsView/ked202611270011"><article class="news">
          <h2 class="news__title">AI memory boom faces test</h2>
          <p class="news__description">Chipflation threatens demand</p>
          <meta itemprop="datePublished" content="2026-11-27 17:53:14"/></article></a>"""
        [a] = sources.parse_ked_listing(html)
        self.assertEqual(a['url'], 'https://www.kedglobal.com/korean-chipmakers/newsView/ked202611270011')
        self.assertEqual(a['published_utc'], '2026-11-27T08:53:14+00:00')
        self.assertEqual(a['section'], 'korean-chipmakers')

    def test_every_source_has_a_parser_kind(self):
        kinds = {'naver', 'nikkei', 'rss', 'register_section', 'toms', 'ked'}
        self.assertEqual(len(sources.SOURCES), 13)
        for src in sources.SOURCES:
            self.assertIn(src['kind'], kinds, src['key'])

    def test_fetch_source_dispatch_and_retry(self):
        session = mock.Mock()
        bad = mock.Mock(side_effect=sources.requests.ConnectionError('down'))
        session.get = bad
        with mock.patch.object(sources.time, 'sleep'):
            with self.assertRaises(sources.requests.ConnectionError):
                sources.fetch_source(session, sources.SOURCE_BY_KEY['cnbc_tech'])
        self.assertEqual(bad.call_count, 2)  # one retry


# --- classifier ----------------------------------------------------------
class ClassifierTests(unittest.TestCase):
    def a(self, title, url='https://www.cnbc.com/2026/12/01/x.html', section='', **kw):
        return {'title': title, 'summary': kw.get('summary', ''), 'url': url, 'section': section,
                'lang': kw.get('lang', 'en'), 'extra': kw.get('extra', {})}

    def test_chip_news_is_relevant(self):
        self.assertTrue(classify.is_relevant(self.a('SK hynix to supply HBM4 to AMD')))
        self.assertGreaterEqual(classify.relevance(self.a('SK hynix to supply HBM4 to AMD')), 6)

    def test_memory_story_counts(self):
        self.assertTrue(classify.is_relevant(self.a('South Korea plots how to preserve memory dominance')))

    def test_deals_and_reviews_are_out(self):
        self.assertFalse(classify.is_relevant(self.a('Best Cyber Monday GPU deals live')))
        self.assertFalse(classify.is_relevant(self.a('Nab an RTX 5070 Ti gaming PC')))
        self.assertFalse(classify.is_relevant(self.a('Nvidia GPU', url='https://www.tomshardware.com/deals/x')))

    def test_business_deal_is_not_a_shopping_deal(self):
        self.assertTrue(classify.is_relevant(self.a('Itochu signs Malaysia deal for AI data center')))

    def test_gaming_needs_a_chip_keyword(self):
        self.assertFalse(classify.is_relevant(self.a('New Xbox game tops charts')))
        self.assertTrue(classify.is_relevant(self.a('Nintendo Switch 2 GPU supply from Nvidia')))

    def test_security_section_needs_chip_keyword(self):
        self.assertFalse(classify.is_relevant(self.a('Malware hits AI tool', section='security')))
        self.assertTrue(classify.is_relevant(self.a('Hackers target TSMC fab data', section='security')))

    def test_naver_rules(self):
        tech = self.a('[SK하이닉스] 다시 성장할 준비', lang='ko', extra={'item': 'SK하이닉스'})
        beauty = self.a('[아모레퍼시픽] 화장품 후기', lang='ko', extra={'item': '아모레퍼시픽'})
        wrap = self.a('[IBKS Daily] 반도체', lang='ko', section='반도체')
        industry = self.a('AI는 산업 혁명', lang='ko', section='IT')
        biotech_ai = self.a('AI 헬스케어: AI 신약개발', lang='ko', section='기타')
        self.assertTrue(classify.is_relevant(tech))
        self.assertFalse(classify.is_relevant(beauty))
        self.assertFalse(classify.is_relevant(wrap))
        self.assertTrue(classify.is_relevant(industry))
        self.assertFalse(classify.is_relevant(biotech_ai))

    def test_categories(self):
        cases = {
            'China restricts exports of humanoid robots': '政策/監管',
            'Nvidia names new compliance chief role reporting to Jensen Huang': '人事',
            'Micron quarterly revenue beats guidance': '財報/營運',
            'Ibiden bets $12.5bn on AI chip substrate capacity': '供應鏈',
            'Anthropic climbs above $100 for first time since debut': '市場/股價',
            'Qualcomm unveils new AI accelerator': '產品發表',
            'Some general musing about the sector': '產業趨勢',
        }
        for title, expected in cases.items():
            self.assertEqual(classify.category([title, '']), expected, title)

    def test_ceo_quote_is_not_personnel_news(self):
        self.assertNotEqual(classify.category(['Sakana AI CEO says foundation models are fast', '']), '人事')

    def test_topics(self):
        self.assertEqual(classify.topic('NAND prices tipped to fall'), '記憶體')
        self.assertEqual(classify.topic('Amazon unveils AI-powered word processor'), 'AI 平台')
        self.assertEqual(classify.topic('China restricts humanoid robots exports'), '機器人')
        self.assertEqual(classify.topic('Nothing matches here'), classify.DEFAULT_TOPIC)
        self.assertEqual(classify.topic('[삼성전자] HBM4 공급'), '記憶體')


# --- translation ---------------------------------------------------------
class TranslateTests(unittest.TestCase):
    def test_taiwan_terms(self):
        self.assertEqual(translate.to_taiwan_terms('英偉達推出新數據中心芯片'), '輝達推出新資料中心晶片')
        self.assertEqual(translate.to_taiwan_terms('AMD 和 SK海力士簽約'), '超微和 SK 海力士簽約')
        self.assertEqual(translate.to_taiwan_terms('Nvidia、Kioxia 聯手開發人工智慧伺服器'), '輝達、鎧俠聯手開發 AI 伺服器')
        self.assertEqual(translate.to_taiwan_terms('美國警告“更大風險”'), '美國警告「更大風險」')
        self.assertEqual(translate.to_taiwan_terms('削減SSD訂單'), '削減 SSD 訂單')
        self.assertEqual(translate.to_taiwan_terms(''), '')

    def _session(self, responses):
        session = mock.Mock()
        session.post = mock.Mock(side_effect=responses)
        return session

    @staticmethod
    def _resp(text, status=200):
        r = mock.Mock(status_code=status)
        r.json.return_value = [[[text, 'src']]]
        r.raise_for_status = mock.Mock()
        return r

    def test_batch_translation(self):
        session = self._session([self._resp('晶片一\n晶片二')])
        with mock.patch.object(translate.time, 'sleep'):
            out = translate.translate_many(session, ['chip one', 'chip two', 'chip one'], 'en')
        self.assertEqual(out, {'chip one': '晶片一', 'chip two': '晶片二'})
        self.assertEqual(session.post.call_count, 1)

    def test_empty_line_falls_back_to_single_requests(self):
        session = self._session([self._resp('一\n'), self._resp('一'), self._resp('二')])
        with mock.patch.object(translate.time, 'sleep'):
            self.assertEqual(translate.translate_many(session, ['a', 'b'], 'en'), {'a': '一', 'b': '二'})

    def test_line_count_mismatch_falls_back_to_single_requests(self):
        session = self._session([self._resp('合併成一行'), self._resp('一'), self._resp('二')])
        with mock.patch.object(translate.time, 'sleep'):
            out = translate.translate_many(session, ['a', 'b'], 'en')
        self.assertEqual(out, {'a': '一', 'b': '二'})

    def test_rate_limit_stops_quietly(self):
        session = self._session([self._resp('', status=429)])
        with mock.patch.object(translate.time, 'sleep'):
            self.assertEqual(translate.translate_many(session, ['a'], 'en'), {})

    def test_network_error_stops_quietly(self):
        session = self._session([translate.requests.ConnectionError('down')])
        self.assertEqual(translate.translate_many(session, ['a'], 'en'), {})

    def test_chunks_respect_size(self):
        chunks = list(translate._chunks(['x' * 1000, 'y' * 1000, 'z']))
        self.assertEqual(len(chunks), 2)


# --- grouping & ranking --------------------------------------------------
T0 = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)


class RankTests(unittest.TestCase):
    def test_same_story_merges_across_outlets(self):
        arts = [
            article('u1', 'China restricts exports of humanoid robots', T0, 'CNBC'),
            article('u2', "China controls export of 'legged' robots with possible military use",
                    T0 + timedelta(hours=2), 'Financial Times', 'ft_technology'),
            article('u3', 'TSMC raises 2nm wafer prices for 2027', T0 + timedelta(hours=1), 'Nikkei Asia', 'nikkei_tech'),
        ]
        events = rank.build_events(arts)
        self.assertIn(['u1', 'u2'], events)
        self.assertIn(['u3'], events)

    def test_link_span_splits_old_coverage(self):
        arts = [article('u1', 'China restricts exports of humanoid robots', T0),
                article('u2', 'China restricts exports of humanoid robots', T0 + timedelta(days=4))]
        self.assertEqual(len(rank.build_events(arts)), 2)

    def test_naver_same_company_same_day_is_one_event(self):
        n = lambda url, broker: article(url, '[SK하이닉스] HBM', T0, 'Naver 研報', 'naver_company', lang='ko',
                                       item='SK하이닉스', write_date='2026-12-01', broker=broker, read_count=900)
        events = rank.build_events([n('k1', 'A증권'), n('k2', 'B증권'),
                                    article('k3', 'AI 산업', T0, 'Naver 研報', 'naver_industry', lang='ko')])
        self.assertIn(['k1', 'k2'], events)
        self.assertIn(['k3'], events)

    def test_score_counts_outlets_and_marks_context(self):
        members = [article('u1', 'Nvidia GPU export rules', T0 + timedelta(hours=10), 'CNBC'),
                   article('u2', 'Nvidia GPU export rules', T0 + timedelta(hours=11), 'Financial Times'),
                   article('u3', 'Nvidia GPU export rules', T0 - timedelta(hours=20), 'Nikkei Asia')]
        scored = rank.score_event(members, T0, T0 + timedelta(hours=12))
        self.assertEqual(scored['n_outlets'], 3)
        self.assertEqual([a['url'] for a in scored['context']], ['u2', 'u1', 'u3'])
        self.assertEqual([a['url'] for a in scored['in_window']], ['u1', 'u2'])
        self.assertGreater(scored['heat'], 3 * rank.HEAT_PER_OUTLET)

    def test_event_outside_window_or_weak_is_dropped(self):
        old = [article('u1', 'Nvidia GPU', T0 - timedelta(days=2))]
        weak = [article('u2', 'Bank app outage', T0 + timedelta(hours=1))]
        self.assertIsNone(rank.score_event(old, T0, T0 + timedelta(hours=4)))
        self.assertIsNone(rank.score_event(weak, T0, T0 + timedelta(hours=4)))

    def test_naver_brokers_count_as_one_outlet(self):
        n = lambda url, broker: article(url, '[SK하이닉스] HBM', T0, 'Naver 研報', 'naver_company', lang='ko',
                                       item='SK하이닉스', write_date='2026-12-01', broker=broker, read_count=0)
        scored = rank.score_event([n(f'k{i}', f'{i}증권') for i in range(13)], T0 - timedelta(hours=1),
                                  T0 + timedelta(hours=1))
        self.assertEqual((scored['n_outlets'], scored['n_brokers']), (1, 13))
        three_news = rank.score_event([article('a', 'Nvidia GPU', T0), article('b', 'Nvidia GPU', T0, 'Nikkei Asia'),
                                       article('c', 'Nvidia GPU', T0, 'Financial Times')],
                                      T0 - timedelta(hours=1), T0 + timedelta(hours=1))
        self.assertGreater(three_news['heat'], scored['heat'])

    def test_rank_window_orders_by_heat_and_limits(self):
        arts = {a['url']: a for a in [
            article('solo', 'Intel CPU roadmap', T0 + timedelta(hours=1)),
            article('m1', 'China restricts exports of humanoid robots', T0 + timedelta(hours=1)),
            article('m2', 'China restricts export of humanoid robots', T0 + timedelta(hours=2), 'Financial Times'),
        ]}
        ranked = rank.rank_window([['solo'], ['m1', 'm2']], arts, T0, T0 + timedelta(hours=4), limit=1)
        self.assertEqual(len(ranked), 1)
        self.assertEqual(ranked[0][0], ['m1', 'm2'])

    def test_analyzer_folds_synonyms(self):
        self.assertIn('complianc', rank.analyze('Nvidia names new compliance chief'))
        self.assertIn('complianc', rank.analyze('better comply with rules'))
        self.assertIn('congress', rank.analyze('Huang heads to Washington'))
        self.assertIn('usa', rank.analyze('U.S. warns'))


# --- pipeline (store, outputs, CLI) ---------------------------------------
class PipelineTests(unittest.TestCase):
    def test_merge_skips_irrelevant_and_unions_pages(self):
        store = {'articles': {}, 'sources': {}}
        a = {'url': 'u', 'title': 'Nvidia GPU export rules', 'summary': '', 'outlet': "Tom's Hardware",
             'page': 'toms_news', 'lang': 'en', 'published_utc': T0.isoformat(), 'precision': 'exact',
             'section': 'tech-industry', 'extra': {}}
        junk = dict(a, url='j', title='Best Cyber Monday deals live')
        self.assertEqual(hot_news.merge_articles(store, [a, junk], T0), 1)
        self.assertEqual(hot_news.merge_articles(store, [dict(a, page='toms_semis')], T0), 0)
        self.assertEqual(store['articles']['u']['pages'], ['toms_news', 'toms_semis'])
        self.assertNotIn('j', store['articles'])

    def test_naver_time_estimate(self):
        a = {'published_utc': '2026-11-30T23:00:00+00:00', 'extra': {'write_date': '2026-12-01'}}
        seen = datetime(2026, 12, 1, 5, 0, tzinfo=UTC)  # 14:00 KST
        # fetched earlier the same KST day -> first-seen time
        self.assertEqual(hot_news.estimate_naver_time(a, '2026-12-01T01:00:00+00:00', seen), seen.isoformat())
        # no earlier fetch that day -> 08:00 KST
        self.assertEqual(hot_news.estimate_naver_time(a, None, seen), '2026-11-30T23:00:00+00:00')
        # never later than first seen
        early = datetime(2026, 11, 30, 21, 0, tzinfo=UTC)
        self.assertEqual(hot_news.estimate_naver_time(a, None, early), early.isoformat())

    def test_coverage_notes(self):
        start = T0
        store = {'sources': {s['key']: {'covered_since_utc': (T0 - timedelta(days=5)).isoformat()}
                             for s in sources.SOURCES}}
        self.assertEqual(hot_news.coverage_notes(store, start), [])
        store['sources']['cnbc_tech']['covered_since_utc'] = (T0 + timedelta(hours=5)).isoformat()
        [note] = hot_news.coverage_notes(store, start)
        self.assertIn('CNBC（12/01 起）', note)
        for s in store['sources'].values():
            s['covered_since_utc'] = (T0 + timedelta(hours=5)).isoformat()
        [note] = hot_news.coverage_notes(store, start)
        self.assertIn('最早只到', note)

    def test_note_coverage_keeps_oldest(self):
        status = {}
        hot_news.note_coverage(status, [{'published_utc': '2026-11-20T00:00:00+00:00'}])
        hot_news.note_coverage(status, [{'published_utc': '2026-11-25T00:00:00+00:00'}])
        self.assertEqual(status['covered_since_utc'], '2026-11-20T00:00:00+00:00')

    def _store(self):
        arts = [
            article('m1', 'China restricts exports of humanoid robots', T0 - timedelta(hours=2),
                    summary='Export controls on robots'),
            article('m2', 'China restricts export of humanoid robots', T0 - timedelta(minutes=90), 'Financial Times',
                    'ft_technology'),
            article('m0', 'China restricts exports of humanoid robots', T0 - timedelta(hours=30), 'Nikkei Asia',
                    'nikkei_tech'),
        ]
        return {'articles': {a['url']: a for a in arts},
                'sources': {'cnbc_tech': {'last_status': 'ok', 'last_ok_utc': T0.isoformat(),
                                          'covered_since_utc': (T0 - timedelta(days=200)).isoformat()}},
                'last_fetch_utc': T0.isoformat()}

    def test_build_outputs_shape(self):
        store = self._store()
        fake = {'China restricts exports of humanoid robots': '中國限制人形機器人出口',
                'Export controls on robots': '機器人出口管制'}
        with mock.patch.object(translate, 'translate_many', side_effect=lambda s, texts, *a: {
                t: fake[t] for t in texts if t in fake}):
            outputs = hot_news.build_outputs(store, T0)
        self.assertEqual(set(outputs), set(hot_news.HOT_NEWS_RANGES))
        day = outputs['1d']
        [ev] = day['events']
        self.assertEqual(ev['n_outlets'], 3)
        self.assertEqual(ev['title_zh'], '中國限制人形機器人出口')
        self.assertEqual(ev['summary_zh'], '機器人出口管制')
        self.assertEqual([s['earlier'] for s in ev['sources']], [False, False, True])
        self.assertEqual(len(day['source_check']), len(sources.SOURCES))
        cnbc = next(r for r in day['source_check'] if r['key'] == 'cnbc_tech')
        self.assertEqual((cnbc['in_window'], cnbc['used']), (1, 1))
        self.assertEqual(outputs['1h']['events'], [])

    def test_build_outputs_topic_ranking_counts_events_beyond_the_card_limit(self):
        store = self._store()
        store['articles']['d1'] = article('d1', 'DRAM prices jump on HBM demand', T0 - timedelta(hours=3),
                                          "Tom's Hardware", 'toms_news')
        with mock.patch.object(translate, 'translate_many', return_value={}), \
                mock.patch.dict(hot_news.EVENT_LIMIT, {'1d': 1}):
            outputs = hot_news.build_outputs(store, T0)
        day = outputs['1d']
        self.assertEqual(len(day['events']), 1)
        self.assertEqual(day['topic_ranking']['n_events'], 2)
        self.assertEqual({t['topic'] for t in day['topic_ranking']['topics']}, {'機器人', '記憶體'})
        self.assertEqual(outputs['1h']['topic_ranking'], {'n_events': 0, 'topics': [], 'other': None})
        for data in outputs.values():
            self.assertIn('topic_ranking', data)

    def test_main_no_fetch_writes_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_path = os.path.join(tmp, 'store.json')
            with open(store_path, 'w', encoding='utf-8') as f:
                json.dump(self._store(), f)
            with mock.patch.multiple(hot_news, ANALYSIS_DIR=tmp, STORE_PATH=store_path,
                                     OUTPUT_TEMPLATE=os.path.join(tmp, 'hot_news_{}.json')), \
                    mock.patch.object(hot_news, 'load_store', return_value=self._store()), \
                    mock.patch.object(translate, 'translate_many', return_value={}), \
                    mock.patch.object(hot_news, 'now_utc', return_value=T0):
                self.assertEqual(hot_news.main(['--no-fetch']), 0)
            self.assertTrue(os.path.exists(os.path.join(tmp, 'hot_news_1q.json')))

    def test_recent_fetch_is_reused(self):
        store = self._store()
        with mock.patch.object(hot_news, 'load_store', return_value=store), \
                mock.patch.object(hot_news, 'now_utc', return_value=T0 + timedelta(minutes=10)), \
                mock.patch.object(hot_news, 'fetch_all') as fetch, \
                mock.patch.object(hot_news, 'write_json_atomic'), \
                mock.patch.object(translate, 'translate_many', return_value={}):
            hot_news.main([])
        fetch.assert_not_called()

    def test_all_sources_failing_exits_1(self):
        store = {'articles': {}, 'sources': {}, 'last_fetch_utc': None}
        with mock.patch.object(hot_news, 'load_store', return_value=store), \
                mock.patch.object(hot_news, 'fetch_all', return_value=(0, len(sources.SOURCES))), \
                mock.patch.object(hot_news, 'write_json_atomic'):
            self.assertEqual(hot_news.main([]), 1)

    def test_fetch_all_survives_one_bad_source(self):
        store = {'articles': {}, 'sources': {}}
        ok_item = {'url': 'u', 'title': 'Nvidia GPU', 'summary': '', 'outlet': 'CNBC', 'page': 'cnbc_tech',
                   'lang': 'en', 'published_utc': T0.isoformat(), 'precision': 'exact', 'section': '', 'extra': {}}

        def fake_fetch(session, src, rss):
            if src['key'] == 'nikkei_tech':
                raise ValueError('layout changed')
            if src['key'] == 'ked_companies':
                return []
            return [dict(ok_item, page=src['key'])]
        with mock.patch.object(sources, 'fetch_source', side_effect=fake_fetch), \
                mock.patch.object(sources, 'fetch_toms_rss_times', return_value={}):
            added, failures = hot_news.fetch_all(store, T0)
        self.assertEqual(failures, 2)
        self.assertEqual(store['sources']['nikkei_tech']['last_status'], 'error')
        self.assertIn('0 items', store['sources']['ked_companies']['last_error'])
        self.assertEqual(store['sources']['cnbc_tech']['last_status'], 'ok')

    def test_unreadable_store_is_set_aside(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'store.json')
            with open(path, 'w') as f:
                f.write('{broken')
            self.assertEqual(hot_news.load_store(path)['articles'], {})
            self.assertTrue(any(n.startswith('store.json.unreadable-') for n in os.listdir(tmp)))

    def test_write_json_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'x.json')
            hot_news.write_json_atomic(path, {'a': 1})
            with open(path, encoding='utf-8') as f:
                self.assertEqual(json.load(f), {'a': 1})
            self.assertEqual(os.listdir(tmp), ['x.json'])


# --- rendering -----------------------------------------------------------
class RenderTests(unittest.TestCase):
    def event(self, **kw):
        ev = {'rank': 1, 'title': 'China <restricts> robots', 'title_zh': '中國限制機器人', 'category': '政策/監管',
              'topic': '機器人', 'n_articles': 2, 'n_outlets': 2, 'latest_utc': '2026-12-01T02:56:04+00:00',
              'latest_precision': 'exact', 'summary_zh': '摘要文字', 'summary': 'x', 'more_sources': 0,
              'sources': [{'url': 'https://a', 'outlet': 'CNBC', 'title': 'China restricts robots',
                           'title_zh': '中國限制機器人', 'published_utc': '2026-12-01T02:56:04+00:00',
                           'precision': 'exact', 'earlier': False},
                          {'url': 'https://b', 'outlet': 'Naver 研報', 'title': '로봇', 'title_zh': '',
                           'published_utc': '2026-11-29T23:00:00+00:00', 'precision': 'date',
                           'earlier': True, 'broker': '하나증권', 'broker_zh': '韓亞證券'}]}
        ev.update(kw)
        return ev

    def test_empty(self):
        self.assertIn('No Hot News data yet', render.render_hot_news(None))
        html = render.render_hot_news({'events': [], 'source_check': []})
        self.assertIn('沒有符合', html)

    def test_card(self):
        html = render.render_hot_news({'events': [self.event()], 'coverage_notes': ['note'], 'source_check': [
            {'label': 'CNBC｜Technology', 'url': 'https://cnbc', 'last_status': 'error', 'last_error': '403',
             'in_window': 3, 'used': 1, 'last_ok_utc': None}]})
        self.assertIn('中國限制機器人（China restricts robots）', html)
        self.assertIn('China &lt;restricts&gt; robots', html)  # escaped
        self.assertIn('2 篇來源 · 2 家媒體', html)
        self.assertIn('家券商', render.render_hot_news({'events': [self.event(n_brokers=3)], 'source_check': []}))
        self.assertIn('最新 12/01 10:56', html)
        self.assertIn('較早', html)
        self.assertIn('Naver 研報・韓亞證券 · 11/30', html)
        self.assertIn('data-cat="政策/監管"', html)
        self.assertIn('抓取失敗', html)
        self.assertIn('<p class="muted hn-note">note</p>', html)

    def test_window_caption(self):
        data = {'window': {'start_tw': 'Dec 01, 10:00', 'end_tw': 'Dec 01, 14:00'},
                'last_fetch_utc': '2026-12-01T06:00:00+00:00'}
        self.assertIn('Dec 01, 10:00 – Dec 01, 14:00', render.window_caption(data))
        self.assertIn('12/01 14:00', render.window_caption(data))
        self.assertEqual(render.window_caption(None), 'No Hot News data yet.')


# --- topic ranking (top of the Rising Trends tab) -------------------------
def scored_event(heat, outlets, text='Nvidia GPU'):
    """A minimal rank.score_event result: one in-window article per outlet listed."""
    arts = [article(f'{text}-{i}', text, T0, outlet) for i, outlet in enumerate(outlets)]
    return ([arts[0]['url']], {'heat': heat, 'in_window': arts, 'context': arts})


class TopicRankingTests(unittest.TestCase):
    def _ranked(self):
        arts = {a['url']: a for a in [
            article('g1', 'Nvidia GPU export rules tighten', T0 + timedelta(hours=1), 'CNBC'),
            article('g2', 'Nvidia GPU export rules tighten', T0 + timedelta(hours=2), 'Financial Times',
                    'ft_technology'),
            article('g0', 'Nvidia GPU export rules tighten', T0 - timedelta(hours=20), 'Nikkei Asia', 'nikkei_tech'),
            article('g3', 'AMD unveils new AI accelerators', T0 + timedelta(hours=3), 'CNBC'),
            article('d1', 'DRAM prices jump on HBM demand', T0 + timedelta(hours=1), "Tom's Hardware", 'toms_news'),
            article('x1', 'Foxconn and Quanta expand in Mexico', T0 + timedelta(hours=1), 'Nikkei Asia', 'nikkei_tech'),
        ]}
        events = [['g0', 'g1', 'g2'], ['g3'], ['d1'], ['x1']]
        return rank.rank_window(events, arts, T0, T0 + timedelta(hours=4), None)

    def test_groups_events_by_topic_and_sums_heat(self):
        ranked = self._ranked()
        result = topics.rank_topics(ranked)
        self.assertEqual(result['n_events'], 4)
        self.assertEqual([t['topic'] for t in result['topics']], ['AI 晶片', '記憶體'])
        chips, memory = result['topics']
        self.assertEqual((chips['rank'], memory['rank']), (1, 2))
        self.assertEqual(chips['n_events'], 2)
        self.assertEqual(chips['n_articles'], 3)  # g0 is earlier coverage, outside the window
        self.assertEqual(chips['n_outlets'], 2)
        self.assertEqual(chips['outlets'], [{'outlet': 'CNBC', 'n_articles': 2},
                                            {'outlet': 'Financial Times', 'n_articles': 1}])
        heat = {urls[0]: scored['heat'] for urls, scored in ranked}
        self.assertAlmostEqual(chips['heat'], round(heat['g0'] + heat['g3'], 1))
        self.assertEqual((memory['n_events'], memory['n_articles'], memory['n_outlets']), (1, 1, 1))

    def test_catch_all_topic_is_listed_apart_not_ranked(self):
        result = topics.rank_topics(self._ranked())
        self.assertNotIn(classify.DEFAULT_TOPIC, [t['topic'] for t in result['topics']])
        other = result['other']
        self.assertEqual((other['topic'], other['n_events'], other['n_articles']), (classify.DEFAULT_TOPIC, 1, 1))
        self.assertNotIn('rank', other)

    def test_no_catch_all_events_means_no_other_row(self):
        result = topics.rank_topics([scored_event(20, ['CNBC'])])
        self.assertIsNone(result['other'])

    def test_empty_window(self):
        self.assertEqual(topics.rank_topics([]), {'n_events': 0, 'topics': [], 'other': None})

    def test_order_is_heat_then_articles_then_rule_order(self):
        result = topics.rank_topics([
            scored_event(30, ['CNBC'], 'Intel CPU roadmap'),
            scored_event(30, ['CNBC', 'Nikkei Asia'], 'TSMC raises 2nm wafer prices'),
            scored_event(30, ['CNBC'], 'DRAM prices jump'),
            scored_event(45, ['CNBC'], 'Humanoid robots ship'),
        ])
        # 機器人 hottest; 晶圓代工 has more articles; 記憶體 precedes CPU in TOPIC_RULES
        self.assertEqual([t['topic'] for t in result['topics']], ['機器人', '晶圓代工', '記憶體', 'CPU'])
        self.assertEqual([t['rank'] for t in result['topics']], [1, 2, 3, 4])

    def test_naver_brokers_are_one_outlet(self):
        n = lambda url, broker: article(url, '[SK하이닉스] HBM', T0, 'Naver 研報', 'naver_company', lang='ko',
                                       item='SK하이닉스', write_date='2026-12-01', broker=broker)
        arts = [n('k1', 'A증권'), n('k2', 'B증권')]
        [row] = topics.rank_topics([(['k1', 'k2'], {'heat': 25.0, 'in_window': arts, 'context': arts})])['topics']
        self.assertEqual((row['topic'], row['n_articles'], row['n_outlets']), ('記憶體', 2, 1))

    def test_card_topic_and_ranking_topic_agree(self):
        ranked = self._ranked()
        store = {'articles': {}, 'sources': {}}
        for i, (urls, scored) in enumerate(ranked):
            card = hot_news.serialize_event(i + 1, urls, scored, store, T0)
            self.assertEqual(card['topic'], topics.event_topic(scored))


class TopicRankingRenderTests(unittest.TestCase):
    def row(self, rank_no, topic='AI 晶片', **kw):
        row = {'rank': rank_no, 'topic': topic, 'heat': 225.04, 'n_events': 11, 'n_articles': 12, 'n_outlets': 4,
               'outlets': [{'outlet': 'CNBC', 'n_articles': 4}, {'outlet': 'Financial Times', 'n_articles': 4},
                           {'outlet': "Tom's Hardware", 'n_articles': 2}, {'outlet': 'Nikkei Asia', 'n_articles': 1},
                           {'outlet': 'KED Global', 'n_articles': 1}]}
        row.update(kw)
        return row

    def data(self, n_topics=1, **kw):
        d = {'coverage_notes': [], 'topic_ranking': {
            'n_events': 34, 'topics': [self.row(i + 1, topic=f'Topic <{i + 1}>') for i in range(n_topics)],
            'other': None}}
        d.update(kw)
        return d

    def test_nothing_without_hot_news_data(self):
        self.assertEqual(render.render_topic_ranking(None), '')
        self.assertEqual(render.render_topic_ranking({'events': []}), '')  # file written before this feature

    def test_card_shows_rank_counts_and_outlets(self):
        html = render.render_topic_ranking(self.data())
        self.assertIn('Hot News 來源', html)
        self.assertIn('<span class="badge score">#1</span>', html)
        self.assertIn('Topic &lt;1&gt;', html)  # escaped
        self.assertIn('熱度 225 · 11 則新聞 · 12 篇來源 · 4 家媒體', html)
        self.assertIn('<span class="chip">CNBC <b>4</b></span>', html)
        self.assertIn('Tom&#x27;s Hardware', html)
        self.assertNotIn('KED Global', html)  # only the top 4 outlets, like the KOL chips

    def test_only_top_ten_are_shown(self):
        html = render.render_topic_ranking(self.data(n_topics=13))
        self.assertIn('#10</span>', html)
        self.assertNotIn('#11</span>', html)
        self.assertIn('前 10 名／共 13 個 Topic', html)
        self.assertIn('共 3 個 Topic', render.render_topic_ranking(self.data(n_topics=3)))

    def test_other_row_and_coverage_notes(self):
        d = self.data(coverage_notes=['回溯不到'])
        d['topic_ranking']['other'] = {'topic': '科技產業', 'n_events': 5, 'n_articles': 6}
        html = render.render_topic_ranking(d)
        self.assertIn('另有 5 則新聞未歸入特定 Topic（科技產業）', html)
        self.assertIn('回溯不到', html)

    def test_empty_window_says_so(self):
        d = self.data(n_topics=0)
        d['topic_ranking']['n_events'] = 0
        html = render.render_topic_ranking(d)
        self.assertIn('Hot News 來源', html)
        self.assertIn('這個區間內沒有', html)

    def test_uses_no_colours_of_its_own(self):
        # "不要改動 Dashboard 原本的底色": existing classes only, no inline styles
        html = render.render_topic_ranking(self.data(n_topics=2))
        self.assertNotIn('style=', html)
        self.assertNotIn('#', html.replace('#1</span>', '').replace('#2</span>', '').replace('&#x27;', ''))


if __name__ == '__main__':
    unittest.main()
