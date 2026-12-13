# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

'''`_stdin_pending()` must count DATA, not readability.

Regression: the probe used `select()`, which reports EOF as readable too, so
`yaha -y -f -o out "task" </dev/null` and a closed-but-empty pipe announced
"ignores piped stdin" for a drop that never happened.
'''

import io
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import MagicMock, patch

import yaha.cli as cli


class _FdStdin:
    '''A non-TTY stream backed by a real fd; reading it is a bug.'''

    def __init__(self, fd):
        self.fd = fd

    def isatty(self):
        return False

    def fileno(self):
        return self.fd

    def read(self, *_args, **_kwargs):
        raise AssertionError('stdin was read')


class _NoFileno(_FdStdin):
    def __init__(self):
        pass

    def fileno(self):
        raise OSError('no fd here')


class TestStdinPendingProbe(unittest.TestCase):
    def test_true_for_a_pipe_with_queued_bytes(self):
        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        self.addCleanup(os.close, write_fd)
        os.write(write_fd, b'xx')

        self.assertTrue(cli._stdin_pending(_FdStdin(read_fd)))

    def test_false_for_a_closed_empty_pipe(self):
        '''select() calls this readable; it holds no data.'''
        read_fd, write_fd = os.pipe()
        os.close(write_fd)
        self.addCleanup(os.close, read_fd)

        self.assertFalse(cli._stdin_pending(_FdStdin(read_fd)))

    def test_false_for_dev_null(self):
        '''FIONREAD is unsupported here; must stay silent, not raise.'''
        null = open(os.devnull, 'rb')
        self.addCleanup(null.close)

        self.assertFalse(cli._stdin_pending(_FdStdin(null.fileno())))

    def test_false_for_a_stream_without_fileno(self):
        self.assertFalse(cli._stdin_pending(_NoFileno()))


class TestDevNullPrintsNoNote(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.mkdtemp(prefix='yaha_null_stdin_')
        yaha_dir = os.path.join(self.workspace, '.yaha')
        for sub in ('memory', 'ext', 'logs'):
            os.makedirs(os.path.join(yaha_dir, sub))
        with open(os.path.join(yaha_dir, 'AgentClass.md'), 'w', encoding='utf-8') as f:
            f.write('## BaseAgent\n- **Code:** Baa\n- **Model:** DefaultModel\n'
                    '- **System Prompt:** > Worker\n### Toolset\n')
        self.original_cwd = os.getcwd()

    def tearDown(self):
        os.chdir(self.original_cwd)
        shutil.rmtree(self.workspace, ignore_errors=True)

    @patch('yaha.cli.check_and_trigger_sleep')
    @patch('yaha.cli.commit_ext_changes')
    @patch('yaha.cli.commit_memory_changes')
    @patch('yaha.cli.YAHAEngine')
    def test_dev_null_stdin_prints_no_note(self, engine_cls, _mem, _ext, _sleep):
        engine = MagicMock()
        engine_cls.return_value = engine
        engine.resolve_agent_class.return_value = MagicMock(name='BaseAgent')
        engine.run_agent.return_value = 'done'
        engine.get_token_usage_report.return_value = ''
        out_file = os.path.join(self.workspace, 'out.md')
        out, err = io.StringIO(), io.StringIO()

        with open(os.devnull, 'rb') as null:
            argv = ['run-yaha', '-w', self.workspace, '-a', 'Baa',
                    '-y', '-f', '-o', out_file, 'task']
            with patch('sys.argv', argv):
                with patch('sys.stdin', null):
                    with redirect_stdout(out):
                        with redirect_stderr(err):
                            cli.main()

        self.assertNotIn('ignores piped stdin', err.getvalue())
        engine.run_agent.assert_called_once()
