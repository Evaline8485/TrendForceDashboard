"""
X Video Ranking only lists videos about semiconductors (2026-12-31). The
searched words have other meanings, and the most liked "PCB" video was about
cricket. All texts here are made up. Run from the repo root:

    python3 -m unittest tests.test_video_relevance -v
"""
import csv
import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import timedelta
from unittest import mock

BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, BASE)

import cluster_topics  # noqa: E402
import video_ranking  # noqa: E402
from video_relevance import about_chips  # noqa: E402

NOW = cluster_topics.X_COUNTS_FIXED_AT + timedelta(days=2)

ABOUT_CHIPS = [
    # one word that only means chips
    'TSMC raises prices again next year', 'A tour of the new wafer line', 'HBM4 is sold out through 2028',
    'Congress votes on the chip export bill', 'China\'s chipmakers rush to stock up', 'U.S. chip curbs start Friday',
    'NVIDIA shares slide before the holiday', '$NVDA and $AVGO both closed higher', '#Semiconductor jobs in Arizona',
    # other languages
    '晶圓代工明年漲價', '輝達執行長談新架構', '芯片出口管制今天生效', '반도체 수출이 늘었다', '半導体株が反発', 'Ngành bán dẫn Việt Nam',
    'La industria de semiconductores crece', 'INDONESIA kuasai teknologi chip',
    # words with a second meaning, next to one that settles it
    'Intel stock is up again', 'Samsung foundry wins a big order', 'AMD earnings beat estimates', 'DRAM prices keep climbing',
    'NAND shortage hits phone makers', 'How a GPU talks to its HBM', 'This ASIC beats a GPU at inference', 'DRAM 價格第一季續漲',
    'A data center full of GPUs', 'Micron says memory is sold out', 'New 28nm chips for cars',
    # found by review
    'China’s chips are catching up', 'Apple chips will be made in Arizona', '記憶體漲價潮來了', '内存价格暴涨', '2奈米量產', '聯電與日月光同步上漲',
    'Google TPU or AWS Trainium?', 'Our first TSMC tapeout is back', 'SK hynix shows 24Gb DDR5 DRAM', 'ETH Zurich and TSMC built it',
]
SOMETHING_ELSE = [
    # the same letters, another meaning
    'PCB names a new captain before the Lahore test', 'Any intel on when the store opens?', 'ASIC suspends a Sydney adviser',
    'My CSP brushes for line art', 'CSP score update, new personal best!', '子育て政策を訴えます', 'The Fed keeps rates on hold',
    'HBM Cement is hiring drivers', 'Yeni DRAM dizisi bu akşam', 'A robot dances at the mall',
    # one ambiguous word is not enough
    'Samsung fan meeting in Bangkok', 'My new GPU arrived', 'How a PCB is made', 'He chips in from the bunker',
    # snacks, casinos, names, memories
    'Chocolate chip cookies from memory', 'Poker chip tricks with a silicon ring', 'Chip Roy talks data centers', 'A trip down memory lane with my old chip pan',
    # chips named in passing
    'Tokenized NVIDIA is live on our crypto exchange', 'Bitcoin miners, this ASIC and its chips are back in stock',
    'Trade TSMC perpetuals from your wallet', 'Laptop for sale: Core i7, 16GB RAM, 512GB SSD, NVIDIA graphics',
    'Rendered on an NVIDIA RTX card in two minutes', 'Build a CPU from NAND gates in #TapeOut', 'NAND and LATCH, our on-chain chip game',
    'Buy SOL, sell your old AMD chips', '新機開箱：記憶體 12GB，螢幕更亮',
    '', None,
]


class Rule(unittest.TestCase):
    def test_kept(self):
        for text in ABOUT_CHIPS:
            with self.subTest(text):
                self.assertTrue(about_chips(text))

    def test_left_out(self):
        for text in SOMETHING_ELSE:
            with self.subTest(text):
                self.assertFalse(about_chips(text))

    def test_words_inside_other_words_do_not_count(self):
        for text in ('A chipper morning at the smichael foundation', 'Fabulous fabrics, asmlike pattern', '$intcom and $muon physics', 'hynixon'):
            with self.subTest(text):
                self.assertFalse(about_chips(text))

    def test_a_crypto_post_that_is_about_chips_stays(self):
        self.assertTrue(about_chips('Not just bitcoin: TSMC and other chip stocks fell today'))

    def test_spam_of_any_length_is_quick(self):
        for text in ('chip ' * 20000, 'HBM ' * 20000, 'nvidia ' * 20000, '1 ' * 50000, '価' * 60000, 'a' * 100000):
            started = time.perf_counter()
            about_chips(text)
            self.assertLess(time.perf_counter() - started, 5, text[:10])


class Ranking(unittest.TestCase):
    def run_with(self, videos):
        """main() on made-up videos, as {range: [handles]} and what it says was never read."""
        with tempfile.TemporaryDirectory() as tmp:
            os.mkdir(os.path.join(tmp, 'x'))
            os.mkdir(os.path.join(tmp, 'analysis'))
            # the topic is that of the search which found the video, as in the real file
            rows = [{'handle': f'@{name}', 'text': text, 'tweetUrl': f'https://x.com/{name}/status/1',
                     'topic': 'PCB / 載板 / 被動元件' if 'PCB' in text else '', 'timestamp': (NOW - timedelta(hours=hours_ago)).isoformat(), 'views': '0', 'likes': str(likes),
                     'retweets': '0', 'replies': '0'} for name, text, hours_ago, likes in videos]
            with open(os.path.join(tmp, 'x', 'video_discovery.csv'), 'w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            out = os.path.join(tmp, 'analysis', 'video_ranking.json')
            none = os.path.join(tmp, 'none.json')
            accounts = {'X': {'dir': os.path.join(tmp, 'x'), 'own': [], 'competitors': []}}
            with mock.patch.multiple(video_ranking, OUT_FILE=out, RISING_TOPICS_FILE=none, ACCOUNT_LOCATIONS_FILE=none,
                                     PLATFORM_ACCOUNTS=accounts), redirect_stdout(io.StringIO()):
                video_ranking.main()
            with open(out, encoding='utf-8') as f:
                result = json.load(f)
        return {key: [p['handle'] for p in result[key]] for key in video_ranking.RANGES}, result

    def test_the_most_liked_video_is_left_out_when_it_is_about_something_else(self):
        names, _ = self.run_with([('cricket', 'PCB names a new captain', 0.2, 900), ('fab', 'Inside a TSMC wafer line', 0.5, 3)])
        self.assertEqual(names['1h'], ['fab'])
        self.assertEqual(names['1w'], ['fab'])

    def test_ranges_still_count_back_from_the_newest_video_of_all(self):
        names, result = self.run_with([('cricket', 'PCB names a new captain', 0, 900), ('fab', 'Inside a TSMC wafer line', 2, 3)])
        self.assertEqual((names['1h'], names['4h']), ([], ['fab']))
        self.assertEqual(result['_window_end'], NOW.isoformat())

    def test_only_videos_about_chips_count_as_never_read(self):
        _, result = self.run_with([('fab', 'Inside a TSMC wafer line', 0, 3), ('old_fab', 'TSMC wafer prices', 60, 0),
                                   ('old_cricket', 'PCB names a new captain', 60, 0)])
        self.assertEqual((result['_unread']['1d'], result['_unread']['1w']), (0, 1))

    def test_nothing_about_chips_gives_empty_lists_not_yesterdays(self):
        names, _ = self.run_with([('cricket', 'PCB names a new captain', 0, 900)])
        self.assertEqual(set(map(tuple, names.values())), {()})


class BuiltPage(unittest.TestCase):
    def test_the_tab_says_what_is_listed(self):
        with open(os.path.join(BASE, 'docs', 'index.html'), encoding='utf-8') as f:
            said = 'Only videos about semiconductors or chip companies are listed.' in f.read()
        self.assertTrue(said, 'the note is missing from docs/index.html')


if __name__ == '__main__':
    unittest.main()
