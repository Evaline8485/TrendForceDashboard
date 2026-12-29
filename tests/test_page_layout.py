"""
Layout rules that keep the Sentiment charts and cards whole on phones and in
narrow windows (2026-12-29). The layout itself was checked in a browser from
375 to 1440px; these hold on to the rules that made the difference. Run from
the repo root:

    python3 -m unittest tests.test_page_layout -v
"""
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

import generate_dashboard as gd  # noqa: E402

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
DESKTOP_WIDTH = 1280  # from here up the page keeps its desktop layout


def page_source():
    with open(os.path.join(REPO, 'generate_dashboard.py'), encoding='utf-8') as f:
        return f.read()


def css(selector):
    """{property: value} from the stylesheet's own rule for selector."""
    body = re.search(r'^  ' + re.escape(selector) + r' \{\{(.*?)\}\}', page_source(), re.S | re.M).group(1)
    return {k.strip(): v.strip() for k, v in (d.split(':', 1) for d in body.split(';') if ':' in d)}


def px(value):
    """'28px 32px 64px' -> [28, 32, 64]"""
    return [int(n) for n in re.findall(r'(\d+)px', value)]


def page_side():
    return px(css('main')['padding'])[1]


def card_side():
    """A card's padding and border, on one side."""
    return px(css('.panel')['padding'])[1] + px(css('.panel')['border'])[0]


def widest_guess(text):
    """14px text, on the wide side: measured in Chrome, the topic names'
    non-Chinese characters average 5.7 to 7.2px."""
    return sum(14 if '\u4e00' <= ch <= '\u9fff' else 8 for ch in text)


class ChartFrameTests(unittest.TestCase):

    def test_a_chart_wider_than_its_frame_scrolls_from_its_left_edge(self):
        frame = css('.trend-chart-wrap')
        self.assertEqual(frame['overflow-x'], 'auto')
        # Centring the frame's content pushes a wider chart off the left edge,
        # where no scrolling reaches it; auto margins only centre one that fits.
        self.assertNotIn('justify-content', frame)
        self.assertRegex(css('.trend-chart')['margin'], r'^\S+ auto')

    def test_the_heatmap_fits_a_desktop_card_with_every_topic_name_whole(self):
        with open(os.path.join(REPO, 'topic_taxonomy.json'), encoding='utf-8') as f:
            names = [t['name'] for t in json.load(f)]
        curve = [{'bucket_end': f'2026-12-28T{h:02d}:00:00+00:00'} for h in range(14)]
        rows = [{'label': n, 'cells': [{'volume': 1, 'net_sentiment': 10.0}] * 14} for n in names]
        html = gd.render_topic_heatmap(rows, curve)
        card_inside = px(css('main')['max-width'])[0] - 2 * page_side() - 2 * card_side()
        self.assertLessEqual(int(re.search(r'<svg[^>]* width="(\d+)"', html).group(1)), card_inside)
        labels = re.findall(r'<text x="(\d+)"[^>]*class="heatmap-row-label">([^<]+)</text>', html)
        self.assertEqual([gd.esc(n) for n in names], [text for _, text in labels])
        for right_edge, name in labels:
            self.assertLessEqual(widest_guess(name), int(right_edge), name)


class TwoCardRowTests(unittest.TestCase):

    def test_two_cards_stack_before_their_tables_outgrow_the_page(self):
        # minmax(0, ...): a wide table scrolls inside its card instead of
        # stretching the page (on a phone that zoomed the whole page out).
        row, source = css('.col-2'), page_source()
        self.assertEqual(row['grid-template-columns'], 'repeat(2, minmax(0, 1fr))')
        stacked = re.search(r'@media \(max-width: (\d+)px\) \{\{\s*\.col-2 \{\{\s*grid-template-columns: minmax\(0, 1fr\);', source)
        self.assertIsNotNone(stacked)
        self.assertGreater(stacked.start(), source.index('  .col-2 {{ display: grid'))  # the later rule wins
        card = px(css('table')['min-width'])[0] - 2 * px(css('.table-wrap')['margin'])[1] + 2 * card_side()
        two_cards = 2 * card + px(row['gap'])[0] + 2 * page_side()
        self.assertGreaterEqual(int(stacked.group(1)), two_cards)
        self.assertLess(int(stacked.group(1)), DESKTOP_WIDTH)


if __name__ == '__main__':
    unittest.main()
