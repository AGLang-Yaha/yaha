# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

"""Venue /history browsing ACROSS the rotating session logs (read-only).

The pager is driven by the scripted `ui.interrupt_read` used elsewhere in the
venue tests; no TTY and no model call are involved.
"""
import os
import shutil
import tempfile
import types
import unittest

from yaha.core.agent import Agent
from yaha.core import log_browser


class _Box:
    def __init__(self, lines=()):
        self.lines = list(lines)

    def pop(self):
        return self.lines.pop(0) if self.lines else None


def _write(path, text):
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(text)


def _make_agent(log_dir, keys=(), history=None):
    agent = object.__new__(Agent)
    agent.config = types.SimpleNamespace(name='Tester')
    agent.agent_id = 'abc123'
    agent.runtime = None
    agent._venue_stack = []
    agent.history = list(history or [
        {'role': 'system', 'content': 'sys prompt'},
        {'role': 'user', 'content': 'hello there'},
    ])
    box = _Box(keys)
    printed = {'info': [], 'warnings': []}
    agent.ui = types.SimpleNamespace(
        interrupt_info=lambda *a, **k: printed['info'].append((a[-2], a[-1])),
        interrupt_read=lambda *a, **k: box.pop(),
        display_warning=lambda *a, **k: printed['warnings'].append(a[-1]),
    )
    agent._printed = printed
    agent._box = box
    agent.session = types.SimpleNamespace(log_dir=log_dir)
    agent.logger = types.SimpleNamespace(
        log_path=os.path.join(log_dir, 'Tester-abc123.md'))
    return agent


def _populate(folder):
    _write(os.path.join(folder, 'Tester-abc123.md'),
           '---\nagent_class: Tester\n---\n\n### System\n\nsys\n')
    _write(os.path.join(folder, 'Tester-abc123-snap-1.md'),
           '---\nsnap_index: 1\nsnap_label: L1\nstage: Coding\n'
           'before_tokens: 100\nafter_tokens: 50\n---\n\n'
           '## Context Compressed\n\nL1 truncation\n')
    body = '\n'.join('line %d' % number for number in range(1, 121))
    _write(os.path.join(folder, 'Tester-abc123-snap-2.md'),
           '---\nsnap_index: 2\nsnap_label: SNAP\nstage: Coding\n'
           'before_tokens: 900\nafter_tokens: 400\n---\n\n'
           '## Context Compressed\n\n' + body + '\n')
    _write(os.path.join(folder, 'Other-xyz.md'), 'foreign\n')


class TestLogDiscovery(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix='yaha_hist_')
        _populate(self.folder)
        self.agent = _make_agent(self.folder)

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_files_ordered_and_annotated(self):
        files = log_browser.log_files(self.agent)
        self.assertEqual([entry['name'] for entry in files],
                         ['Tester-abc123.md',
                          'Tester-abc123-snap-1.md',
                          'Tester-abc123-snap-2.md'])
        self.assertEqual([entry['kind'] for entry in files],
                         ['base', 'snap', 'snap'])
        self.assertEqual([entry['index'] for entry in files], [0, 1, 2])
        self.assertEqual(files[1]['label'], 'L1')
        self.assertEqual(files[2]['label'], 'SNAP')
        self.assertEqual(files[2]['fields']['stage'], 'Coding')
        self.assertIsNotNone(files[0]['size'])
        summary = log_browser.summary(files[2])
        self.assertIn('snap #2 SNAP', summary)
        self.assertIn('stage Coding', summary)
        self.assertIn('900 -> 400 tokens (est.)', summary)

    def test_page_header_lines_and_nav(self):
        files = log_browser.log_files(self.agent)
        text, page, pages = log_browser.render_page(
            files[2], 1, 40, position=3, total_files=3)
        self.assertEqual(page, 1)
        self.assertGreater(pages, 1)
        self.assertIn('log 3/3:', text)
        self.assertIn('snap #2 SNAP', text)
        self.assertIn('(page 1/%d)' % pages, text)
        self.assertIn('    1 | ---', text)
        self.assertIn('nav:', text)

    def test_resolve_forms(self):
        files = log_browser.log_files(self.agent)
        self.assertEqual(log_browser.resolve(files, ''), 0)
        self.assertEqual(log_browser.resolve(files, 'base'), 0)
        self.assertEqual(log_browser.resolve(files, '1'), 0)
        self.assertEqual(log_browser.resolve(files, '2'), 1)
        self.assertEqual(log_browser.resolve(files, 'snap-2'), 2)
        self.assertEqual(log_browser.resolve(files, 'SNAP'), 2)
        self.assertIsNone(log_browser.resolve(files, 'nope'))
        self.assertIsNone(log_browser.resolve(files, '99'))

    def test_resolve_base_without_a_base_file(self):
        snaps_only = [
            {'name': 'Tester-abc123-snap-1.md', 'kind': 'snap',
             'index': 1, 'label': 'snap-1'},
        ]
        self.assertIsNone(log_browser.resolve(snaps_only, 'base'))
        self.assertIsNone(log_browser.resolve(snaps_only, ''))
        self.assertIsNone(log_browser.resolve(snaps_only, '0'))
        self.assertEqual(log_browser.resolve(snaps_only, 'snap-1'), 0)


class TestVenueLogBrowsing(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix='yaha_hist_')
        _populate(self.folder)

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_logs_listing(self):
        agent = _make_agent(self.folder, keys=['q'])
        Agent._venue_history_browser(agent, 'logs')
        title, text = agent._printed['info'][-1]
        self.assertEqual(title, 'Interrupt History Logs')
        self.assertIn('3 file(s)', text)
        self.assertIn('Tester-abc123-snap-2.md', text)
        self.assertIn('open: /history log', text)
        # Each file is self-describing: label, stage and before/after tokens.
        self.assertIn('L1', text)
        self.assertIn('SNAP', text)
        self.assertIn('stage Coding', text)
        self.assertIn('900 -> 400 tokens (est.)', text)

    def test_browse_pages_and_walks_across_files(self):
        agent = _make_agent(self.folder, keys=['n', 'b', 'l', 'q'])
        Agent._venue_history_browser(agent, 'log snap-2')
        infos = [text for _title, text in agent._printed['info']]
        self.assertIn('log 3/3:', infos[0])
        self.assertIn('snap #2 SNAP', infos[0])
        self.assertIn('(page 1/', infos[0])
        self.assertIn('(page 2/', infos[1])
        # 'b' walks to the PREVIOUS file (snap-1), not just a page.
        self.assertIn('log 2/3:', infos[2])
        # 'l' returns to the listing.
        self.assertIn('3 file(s)', infos[3])

    def test_unknown_operand_warns(self):
        agent = _make_agent(self.folder, keys=[])
        Agent._venue_history_browser(agent, 'log 99')
        self.assertTrue(agent._printed['warnings'])
        self.assertIn('No log file matches', agent._printed['warnings'][-1])

    def test_no_logs_warns(self):
        empty = tempfile.mkdtemp(prefix='yaha_hist_empty_')
        try:
            agent = _make_agent(empty, keys=[])
            Agent._venue_history_browser(agent, 'logs')
            self.assertIn('no log files found',
                          agent._printed['warnings'][-1])
        finally:
            shutil.rmtree(empty, ignore_errors=True)

    def test_in_memory_history_unchanged(self):
        agent = _make_agent(self.folder, keys=['q'])
        Agent._venue_history_browser(agent, '')
        title, text = agent._printed['info'][-1]
        self.assertEqual(title, 'Interrupt History')
        self.assertIn('history: 2 messages', text)

    def test_lone_number_still_means_page_size(self):
        agent = _make_agent(self.folder, keys=['q'])
        Agent._venue_history_browser(agent, '1')
        _title, text = agent._printed['info'][-1]
        self.assertIn('history: 2 messages', text)
        self.assertIn('page 2/2', text)

    def test_base_entry_points(self):
        for arg in ('log base', 'log 1', 'log'):
            agent = _make_agent(self.folder, keys=['q'])
            Agent._venue_history_browser(agent, arg)
            _title, text = agent._printed['info'][-1]
            self.assertIn('base log', text, arg)
            self.assertIn('Tester-abc123.md', text, arg)

    def test_other_agent_listing(self):
        other_folder = tempfile.mkdtemp(prefix='yaha_hist_other_')
        try:
            _write(os.path.join(other_folder, 'Helper-h99.md'), 'base\n')
            _write(os.path.join(other_folder, 'Helper-h99-snap-1.md'),
                   '---\nsnap_index: 1\nsnap_label: SNAP\n---\n\nhi\n')
            helper = _make_agent(other_folder, keys=['q'])
            helper.config = types.SimpleNamespace(name='Helper')
            helper.agent_id = 'h99'
            helper.logger = types.SimpleNamespace(
                log_path=os.path.join(other_folder, 'Helper-h99.md'))

            main = _make_agent(self.folder, keys=['q'])
            main._venue_stack = [{'name': 'Helper', 'agent': helper}]
            Agent._venue_history_browser(main, 'logs Helper')

            _title, text = main._printed['info'][-1]
            self.assertIn('Helper-h99.md', text)
            self.assertIn('2 file(s)', text)
            self.assertNotIn('Tester-abc123.md', text)
        finally:
            shutil.rmtree(other_folder, ignore_errors=True)

    def test_long_line_is_truncated(self):
        path = os.path.join(self.folder, 'Tester-abc123-snap-3.md')
        _write(path, 'x' * 300 + '\n')
        agent = _make_agent(self.folder)
        files = log_browser.log_files(agent)
        entry = [item for item in files if item['name'].endswith('snap-3.md')][0]

        text, _page, _pages = log_browser.render_page(entry, 1, 40)

        self.assertIn('...', text)
        shown = [line for line in text.splitlines() if '| ' in line][0]
        self.assertLessEqual(
            len(shown.split('| ', 1)[1]), log_browser.LINE_DISPLAY_LIMIT)

    def test_zero_byte_file_is_reported_as_zero(self):
        open(os.path.join(self.folder, 'Tester-abc123-snap-3.md'), 'w').close()
        agent = _make_agent(self.folder, keys=['q'])
        Agent._venue_history_browser(agent, 'logs')
        _title, text = agent._printed['info'][-1]
        self.assertIn('0.0 KB', text)
        self.assertNotIn('? KB', text)


if __name__ == '__main__':
    unittest.main()
