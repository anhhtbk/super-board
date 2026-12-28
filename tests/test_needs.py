#!/usr/bin/env python3
"""super-board-needs.py: which cards of a plan can this machine do? A real local server answers; no other network."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

NEEDS = Path(__file__).resolve().parents[1] / 'scripts/super-board-needs.py'


class Server(BaseHTTPRequestHandler):
    asked = []

    def do_HEAD(self):
        self.asked.append(self.path)
        self.send_response(int(self.path.strip('/')))
        self.send_header('Location', '/500')
        self.end_headers()

    def log_message(self, *_):
        pass


class Needs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = {key: value for key, value in os.environ.items() if not key.lower().endswith('_proxy')}
        self.env['SB_REPO_PATH'] = str(self.root)

    def split(self, *lines):
        """One card per line; {number: what is said about it} for those that are not planned."""
        cards = [{'number': number, 'title': f'Card {number}', 'status': 'Ready', 'lane': 'build', 'labels': []} for number in range(1, len(lines) + 1)]
        deps = {str(number): {'needs': [line] if line is not None else []} for number, line in enumerate(lines, 1)}
        (self.root / 'deps.json').write_text(json.dumps(deps), encoding='utf-8')
        done = subprocess.run([sys.executable, str(NEEDS), '--deps', str(self.root / 'deps.json')], input=json.dumps({'cards': cards, 'flag': [], 'sweep': [7]}),
                              capture_output=True, text=True, env=self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.said = done.stdout + done.stderr
        plan = json.loads(done.stdout)
        self.assertEqual(plan['sweep'], [7], 'the other lists pass through')
        return [card['number'] for card in plan['cards']], {card['number']: card['missing'] for card in plan['lacking']}, {card['number']: card['why'] for card in plan['flag']}

    def test_nothing_needed(self):
        self.assertEqual(self.split(None, 'none', 'None.', ''), ([1, 2, 3, 4], {}, {}))

    def test_keys_come_from_the_dotenv_file_or_the_environment_and_stay_secret(self):
        (self.root / '.env').write_text('IN_FILE=s3cret-value\nNO_VALUE=\n', encoding='utf-8')
        self.env['IN_ENVIRONMENT'] = 'other-s3cret'
        self.assertEqual(self.split('env `IN_FILE` · env IN_ENVIRONMENT', 'env `NO_VALUE`', 'env `IN_FILE` · env `NOWHERE`'),
                         ([1], {2: ['env NO_VALUE: empty'], 3: ['env NOWHERE: missing']}, {}))
        self.assertNotIn('s3cret', self.said)

    def test_a_tool_is_looked_up_and_not_started(self):
        tool, mark = self.root / 'bin/some-tool', self.root / 'started'
        tool.parent.mkdir()
        tool.write_text(f'#!/bin/sh\ntouch "{mark}"\n', encoding='utf-8')
        tool.chmod(0o755)
        self.env['PATH'] = f'{tool.parent}{os.pathsep}{self.env["PATH"]}'
        self.assertEqual(self.split('tool `some-tool`', 'tool `no-such-tool`'), ([1], {2: ['tool no-such-tool: not on PATH']}, {}))
        self.assertFalse(mark.exists())

    def test_an_address_has_to_answer(self):
        server = HTTPServer(('127.0.0.1', 0), Server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        at = f'http://127.0.0.1:{server.server_port}'
        Server.asked.clear()
        cards, lacking, flag = self.split(f'url {at}/200', f'url `{at}/302`', f'url {at}/405', f'url {at}/503')
        server.shutdown()
        server.server_close()
        self.assertEqual((cards, lacking, flag), ([1, 2, 3], {4: [f'url {at}/503: answers 503']}, {}))
        self.assertEqual(sorted(Server.asked), ['/200', '/302', '/405', '/503', '/503'], 'no redirect followed; only the failure asked twice')
        self.assertEqual(self.split(f'url {at}/200')[1], {1: [f'url {at}/200: no answer']})

    def test_a_line_nobody_can_read_is_flagged(self):
        cards, lacking, flag = self.split('OPENAI_API_KEY', 'env A, B', 'tool `rm -rf x`', 'url ftp://example.com', 'env `NOWHERE` · a login',
                                          'url https://ann:hunter2@example.com', 'url https://example.com/?token=hunter2')
        self.assertEqual((cards, lacking, sorted(flag)), ([], {}, [1, 2, 3, 4, 5, 6, 7]))
        self.assertIn('`OPENAI_API_KEY` is not `env KEY`', flag[1])
        self.assertNotIn('hunter2', self.said, 'the reason ends up in a comment')


if __name__ == '__main__':
    unittest.main()
