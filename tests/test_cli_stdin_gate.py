# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

'''Regression tests for the CLI stdin gate.

Bug: `yaha --list agents` hung forever when stdin was an open-but-silent pipe
(the normal shape of `producer | yaha ...` and of a spawner-inherited stdin),
because yaha/cli.py read stdin unconditionally for every non-TTY invocation and
exempted only `--compile`.  The gate is now opt-in: read-only/setup modes never
read stdin, and neither does unattended (`--force`) automation that already has
its task on argv.

These tests are in-process on purpose: `yaha-harness` is pip-installed editable
against the MAIN repo, so a subprocess test would not prove this worktree.
'''

import io
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import yaha.cli as cli


class _BlockingStdin:
    '''A non-TTY stdin that fails loudly if anything reads it.

    Standing in for the pipe in `producer | yaha --list agents`: reading it
    blocks until a writer that may never write.  Any read is therefore a bug.
    '''

    def __init__(self, data=None):
        self.data = data
        self.reads = 0

    def isatty(self):
        return False

    def read(self, *_args, **_kwargs):
        self.reads += 1
        if self.data is None:
            raise AssertionError(
                "cli read stdin for a non-interactive mode - this blocks on "
                "an open pipe")
        return self.data

    def readable(self):
        return True


class _PipeStdin:
    '''A real OS pipe standing in for `producer | yaha ...`.

    The write end is kept open and one byte is pre-written, so a non-blocking
    probe sees data pending while a blocking read would hang.
    '''

    def __init__(self):
        self.read_fd, self.write_fd = os.pipe()
        os.write(self.write_fd, b"x")
        self.reads = 0

    def isatty(self):
        return False

    def fileno(self):
        return self.read_fd

    def read(self, *_args, **_kwargs):
        self.reads += 1
        raise AssertionError("stdin was read although the data was left pending")

    def close(self):
        for fd in (self.read_fd, self.write_fd):
            try:
                os.close(fd)
            except OSError:
                pass


class TestCLIStdinGate(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.mkdtemp(prefix="yaha_cli_stdin_")
        yaha_dir = os.path.join(self.workspace, ".yaha")
        for sub in ("memory", "ext", "logs"):
            os.makedirs(os.path.join(yaha_dir, sub))
        with open(os.path.join(yaha_dir, "AgentClass.md"), "w", encoding="utf-8") as f:
            f.write("## BaseAgent\n- **Code:** Baa\n- **Model:** DefaultModel\n"
                    "- **System Prompt:** > Worker prompt\n### Toolset\n")
        self.original_cwd = os.getcwd()

    def tearDown(self):
        os.chdir(self.original_cwd)
        shutil.rmtree(self.workspace, ignore_errors=True)

    def _run_main(self, argv, stdin_obj):
        buf = io.StringIO()
        with patch("sys.argv", ["run-yaha"] + argv):
            with patch("sys.stdin", stdin_obj):
                with redirect_stdout(buf):
                    cli.main()
        return buf.getvalue()

    @patch("yaha.ui.terminal.YAHAUI")
    @patch("yaha.cli.YAHAEngine")
    def test_list_agents_never_reads_stdin(self, mock_engine_cls, mock_ui_cls):
        engine = MagicMock()
        mock_engine_cls.return_value = engine
        engine.agent_classes = {
            "BaseAgent": SimpleNamespace(code="Baa", model="DefaultModel",
                                         description="Worker")}
        stdin = _BlockingStdin()

        self._run_main(["-w", self.workspace, "--list", "agents"], stdin)

        self.assertEqual(stdin.reads, 0, "--list must never touch stdin")
        mock_ui_cls.return_value.display_list.assert_called_once()

    @patch("yaha.ui.terminal.YAHAUI")
    @patch("yaha.cli.YAHAEngine")
    def test_list_tools_never_reads_stdin(self, mock_engine_cls, mock_ui_cls):
        engine = MagicMock()
        mock_engine_cls.return_value = engine
        engine.tool_schemas = []
        stdin = _BlockingStdin()

        self._run_main(["-w", self.workspace, "--list", "tools"], stdin)

        self.assertEqual(stdin.reads, 0, "--list must never touch stdin")

    @patch("yaha.core.runtime.validate_wait_events", return_value=[])
    @patch("yaha.cli.YAHAEngine")
    def test_compile_still_skips_stdin(self, mock_engine_cls, _mock_validate):
        engine = MagicMock()
        mock_engine_cls.return_value = engine
        engine.agent_classes = {
            "BaseAgent": SimpleNamespace(code="Baa", model=None, model_name=None)}
        engine.unknown_parents = []
        engine.class_conflicts = {}
        engine.class_sources = {}
        engine.models_config = None
        stdin = _BlockingStdin()

        out = self._run_main(["-w", self.workspace, "--compile"], stdin)

        self.assertEqual(stdin.reads, 0, "--compile must never touch stdin")
        self.assertIn("Checked 1 class(es)", out)

    @patch("yaha.cli.check_and_trigger_sleep")
    @patch("yaha.cli.commit_ext_changes")
    @patch("yaha.cli.commit_memory_changes")
    @patch("yaha.cli.YAHAEngine")
    def test_run_mode_still_appends_piped_stdin(self, mock_engine_cls,
                                                _mock_mem, _mock_ext, _mock_sleep):
        engine = MagicMock()
        mock_engine_cls.return_value = engine
        engine.resolve_agent_class.return_value = SimpleNamespace(name="BaseAgent")
        engine.run_agent.return_value = "done"
        engine.get_token_usage_report.return_value = ""
        stdin = _BlockingStdin(data="extra context\n")

        self._run_main(["-w", self.workspace, "-a", "BaseAgent", "Do a task"],
                       stdin)

        self.assertEqual(stdin.reads, 1, "a piped prompt must still be consumed")
        sent_prompt = engine.run_agent.call_args[0][1]
        self.assertIn("Do a task", sent_prompt)
        self.assertIn("extra context", sent_prompt)

    @patch("yaha.cli.check_and_trigger_sleep")
    @patch("yaha.cli.commit_ext_changes")
    @patch("yaha.cli.commit_memory_changes")
    @patch("yaha.cli.YAHAEngine")
    def test_force_with_prompt_on_argv_never_reads_stdin(self, mock_engine_cls,
                                                         _mock_mem, _mock_ext,
                                                         _mock_sleep):
        '''`-y -f -o out.md "task"` under a spawner: stdin may never close.'''
        engine = MagicMock()
        mock_engine_cls.return_value = engine
        engine.resolve_agent_class.return_value = SimpleNamespace(name="BaseAgent")
        engine.run_agent.return_value = "done"
        engine.get_token_usage_report.return_value = ""
        out_file = os.path.join(self.workspace, "out.md")
        stdin = _BlockingStdin()

        self._run_main(["-w", self.workspace, "-a", "BaseAgent", "-y", "-f",
                        "-o", out_file, "Do a task"], stdin)

        self.assertEqual(stdin.reads, 0,
                         "--force with a task on argv must not block on stdin")
        engine.run_agent.assert_called_once()
        self.assertTrue(os.path.exists(out_file))

    @patch("yaha.cli.check_and_trigger_sleep")
    @patch("yaha.cli.commit_ext_changes")
    @patch("yaha.cli.commit_memory_changes")
    @patch("yaha.cli.YAHAEngine")
    def test_force_with_file_never_reads_stdin(self, mock_engine_cls,
                                               _mock_mem, _mock_ext, _mock_sleep):
        '''`-y -f -o out.md -F task.md`: the task is on the command line too.'''
        engine = MagicMock()
        mock_engine_cls.return_value = engine
        engine.resolve_agent_class.return_value = SimpleNamespace(name="BaseAgent")
        engine.run_agent.return_value = "done"
        engine.get_token_usage_report.return_value = ""
        out_file = os.path.join(self.workspace, "out.md")
        task_file = os.path.join(self.workspace, "task.md")
        with open(task_file, "w", encoding="utf-8") as f:
            f.write("task from file")
        stdin = _BlockingStdin()

        self._run_main(["-w", self.workspace, "-a", "BaseAgent", "-y", "-f",
                        "-o", out_file, "-F", task_file], stdin)

        self.assertEqual(stdin.reads, 0,
                         "--force with -F must not block on stdin")
        engine.run_agent.assert_called_once()
        # Skipping the read must not skip the -F merge.
        self.assertIn("task from file", engine.run_agent.call_args[0][1])

    @patch("yaha.cli.check_and_trigger_sleep")
    @patch("yaha.cli.commit_ext_changes")
    @patch("yaha.cli.commit_memory_changes")
    @patch("yaha.cli.YAHAEngine")
    def test_force_dropped_pipe_is_announced(self, mock_engine_cls,
                                             _mock_mem, _mock_ext, _mock_sleep):
        '''Data really waiting on stdin is dropped loudly, not silently.'''
        engine = MagicMock()
        mock_engine_cls.return_value = engine
        engine.resolve_agent_class.return_value = SimpleNamespace(name="BaseAgent")
        engine.run_agent.return_value = "done"
        engine.get_token_usage_report.return_value = ""
        out_file = os.path.join(self.workspace, "out.md")
        stdin = _PipeStdin()
        self.addCleanup(stdin.close)
        out, err = io.StringIO(), io.StringIO()

        with patch("sys.argv", ["run-yaha", "-w", self.workspace, "-a",
                                "BaseAgent", "-y", "-f", "-o", out_file,
                                "Do a task"]):
            with patch("sys.stdin", stdin):
                with redirect_stdout(out):
                    with redirect_stderr(err):
                        cli.main()

        self.assertEqual(stdin.reads, 0, "pending data must not be consumed")
        self.assertIn("ignores piped stdin", err.getvalue())
        engine.run_agent.assert_called_once()


if __name__ == "__main__":
    unittest.main()
