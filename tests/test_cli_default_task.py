# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

'''Regression tests for the CLI default-task feature.

Multi-round agents are the norm now: the instruction is fed interactively, so a
command-line task is often absent (and a stale one recorded in memory is worse
than none).  A missing task used to be fatal:

    Error: No task prompt provided.
    (usage spam)
    exit 1

Now the CLI injects DEFAULT_TASK_INSTRUCTION and carries on, so the agent can
collect the real instruction itself (ask_user).  Whitespace-only counts as
missing; an explicit positional prompt, a piped prompt and -F/--file all still
win; and an unknown agent class is still reported first.

In-process on purpose: yaha-harness is pip-installed editable against the MAIN
repo, so a subprocess test would not prove THIS worktree.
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


class _TtyStdin:
    '''An interactive stdin: nothing may be read from it.'''

    def isatty(self):
        return True

    def read(self, *_args, **_kwargs):
        raise AssertionError("cli read stdin for an interactive (TTY) run")


class _PipeStdin:
    '''A piped (non-TTY) stdin that carries a real prompt.'''

    def __init__(self, data):
        self.data = data
        self.reads = 0

    def isatty(self):
        return False

    def read(self, *_args, **_kwargs):
        self.reads += 1
        return self.data


class TestCLIDefaultTask(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.mkdtemp(prefix="yaha_cli_default_")
        yaha_dir = os.path.join(self.workspace, ".yaha")
        for sub in ("memory", "ext", "logs"):
            os.makedirs(os.path.join(yaha_dir, sub))
        with open(os.path.join(yaha_dir, "AgentClass.md"), "w", encoding="utf-8") as f:
            f.write("## BaseAgent\n- **Code:** Baa\n- **Model:** DefaultModel\n"
                    "- **System Prompt:** Worker prompt\n### Toolset\n")
        self.original_cwd = os.getcwd()

    def tearDown(self):
        os.chdir(self.original_cwd)
        shutil.rmtree(self.workspace, ignore_errors=True)

    def _run(self, argv, stdin_obj=None, expect_exit=False):
        stdin_obj = stdin_obj if stdin_obj is not None else _TtyStdin()
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.argv", ["run-yaha"] + argv):
            with patch("sys.stdin", stdin_obj):
                with redirect_stdout(out):
                    with redirect_stderr(err):
                        if expect_exit:
                            with self.assertRaises(SystemExit):
                                cli.main()
                        else:
                            cli.main()
        return out.getvalue(), err.getvalue()

    def _mock_engine(self, mock_engine_cls, resolve_name="BaseAgent"):
        engine = MagicMock()
        mock_engine_cls.return_value = engine
        engine.resolve_agent_class.return_value = (
            None if resolve_name is None else SimpleNamespace(name=resolve_name))
        engine.run_agent.return_value = "done"
        engine.get_token_usage_report.return_value = ""
        return engine

    @patch("yaha.cli.check_and_trigger_sleep")
    @patch("yaha.cli.commit_ext_changes")
    @patch("yaha.cli.commit_memory_changes")
    @patch("yaha.cli.YAHAEngine")
    def test_bare_run_injects_default_instruction(self, mock_engine_cls,
                                                  _mock_mem, _mock_ext,
                                                  _mock_sleep):
        '''`yaha -a BaseAgent` with no task runs the greeting, not an error.'''
        engine = self._mock_engine(mock_engine_cls)

        out, err = self._run(["-w", self.workspace, "-a", "BaseAgent"])

        engine.run_agent.assert_called_once()
        self.assertEqual(engine.run_agent.call_args[0][1],
                         cli.DEFAULT_TASK_INSTRUCTION)
        self.assertNotIn("Error: No task prompt provided", out)
        self.assertNotIn("usage:", out)
        self.assertIn("default greeting instruction", err)

    @patch("yaha.cli.check_and_trigger_sleep")
    @patch("yaha.cli.commit_ext_changes")
    @patch("yaha.cli.commit_memory_changes")
    @patch("yaha.cli.YAHAEngine")
    def test_explicit_prompt_is_not_overridden(self, mock_engine_cls,
                                               _mock_mem, _mock_ext,
                                               _mock_sleep):
        engine = self._mock_engine(mock_engine_cls)

        out, err = self._run(["-w", self.workspace, "-a", "BaseAgent",
                              "Do a task"])

        self.assertEqual(engine.run_agent.call_args[0][1], "Do a task")
        self.assertNotIn(cli.DEFAULT_TASK_INSTRUCTION,
                         engine.run_agent.call_args[0][1])
        self.assertNotIn("default greeting instruction", err)

    @patch("yaha.cli.check_and_trigger_sleep")
    @patch("yaha.cli.commit_ext_changes")
    @patch("yaha.cli.commit_memory_changes")
    @patch("yaha.cli.YAHAEngine")
    def test_whitespace_prompt_counts_as_missing(self, mock_engine_cls,
                                                 _mock_mem, _mock_ext,
                                                 _mock_sleep):
        '''A stray `yaha "   "` is a missing task, not a blank task.'''
        engine = self._mock_engine(mock_engine_cls)

        _out, err = self._run(["-w", self.workspace, "-a", "BaseAgent", "   "])

        self.assertEqual(engine.run_agent.call_args[0][1],
                         cli.DEFAULT_TASK_INSTRUCTION)
        self.assertIn("default greeting instruction", err)

    @patch("yaha.cli.check_and_trigger_sleep")
    @patch("yaha.cli.commit_ext_changes")
    @patch("yaha.cli.commit_memory_changes")
    @patch("yaha.cli.YAHAEngine")
    def test_stdin_prompt_is_not_overridden(self, mock_engine_cls,
                                            _mock_mem, _mock_ext, _mock_sleep):
        '''`echo task | yaha` still uses the piped task.'''
        engine = self._mock_engine(mock_engine_cls)
        stdin = _PipeStdin("piped task\n")

        _out, err = self._run(["-w", self.workspace, "-a", "BaseAgent"], stdin)

        self.assertEqual(stdin.reads, 1)
        self.assertEqual(engine.run_agent.call_args[0][1], "piped task")
        self.assertNotIn("default greeting instruction", err)

    @patch("yaha.cli.check_and_trigger_sleep")
    @patch("yaha.cli.commit_ext_changes")
    @patch("yaha.cli.commit_memory_changes")
    @patch("yaha.cli.YAHAEngine")
    def test_file_prompt_is_not_overridden(self, mock_engine_cls,
                                           _mock_mem, _mock_ext, _mock_sleep):
        '''`-F task.md` alone is a task, not a greeting.'''
        engine = self._mock_engine(mock_engine_cls)
        task_file = os.path.join(self.workspace, "task.md")
        with open(task_file, "w", encoding="utf-8") as f:
            f.write("task from file")

        _out, err = self._run(["-w", self.workspace, "-a", "BaseAgent",
                               "-F", task_file])

        self.assertEqual(engine.run_agent.call_args[0][1], "task from file")
        self.assertNotIn("default greeting instruction", err)

    @patch("yaha.cli.check_and_trigger_sleep")
    @patch("yaha.cli.commit_ext_changes")
    @patch("yaha.cli.commit_memory_changes")
    @patch("yaha.cli.YAHAEngine")
    def test_unknown_class_still_errors(self, mock_engine_cls,
                                        _mock_mem, _mock_ext, _mock_sleep):
        '''The greeting default must not mask an unknown agent class.'''
        engine = self._mock_engine(mock_engine_cls, resolve_name=None)

        out, _err = self._run(["-w", self.workspace, "-a", "NoSuchAgent"],
                              expect_exit=True)

        self.assertIn("Unknown agent class", out)
        engine.run_agent.assert_not_called()

    @patch("yaha.cli.check_and_trigger_sleep")
    @patch("yaha.cli.commit_ext_changes")
    @patch("yaha.cli.commit_memory_changes")
    @patch("yaha.cli.YAHAEngine")
    def test_default_prompt_commit_label(self, mock_engine_cls,
                                         mock_mem, mock_ext, _mock_sleep):
        '''A greeting run must not title memory history with a task nobody gave.'''
        self._mock_engine(mock_engine_cls)

        self._run(["-w", self.workspace, "-a", "BaseAgent"])

        mock_mem.assert_called_once_with(".", cli.DEFAULT_COMMIT_LABEL)
        mock_ext.assert_called_once_with(".", cli.DEFAULT_COMMIT_LABEL)

        mock_mem.reset_mock()
        mock_ext.reset_mock()

        self._run(["-w", self.workspace, "-a", "BaseAgent", "Real task"])

        mock_mem.assert_called_once_with(".", "Real task")
        mock_ext.assert_called_once_with(".", "Real task")


if __name__ == "__main__":
    unittest.main()