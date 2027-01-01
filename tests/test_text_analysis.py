"""Each text is analysed once; the answers are kept on disk (text_analysis.py)."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import nlp_sentiment as ns
import text_analysis as ta

ZH = '台積電 今天 宣布 好消息，輝達 也 很 開心'
ZH_BAD = '工廠 失火，損失 慘重，大家 都 很 難過'
EN = 'NVIDIA posts a great quarter'


class AnalyseTextsTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = os.path.join(d.name, 'answers.json')

    def _run(self, texts, **kw):
        """(answers, the texts that had to be worked out)"""
        done = []
        real = ta.analyse_text
        with mock.patch.object(ta, 'analyse_text', lambda text: done.append(text) or real(text)):
            return ta.analyse_texts(texts, path=self.path, **kw), done

    def test_same_answers_as_asking_directly(self):
        answers, _ = self._run([ZH, ZH_BAD, EN, ''])
        for text in (ZH, ZH_BAD, EN, ''):
            label, score = ta.score_sentiment(text)
            self.assertEqual(answers[text], [label, score, ta.extract_entities(text)])
        self.assertIn('台積電', answers[ZH][2])
        self.assertEqual(answers[ZH_BAD][0], 'negative')
        self.assertEqual(answers[EN][0], 'positive')

    def test_a_text_is_worked_out_once(self):
        first, done = self._run([ZH, EN, ZH])
        self.assertEqual(sorted(done), sorted([ZH, EN]))
        second, done = self._run([EN, ZH])
        self.assertEqual(done, [])
        self.assertEqual(second, first)

    def test_only_new_texts_are_worked_out_and_the_others_are_kept(self):
        self._run([ZH])
        _, done = self._run([ZH_BAD])
        self.assertEqual(done, [ZH_BAD])
        _, done = self._run([ZH, ZH_BAD])
        self.assertEqual(done, [])

    def test_all_over_again_when_something_else_changed(self):
        self._run([ZH], stamp='a')
        self.assertEqual(self._run([ZH], stamp='b')[1], [ZH])
        self.assertEqual(self._run([ZH], stamp='b')[1], [])

    def test_a_run_that_is_cut_off_keeps_what_it_had(self):
        texts = [f'{EN} {i}' for i in range(5)]
        def until_the_fourth(text):
            if text == texts[3]:
                raise KeyboardInterrupt
            return ['neutral', 0.0, []]
        with mock.patch.object(ta, 'SAVE_EVERY', 2), mock.patch.object(ta, 'analyse_text', until_the_fourth), \
                self.assertRaises(KeyboardInterrupt):
            ta.analyse_texts(texts, path=self.path)
        self.assertEqual(self._run(texts)[1], texts[2:])

    def test_a_damaged_file_is_replaced(self):
        for damaged in ('{"stamp": "x", "ans', '[1, 2]', '{"stamp": null}', '', '{"stamp": "s", "answers": 3}'):
            with open(self.path, 'w') as f:
                f.write(damaged)
            self.assertEqual(self._run([ZH], stamp='s')[1], [ZH], damaged)
            self.assertEqual(self._run([ZH], stamp='s')[1], [], damaged)

    def test_still_answers_when_nothing_can_be_saved(self):
        self.path = os.path.join(self.path, 'no', 'such', 'folder.json')
        answers, _ = self._run([EN])
        self.assertEqual(answers[EN][0], 'positive')

    def test_the_file_has_no_whole_texts_and_nothing_is_left_next_to_it(self):
        self._run([ZH, EN])
        with open(self.path) as f:
            kept = f.read()
        self.assertNotIn(EN, kept)
        self.assertNotIn(ZH, json.dumps(json.loads(kept), ensure_ascii=False))
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ['answers.json'])

    def test_odd_characters(self):
        odd = '台積電\ud83d 😀'
        self.assertEqual(self._run([odd])[0], self._run([odd])[0])


class StampTests(unittest.TestCase):
    def test_depends_on_the_code_the_word_list_and_the_libraries(self):
        with tempfile.TemporaryDirectory() as d:
            words, code = os.path.join(d, 'words.txt'), os.path.join(d, 'code.py')
            def stamp(w='台積電', c='x = 1', versions=('1', '2')):
                for path, content in ((words, w), (code, c)):
                    with open(path, 'w', encoding='utf-8') as f:
                        f.write(content)
                return ta.make_stamp([words, code], versions)
            self.assertEqual(stamp(), stamp())
            self.assertEqual(len({stamp(), stamp(w='輝達'), stamp(c='x = 2'), stamp(versions=('1', '3'))}), 4)

    def test_the_one_in_use_covers_this_file_and_the_word_list(self):
        names = {os.path.basename(p) for p in ta.STAMPED_FILES}
        self.assertEqual(names, {'text_analysis.py', 'jieba_userdict.txt'})
        self.assertNotIn(None, ta.library_versions()[:4])

    def test_spacy_counts_only_while_its_model_is_in_use(self):
        def versions(spacy, model):
            with mock.patch.object(ta.metadata, 'version', lambda name: spacy if name == 'spacy' else '1'), \
                    mock.patch.object(ta, '_NLP_EN', model and mock.Mock(meta={'version': model})):
                return ta.library_versions()
        self.assertEqual(versions('3.8', None), versions('3.9', None))
        self.assertNotEqual(versions('3.8', '1.0'), versions('3.9', '1.0'))
        self.assertNotEqual(versions('3.8', '1.0'), versions('3.8', '2.0'))


class LoadDashboardPostsTests(unittest.TestCase):
    def test_every_post_gets_its_own_answer(self):
        posts = [{'text': ZH, 'timestamp': '2027-01-01T00:00:00Z'}, {'text': ZH, 'timestamp': ''}, {'text': EN, 'timestamp': 'x'}]
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(ns, 'load_posts', lambda: [dict(p) for p in posts]), \
                mock.patch.object(ta, 'ANSWERS_FILE', os.path.join(d, 'answers.json')):
            got = ns.load_dashboard_posts()
        for before, p in zip(posts, got):
            self.assertEqual((p['sentiment'], p['sentiment_score']), ns.score_sentiment(before['text']))
            self.assertEqual(p['entities'], ta.extract_entities(before['text']))
            self.assertEqual(p['ts'], ns.parse_ts(before['timestamp']))
        got[0]['entities'].append('changed')
        self.assertNotIn('changed', got[1]['entities'])


if __name__ == '__main__':
    unittest.main()
