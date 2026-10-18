# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

"""`wait_tool`: cooperative event wait with a timeout."""
import time
import types
import unittest
from pathlib import Path

from yaha.core.agent import Agent, _WAIT_SENTINEL
from yaha.core.runtime import AgentHandle, AgentRuntime, WAITING


def _bare_agent(runtime=None):
    agent = object.__new__(Agent)
    agent.runtime = runtime
    agent._pending_wait = None
    return agent


def _handle(name, *tokens):
    def generator():
        for token in tokens:
            yield token
    return AgentHandle(name, name, types.SimpleNamespace(), generator())


class WaitToolUnitTests(unittest.TestCase):
    def test_inactivable_event_without_a_runtime(self):
        agent = _bare_agent(runtime=None)
        started = time.monotonic()
        result = agent.wait_tool('go', timeout=5)
        self.assertIn('Inactivable event', result)
        self.assertIn('go', result)
        self.assertLess(time.monotonic() - started, 1.0)

    def test_argument_errors(self):
        agent = _bare_agent(runtime=object())
        self.assertIn('requires an event name', agent.wait_tool(''))
        self.assertIn('number of seconds', agent.wait_tool('go', timeout='soon'))
        self.assertIn('not be negative', agent.wait_tool('go', timeout=-1))

    def test_parks_through_the_sentinel(self):
        agent = _bare_agent(runtime=object())
        self.assertIs(agent.wait_tool('go', timeout=0.5), _WAIT_SENTINEL)
        self.assertEqual(agent._pending_wait['event'], 'go')
        self.assertEqual(agent._pending_wait['timeout'], 0.5)
        agent.wait_tool('go', timeout=0)
        self.assertIsNone(agent._pending_wait['timeout'])

    def test_colon_names_survive_rpartition(self):
        for event in ('a:b', 'http://127.0.0.1:9000/v1'):
            tail = '%s:%s' % (event, '')
            parsed, _sep, timeout_text = tail.rpartition(':')
            self.assertEqual(parsed, event)
            self.assertIsNone(timeout_text or None)


class RuntimeTimedWaitTests(unittest.TestCase):
    def test_timeout_releases_the_handle(self):
        runtime = AgentRuntime()
        handle = _handle('a1', ('wait', 'never', 0.05), None)
        runtime.pool['a1'] = handle
        runtime._step(handle)
        self.assertEqual(handle.status, WAITING)
        time.sleep(0.06)
        self.assertEqual(runtime._expire_wait_deadlines(), 1)
        self.assertEqual(handle.wait_result, 'timeout')

    def test_event_releases_with_the_event_reason(self):
        runtime = AgentRuntime()
        handle = _handle('a2', ('wait', 'go', 5), None)
        runtime.pool['a2'] = handle
        runtime._step(handle)
        runtime.set_event('go')
        self.assertEqual(handle.wait_result, 'event')
        self.assertIsNone(handle.wait_deadline)

    def test_untimed_waits_are_never_expired(self):
        runtime = AgentRuntime()
        handle = _handle('a3', ('wait', 'go'), None)
        runtime.pool['a3'] = handle
        runtime._step(handle)
        self.assertIsNone(handle.wait_deadline)
        self.assertEqual(runtime._expire_wait_deadlines(), 0)
        self.assertIsNone(runtime._next_wait_deadline())


if __name__ == '__main__':
    unittest.main()


class SentinelBranchCoverageTests(unittest.TestCase):
    """Pin the branch that regressed twice: EVERY tool-result site must convert
    the sentinel, otherwise a normal wait_tool call reaches the formatter as an
    object() and raises AttributeError."""

    def test_every_tool_result_site_checks_the_sentinel(self):
        root = Path(__file__).resolve().parent.parent
        source = (root / 'yaha' / 'core' / 'agent.py').read_text(encoding='utf-8')
        lines = source.splitlines()
        sites = [i for i, line in enumerate(lines)
                 if line.strip().startswith('tool_result, hook_failure, hook_ran =')]
        self.assertEqual(len(sites), 3, 'expected three tool-result sites')
        for site in sites:
            window = '\n'.join(lines[site:site + 12])
            self.assertIn('tool_result is _WAIT_SENTINEL', window,
                          'tool-result site at line %d has no sentinel check'
                          % (site + 1))
