"""The review queue is on this Mac only, so a run cut off while saving must not damage it."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import manual_review as mr


class SaveQueueTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = os.path.join(d.name, 'analysis', 'review_queue.json')
        patcher = mock.patch.object(mr, 'QUEUE_FILE', self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_saves_and_loads(self):
        self.assertEqual(mr.load_queue(), {})
        mr.save_queue({'a': {'status': 'corrected', 'notes': '台積電'}})
        self.assertEqual(mr.load_queue(), {'a': {'status': 'corrected', 'notes': '台積電'}})
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ['review_queue.json'])

    def test_cut_off_while_saving_keeps_the_last_one(self):
        mr.save_queue({'a': 1})
        def half(queue, f, **kw):
            f.write('{"a": 1, "b"')
            raise KeyboardInterrupt
        with mock.patch.object(json, 'dump', half), self.assertRaises(KeyboardInterrupt):
            mr.save_queue({'a': 1, 'b': 2})
        self.assertEqual(mr.load_queue(), {'a': 1})


if __name__ == '__main__':
    unittest.main()
