"""Competitor Watch search: account / Topic / keyword, in time order (2026-12-28).

The browser half (COMPETITOR_WATCH_JS) runs under node with a stub document,
so the tests exercise the exact script the page ships.
"""
import copy
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import competitor_watch as cw

TW = timezone(timedelta(hours=8))
NODE = shutil.which('node')
GENERATOR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'generate_dashboard.py')


def sentiment_search_js():
    """The Sentiment tab's keyword search (renderKeywordResults), cut out of
    the page template in generate_dashboard.py - an f-string, so its braces
    are doubled there."""
    with open(GENERATOR, encoding='utf-8') as f:
        src = f.read()
    start = src.index('  function renderKeywordResults(range) {{')
    end = src.index('\n  }}\n', start) + len('\n  }}\n')
    return src[start:end].replace('{{', '{').replace('}}', '}')


def entry(handle, ts, text, platform='X', is_own=False, url=None, **extra):
    return {'handle': handle, 'platform': platform, 'ts': ts, 'text': text,
            'url': f'https://x.com/{handle}/status/{abs(hash(ts)) % 10**8}' if url is None else url,
            'is_own': is_own, **extra}


def raw(handle, ts, text, raw_text, platform='X'):
    return {'handle': handle, 'platform': platform, 'timestamp': ts, 'text': text, 'raw_text': raw_text,
            'url': '', 'likes': 0, 'replies': 0, 'interaction': 0}


def fake_classify(text):
    codes = []
    if 'HBM4' in text or 'hbm' in text.lower():
        codes.append('A')
    if 'NVIDIA' in text:
        codes.append('B')
    return codes


class DisplayTextTests(unittest.TestCase):
    def test_removes_links_and_collapses_whitespace(self):
        self.assertEqual(cw.display_text('SK hynix  HBM4\n\norders https://t.co/abc rise'),
                         'SK hynix HBM4 orders rise')

    def test_keeps_long_text_whole(self):
        text = 'word ' * 60
        self.assertEqual(cw.display_text(text), text.strip())

    def test_facebook_cut_off_marker_becomes_an_ellipsis(self):
        self.assertEqual(cw.display_text('施振榮談價值…… 查看更多'), '施振榮談價值…')
        self.assertEqual(cw.display_text('Long post... See more'), 'Long post…')
        self.assertEqual(cw.display_text('查看更多的人'), '查看更多的人')

    def test_short_and_empty_text(self):
        self.assertEqual(cw.display_text('台積電 2 奈米量產'), '台積電 2 奈米量產')
        self.assertEqual(cw.display_text(''), '')
        self.assertEqual(cw.display_text(None), '')


class EarliestWindowStartTests(unittest.TestCase):
    def test_widest_window_wins_and_missing_ranges_are_ignored(self):
        bounds = {'1h': {'start': '2026-12-28T11:00:00+08:00', 'end': '2026-12-28T12:00:00+08:00'},
                  '1q': {'start': '2026-09-29T12:00:00+08:00', 'end': '2026-12-28T12:00:00+08:00'},
                  '1w': None}
        self.assertEqual(cw.earliest_window_start(bounds), datetime(2026, 9, 29, 12, 0, tzinfo=TW))

    def test_no_windows(self):
        self.assertIsNone(cw.earliest_window_start({'1d': None}))
        self.assertIsNone(cw.earliest_window_start({}))


class PrepareKeywordIndexTests(unittest.TestCase):
    KEEP_FROM = datetime(2026, 12, 1, 0, 0, tzinfo=TW)

    def test_drops_posts_older_than_the_widest_window(self):
        index = [entry('FT', '2026-11-30T23:59:59+08:00', 'old'),
                 entry('FT', '2026-12-01T00:00:00+08:00', 'edge'),
                 entry('TrendForce', '2026-11-01T00:00:00+08:00', 'own old', is_own=True),
                 entry('FT', '2026-12-02T09:00:00+00:00', 'new')]
        prepared = cw.prepare_keyword_index(index, [], fake_classify, self.KEEP_FROM)
        self.assertEqual([e['text'] for e in prepared], ['edge', 'new'])

    def test_keeps_everything_without_a_window(self):
        index = [entry('FT', '2020-01-01T00:00:00+00:00', 'ancient')]
        self.assertEqual(len(cw.prepare_keyword_index(index, [], fake_classify, None)), 1)

    def test_keeps_timestamps_it_cannot_compare(self):
        index = [entry('FT', 'not a date', 'a'), entry('FT', '2020-01-01T00:00:00', 'naive')]
        prepared = cw.prepare_keyword_index(index, [], fake_classify, self.KEEP_FROM)
        self.assertEqual(len(prepared), 2)

    def test_competitor_post_gets_topics_and_snippet_from_its_raw_text(self):
        ts = '2026-12-28T10:00:00+08:00'
        cleaned = 'SK hynix HBM E   Hi'  # digits stripped, as nlp_sentiment leaves it
        index = [entry('jukan05', ts, cleaned)]
        posts = [raw('jukan05', ts, cleaned, 'SK hynix HBM4E 16-Hi for NVIDIA https://t.co/x')]
        [post] = cw.prepare_keyword_index(index, posts, fake_classify, self.KEEP_FROM)
        self.assertEqual(post['tp'], ['A', 'B'])
        self.assertEqual(post['s'], 'SK hynix HBM4E 16-Hi for NVIDIA')
        self.assertEqual(post['text'], cleaned)

    def test_no_topic_means_no_tp_field(self):
        ts = '2026-12-28T10:00:00+08:00'
        index = [entry('FT', ts, 'Oil prices fall')]
        [post] = cw.prepare_keyword_index(index, [raw('FT', ts, 'Oil prices fall', 'Oil prices fall')],
                                          fake_classify, self.KEEP_FROM)
        self.assertNotIn('tp', post)
        self.assertEqual(post['s'], 'Oil prices fall')

    def test_without_its_raw_row_a_post_is_classified_on_the_cleaned_text(self):
        index = [entry('FT', '2026-12-28T10:00:00+08:00', 'NVIDIA ships')]
        [post] = cw.prepare_keyword_index(index, [], fake_classify, self.KEEP_FROM)
        self.assertEqual(post['tp'], ['B'])
        self.assertNotIn('s', post)

    def test_own_posts_get_their_text_but_no_topics(self):
        # 's' lets the Sentiment tab's keyword search find HBM4 in our own
        # posts too; Topics are only shown for competitors.
        ts = '2026-12-28T10:00:00+08:00'
        index = [entry('TrendForce', ts, 'HBM  outlook', is_own=True)]
        posts = [raw('TrendForce', ts, 'HBM  outlook', 'HBM4 outlook')]
        [post] = cw.prepare_keyword_index(index, posts, fake_classify, self.KEEP_FROM)
        self.assertNotIn('tp', post)
        self.assertEqual(post['s'], 'HBM4 outlook')

    def test_inputs_are_not_changed(self):
        ts = '2026-12-28T10:00:00+08:00'
        index = [entry('FT', ts, 'NVIDIA'), entry('FT', '2026-01-01T00:00:00+08:00', 'old')]
        posts = [raw('FT', ts, 'NVIDIA', 'NVIDIA!')]
        before = copy.deepcopy((index, posts))
        cw.prepare_keyword_index(index, posts, fake_classify, self.KEEP_FROM)
        self.assertEqual((index, posts), before)


class AccountsAndTopicsTests(unittest.TestCase):
    def test_accounts_merge_index_and_config_without_own(self):
        index = [entry('jukan05', 't', ''), entry('ctee.fans', 't', '', platform='Facebook'),
                 entry('TrendForce', 't', '', is_own=True), entry('jukan05', 't2', '')]
        accounts = cw.competitor_accounts(index, configured=[('X', 'FT'), ('LinkedIn', 'quiet-one'),
                                                             ('Threads', 'zeta')])
        self.assertEqual(accounts, [{'platform': 'X', 'handle': 'FT'},
                                    {'platform': 'X', 'handle': 'jukan05'},
                                    {'platform': 'Facebook', 'handle': 'ctee.fans'},
                                    {'platform': 'LinkedIn', 'handle': 'quiet-one'},
                                    {'platform': 'Threads', 'handle': 'zeta'}])

    def test_topic_options(self):
        taxonomy = [{'code': 'A', 'name': '記憶體 / HBM', 'name_en': 'Memory', 'keywords': []},
                    {'code': 'Q', 'name': '機器人 / Robotics', 'name_en': '', 'keywords': []},
                    {'code': 'R', 'name': '散熱', 'keywords': []}]
        self.assertEqual(cw.topic_options(taxonomy), [
            {'code': 'A', 'name': '記憶體 / HBM', 'name_en': 'Memory'},
            {'code': 'Q', 'name': '機器人 / Robotics', 'name_en': ''},
            {'code': 'R', 'name': '散熱', 'name_en': ''}])


class BuildCompetitorWatchTests(unittest.TestCase):
    def test_uses_the_real_taxonomy_on_raw_text(self):
        ts = '2026-12-28T10:00:00+08:00'
        index = [entry('jukan05', ts, 'Samsung HBM   qualification')]
        posts = [raw('jukan05', ts, 'Samsung HBM   qualification', 'Samsung HBM4 qualification')]
        bounds = {'1q': {'start': '2026-09-29T12:00:00+08:00', 'end': '2026-12-28T12:00:00+08:00'}}
        prepared, topics = cw.build_competitor_watch(index, bounds, raw_posts=posts)
        self.assertIn('A', prepared[0]['tp'])
        self.assertEqual(len(topics), 19)
        self.assertEqual(topics[0]['code'], 'A')

    def test_a_failure_leaves_the_plain_index(self):
        index = [entry('FT', '2026-12-28T10:00:00+08:00', 'x')]
        with mock.patch('cluster_topics.load_topic_taxonomy', side_effect=OSError('gone')), \
                mock.patch('builtins.print') as printed:
            prepared, topics = cw.build_competitor_watch(index, {}, raw_posts=[])
        self.assertIs(prepared, index)
        self.assertEqual(topics, [])
        self.assertIn('Competitor Watch', printed.call_args[0][0])


class ScriptJsonTests(unittest.TestCase):
    def test_cannot_end_the_script_block(self):
        value = [{'s': 'bad </script><script>alert(1)</script> & <!-- \u2028 end'}]
        out = cw.script_json(value)
        self.assertNotIn('<', out)
        self.assertNotIn('>', out)
        self.assertNotIn('\u2028', out)
        self.assertEqual(json.loads(out), value)


class SearchPanelTests(unittest.TestCase):
    ACCOUNTS = [{'platform': 'X', 'handle': 'FT'}, {'platform': 'X', 'handle': 'a<b'},
                {'platform': 'Facebook', 'handle': 'ctee.fans'}, {'platform': 'LinkedIn', 'handle': 'FT'}]
    TOPICS = [{'code': 'A', 'name': '記憶體 / HBM', 'name_en': 'Memory'},
              {'code': 'Q', 'name': '機器人 / Robotics', 'name_en': ''}]

    def test_box_menus_and_suggestions(self):
        out = cw.render_search_panel(self.ACCOUNTS, self.TOPICS)
        self.assertIn('id="competitor-keyword-input" list="cw-suggestions"', out)
        self.assertIn('<optgroup label="X"><option value="FT">FT</option><option value="a&lt;b">a&lt;b</option></optgroup>', out)
        self.assertIn('<optgroup label="Facebook"><option value="ctee.fans">', out)
        self.assertIn('<option value="記憶體 / HBM">記憶體 / HBM · Memory</option>', out)
        self.assertIn('<option value="機器人 / Robotics">機器人 / Robotics</option>', out)
        self.assertIn('<option value="FT" label="Account · X, LinkedIn"></option>', out)
        self.assertEqual(out.count('<option value="FT" label='), 1)
        self.assertIn('<option value="記憶體 / HBM" label="Topic · Memory"></option>', out)
        self.assertIn('<option value="機器人 / Robotics" label="Topic"></option>', out)
        self.assertIn(cw.HINT_HTML, out)
        self.assertNotIn('a<b', out)

    def test_no_topic_menu_without_topics(self):
        out = cw.render_search_panel(self.ACCOUNTS, [])
        self.assertNotIn('cw-topic-pick', out)
        self.assertIn('cw-account-pick', out)


# --- browser half -------------------------------------------------------

TOPICS = [{'code': 'A', 'name': '記憶體 / HBM', 'name_en': 'Memory'},
          {'code': 'B', 'name': 'GPU / AI 加速器', 'name_en': 'Accelerators'},
          {'code': 'Q', 'name': '機器人 / Robotics', 'name_en': ''}]
ACCOUNTS = [{'platform': 'X', 'handle': 'FT'}, {'platform': 'X', 'handle': 'jukan05'},
            {'platform': 'Facebook', 'handle': 'ctee.fans'}]
BOUNDS = {'1d': {'start': '2026-12-27T12:00:00+08:00', 'end': '2026-12-28T12:00:00+08:00'},
          '1q': {'start': '2026-09-29T12:00:00+08:00', 'end': '2026-12-28T12:00:00+08:00'},
          '1h': None}
POSTS = [
    entry('FT', '2026-12-28T10:00:00+08:00', 'chip tariffs', tp=['A', 'B'], s='Chip tariffs hit HBM4', url='https://x.com/FT/status/1'),
    entry('FT', '2026-12-27T17:30:00+00:00', 'tariff talk', s='Tariff talk', url='https://x.com/FT/status/2'),  # Dec 28 01:30 Taiwan
    entry('FT', '2026-12-27T13:00:00+08:00', 'nvidia', tp=['B'], s='NVIDIA <img src=x onerror=1>', url='javascript:alert(1)'),
    entry('jukan05', '2026-12-28T01:00:00.123456+00:00', 'samsung hbm', tp=['A'], s='Samsung HBM4', platform='X'),
    entry('ctee.fans', '2026-12-28T11:00:00+08:00', '記憶體 漲價', tp=['A'], s='記憶體漲價 10%', platform='Facebook'),
    entry('FT', '2026-12-20T10:00:00+08:00', 'tariff old', tp=['A'], s='Old one'),           # outside 1d, inside 1q
    entry('TrendForce', '2026-12-28T10:30:00+08:00', 'tariff hbm', tp=['A'], is_own=True),  # ours: never listed
]


@unittest.skipUnless(NODE, 'node is not installed')
class BrowserSearchTests(unittest.TestCase):
    def run_js(self, script, posts=POSTS):
        program = '\n'.join([
            f'const KEYWORD_POSTS = {json.dumps(posts)};',
            f'const CW_TOPICS = {json.dumps(TOPICS)};',
            f'const CW_ACCOUNTS = {json.dumps(ACCOUNTS)};',
            f'const RANGE_BOUNDS = {json.dumps(BOUNDS)};',
            "function escapeHtml(s) { return String(s == null ? '' : s).replace(/&/g, '&amp;')"
            ".replace(/</g, '&lt;').replace(/>/g, '&gt;'); }",
            "function escapeAttr(s) { return escapeHtml(s).replace(/\"/g, '&quot;'); }",
            'const stub = props => ({ addEventListener() {}, ...props });',
            "const elements = { 'competitor-results': stub({ innerHTML: '' }), 'range-select': stub({ value: '1d' }),"
            " 'cw-account-pick': stub({ value: '' }), 'cw-topic-pick': stub({ value: '' }),"
            " 'keyword-results': stub({ innerHTML: '' }) };",
            'const document = { getElementById: id => elements[id] || null };',
            cw.COMPETITOR_WATCH_JS,
            'function render(q, range) { currentCompetitorKeyword = q; renderCompetitorResults(range || "1d");'
            ' return elements["competitor-results"].innerHTML; }',
            script,
        ])
        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False, encoding='utf-8') as f:
            f.write(program)
        try:
            done = subprocess.run([NODE, f.name], capture_output=True, text=True, timeout=60)
        finally:
            os.unlink(f.name)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_resolves_account_topic_and_keyword(self):
        out = self.run_js('console.log(JSON.stringify(["@ft", "https://x.com/JUKAN05/status/9", "FT ",'
                          ' "記憶體 / hbm", "memory", "Accelerators", "tariff", "", "  ", "FT/Nikkei", "FT?"]'
                          '.map(cwResolve)));')
        self.assertEqual(out[0]['mode'], 'account')
        self.assertEqual(out[0]['handle'], 'FT')
        self.assertEqual(out[1]['handle'], 'jukan05')
        self.assertEqual(out[2]['mode'], 'account')
        self.assertEqual(out[3]['topic']['code'], 'A')
        # English Topic names are everyday words: they stay keyword searches
        self.assertEqual(out[4], {'mode': 'keyword', 'key': 'k:memory', 'kw': 'memory'})
        self.assertEqual(out[5]['mode'], 'keyword')
        self.assertEqual(out[6], {'mode': 'keyword', 'key': 'k:tariff', 'kw': 'tariff'})
        self.assertIsNone(out[7])
        self.assertIsNone(out[8])
        self.assertEqual(out[9]['mode'], 'keyword')
        self.assertEqual(out[10]['mode'], 'keyword')

    def test_account_search_lists_its_posts_newest_first_with_topics_and_links(self):
        html = self.run_js('console.log(JSON.stringify(render("FT")));')
        self.assertIn('3 posts by <b>FT</b> (X)', html)
        # newest first, split by Taiwan date
        order = [html.index(s) for s in ('Chip tariffs hit HBM4', 'Tariff talk', 'NVIDIA')]
        self.assertEqual(order, sorted(order))
        self.assertIn('Mon, Dec 28 <span class="muted">· 2 posts</span>', html)
        self.assertIn('Sun, Dec 27 <span class="muted">· 1 post</span>', html)
        self.assertIn('<td class="cw-time">01:30</td>', html)
        self.assertIn('<span class="cw-topic" title="Memory">記憶體 / HBM</span>', html)
        self.assertIn('<a href="https://x.com/FT/status/1" target="_blank" rel="noopener noreferrer">Open post</a>', html)
        # which Topics FT posted, with No Topic last on a tie
        self.assertIn('Topics in these posts', html)
        self.assertLess(html.index('data-narrow="B"'), html.index('data-narrow="A"'))
        self.assertLess(html.index('data-narrow="A"'), html.index('data-narrow="-"'))
        self.assertNotIn('Old one', html)  # outside the range

    def test_unsafe_link_and_markup_in_a_post_are_neutralised(self):
        html = self.run_js('console.log(JSON.stringify(render("FT")));')
        self.assertNotIn('javascript:', html)
        self.assertNotIn('<img', html)
        self.assertIn('NVIDIA &lt;img src=x onerror=1&gt;', html)

    def test_topic_search_shows_which_accounts_posted(self):
        html = self.run_js('console.log(JSON.stringify(render("記憶體 / HBM")));')
        self.assertIn('3 posts on Topic <b>記憶體 / HBM</b> (Memory) from 3 accounts', html)
        for key in ('X|FT', 'X|jukan05', 'Facebook|ctee.fans'):
            self.assertIn(f'data-narrow="{key}"', html)
        self.assertNotIn('TrendForce', html)
        self.assertIn('Samsung HBM4', html)  # microsecond timestamp parsed

    def test_keyword_with_digits_is_found_in_the_post_as_written(self):
        html = self.run_js('console.log(JSON.stringify(render("HBM4")));')
        self.assertIn('2 posts mention "<b>hbm4</b>" from 2 accounts', html)

    def test_long_posts_are_cut_for_the_table(self):
        long_post = [entry('jukan05', '2026-12-28T09:00:00+08:00', 'x', s='A' * 150 + ' tail')]
        html = self.run_js('console.log(JSON.stringify(render("jukan05")));', posts=long_post)
        self.assertIn('<td class="cw-post">' + 'A' * 140 + '…</td>', html)
        self.assertNotIn('tail', html)

    def test_keyword_excerpt_shows_the_match_and_never_splits_an_emoji(self):
        late = [entry('jukan05', '2026-12-28T09:00:00+08:00', 'x', s='B' * 200 + ' CoWoS-L capacity ' + 'C' * 200),
                entry('jukan05', '2026-12-28T08:30:00+08:00', 'x', s='E' * 300 + ' CoWoS-L'),
                entry('jukan05', '2026-12-28T08:00:00+08:00', 'x cowos-l', s='A' * 139 + '😀' + 'D' * 20)]
        out = self.run_js('console.log(JSON.stringify([render("cowos-l"), render("jukan05")]));', posts=late)
        cells = [re.findall(r'<td class="cw-post">(.*?)</td>', html) for html in out]
        middle, at_end, no_match = cells[0]
        # the window opens 40 characters before the match, and stays 140 long
        self.assertEqual(middle, '…' + 'B' * 39 + ' CoWoS-L capacity ' + 'C' * 83 + '…')
        # a match at the very end: the window slides back to keep 140 characters
        self.assertEqual(at_end, '…' + 'E' * 132 + ' CoWoS-L')
        # matched only in the cleaned text: cut from the start, the emoji kept whole
        self.assertEqual(no_match, 'A' * 139 + '😀…')
        self.assertEqual(cells[1][0], 'B' * 140 + '…')  # an account search always starts at the start

    def test_keyword_haystack_covers_every_post_in_index_order(self):
        posts = [entry('TrendForce', '2026-12-28T10:00:00+08:00', 'hbm  e', s='HBM4E ramps', is_own=True),
                 entry('FT', '2026-12-28T09:00:00+08:00', 'only cleaned'),
                 entry('jukan05', '2026-12-28T08:00:00+08:00', 'x', s='2nm')]
        out = self.run_js('const a = keywordHaystack(); console.log(JSON.stringify({ hay: a, same: a === keywordHaystack() }));',
                          posts=posts)
        self.assertEqual(out['hay'], ['hbm4e ramps\nhbm  e', '\nonly cleaned', '2nm\nx'])
        self.assertTrue(out['same'])  # built once, then reused

    def test_sentiment_keyword_search_finds_words_with_digits(self):
        # The cleaned 'text' has no digits, so HBM4 used to find nothing there.
        # The first post is outside the window: the search must still read
        # each post's own haystack entry, not one shifted by the time filter.
        posts = [entry('FT', '2026-12-20T10:00:00+08:00', 'hbm  old news', s='HBM4 old news'),
                 entry('TrendForce', '2026-12-28T10:00:00+08:00', 'hbm  outlook', s='HBM4 outlook', is_own=True),
                 entry('jukan05', '2026-12-28T09:00:00+08:00', 'samsung hbm', s='Samsung HBM4'),
                 entry('FT', '2026-12-28T08:00:00+08:00', 'chip tariffs')]  # no 's': the cleaned text still counts
        out = self.run_js(sentiment_search_js() + """
          let currentKeyword = '';
          const results = kw => { currentKeyword = kw; renderKeywordResults("1d"); return elements["keyword-results"].innerHTML; };
          console.log(JSON.stringify([results("HBM4"), results("Tariffs"), results("hbm5"), results("a<b")]));""",
                          posts=posts)
        hbm4, tariffs, none, markup = out
        self.assertIn('2 post(s) mention "hbm4"', hbm4)
        self.assertIn('<td>TrendForce</td>', hbm4)
        self.assertIn('<td>jukan05</td>', hbm4)
        self.assertIn('1 post(s) mention "tariffs"', tariffs)
        self.assertIn('No mentions of "hbm5"', none)
        self.assertIn('No mentions of "a&lt;b"', markup)  # the typed keyword is shown as text

    def test_keyword_search_still_matches_post_text(self):
        html = self.run_js('console.log(JSON.stringify([render("TARIFF"), render("tariff", "1q"), render("zzz")]));')
        self.assertIn('2 posts mention "<b>tariff</b>" from 1 account', html[0])
        self.assertIn('3 posts mention', html[1])
        self.assertIn('No non-TrendForce posts mention "zzz" in this time range.', html[2])

    def test_chip_narrows_and_resets_on_a_new_search_but_not_on_a_range_change(self):
        out = self.run_js('''
          render("記憶體 / HBM");
          cwView = { ...cwView, narrow: "X|jukan05" };
          const narrowed = render("記憶體 / HBM");
          const otherRange = render("記憶體 / HBM", "1q");
          const keptNarrow = cwView.narrow;
          const fresh = render("FT");
          console.log(JSON.stringify({ narrowed, keptNarrow, freshNarrow: cwView.narrow, fresh }));''')
        self.assertIn('Samsung HBM4', out['narrowed'])
        self.assertNotIn('記憶體漲價', out['narrowed'])
        self.assertIn('class="cw-chip active" data-narrow="X|jukan05"', out['narrowed'])
        self.assertIn('<span class="muted">1 post</span>', out['narrowed'])  # the narrowed count
        self.assertEqual(out['keptNarrow'], 'X|jukan05')
        self.assertEqual(out['freshNarrow'], '')

    def test_no_topic_chip_and_oldest_first(self):
        out = self.run_js('''
          render("FT");
          cwView = { ...cwView, narrow: "-", order: "asc" };
          console.log(JSON.stringify(render("FT")));''')
        self.assertIn('Tariff talk', out)
        self.assertNotIn('Chip tariffs', out)
        self.assertIn('data-order="asc" class="on"', out)

    def test_pages_of_two_hundred(self):
        many = [entry('jukan05', f'2026-12-28T0{h}:{m:02d}:00+08:00', 'hbm', tp=['A'])
                for h in range(4) for m in range(52)]  # 208 posts
        out = self.run_js('''
          const first = render("jukan05");
          cwView = { ...cwView, shown: cwView.shown + CW_PAGE_SIZE };
          const second = render("jukan05");
          console.log(JSON.stringify({ first, second }));''', posts=many)
        self.assertIn('Showing 200 of 208', out['first'])
        self.assertIn('Show 8 more', out['first'])
        self.assertEqual(out['first'].count('<td class="cw-time">'), 200)
        self.assertEqual(out['second'].count('<td class="cw-time">'), 208)
        self.assertNotIn('cw-more', out['second'])

    def test_menus_follow_the_search_and_empty_search_shows_the_hint(self):
        out = self.run_js('''
          render("ft");
          const account = [elements["cw-account-pick"].value, elements["cw-topic-pick"].value];
          render("記憶體 / HBM");
          const topic = [elements["cw-account-pick"].value, elements["cw-topic-pick"].value];
          const hint = render("");
          const noWindow = render("FT", "1h");
          console.log(JSON.stringify({ account, topic, hint, noWindow }));''')
        self.assertEqual(out['account'], ['FT', ''])
        self.assertEqual(out['topic'], ['', '記憶體 / HBM'])
        self.assertEqual(out['hint'], cw.HINT_HTML)
        self.assertIn('No data window available', out['noWindow'])

    def test_account_with_no_posts_in_range(self):
        out = self.run_js('console.log(JSON.stringify(render("ctee.fans", "1d")));',
                          posts=[p for p in POSTS if p['handle'] != 'ctee.fans'])
        self.assertIn('No posts from ctee.fans in this time range.', out)


if __name__ == '__main__':
    unittest.main()
