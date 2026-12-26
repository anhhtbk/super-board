#!/usr/bin/env python3
"""What a lane's instructions tell it to call is in the verb list its prompt gets.

help --lane prints LANES to the agent. A verb that run.md or a skill uses and LANES
leaves out would send the agent looking for the forge's own command instead."""
import importlib.util
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('forge', ROOT / 'scripts/super-board-forge.py')
forge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(forge)

# lane: (its skill, its headings in run.md)
PROSE = {
    'preflight': (None, ['### Builder pre-flight']),
    'build': ('super-build', ['### Builder (first pass)', '### Builder (rebuild)']),
    'qa': ('super-qa', ['### Tester (first pass', '#### Screenshot embed format', '### Tester (rebuild']),
    'review': ('super-review', ['### Reviewer', '### Merge protocol']),
}
SHARED = ['## Calling the forge', '## PR review-comment threads', '## Commenting cadence', '## Worker contract', '## Worker self-check']
# Named to say who does it, not for the lane to call.
NOT_CALLED = {'change merge', 'run resume', 'run halt', 'help --lane'}


def section(text, heading):
    """From the heading to the next one of its level or above."""
    start = text.index('\n' + heading) + 1
    level = len(heading) - len(heading.lstrip('#'))
    end = re.search(rf'^#{{1,{level}}} ', text[start + level + 1:], re.M)
    return text[start:start + level + 1 + end.start()] if end else text[start:]


def verbs(text):
    # In code only: "card status" is also plain English.
    code = '\n'.join(re.findall(r'```.*?```|`[^`\n]+`', text, re.S))
    return {verb for verb in forge.VERBS if re.search(rf'(?<![\w-]){re.escape(verb)}(?![\w-])', code)} - NOT_CALLED


class LaneVerbs(unittest.TestCase):
    def test_every_verb_a_lane_is_told_to_use_is_in_its_list(self):
        run = (ROOT / 'skills/super-board/references/run.md').read_text(encoding='utf-8')
        for lane, (skill, headings) in PROSE.items():
            text = [section(run, heading) for heading in headings]
            if skill:
                text += [section(run, heading) for heading in SHARED]
                text.append(section((ROOT / f'skills/{skill}/SKILL.md').read_text(encoding='utf-8'), '## super-board integration'))
            used = verbs('\n'.join(text))
            with self.subTest(lane=lane):
                self.assertTrue(used, 'found no verb in the prose: did a heading change?')
                self.assertEqual(sorted(used - set(forge.LANES[lane])), [])


if __name__ == '__main__':
    unittest.main()
