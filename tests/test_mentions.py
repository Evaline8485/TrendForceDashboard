"""
Who names TrendForce on X and LinkedIn (2026-12-29): mentions.py (tone, Topics,
merging) and mentions_view.py (heatmap rows, the list, its page script). The
script runs under node with a stub document, so the tests exercise the exact
code the page ships. Run from the repo root:

    python3 -m unittest tests.test_mentions -v
"""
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

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

import mentions  # noqa: E402
import mentions_view as view  # noqa: E402

NODE = shutil.which('node')
UTC = timezone.utc
NOW = datetime(2026, 12, 29, 8, 0, tzinfo=UTC)


def ago(hours):
    return (NOW - timedelta(hours=hours)).isoformat()


def post(n, hours=1.0, platform='X', handle='someone', text='TrendForce expects more', **extra):
    on_x = platform == 'X'
    return {'platform': platform,
            'url': f'https://x.com/{handle}/status/{n}' if on_x else f'https://www.linkedin.com/feed/update/urn:li:activity:{n}/',
            'posted_at': ago(hours), 'author': handle.title(), 'handle': handle if on_x else '',
            'author_url': f'https://x.com/{handle}' if on_x else f'https://www.linkedin.com/in/{handle}/',
            'text': text, 'lang': 'en', 'translated_from': '', 'how': 'text', 'likes': 0, 'reposts': 0, 'comments': 0, **extra}


def source(*posts, covered=(48, 0)):
    return {'last_checked': ago(covered[1]), 'coverage': [[ago(covered[0]), ago(covered[1])]], 'posts': list(posts)}


def tracked_row(n, hours=1.0, handle='QQ_Timmy', text='集邦科技預估', platform='X', **extra):
    return {'platform': platform, 'handle': handle, 'timestamp': ago(hours), 'raw_text': text, 'text': text,
            'url': f'https://x.com/{handle}/status/{n}', 'likes': 3, 'replies': 1, 'interaction': 6, **extra}


class ToneLanguageTests(unittest.TestCase):

    def test_x_says_which_language_it_is(self):
        self.assertEqual(mentions.tone_language({'lang': 'en', 'text': '集邦'}), 'en')
        self.assertEqual(mentions.tone_language({'lang': 'zh-TW', 'text': 'x'}), 'zh')
        self.assertIsNone(mentions.tone_language({'lang': 'ja', 'text': 'the DRAM market is up'}))
        self.assertEqual(mentions.tone_language({'lang': '', 'translated_from': 'Japanese', 'text': 'Prices are up'}), 'en')

    def test_without_a_label_it_goes_by_the_letters(self):
        for text, expected in {
            'TrendForce says the price of DRAM is going to fall in the second quarter': 'en',
            '集邦科技預估 DRAM 與 NAND Flash 合約價第一季續漲，AI 伺服器需求強勁': 'zh',
            '根據 TrendForce 最新調查，SK hynix 與 Samsung 的 HBM4 出貨比重提升': 'zh',
            'TSMC、CoPoSの装置選定に入ったと報道、2027年に量産': None,
            '클라우드 회사가 내는 AI 칩값은 NVIDIA, Broadcom 같은 회사가 받고': None,
            'Les prix de la DDR5 ont été multipliés par plus de six en un an selon TrendForce, on attend la suite': None,
            'Laut TrendForce steigen die Preise in Asien weiter an, was die Hersteller an der Börse freut': None,
            'Segundo a TrendForce, as memórias DRAM e as placas vão subir de preço no próximo ano': None,
            'SK hynix avvia la produzione delle HBM4E, le nuove memorie per i centri dati': None,
            'https://example.com/the/of/and/to/in 519 Euro für 32 GB': None,
            '': None,
        }.items():
            self.assertEqual(mentions.tone_language({'text': text}), expected, text)


class CollectingTests(unittest.TestCase):

    def test_tracked_accounts_posts_are_added_only_when_they_name_us(self):
        rows = [tracked_row(1), tracked_row(2, text='記憶體漲價'), tracked_row(3, handle='TrendForce'),
                tracked_row(4, platform='Facebook'), tracked_row(5, hours=24 * 101), tracked_row(6, url=''),
                tracked_row(7, timestamp=None)]
        found = mentions.tracked_mentions(rows, NOW - timedelta(days=100))
        self.assertEqual([p['url'][-1] for p in found], ['1'])
        self.assertEqual((found[0]['likes'], found[0]['reposts'], found[0]['comments']), (3, 2, 1))
        self.assertEqual(found[0]['author_url'], 'https://x.com/QQ_Timmy')

    def test_a_post_in_both_is_listed_once_with_the_higher_counts(self):
        collected = [post(1, handle='QQ_Timmy', author='駿HaYaO', likes=9)]
        merged = mentions.add_tracked(collected, mentions.tracked_mentions([tracked_row(1), tracked_row(2)], NOW - timedelta(days=9)))
        self.assertEqual(len(merged), 2)
        self.assertEqual((merged[0]['author'], merged[0]['likes'], merged[0]['comments']), ('駿HaYaO', 9, 1))
        self.assertEqual(collected[0]['comments'], 0, 'the input is left as it was')

    def test_linkedins_several_ids_for_one_post(self):
        mine = post(111, platform='LinkedIn', text='TrendForce on photonics, a long story')
        same = {**mine, 'url': 'https://www.linkedin.com/feed/update/urn:li:share:222/', 'posted_at': ago(1.01)}
        later = {**same, 'url': 'https://www.linkedin.com/feed/update/urn:li:share:333/', 'posted_at': ago(9)}
        self.assertEqual(len(mentions.add_tracked([mine], [same])), 1)
        self.assertEqual(len(mentions.add_tracked([mine], [later])), 2)

    def test_an_odd_post_is_left_out_not_the_whole_list(self):
        odd = [{**post(2), 'posted_at': ''}, {**post(3), 'posted_at': '2026-12-29T05:00:00'}, {**post(4), 'posted_at': 5},
               {**post(5), 'author': None}, {**post(6), 'text': None}, 'nonsense', {}]
        with tempfile.TemporaryDirectory() as d, redirect_stdout(io.StringIO()) as said:
            path = os.path.join(d, 'x.json')
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(source(post(1), *odd), f)
            store = mentions.read_source(path, 'X')
        self.assertEqual([p['url'][-1] for p in store['posts']], ['1'])
        self.assertIn('left out 7 X post(s)', said.getvalue())

    def test_a_missing_file_is_empty_and_a_broken_one_is_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(mentions.read_source(os.path.join(d, 'x.json'), 'X')['posts'], [])
            for text in ('{"posts": [', '[]', '{"posts": 3}'):
                with open(os.path.join(d, 'x.json'), 'w', encoding='utf-8') as f:
                    f.write(text)
                with self.assertRaises(ValueError):
                    mentions.read_source(os.path.join(d, 'x.json'), 'X')


class BuildTests(unittest.TestCase):

    def setUp(self):
        self.score = mock.Mock(return_value='positive')
        self.classify = mock.Mock(return_value=['A'])

    def build(self, *posts, known=None, tracked=()):
        return mentions.build({'X': source(*posts)}, list(tracked), self.score, self.classify, NOW, known)

    def test_newest_first_without_old_or_own_posts(self):
        out = self.build(post(1, 5), post(2, 1), post(3, 24 * 101), post(4, handle='technews_tw'), post(5, handle='trendforce'))
        self.assertEqual([p['url'][-1] for p in out['posts']], ['2', '1'])
        self.assertEqual(out['platforms']['X']['coverage'], [[ago(48), ago(0)]])
        self.assertEqual((out['posts'][0]['tone'], out['posts'][0]['topics'], out['posts'][0]['platform']), ('positive', ['A'], 'X'))

    def test_a_language_the_word_lists_do_not_know_has_no_tone(self):
        self.assertIsNone(self.build(post(1, lang='ko'))['posts'][0]['tone'])
        self.score.assert_not_called()

    def test_an_unchanged_post_is_not_read_again_but_its_counts_are_new(self):
        first = self.build(post(1), post(2))
        self.score.reset_mock(), self.classify.reset_mock()
        known = {p['url']: p for p in first['posts']}
        again = self.build(post(1, likes=50), post(2, text='TrendForce expects less'), known=known)
        self.assertEqual(self.score.call_count, 1)
        self.assertEqual(self.classify.call_count, 1)
        self.assertEqual({p['url'][-1]: (p['likes'], p['tone']) for p in again['posts']}, {'1': (50, 'positive'), '2': (0, 'positive')})

    def test_last_results_count_only_under_the_same_rules(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'scored.json')
            self.assertEqual(mentions.read_known(path, 'r1'), {})
            mentions.write_json(path, {**self.build(post(1)), 'rules': 'r1'})
            self.assertEqual(os.listdir(d), ['scored.json'])
            self.assertEqual(len(mentions.read_known(path, 'r1')), 1)
            self.assertEqual(mentions.read_known(path, 'r2'), {})
            with open(path, 'w', encoding='utf-8') as f:
                f.write('{')
            with redirect_stdout(io.StringIO()) as said:
                self.assertEqual(mentions.read_known(path, 'r1'), {})
            self.assertIn('[WARN]', said.getvalue())

    def test_half_an_emoji_does_not_stop_the_list(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'scored.json')
            mentions.write_json(path, self.build(post(1, text='TrendForce \ud83d'), post(2, 2)))
            self.assertEqual([p['text'] for p in view.load_mentions(path)['posts']], ['TrendForce expects more', 'TrendForce ?'])

    def test_the_rules_id_covers_the_files_that_exist(self):
        self.assertRegex(mentions.rules_id(), r'^[0-9a-f]{64}$')


class SameNamesEverywhereTests(unittest.TestCase):

    def test_the_company_name_as_people_write_it(self):
        for pattern in (mentions.NAME_RE, view.NAME_RE):
            for yes in ('via @trendforce', '#TRENDFORCE', 'data by Trend Force', '集邦咨询', '트렌드 포스', 'トレンド・フォース'):
                self.assertTrue(pattern.search(yes), yes)
            for no in ('the trend force index', '情報収集、邦人対応', 'trend'):
                self.assertFalse(pattern.search(no), no)


def curve(hours=24, slots=6):
    step = timedelta(hours=hours) / slots
    start = NOW - timedelta(hours=hours)
    return [{'bucket_start': (start + step * i).isoformat(), 'bucket_end': (start + step * (i + 1)).isoformat()} for i in range(slots)]


def loaded(*posts, coverage=((48, 0),), platforms=('X', 'LinkedIn')):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'scored.json')
        info = {'last_checked': ago(0), 'coverage': [[ago(a), ago(b)] for a, b in coverage]}
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'platforms': {name: info for name in platforms}, 'posts': list(posts)}, f)
        return view.load_mentions(path)


class LoadTests(unittest.TestCase):

    def test_nothing_collected_yet(self):
        self.assertIsNone(view.load_mentions('/nonexistent/scored.json'))
        self.assertEqual(view.heatmap_rows(None, curve()), [])
        self.assertEqual(view.render_block(None, '1d', {'start': ago(24), 'end': ago(0)}), '')
        self.assertEqual(view.page_data(None, {'1d': None}), {'posts': [], 'accounts': [], 'ranges': {}})

    def load_text(self, text):
        with tempfile.NamedTemporaryFile('w', suffix='.json', encoding='utf-8') as f, redirect_stdout(io.StringIO()) as said:
            f.write(text)
            f.flush()
            return view.load_mentions(f.name), said.getvalue()

    def test_a_broken_file_never_stops_the_page(self):
        for text in ('{"platforms": ', '[]', '{"platforms": {"X": {"last_checked": "2026-12-29T00:00:00Z"}}, "posts": []}',
                     json.dumps({'platforms': {'X': {'last_checked': ago(0), 'coverage': []}}, 'posts': [{**post(1), 'posted_at': '?'}]})):
            shown, said = self.load_text(text)
            self.assertIsNone(shown, text)
            self.assertIn('[WARN]', said, text)

    def test_a_platform_that_was_never_searched_is_left_out(self):
        never = {'last_checked': None, 'coverage': []}
        shown, said = self.load_text(json.dumps({'platforms': {'X': never, 'LinkedIn': never}, 'posts': [post(1)]}))
        self.assertEqual((shown, said), (None, ''))
        shown, _ = self.load_text(json.dumps({'platforms': {'X': {'last_checked': ago(0), 'coverage': []}, 'LinkedIn': never},
                                              'posts': [post(1), post(2, platform='LinkedIn')]}))
        self.assertEqual((list(shown['platforms']), len(shown['posts'])), (['X'], 1))

    def test_links_that_do_not_go_to_the_platform_are_dropped(self):
        m = loaded(post(1), {**post(2), 'url': 'javascript:alert(1)'}, {**post(3), 'url': 'https://x.com.evil.example/a'},
                   {**post(4), 'author_url': 'javascript:alert(1)'}, {**post(5), 'platform': 'Elsewhere'})
        self.assertEqual([p['url'][-1] for p in m['posts']], ['1', '4'])
        self.assertEqual(m['posts'][1]['author_url'], '')


    def test_odd_posts_are_left_out_and_the_rest_still_shows(self):
        window = {'start': ago(24), 'end': ago(0)}
        nameless = {k: v for k, v in post(6).items() if k != 'author'}
        m = loaded({**post(1), 'handle': None, 'topics': None, 'how': None, 'likes': None}, {**post(2), 'author': None}, {**post(3), 'text': 5},
                   {**post(4), 'tone': 'mixed'}, {**post(5), 'author': None, 'handle': None, 'author_url': None}, nameless)
        self.assertEqual([p['url'][-1] for p in m['posts']], ['1'])
        self.assertEqual(sum(c['volume'] for c in view.heatmap_rows(m, curve())[0]['cells']), 1)
        self.assertIn('<b>1 account</b>', view.render_block(m, '1d', window))
        self.assertEqual(len(view.page_data(m, {'1d': window})['posts']), 1)

    def test_a_time_without_a_zone_is_utc(self):
        naive = [t.replace('+00:00', '') for t in (ago(30), ago(0))]
        shown, _ = self.load_text(json.dumps({'platforms': {'X': {'last_checked': naive[1], 'coverage': [naive]}},
                                              'posts': [{**post(1), 'posted_at': ago(1).replace('+00:00', '')}]}))
        cells = view.heatmap_rows(shown, curve())[0]['cells']
        self.assertEqual([(c['volume'], c['partial']) for c in cells], [(0, False)] * 5 + [(1, False)])

    def test_a_group_post_belongs_to_the_same_person(self):
        def linkedin(n, name, link):
            return {**post(n, n, platform='LinkedIn', author=name), 'author_url': link and f'https://www.linkedin.com/in/{link}/'}
        m = loaded(linkedin(1, 'Hedy Huang', 'hedy'), linkedin(2, 'Hedy Huang', ''),
                   linkedin(3, 'Ann Lee', 'ann-1'), linkedin(4, 'Ann Lee', 'ann-2'), linkedin(5, 'Ann Lee', ''))
        rows = view.page_data(m, {'1d': {'start': ago(24), 'end': ago(0)}})
        self.assertEqual(sorted((rows['accounts'][r[0]]['n'], rows['accounts'][r[0]]['u'][-6:], r[1]) for r in rows['ranges']['1d']),
                         [('Ann Lee', '', 1), ('Ann Lee', 'ann-1/', 1), ('Ann Lee', 'ann-2/', 1), ('Hedy Huang', '/hedy/', 2)])


class HeatmapRowTests(unittest.TestCase):

    def test_slots_accounts_and_tone(self):
        m = loaded(post(1, 0.5, likes=5, tone='positive'), post(2, 1, tone='negative'), post(3, 1.5, tone='positive', handle='other', likes=9),
                   post(4, 2, lang='ko', tone=None), post(5, 23, tone='negative'), post(6, 1, platform='LinkedIn', tone=None))
        x, linkedin = view.heatmap_rows(m, curve())
        self.assertEqual((x['label'], linkedin['label']), ('X', 'LinkedIn'))
        self.assertEqual([c['volume'] for c in x['cells']], [1, 0, 0, 0, 0, 4])
        last = x['cells'][-1]
        self.assertEqual((last['net_sentiment'], last['accounts'], last['top_accounts']), (33.3, 2, ['Other', 'Someone']))
        self.assertEqual((linkedin['cells'][-1]['volume'], linkedin['cells'][-1]['net_sentiment']), (1, None))

    def test_a_post_on_the_edge_of_two_slots_counts_once(self):
        x = view.heatmap_rows(loaded(post(1, 4), platforms=('X',)), curve())[0]
        self.assertEqual([c['volume'] for c in x['cells']], [0, 0, 0, 0, 0, 1])

    def test_the_post_the_range_ends_with_is_in_both_the_heatmap_and_the_list(self):
        m = loaded(post(1, 0), post(2, 24), platforms=('X',))
        self.assertEqual([c['volume'] for c in view.heatmap_rows(m, curve())[0]['cells']], [1, 0, 0, 0, 0, 1])
        self.assertIn('2 posts on X.', view.render_block(m, '1d', {'start': ago(24), 'end': ago(0)}))

    def test_a_slot_is_partial_unless_it_was_read_completely(self):
        cells = view.heatmap_rows(loaded(post(1), coverage=((25, 15.9), (12.1, 3)), platforms=('X',)), curve())[0]['cells']
        self.assertEqual([c['partial'] for c in cells], [False, False, True, False, False, True])

    def test_a_platform_that_was_never_searched_has_no_row(self):
        self.assertEqual([r['label'] for r in view.heatmap_rows(loaded(post(1), platforms=('X',)), curve())], ['X'])

    def test_the_cell_says_what_it_shows(self):
        cell = {'volume': 1, 'net_sentiment': None, 'accounts': 1, 'top_accounts': ['A'], 'partial': True}
        self.assertEqual(view.cell_title('X', cell, 'Dec 29'), 'TrendForce named on X · Dec 29\n1 post from 1 account · tone not read\n'
                         'Most engagement: A\nNot every post of this time slot was collected')
        self.assertIn('No posts found', view.cell_title('X', {'volume': 0, 'partial': False}, 'Dec 29'))
        self.assertIn('2 posts from 2 accounts · net sentiment -50', view.cell_title('X', {**cell, 'volume': 2, 'accounts': 2, 'net_sentiment': -50.0}, ''))


class ExcerptTests(unittest.TestCase):

    def test_short_text_is_whole_and_links_go(self):
        self.assertEqual(view.excerpt('See https://t.co/x\n\nTrendForce  says'), 'See TrendForce says')
        self.assertEqual(view.excerpt(None), '')

    def test_a_long_text_is_cut_between_words_around_the_name(self):
        early = view.excerpt('TrendForce ' + 'something ' * 40)
        self.assertRegex(early, r'^TrendForce (something )+something…$')
        late = view.excerpt('leading ' * 40 + 'says TrendForce today ' + 'trailing ' * 40)
        self.assertRegex(late, r'^…(leading )+says TrendForce today (trailing )*trailing…$')
        for text in (early, late, view.excerpt('前文' * 200 + '集邦科技說' + '後文' * 200), view.excerpt('x' * 900)):
            self.assertLessEqual(len(text), view.EXCERPT_CHARS + 2)
        self.assertIn('集邦科技', view.excerpt('前文' * 200 + '集邦科技說' + '後文' * 200))
        self.assertTrue(view.excerpt('前文' * 200 + '集邦科技').endswith('集邦科技'))


class PageDataTests(unittest.TestCase):

    WINDOWS = {'4h': {'start': ago(4), 'end': ago(0)}, '1d': {'start': ago(24), 'end': ago(0)}, '1q': None}

    def test_ranges_share_their_posts_and_accounts(self):
        data = view.page_data(loaded(post(1, 1, likes=4), post(2, 20, reposts=2), post(3, 2, platform='LinkedIn', comments=1)), self.WINDOWS)
        self.assertEqual((len(data['posts']), len(data['accounts'])), (3, 2))
        self.assertEqual(set(data['ranges']), {'4h', '1d'})
        self.assertEqual([row[1:3] for row in data['ranges']['4h']], [[1, 4], [1, 1]])
        self.assertEqual([row[1:3] for row in data['ranges']['1d']], [[2, 6], [1, 1]])
        self.assertEqual(data['posts'][data['ranges']['1d'][0][3][0]]['u'], 'https://x.com/someone/status/1', 'newest first')

    def test_the_post_at_the_end_of_the_window_is_in(self):
        self.assertEqual(len(view.page_data(loaded(post(1, 0)), self.WINDOWS)['ranges']['4h']), 1)

    def test_an_account_shows_its_newest_and_its_most_engaging_posts(self):
        data = view.page_data(loaded(*[post(n, n, likes=n) for n in range(1, 8)]), self.WINDOWS)
        [row] = data['ranges']['1d']
        self.assertEqual((row[1], row[2]), (7, 28))
        self.assertEqual([data['posts'][i]['u'][-1] for i in row[3]], ['1', '6', '7'])

    def test_a_real_name_wins_over_a_handle(self):
        data = view.page_data(loaded(post(1, 1, author='someone'), post(2, 2, author='Some One 📈')), self.WINDOWS)
        self.assertEqual(data['accounts'][0]['n'], 'Some One 📈')

    def test_a_busy_month_lists_the_top_accounts_of_each_order(self):
        singles = [post(n, 1 + n / 100, handle=f'single{n}', likes=n % 97) for n in range(320)]
        pairs = [post(1000 + n * 2 + k, 12 - n / 100, handle=f'pair{n}', likes=int(n == 0)) for n in range(90) for k in (0, 1)]
        data = view.page_data(loaded(*singles, *pairs), self.WINDOWS)
        listed = {data['accounts'][r[0]]['h'] for r in data['ranges']['1d']}
        everyone = {}
        for p in singles + pairs:
            n, likes, latest = everyone.get(p['handle'], (0, 0, ''))
            everyone[p['handle']] = (n + 1, likes + p['likes'], max(latest, p['posted_at']))
        for name, order in {'engagement': lambda a: (a[1], a[2]), 'posts': lambda a: a, 'newest': lambda a: a[2]}.items():
            top = sorted(everyone, key=lambda h: order(everyone[h]), reverse=True)[:view.TOP_PER_ORDER]
            self.assertLessEqual(set(top), listed, name)
        self.assertLessEqual(len(listed), 3 * view.TOP_PER_ORDER)

    def test_what_a_post_carries(self):
        m = loaded(post(1, 1, tone='negative', topics=['A', 'B', 'C']), post(2, 2, how='reply', text='thanks'), post(3, 3, text='x' * 500))
        by_id = {p['u'][-1]: p for p in view.page_data(m, self.WINDOWS)['posts']}
        self.assertEqual((by_id['1']['s'], by_id['1']['k']), ('g', ['A', 'B']))
        self.assertNotIn('h', by_id['1'])
        self.assertEqual((by_id['2']['h'], by_id['3']['h']), ('reply', 'below'))


class BlockTests(unittest.TestCase):

    WINDOW = {'start': ago(24), 'end': ago(0)}

    def test_the_frame_counts_everyone(self):
        block = view.render_block(loaded(post(1), post(2), post(3, handle='b'), post(4, platform='LinkedIn', handle='c')), '1d', self.WINDOW)
        self.assertIn('<b>3 accounts</b> in this time range: 3 posts on X, 1 post on LinkedIn.', block)
        for label in ('All 3', 'X 2', 'LinkedIn 1', 'Most engagement', 'Most posts', 'Newest'):
            self.assertIn(f'>{label}</button>', block)
        self.assertIn('data-range="1d"', block)

    def test_the_notes_say_since_when_it_is_complete(self):
        block = view.render_block(loaded(post(1), coverage=((60, 50), (24, 0))), '1d', self.WINDOW)
        self.assertIn('Last searched X at Dec 29, 16:00 and LinkedIn at Dec 29, 16:00 (Taiwan time)', block)
        self.assertIn('since Dec 28, 16:00 on X and Dec 28, 16:00 on LinkedIn', block)

    def test_the_notes_say_what_the_range_leaves_out(self):
        def notes(m, hours=0):
            return view.render_block(m, '1d', {'start': ago(24), 'end': ago(hours)}).split('tfm-notes')[1]
        self.assertNotIn('newer', notes(loaded(post(1), post(2, 0))))
        self.assertIn('This time range ends at Dec 29, 13:00, so 2 newer posts are not in it yet.',
                      notes(loaded(post(1, 5), post(2, 3), post(3, 2), post(4, 1)), hours=3))
        self.assertIn('so 1 newer post is not in it yet.', notes(loaded(post(1, 5), post(2, 1)), hours=3))
        crowd = [post(n, 2, handle=f'u{n}') for n in range(view.LIST_ALL_UP_TO + 1)]
        self.assertIn('X has 301 accounts in this time range. The list has the 60 with the most engagement', notes(loaded(*crowd)))
        self.assertNotIn('accounts in this time range', notes(loaded(*crowd[1:])))

    def test_an_empty_range_says_so(self):
        block = view.render_block(loaded(post(1, 30)), '1d', self.WINDOW)
        self.assertIn('No posts naming TrendForce were found in this time range.', block)
        self.assertNotIn('data-range', block, 'nothing for the page script to fill')


STUB_PAGE = r"""
const escapeHtml = s => String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const escapeAttr = s => escapeHtml(s).replace(/"/g, '&quot;');
const CW_TOPICS = [{ code: 'A', name: '記憶體 / HBM' }];
let onClick;
const classList = () => { const set = new Set(); return { toggle: (c, on) => (on ? set.add(c) : set.delete(c)), has: c => set.has(c) }; };
const button = data => ({ dataset: data, classList: classList(), attrs: {}, setAttribute(k, v) { this.attrs[k] = v; } });
const platforms = ['', 'X', 'LinkedIn'].map(platform => button({ platform }));
const orders = ['eng', 'n', 'new'].map(order => button({ order }));
const parts = { '.tfm-list': { innerHTML: '' }, '.tfm-more': { ...button({}), hidden: true }, '.tfm-shown': { textContent: '' } };
let block = { dataset: { range: '1d' }, querySelector: s => parts[s], querySelectorAll: s => (s.includes('platforms') ? platforms : orders) };
const document = {
  querySelector: s => (s === '.tfm[data-range]' ? block : null),
  getElementById: id => ({ addEventListener: (_, f) => { if (id === 'sentiment-content') onClick = f; } }),
};
const click = target => onClick({ target: { closest: s => (s === '.tfm button' ? target : null) } });
"""


@unittest.skipUnless(NODE, 'node is not installed')
class PageScriptTests(unittest.TestCase):

    def run_page(self, data, script):
        code = f'{STUB_PAGE}\nconst MENTIONS = {json.dumps(data)};\n{view.MENTIONS_JS}\n{script}'
        done = subprocess.run([NODE, '-e', code], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def data(self, *posts):
        return view.page_data(loaded(*posts), {'1d': {'start': ago(24), 'end': ago(0)}})

    def test_orders_and_platforms(self):
        data = self.data(post(1, 5, handle='liked', likes=90), post(2, 3, handle='busy'), post(3, 4, handle='busy'),
                         post(4, 1, handle='fresh'), post(5, 2, platform='LinkedIn', handle='linked', comments=7))
        out = self.run_page(data, '''
          const names = () => [...parts['.tfm-list'].innerHTML.matchAll(/<strong>.*?>(.*?)<\\/a>/g)].map(m => m[1]);
          renderMentions(); const eng = names();
          click(orders[1]); const n = names();
          click(orders[2]); const newest = names();
          click(platforms[2]); const linkedin = names();
          console.log(JSON.stringify({ eng, n, newest, linkedin, on: orders.map(b => b.classList.has('on')), pressed: platforms.map(b => b.attrs['aria-pressed']), shown: parts['.tfm-shown'].textContent }));
        ''')
        self.assertEqual(out['eng'], ['Liked', 'Linked', 'Fresh', 'Busy'])
        self.assertEqual(out['n'][0], 'Busy')
        self.assertEqual(out['newest'], ['Fresh', 'Linked', 'Busy', 'Liked'])
        self.assertEqual(out['linkedin'], ['Linked'])
        self.assertEqual((out['on'], out['pressed']), ([False, False, True], ['false', 'false', 'true']))
        self.assertEqual(out['shown'], 'Showing 1 of 1 account')

    def test_show_more_and_back_to_the_first_page(self):
        out = self.run_page(self.data(*[post(n, 1 + n / 50, handle=f'u{n}', likes=n) for n in range(25)]), '''
          const state = () => [(parts['.tfm-list'].innerHTML.match(/tfm-row/g) || []).length, parts['.tfm-more'].hidden];
          renderMentions(); const steps = [state()];
          click(parts['.tfm-more']); steps.push(state()); click(parts['.tfm-more']); steps.push(state());
          click(orders[2]); steps.push(state());
          console.log(JSON.stringify(steps));
        ''')
        self.assertEqual(out, [[10, False], [20, False], [25, True], [10, False]])

    def test_strangers_text_stays_text(self):
        nasty = '<img src=x onerror=alert(1)> TrendForce & "co"'
        data = self.data(post(1, author=nasty, text=nasty, topics=['A', '?'], tone='positive', how='reply'))
        data['accounts'][0]['u'] = 'javascript:alert(1)'
        html = self.run_page(data, "renderMentions(); console.log(JSON.stringify(parts['.tfm-list'].innerHTML));")
        self.assertNotIn('<img', html)
        self.assertNotIn('javascript:', html)
        self.assertIn('&lt;img src=x onerror=alert(1)&gt; <b>TrendForce</b> &amp;', html)
        self.assertIn('Positive</span> · replying to us · 記憶體 / HBM</span>', html)
        self.assertRegex(html, r'<a href="https://x\.com/someone/status/1" target="_blank" rel="noopener noreferrer">')

    def test_an_empty_platform_says_so_and_a_page_without_the_list_is_fine(self):
        out = self.run_page(self.data(post(1)), '''
          renderMentions(); click(platforms[2]); const html = parts['.tfm-list'].innerHTML; block = null; renderMentions();
          console.log(JSON.stringify([html, parts['.tfm-shown'].textContent]));
        ''')
        self.assertEqual(out, ['<p class="empty">No posts on LinkedIn name TrendForce in this time range.</p>', ''])


class HeatmapDrawingTests(unittest.TestCase):

    def setUp(self):
        import generate_dashboard
        self.gd = generate_dashboard
        self.curve = [{'bucket_start': b['bucket_start'], 'bucket_end': b['bucket_end']} for b in curve(slots=14)]
        self.topics = [{'label': '記憶體 / HBM', 'cells': [{'volume': 2, 'net_sentiment': -10.0}] * 14}]
        self.ours = view.heatmap_rows(loaded(post(1, 1, tone='positive'), post(2, 2, platform='LinkedIn', tone=None), coverage=((5, 0),)), self.curve)

    def test_our_rows_come_first_under_their_own_heading(self):
        html = self.gd.render_topic_heatmap(self.topics, self.curve, self.ours)
        labels = re.findall(r'class="heatmap-(?:group|row)-label">([^<]+)<', html)
        self.assertEqual(labels, ['Posts by others that name TrendForce', 'X', 'LinkedIn', 'Topics in the posts of the accounts we track', '記憶體 / HBM'])
        ys = [float(y) for y in re.findall(r'<text x="\d+" y="([\d.]+)"[^>]*class="heatmap-(?:group|row)-label"', html)]
        self.assertEqual(ys, sorted(ys))
        height = int(re.search(r'<svg[^>]* height="(\d+)"', html).group(1))
        self.assertGreater(height, ys[-1] + 40)

    def test_dashes_only_where_posts_are_missing(self):
        html = self.gd.render_topic_heatmap(self.topics, self.curve, self.ours)
        self.assertEqual(html.count('class="heatmap-partial"'), 2 * 12)  # 5 of 24 hours were read: 2 of 14 slots per platform
        self.assertIn('Not every post of that time slot was collected</span>', html)
        complete = view.heatmap_rows(loaded(post(1, 1)), self.curve)
        self.assertNotIn('legend-dashed', self.gd.render_topic_heatmap(self.topics, self.curve, complete))

    def test_a_cell_without_a_tone_is_grey(self):
        html = self.gd.render_topic_heatmap([], self.curve, self.ours)
        self.assertEqual(html.count('fill="var(--muted-dim)"'), 1)

    def test_without_mentions_the_heatmap_is_what_it_was(self):
        html = self.gd.render_topic_heatmap(self.topics, self.curve)
        self.assertEqual(re.findall(r'class="heatmap-(?:group|row)-label">([^<]+)<', html), ['記憶體 / HBM'])
        self.assertIn('>Shade = volume &middot; hover any cell for the exact value</span>', html)
        self.assertIn('height="84"', html)
        self.assertIn('Not enough data', self.gd.render_topic_heatmap([], self.curve))

    def test_the_sentiment_tab_builds_with_and_without_mentions(self):
        path = os.path.join(self.gd.ANALYSIS_DIR, 'sentiment_dashboard_1d.json')
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        plain = self.gd.render_sentiment(data)
        self.assertNotIn('class="tfm"', plain)
        window = self.gd.range_window(data)
        inside = (datetime.fromisoformat(window['end']) - timedelta(hours=1)).isoformat()
        with_ours = self.gd.render_sentiment(data, loaded({**post(1), 'posted_at': inside}), '1d')
        self.assertIn('Who mentioned TrendForce', with_ours)
        self.assertIn('class="tfm" data-range="1d"', with_ours)


class BuiltPageTests(unittest.TestCase):

    def test_every_list_on_the_page_finds_its_accounts(self):
        """On docs/index.html as last built: a range that draws the list
        without having its rows in MENTIONS would show an empty one."""
        with open(os.path.join(mentions.BASE, 'docs', 'index.html'), encoding='utf-8') as f:
            page = f.read()
        marker = 'const MENTIONS = '
        if marker not in page:
            self.skipTest('built before the list existed')
        data = json.JSONDecoder().raw_decode(page, page.index(marker) + len(marker))[0]
        drawn = re.findall(r'class=\\"tfm\\" data-range=\\"(\w+)\\">.*?<b>([\d,]+) account', page)
        self.assertEqual({key for key, _ in drawn}, {key for key, rows in data['ranges'].items() if rows})
        for key, count in drawn:
            self.assertLessEqual(len(data['ranges'][key]), int(count.replace(',', '')), key)


if __name__ == '__main__':
    unittest.main()
