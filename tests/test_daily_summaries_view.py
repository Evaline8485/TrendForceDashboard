"""
Tests for daily_summaries_view.py: the Daily Summaries cards as bullet
lists, and the Hot News cards' source menus. Run from the repo root:

    python3 -m unittest tests.test_daily_summaries_view -v
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

import daily_summaries_view as view  # noqa: E402

NODE = shutil.which('node')
REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')

GENERATED = '2026-12-28T02:08:13.210284+00:00'  # 10:08 Taiwan time


def source(url, outlet='CNBC', published='2026-12-28T01:10:58+00:00', **kw):
    return {'url': url, 'title': f'{outlet} story', 'title_zh': f'{outlet} 報導標題', 'outlet': outlet,
            'published_utc': published, 'precision': 'exact', **kw}


# As generate_summaries.py wrote them before 'points' and the source list
# were stored (today's file when this shipped).
OLD_HOT = {
    'id': 'hot_news-0', 'category': 'hot_news',
    'ref': {'event_id': 'ev-1', 'title': '川普表示，他將讓法案成為法律', 'url': 'https://asia.nikkei.com/a',
            'n_articles': 4, 'n_outlets': 3, 'n_brokers': 0},
    'text': ('今日熱門新聞第1名：「川普表示，他將讓法案成為法律」。3家媒體共4篇報導（CNBC、Financial Times、Nikkei Asia）。'
             '重點：美國總統警告立法「嚴重損害」與北京的關係。主題為科技政策, 屬政策/監管, 最新報導於12/28 09:10。'
             '建議評估從科技政策角度跟進, 補上TrendForce觀點。'),
}
OLD_BROKER = {
    'id': 'hot_news-2', 'category': 'hot_news',
    'ref': {'event_id': 'ev-2', 'title': '[SK 海力士]表現不錯。需密切關注中美衝突', 'url': 'https://m.stock.naver.com/r/1',
            'n_articles': 1, 'n_outlets': 1, 'n_brokers': 1},
    'text': '今日熱門新聞第3名：「[SK 海力士]表現不錯。需密切關注中美衝突」。Naver 研報報導。主題為科技產業, 屬財報/營運, 最新報導於12/28 07:00。',
}
NEW_HOT = {
    'id': 'hot_news-1', 'category': 'hot_news',
    'ref': {'event_id': 'ev-9', 'title': 'SK 海力士量產 HBM4E', 'url': 'https://www.kedglobal.com/a',
            'n_articles': 3, 'n_outlets': 2, 'n_brokers': 0, 'coverage': '2家媒體共3篇報導（KED Global、Nikkei Asia）',
            'sources': [source('https://www.kedglobal.com/a', 'KED Global'), source('https://asia.nikkei.com/b', 'Nikkei Asia')],
            'more_sources': 1},
    'text': 'unused when points are stored',
    'points': ['今日熱門新聞第2名：「SK 海力士量產 HBM4E」', '2家媒體共3篇報導（KED Global、Nikkei Asia）', '主題為記憶體, 屬供應鏈'],
}
RISING = {
    'id': 'rising_topic-5', 'category': 'rising_topic', 'ref': {'platform': 'X', 'topic_id': 'J', 'label': 'PCB'},
    'text': 'X平台「PCB / 載板」議題升溫, 熱度評分90.0。近7日發文量成長80%, 共7個帳號參與討論。領先帳號為QQ_Timmy, 發文量成長400%。',
}
EVENTS = {
    'ev-1': {'id': 'ev-1', 'sources': [
        source('https://asia.nikkei.com/a', 'Nikkei Asia'),
        source('https://www.ft.com/b', 'Financial Times', '2026-12-27T23:35:00+00:00'),
        source('https://www.cnbc.com/c', 'CNBC', '2026-12-27T22:58:00+00:00'),
        source('https://www.cnbc.com/late', 'CNBC', '2026-12-28T05:00:00+00:00'),  # after the summary was written
    ]},
}


def cards(html):
    return re.findall(r'<div class="summary-card">.*?</ul></div>', html)


def bullets(card):
    return re.findall(r'<li(?: class="lead")?>(.*?)</li>', card.split('<ul class="summary-points">')[1])


class SplitSummaryTextTests(unittest.TestCase):
    def test_splits_on_the_clause_mark(self):
        self.assertEqual(view.split_summary_text(RISING['text']), [
            'X平台「PCB / 載板」議題升溫, 熱度評分90.0', '近7日發文量成長80%, 共7個帳號參與討論', '領先帳號為QQ_Timmy, 發文量成長400%'])

    def test_a_mark_inside_quotes_is_part_of_the_headline(self):
        points = view.split_summary_text(OLD_BROKER['text'])
        self.assertEqual(points[0], '今日熱門新聞第3名：「[SK 海力士]表現不錯。需密切關注中美衝突」')
        self.assertEqual(len(points), 3)

    def test_empty_text(self):
        self.assertEqual(view.split_summary_text(''), [])
        self.assertEqual(view.split_summary_text('。。'), [])

    def test_stored_points_win(self):
        self.assertEqual(view.summary_points(NEW_HOT), NEW_HOT['points'])
        self.assertEqual(view.summary_points({'points': [], 'text': '甲。乙。'}), ['甲', '乙'])


class CoverageTests(unittest.TestCase):
    def test_stored_coverage(self):
        self.assertEqual(view.coverage_index(NEW_HOT, NEW_HOT['points']), 1)

    def test_older_files_by_shape(self):
        self.assertEqual(view.coverage_index(OLD_HOT, view.summary_points(OLD_HOT)), 1)
        self.assertEqual(view.coverage_index(OLD_BROKER, view.summary_points(OLD_BROKER)), 1)
        brokers = '今日熱門新聞第1名：「三星」。共13家券商發布研報。主題為記憶體。'
        self.assertEqual(view.coverage_index({'category': 'hot_news'}, view.split_summary_text(brokers)), 1)

    def test_a_key_point_is_never_taken_for_coverage(self):
        # coverage did not fit, so the clause after the headline is the key point
        points = ['今日熱門新聞第1名：「很長的標題」', '重點：據路透報導', '主題為AI']
        self.assertIsNone(view.coverage_index({'category': 'hot_news'}, points))
        self.assertIsNone(view.coverage_index(RISING, view.summary_points(RISING)))


class SourcesTests(unittest.TestCase):
    def test_stored_sources(self):
        listed, more, detailed = view.summary_sources(NEW_HOT, EVENTS, GENERATED)
        self.assertEqual([s['outlet'] for s in listed], ['KED Global', 'Nikkei Asia'])
        self.assertEqual((more, detailed), (1, True))

    def test_older_files_use_the_hot_news_event_as_of_the_summary(self):
        listed, more, detailed = view.summary_sources(OLD_HOT, EVENTS, GENERATED)
        self.assertEqual([s['url'] for s in listed],
                         ['https://asia.nikkei.com/a', 'https://www.ft.com/b', 'https://www.cnbc.com/c'])
        self.assertEqual((more, detailed), (1, True))

    def test_falls_back_to_the_first_source_link(self):
        listed, more, detailed = view.summary_sources(OLD_BROKER, {}, GENERATED)
        self.assertEqual(listed, [{'url': 'https://m.stock.naver.com/r/1', 'title_zh': OLD_BROKER['ref']['title']}])
        self.assertEqual((more, detailed), (0, False))
        self.assertEqual(view.summary_sources({'category': 'hot_news', 'ref': {'n_articles': 2}}, {}, GENERATED),
                         ([], 2, False))

    def test_event_index_prefers_the_daily_file(self):
        index = view.hot_events_index({
            '1w': {'events': [{'id': 'a', 'from': '1w'}, {'id': 'b', 'from': '1w'}]},
            '1d': {'events': [{'id': 'a', 'from': '1d'}]},
            '4h': None,
        })
        self.assertEqual(index['a']['from'], '1d')
        self.assertEqual(index['b']['from'], '1w')


class RenderTests(unittest.TestCase):
    def render(self, summaries, events=EVENTS):
        return view.render_summary_grid({'generated_at': GENERATED, 'summaries': summaries}, events)

    def test_every_card_is_a_bullet_list_with_a_bold_lead(self):
        [card] = cards(self.render([RISING]))
        self.assertIn('<li class="lead">X平台「PCB / 載板」議題升溫, 熱度評分90.0</li>', card)
        self.assertEqual(len(bullets(card)), 3)
        self.assertNotIn('。', card)
        self.assertNotIn('summary-src', card)  # rising topics have no sources to list

    def test_hot_news_label_opens_a_menu_of_its_sources(self):
        [card] = cards(self.render([OLD_HOT]))
        self.assertIn('<button type="button" class="summary-src-btn" aria-expanded="false"'
                      ' aria-controls="summary-src-hot_news-0">4 篇來源 · 3 家媒體</button>', card)
        links = re.findall(r'<a href="([^"]+)" target="_blank" rel="noopener noreferrer">', card)
        self.assertEqual(links, ['https://asia.nikkei.com/a', 'https://www.ft.com/b', 'https://www.cnbc.com/c'])
        self.assertIn('<span class="summary-src-meta">Nikkei Asia · 12/28 09:10</span>', card)
        self.assertIn('另有 1 篇', card)
        # the outlets bullet is gone; the rest stay, in order
        self.assertEqual(bullets(card)[0], '今日熱門新聞第1名：「川普表示，他將讓法案成為法律」')
        self.assertFalse(any('篇報導' in b for b in bullets(card)))
        self.assertEqual(len(bullets(card)), 4)

    def test_broker_source_and_date_only_time(self):
        summary = {**OLD_BROKER, 'ref': {**OLD_BROKER['ref'], 'sources': [source(
            'https://m.stock.naver.com/r/1', 'Naver 研報', '2026-12-27T23:00:00+00:00',
            precision='date', broker='하나증권', broker_zh='韓亞證券')]}}
        [card] = cards(self.render([summary]))
        self.assertIn('<span class="summary-src-meta">Naver 研報・韓亞證券 · 12/28</span>', card)
        self.assertNotIn('Naver 研報報導', card)

    def test_with_only_the_first_link_the_outlets_bullet_stays(self):
        [card] = cards(self.render([OLD_HOT], events={}))  # the story left every Hot News file
        self.assertIn('summary-src-btn', card)
        self.assertEqual(re.findall(r'<a href="([^"]+)"', card), ['https://asia.nikkei.com/a'])
        self.assertIn('另有 3 篇', card)
        self.assertIn('3家媒體共4篇報導（CNBC、Financial Times、Nikkei Asia）', bullets(card))

    def test_without_any_link_the_label_stays_text_and_the_bullet_stays(self):
        summary = {**OLD_HOT, 'ref': {k: v for k, v in OLD_HOT['ref'].items() if k != 'url'}}
        [card] = cards(self.render([summary], events={}))
        self.assertIn('<span class="summary-sources">4 篇來源 · 3 家媒體</span>', card)
        self.assertNotIn('summary-src-btn', card)
        self.assertTrue(any('篇報導' in b for b in bullets(card)))

    def test_unsafe_links_and_markup_are_not_rendered(self):
        summary = {**NEW_HOT, 'points': ['<img src=x onerror=1>'], 'ref': {**NEW_HOT['ref'], 'sources': [
            source('javascript:alert(1)', 'Evil <b>Outlet</b>'), source('https://ok.example/"onmouseover="x', 'OK')]}}
        html = self.render([summary])
        self.assertNotIn('javascript:', html)
        self.assertNotIn('<img', html)
        self.assertNotIn('<b>', html)
        self.assertIn('href="https://ok.example/&quot;onmouseover=&quot;x"', html)
        self.assertIn('Evil &lt;b&gt;Outlet&lt;/b&gt;', html)

    def test_menu_ids_are_unique(self):
        html = self.render([OLD_HOT, NEW_HOT, {**NEW_HOT, 'id': None}])
        ids = re.findall(r' id="([^"]+)"', html)
        self.assertEqual(len(ids), len(set(ids)), ids)


class PageWiringTests(unittest.TestCase):
    """generate_dashboard.py puts the cards, their CSS and their script on
    the page, and hands the Hot News events to the cards."""

    def test_generator_renders_the_menus(self):
        import generate_dashboard
        html = generate_dashboard.render_summaries({'generated_at': GENERATED, 'summaries': [OLD_HOT]}, EVENTS)
        self.assertIn('summary-src-btn', html)
        self.assertIn('https://www.ft.com/b', html)

    def test_template_includes_css_script_and_events(self):
        with open(os.path.join(REPO, 'generate_dashboard.py'), encoding='utf-8') as f:
            src = f.read()
        for needle in ('{SUMMARIES_CSS}', '{SUMMARIES_JS}', 'hot_news_by_range[range_key] = hot_news',
                       'hot_events_index(hot_news_by_range)', 'render_summaries(daily_summaries, hot_events_by_id)'):
            self.assertIn(needle, src)


# A small stand-in for the page, enough for the menu script: elements with
# classes, a parent chain, and :hover / :focus-visible / :focus-within that
# the test sets by hand.
FAKE_DOM = r"""
const listeners = {};
const hovered = new Set();
let focusVisible = false;
const pending = [];
global.setTimeout = fn => pending.push(fn);
const flush = () => { while (pending.length) pending.shift()(); };
class El {
  constructor(cls, parent) {
    this.cls = new Set(cls.split(' ').filter(Boolean)); this.parent = parent || null;
    this.children = []; this.attrs = {}; if (parent) parent.children.push(this);
  }
  get classList() {
    const s = this.cls;
    return { contains: c => s.has(c), add: (...c) => c.forEach(x => s.add(x)),
             remove: (...c) => c.forEach(x => s.delete(x)), toggle: (c, on) => (on ? s.add(c) : s.delete(c)) };
  }
  is(sel) { return sel.split(',').some(one => one.trim().split('.').filter(Boolean).every(c => this.cls.has(c))); }
  closest(sel) { let n = this; while (n) { if (n.is(sel)) return n; n = n.parent; } return null; }
  contains(n) { while (n) { if (n === this) return true; n = n.parent; } return false; }
  all() { return this.children.flatMap(c => [c, ...c.all()]); }
  querySelectorAll(sel) { return this.all().filter(n => n.is(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  matches(sel) {
    if (sel === ':hover') return [...hovered].some(h => this.contains(h));
    if (sel === ':focus-visible') return document.activeElement === this && focusVisible;
    if (sel === ':focus-within') return this.contains(document.activeElement);
    return this.is(sel);
  }
  setAttribute(k, v) { this.attrs[k] = v; }
  focus() { document.activeElement = this; focusVisible = true; }
}
const body = new El('body');
const document = {
  activeElement: body,
  querySelectorAll: sel => body.querySelectorAll(sel),
  addEventListener: (type, fn) => { (listeners[type] = listeners[type] || []).push(fn); },
};
const fire = (type, target, extra = {}) => { (listeners[type] || []).forEach(fn => fn({ target, ...extra })); flush(); };
const card = new El('summary-card', body);
const wrap = new El('summary-src', card);
const btn = new El('summary-src-btn', wrap);
const pop = new El('summary-src-pop', wrap);
const link = new El('', pop);
const elsewhere = new El('panel', body);
const state = () => ({ open: wrap.cls.has('open'), dismissed: wrap.cls.has('dismissed'), expanded: btn.attrs['aria-expanded'] });
"""


@unittest.skipUnless(NODE, 'node is not installed')
class MenuScriptTests(unittest.TestCase):
    def run_js(self, steps):
        program = FAKE_DOM + view.SUMMARIES_JS + steps
        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False, encoding='utf-8') as f:
            f.write(program)
        try:
            done = subprocess.run([NODE, f.name], capture_output=True, text=True, timeout=60)
        finally:
            os.unlink(f.name)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_click_pins_and_a_second_click_closes_under_the_pointer(self):
        out = self.run_js("""
          const log = [];
          hovered.add(btn); fire('mouseover', btn); log.push(state());   // hover shows it
          fire('click', btn); log.push(state());                         // pinned
          fire('click', btn); log.push(state());                         // closed, though still hovered
          hovered.clear(); fire('mouseout', btn, { relatedTarget: elsewhere }); log.push(state());
          console.log(JSON.stringify(log));""")
        self.assertEqual(out, [
            {'open': False, 'dismissed': False, 'expanded': 'true'},
            {'open': True, 'dismissed': False, 'expanded': 'true'},
            {'open': False, 'dismissed': True, 'expanded': 'false'},
            {'open': False, 'dismissed': False, 'expanded': 'false'},
        ])

    def test_a_press_elsewhere_closes_a_pinned_menu(self):
        out = self.run_js("""
          fire('click', btn);
          fire('pointerdown', link); const inside = state();   // a press inside keeps it
          fire('pointerdown', elsewhere);
          console.log(JSON.stringify([inside, state()]));""")
        self.assertEqual(out, [{'open': True, 'dismissed': False, 'expanded': 'true'},
                               {'open': False, 'dismissed': False, 'expanded': 'false'}])

    def test_escape_on_a_pinned_menu_away_from_the_pointer_leaves_hover_working(self):
        out = self.run_js("""
          fire('click', btn);                       // Safari: the click does not focus the button
          fire('keydown', body, { key: 'Escape' });
          console.log(JSON.stringify(state()));""")
        self.assertEqual(out, {'open': False, 'dismissed': False, 'expanded': 'false'})

    def test_escape_from_a_link_returns_focus_to_the_label(self):
        out = self.run_js("""
          link.focus(); fire('focusin', link);
          const before = state();
          fire('keydown', link, { key: 'Escape' });
          const after = { ...state(), focusOnLabel: document.activeElement === btn };
          document.activeElement = elsewhere; focusVisible = false; fire('focusout', btn, { relatedTarget: elsewhere });
          console.log(JSON.stringify([before, after, state()]));""")
        self.assertEqual(out, [
            {'open': False, 'dismissed': False, 'expanded': 'true'},
            {'open': False, 'dismissed': True, 'expanded': 'false', 'focusOnLabel': True},
            {'open': False, 'dismissed': False, 'expanded': 'false'},
        ])


if __name__ == '__main__':
    unittest.main()
