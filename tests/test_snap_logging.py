# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

"""Rotating snap logs: each context compression starts a NEW active log file.

The snap file carries the compression metadata in its frontmatter and receives
every later append; the previous file is frozen for review.
"""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from _compression_fixture import AgentCase, history_with_old_tool, old_tool_result
from yaha.core.logger import AgentLogger
from yaha.core.session import Session


def _big_result(size=9000):
    return ('TOOL RESULT (bash_tool):\n- **Status**: SUCCESS\n- **Content**:\n```\n'
            + ('x' * size) + '\n```')


def _front_matter(text):
    """The YAML block of a rendered log (between the first two fences)."""
    return text.split('---\n', 2)[1]


class TestSnapLogRotationUnit(unittest.TestCase):
    """The logger-level rotation contract (no agent involved)."""

    def setUp(self):
        self.workspace = tempfile.mkdtemp(prefix='yaha_snap_')
        os.makedirs(os.path.join(self.workspace, '.yaha', 'logs'), exist_ok=True)
        self.session = Session(workspace_dir=self.workspace)
        # Anchor the session folder inside the temp workspace.
        self.session.log_dir = os.path.join(
            self.workspace, '.yaha', 'logs', self.session.folder_name)
        self.logger = AgentLogger(self.session, 'BaseAgent', 'snap-tester')

    def tearDown(self):
        shutil.rmtree(self.workspace, ignore_errors=True)

    def test_rotation_writes_frontmatter_and_context(self):
        history = [
            {'role': 'system', 'content': 'SYS PROMPT'},
            {'role': 'user', 'content': 'hello task'},
            {'role': 'assistant', 'content': 'working on it'},
        ]
        self.logger.log_turn(1, history)

        path = self.logger.rotate_after_compression(
            history, 'L2 reflection + cold restart.', label='L2',
            stage='Coding', phase='l2-cold-restart',
            before_tokens=900, after_tokens=400, delta_tokens=500,
            before_ratio='0.900', after_ratio='0.400', target_ratio='0.400',
            truncated=2, compress_count=1)

        self.assertIsNotNone(path)
        self.assertTrue(path.endswith('-snap-1.md'), path)
        self.assertEqual(self.logger.log_path, path)

        text = Path(path).read_text(encoding='utf-8')
        head = _front_matter(text)
        for expected in ('snap_index: 1', 'snap_label: L2', 'stage: Coding',
                         'phase: l2-cold-restart', 'before_tokens: 900',
                         'after_tokens: 400', 'delta_tokens: 500',
                         'target_ratio: 0.400', 'truncated: 2',
                         'compress_count: 1',
                         'previous_log: BaseAgent-snap-tester.md'):
            self.assertIn(expected, head)

        # Body: the marker, the note, and the FULL current context (system too).
        self.assertIn('## Context Compressed', text)
        self.assertIn('L2 reflection + cold restart.', text)
        self.assertIn('hello task', text)
        self.assertIn('SYS PROMPT', text)

    def test_previous_file_is_frozen(self):
        base = self.logger.log_path
        history = [{'role': 'user', 'content': 'first task'}]
        self.logger.log_turn(1, history)
        frozen = Path(base).read_bytes()

        path = self.logger.rotate_after_compression(history, 'rotated', label='SNAP')
        self.assertNotEqual(path, base)

        # Later appends must land in the NEW file only.
        self.logger.log_turn(
            2, history + [{'role': 'assistant', 'content': 'after snap answer'}])

        self.assertEqual(Path(base).read_bytes(), frozen)
        self.assertIn('after snap answer', Path(path).read_text(encoding='utf-8'))
        self.assertNotIn('after snap answer', Path(base).read_text(encoding='utf-8'))

    def test_second_rotation_numbers_and_links(self):
        history = [{'role': 'user', 'content': 'task'}]
        first = self.logger.rotate_after_compression(history, 'one', label='L1')
        frozen = Path(first).read_bytes()
        second = self.logger.rotate_after_compression(history, 'two', label='L2')

        self.assertTrue(first.endswith('-snap-1.md'), first)
        self.assertTrue(second.endswith('-snap-2.md'), second)
        head = _front_matter(Path(second).read_text(encoding='utf-8'))
        self.assertIn('snap_index: 2', head)
        self.assertIn('snap_label: L2', head)
        self.assertIn(os.path.basename(first), head)
        # The older snap log is frozen.
        self.assertEqual(Path(first).read_bytes(), frozen)

    def test_rotation_is_fail_soft(self):
        original = self.logger.log_path
        blocker = os.path.join(self.workspace, 'blocked')
        Path(blocker).write_text('x', encoding='utf-8')
        # A file where the directory should be makes the rotation impossible.
        self.session.log_dir = os.path.join(blocker, 'logs')

        path = self.logger.rotate_after_compression(
            [{'role': 'user', 'content': 'x'}], 'nope', label='L1')

        self.assertIsNone(path)
        self.assertEqual(self.logger.log_path, original)
        self.logger.log_compression('still logging here')
        self.assertIn('still logging here',
                      Path(original).read_text(encoding='utf-8'))

    def test_set_task_appends_instead_of_truncating_snap_log(self):
        history = [{'role': 'user', 'content': 'compressed history marker'}]
        path = self.logger.rotate_after_compression(history, 'rotated', label='SNAP')

        self.logger.set_task('second task')

        text = Path(path).read_text(encoding='utf-8')
        # The compressed history survives (no truncation) ...
        self.assertIn('compressed history marker', text)
        # ... and the new task is appended as its own block.
        self.assertIn('## New Task', text)
        self.assertIn('second task', text)
        self.assertEqual(self.logger.log_path, path)

    def test_new_task_logs_its_system_and_user_prompt(self):
        first = [{'role': 'system', 'content': 'SYS-ONE'},
                 {'role': 'user', 'content': 'TASK-ONE'}]
        path = self.logger.rotate_after_compression(
            first, 'compressed marker', label='SNAP')

        self.logger.set_task('second task')
        # iter_run rebuilds the history for the new task and logs turn 0/1 with it.
        self.logger.log_turn(1, [{'role': 'system', 'content': 'SYS-SECOND'},
                                 {'role': 'user', 'content': 'USER-SECOND'}])

        text = Path(path).read_text(encoding='utf-8')
        # The new task must start from the TOP of its history, not from the
        # post-compression cursor.
        self.assertIn('SYS-SECOND', text)
        self.assertIn('USER-SECOND', text)
        # ... and the compressed history is still there.
        self.assertIn('compressed marker', text)

    def test_frontmatter_values_are_yaml_safe(self):
        path = self.logger.rotate_after_compression(
            [{'role': 'user', 'content': 'x'}], 'note', label='L1',
            stage='Weird: stage #1', reason='[bracket', phase='-')

        head = _front_matter(Path(path).read_text(encoding='utf-8'))
        self.assertIn('stage: "Weird: stage #1"', head)
        self.assertIn('reason: "[bracket"', head)
        # A bare '-' would be a YAML sequence entry, not a scalar.
        self.assertIn('phase: "-"', head)

        try:
            import yaml
        except ImportError:
            return
        data = yaml.safe_load(head)
        self.assertEqual(data['stage'], 'Weird: stage #1')
        self.assertEqual(data['reason'], '[bracket')
        self.assertEqual(data['phase'], '-')

    def test_rotation_failure_is_reported_once(self):
        blocker = os.path.join(self.workspace, 'blocked')
        Path(blocker).write_text('x', encoding='utf-8')
        self.session.log_dir = os.path.join(blocker, 'logs')

        for label in ('L1', 'L2'):
            self.assertIsNone(self.logger.rotate_after_compression(
                [{'role': 'user', 'content': 'x'}], label, label=label))

        error_log = Path(self.session.get_error_log_path()).read_text(encoding='utf-8')
        self.assertEqual(error_log.count('snap-log-rotation'), 1, error_log)

    def test_snap_numbering_seeds_from_existing_files(self):
        os.makedirs(self.session.log_dir, exist_ok=True)
        existing = os.path.join(self.session.log_dir,
                                'BaseAgent-snap-tester-snap-3.md')
        Path(existing).write_text('older snap', encoding='utf-8')

        path = self.logger.rotate_after_compression(
            [{'role': 'user', 'content': 'x'}], 'n', label='L1')

        self.assertTrue(path.endswith('-snap-4.md'), path)
        self.assertEqual(Path(existing).read_text(encoding='utf-8'), 'older snap')

    def test_rotation_registers_snap_log_in_index(self):
        index_path = os.path.join(self.workspace, '.yaha', 'Logs.md')

        first = self.logger.rotate_after_compression(
            [{'role': 'user', 'content': 'x'}], 'note', label='SNAP')

        text = Path(index_path).read_text(encoding='utf-8')
        rel = os.path.join(self.session.log_dir, os.path.basename(first))
        self.assertIn(f'[[{rel}|', text)
        self.assertIn('snap #1 SNAP', text)

        self.logger.rotate_after_compression(
            [{'role': 'user', 'content': 'x'}], 'note', label='L2')

        text = Path(index_path).read_text(encoding='utf-8')
        self.assertIn('snap #2 L2', text)
        self.assertEqual(text.count('snap #'), 2)


class TestCompressionRotationIntegration(unittest.TestCase):
    """The agent wires the rotation at every compression outcome."""

    def _case(self, context_size=1000):
        case = AgentCase(context_size=context_size)
        session = case.agent.logger.session
        session.log_dir = os.path.join(
            str(case.ws), '.yaha', 'logs', session.folder_name)
        return case

    def test_l2_cold_restart_rotates_with_label(self):
        with self._case() as case:
            agent = case.agent
            # Several oversized OLD tool results keep the context above the Snap To
            # target even after L1, so the pipeline really escalates to L2.
            big = _big_result(20000)
            agent.history = [{'role': 'system', 'content': 'sys'}]
            for _ in range(4):
                agent.history.append({'role': 'assistant', 'content': 'c'})
                agent.history.append({'role': 'user', 'content': big})
            agent.history.append({'role': 'assistant', 'content': 'recent'})
            agent.history.append({'role': 'user', 'content': 'TOOL RESULT (bash_tool): small'})
            case.anchor(960)

            restarted, _ = agent._compress_context({'name': 'Task'}, 'stage prompt', 1)

            self.assertTrue(restarted)
            self.assertTrue(agent.logger.log_path.endswith('-snap-1.md'),
                            agent.logger.log_path)
            text = Path(agent.logger.log_path).read_text(encoding='utf-8')
            self.assertIn('snap_label: L2', _front_matter(text))
            self.assertIn('## Context Compressed', text)
            self.assertIn('L2 reflection + cold restart', text)
            self.assertIn('CONTEXT DIGEST', text)
            # The post-rotation marker must not repeat the heading.
            self.assertEqual(text.count('## Context Compressed'), 1)

    def test_l1_only_rotates_with_label(self):
        with self._case() as case:
            agent = case.agent
            big = _big_result()
            agent.history = [
                {'role': 'system', 'content': 'sys'},
                {'role': 'assistant', 'content': 'a'},
                {'role': 'user', 'content': big},
                {'role': 'assistant', 'content': 'b'},
                {'role': 'user', 'content': big},
                {'role': 'assistant', 'content': 'c'},
                {'role': 'user', 'content': 'TOOL RESULT (bash_tool): small 1'},
                {'role': 'assistant', 'content': 'd'},
                {'role': 'user', 'content': 'TOOL RESULT (bash_tool): small 2'},
                {'role': 'assistant', 'content': 'e'},
                {'role': 'user', 'content': 'TOOL RESULT (bash_tool): small 3'},
            ]
            agent.logger.set_task('task')

            restarted, _ = agent._compress_context({'name': 'Task'}, 'stage prompt', 1)

            self.assertFalse(restarted)
            self.assertTrue(agent.logger.log_path.endswith('-snap-1.md'),
                            agent.logger.log_path)
            text = Path(agent.logger.log_path).read_text(encoding='utf-8')
            head = _front_matter(text)
            self.assertIn('snap_label: L1', head)
            self.assertIn('truncated: 2', head)
            self.assertIn('L1 truncation', text)

    def test_l2_failed_fallback_rotates_with_reason(self):
        with self._case() as case:
            agent = case.agent
            agent.config.detached_stages.pop('Compression', None)
            big = _big_result(20000)
            agent.history = [{'role': 'system', 'content': 'sys'}]
            for _ in range(4):
                agent.history.append({'role': 'assistant', 'content': 'c'})
                agent.history.append({'role': 'user', 'content': big})
            agent.history.append({'role': 'assistant', 'content': 'recent'})
            agent.history.append({'role': 'user', 'content': 'TOOL RESULT (bash_tool): small'})
            agent.logger.set_task('task')

            restarted, _ = agent._compress_context({'name': 'Task'}, 'stage prompt', 1)

            self.assertFalse(restarted)
            self.assertTrue(agent.logger.log_path.endswith('-snap-1.md'),
                            agent.logger.log_path)
            text = Path(agent.logger.log_path).read_text(encoding='utf-8')
            head = _front_matter(text)
            self.assertIn('L1 (L2 failed)', head)
            self.assertIn('Compression stage missing', head)

    def test_handler_failure_does_not_rotate(self):
        with self._case() as case:
            agent = case.agent
            agent.history = history_with_old_tool()
            case.anchor(960)
            original_log = agent.logger.log_path
            original_history = list(agent.history)
            # The handler aborts without producing a digest.
            agent._run_react_loop = lambda *a, **k: ('', 'ERROR', 1)

            agent._maybe_snap(
                {'name': 'Coding', 'snap': 'enabled'}, 1, force=True)

            self.assertEqual(agent.history, original_history)
            self.assertEqual(agent.logger.log_path, original_log)
            text = Path(original_log).read_text(encoding='utf-8')
            self.assertIn('produced no digest', text)


if __name__ == '__main__':
    unittest.main()