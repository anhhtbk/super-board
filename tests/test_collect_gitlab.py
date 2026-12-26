#!/usr/bin/env python3
"""super-collect on a GitLab board: its source, the cards that are not filed again, and what
the prs source says it left out. Offline: tests/fixtures/fake_glab.py is the GitLab."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
from fake_glab import change, issue, note, world  # noqa: E402
from forge_case import GITLAB, ROOT, ForgeCase  # noqa: E402

SCRIPTS = ROOT / 'skills/super-collect/scripts'
COLUMNS = [f'status::{name}' for name in ('backlog', 'ready', 'building', 'qa', 'review', 'blocked', 'done')]
BODY = ROOT / 'tests/fixtures/collect/tickets/fix-prs-date-only-parsing.md'
KEY = 'prs|dates|local-getters'
STAMP = f'<!-- super-collect-fingerprint: {KEY} -->'


class CollectCase(ForgeCase):
    def setUp(self):
        super().setUp()
        self.board = self.config('lab', **GITLAB)
        self.env['SUPER_BOARD_BIN'] = str(ROOT / 'scripts')
        self.has()

    def has(self, *issues, **more):
        self.gitlab(world(labels=[*COLUMNS, 'dropped'], issues=list(issues), **more))

    def now(self):
        return json.loads(self.gitlab_file.read_text())

    def file(self, *more, source='prs', key=KEY):
        return self.collect('--type', 'fix', '--source', source, '--title', 'Dates are a day off', '--body-file', BODY, '--fingerprint', key, *more)

    def collect(self, *arguments):
        return self.run_cmd(SCRIPTS / 'super-collect-file.sh', '--config', self.board, *arguments)

    def says(self, result, text):
        self.assertExit(0, result)
        self.assertEqual(result.stdout.strip(), text)

    def writes(self):
        return [call[3:5] for call in self.calls() if '-X' in call or 'mutation(' in call[-1]['stdin']]


class Filing(CollectCase):
    def test_a_finding_becomes_a_card_in_backlog(self):
        self.says(self.file(), 'would-file|fix|Dates are a day off|Backlog')
        self.assertEqual(self.writes(), [])
        self.says(self.file('--yes'), '1')
        [filed] = self.now()['issues']
        self.assertIn(STAMP, filed['description'])
        self.assertEqual({'status::backlog', 'source:collect', 'collect:prs', 'tech-debt'} - set(filed['labels']), set())
        self.assertNotIn('status::ready', filed['labels'])

    def test_a_refactor_too(self):
        self.says(self.collect('--type', 'refactor', '--source', 'architecture', '--title', 'Shallow', '--body-file', BODY, '--fingerprint', 'arch|dates|shallow', '--yes'), '1')
        self.assertIn('status::backlog', self.now()['issues'][0]['labels'])

    def test_the_config_that_was_given_is_the_board(self):
        """Two boards, none active: the QA filer below must not guess."""
        self.config('other', forge='gitlab', gitlab={**GITLAB['gitlab'], 'project': 'group/other'})
        self.says(self.file('--yes'), '1')

    def test_an_open_one_gets_a_comment(self):
        self.has(issue(4, description=STAMP))
        self.says(self.file(), 'duplicate|#4|fix|Dates are a day off')
        self.says(self.file('--yes'), '4')
        self.says(self.file('--yes'), '4')
        [found] = self.now()['issues']
        self.assertEqual(['Seen again by super-collect (prs).' in entry['body'] for entry in found['notes']], [True])

    def test_a_closed_one_is_a_recurrence(self):
        self.has(issue(4, description=STAMP, state='closed'), issue(9, description=STAMP.replace(KEY, KEY + '-too')))
        self.says(self.file(), 'recurrence|#4|fix|Dates are a day off|Backlog')
        self.says(self.file('--yes'), '10')
        self.assertIn('last filed as #4', self.now()['issues'][-1]['description'])

    def test_a_dropped_one_is_not_filed_again(self):
        done, dropped = (issue(number, description=STAMP, state='closed', labels=labels) for number, labels in ((4, []), (7, ['dropped'])))
        self.has(done, dropped)
        self.says(self.file(), 'dropped|#7|fix|Dates are a day off')
        self.says(self.file('--yes'), '7')
        self.assertEqual(self.writes(), [])
        # Only the latest one counts, and only while it has the label.
        self.has(issue(4, description=STAMP, state='closed', labels=['dropped']), issue(7, description=STAMP, state='closed'))
        self.assertIn('recurrence|#7', self.file().stdout)
        self.has(dropped, issue(8, description=STAMP))
        self.assertIn('duplicate|#8', self.file().stdout)

    def test_an_unread_history_files_nothing(self):
        self.has(faults=[{'match': 'issues(sort:CREATED_DESC', 'status': 503}])
        self.assertExit(79, self.file('--yes'))
        self.assertEqual((self.writes(), self.now()['issues']), ([], []))
        self.assertTrue(self.halt.exists())

    def test_the_source_must_be_the_forge_of_the_board(self):
        self.assertExit(64, self.file(source='github', key='github|4'), "the source 'gitlab'")
        self.assertExit(64, self.file(source='gitlab', key='github|4'), "must start with 'gitlab|'")
        self.says(self.file('--yes', source='gitlab', key='gitlab|4'), '1')
        self.assertIn('collect:gitlab', self.now()['issues'][0]['labels'])
        self.board = self.config('hub', repo={'remote': 'https://github.com/acme/app'}, project={'owner': 'acme', 'number': 7})
        self.assertExit(64, self.file(source='gitlab', key='gitlab|4'), "the source 'github'")

    def test_no_holding_column(self):
        self.gitlab(world(labels=['status::ready', 'status::done']))
        self.assertExit(65, self.file('--yes'), 'group/team/app has no holding column')


class Adopt(CollectCase):
    def adopt(self, number, *more):
        return self.collect('--adopt', number, '--type', 'bug', *more)

    def test_an_issue_somebody_wrote(self):
        self.has(issue(3, 'Broken', labels=['mine']))
        self.says(self.adopt(3), 'would-adopt|#3|bug|Backlog')
        self.assertEqual(self.writes(), [])
        self.says(self.adopt(3, '--yes'), '3')
        self.assertEqual(set(self.now()['issues'][0]['labels']), {'mine', 'bug', 'source:collect', 'status::backlog'})

    def test_a_card_stays_where_it_is(self):
        self.has(issue(3, labels=['status::building']))
        self.says(self.adopt(3, '--yes'), '3')
        self.assertEqual(self.writes(), [])

    def test_a_closed_one_is_refused(self):
        self.has(issue(3, state='closed'))
        for more in ((), ('--yes',)):
            self.assertExit(64, self.adopt(3, *more), '#3 is closed')
        self.assertEqual(self.writes(), [])
        self.assertFalse(self.halt.exists())


class History(CollectCase):
    def prs(self, *more, code=0):
        result = self.run_cmd(sys.executable, SCRIPTS / 'collect_prs.py', '--config', self.board, 'list', '--since', '2026-10-01', *more)
        self.assertExit(code, result)
        return json.loads(result.stdout)

    def merged(self, number, *notes):
        return change(number, f'C{number}', state='merged', merged_at=f'2026-10-{number:02}T10:00:00.000Z', notes=list(notes))

    def test_what_was_said_about_the_merged_changes(self):
        self.has(changes=[self.merged(2, note(1, '<!-- super-review:report -->\nTwo findings', 'robot'), note(2, 'Off by one', resolvable=True, position={'new_path': 'a.ts', 'old_path': 'a.ts'}))])
        found = self.prs()
        self.assertEqual((found['repo'], found['truncated'], found['superReviewReports']), ('group/team/app', False, 1))
        [entry] = found['prs']
        self.assertEqual((entry['number'], entry['reviews'], entry['threads'][0]['path'], entry['comments'][0]['author']), (2, None, 'a.ts', {'login': 'robot', 'bot': True}))
        self.assertNotIn('partial', entry)

    def test_more_comments_than_were_read(self):
        self.has(changes=[self.merged(2), self.merged(3, *(note(number, 'x') for number in range(101)))])
        found = self.prs()
        self.assertEqual((found['truncated'], [entry.get('partial') for entry in found['prs']], len(found['prs'][0]['comments'])), (True, [True, None], 100))

    def test_more_changes_than_were_asked_for(self):
        self.has(changes=[self.merged(number) for number in (2, 3, 4)])
        found = self.prs('--max', '2')
        self.assertEqual((found['truncated'], [entry['number'] for entry in found['prs']]), (True, [4, 3]))

    def test_out_of_reach_is_not_empty(self):
        self.has(faults=[{'match': 'graphql', 'status': 503}])
        self.assertEqual(self.prs(code=2)['status'], 'unavailable')
        self.assertFalse(self.halt.exists())


if __name__ == '__main__':
    unittest.main()
