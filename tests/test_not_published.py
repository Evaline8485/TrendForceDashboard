"""publish.sh runs `git add -A`, and the repo is public: what must stay on the Mac has to be ignored."""
import os
import subprocess
import unittest

REPO = os.path.join(os.path.dirname(__file__), '..')
STAYS_HERE = [
    'mentions_data/x.csv',                # other people's posts
    'analysis/review_queue.json', 'analysis/review_queue.json.123.tmp',  # 86 MB and growing; GitHub refuses files over 100 MiB
    '.text_answers.json', '.text_answers.json.123.tmp',
    '.catchup_kicked.json', '.run_pipeline.holder', 'pipeline.log',
]


def git(*args):
    return subprocess.run(['git', *args], cwd=REPO, capture_output=True, text=True)


class NotPublishedTests(unittest.TestCase):
    def test_ignored(self):
        for path in STAYS_HERE:
            with self.subTest(path):
                self.assertEqual(git('check-ignore', '-q', '--no-index', path).returncode, 0)

    def test_not_in_the_repo(self):
        self.assertEqual(git('ls-files', '--', *STAYS_HERE, 'mentions_data').stdout, '')


if __name__ == '__main__':
    unittest.main()
