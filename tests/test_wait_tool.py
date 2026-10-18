# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

"""`wait_tool`: cooperative event wait with a timeout."""
import json
import time
import types
import unittest
from pathlib import Path

from yaha.core import agent as agent_module
from yaha.core.agent import (Agent, WAIT_TOOL_DESCRIPTION, _WAIT_SENTINEL,
                             _wait_result_text)
from yaha.core.runtime import AgentHandle, AgentRuntime, READY, WAITING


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


class LatchedPulseTests(unittest.TestCase):
    """A one-shot pulse that fires BEFORE the wait must not be lost."""

    def test_early_pulse_is_consumed_without_parking(self):
        runtime = AgentRuntime()
        runtime.set_event('go')            # nobody parked -> latches
        self.assertTrue(runtime.event_is_set('go'))
        agent = _bare_agent(runtime=runtime)
        started = time.monotonic()

        result = agent.wait_tool('go', timeout=5)

        self.assertIn('already latched', result)
        self.assertLess(time.monotonic() - started, 0.5, 'must not park')
        self.assertFalse(runtime.event_is_set('go'), 'latch consumed once')
        self.assertIsNone(agent._pending_wait)

    def test_early_pulse_with_timeout_reports_fired_not_timeout(self):
        runtime = AgentRuntime()
        runtime.set_event('go')
        agent = _bare_agent(runtime=runtime)

        result = agent.wait_tool('go', timeout=0.05)

        self.assertIn('already latched', result)
        self.assertNotIn('TIMEOUT', result)

    def test_step_consumes_a_pulse_that_arrived_before_the_park(self):
        runtime = AgentRuntime()
        runtime.set_event('go')
        handle = _handle('a4', ('wait', 'go', 5), None)
        runtime.pool['a4'] = handle

        runtime._step(handle)

        self.assertEqual(handle.status, READY)
        self.assertEqual(handle.wait_result, 'event')
        self.assertNotIn('go', runtime.waiting)
        self.assertFalse(runtime.event_is_set('go'))

    def test_park_then_signal_still_works(self):
        runtime = AgentRuntime()
        handle = _handle('a5', ('wait', 'go', 5), None)
        runtime.pool['a5'] = handle
        runtime._step(handle)
        self.assertEqual(handle.status, WAITING)

        runtime.set_event('go')

        self.assertEqual(handle.status, READY)
        self.assertEqual(handle.wait_result, 'event')

class WaitTextTests(unittest.TestCase):
    """Issue #5: one wording, one header, and no stale pending wait."""

    def test_latched_hit_returns_a_body_not_a_wrapped_result(self):
        runtime = AgentRuntime()
        runtime.set_event('go')
        agent = _bare_agent(runtime=runtime)

        result = agent.wait_tool('go', timeout=5)

        self.assertEqual(result, "event 'go' fired (already latched).")
        self.assertFalse(result.startswith('TOOL RESULT ('),
                         'the normal tool-result wrapper adds the header itself')

    def test_success_text_is_structured(self):
        text = _wait_result_text('go')
        self.assertTrue(text.startswith('TOOL RESULT (wait_tool):'))
        self.assertIn('- **Status**: SUCCESS', text)
        self.assertIn("- **Detail**: event 'go' fired.", text)

    def test_timeout_text_is_structured(self):
        text = _wait_result_text('go', 0.5, timed_out=True)
        self.assertTrue(text.startswith('TOOL RESULT (wait_tool):'))
        self.assertIn('- **Status**: TIMEOUT', text)
        self.assertIn("timed out after 0.5s waiting for event 'go'.", text)

    def test_tool_schema_copies_agree(self):
        schema_path = (Path(agent_module.__file__).resolve().parent.parent
                       / 'templates' / 'tool-schema.md')
        raw = schema_path.read_text(encoding='utf-8')
        body = raw.split('```json', 1)[1].split('```', 1)[0]
        tools = json.loads(body)
        published = [t for t in tools if t['name'] == 'wait_tool']
        self.assertEqual(len(published), 1, 'one wait_tool entry in the template')
        self.assertEqual(published[0]['description'], WAIT_TOOL_DESCRIPTION)

    def test_every_hook_failure_return_clears_the_pending_wait(self):
        source = Path(agent_module.__file__).read_text(encoding='utf-8')
        lines = source.splitlines()
        sites = [i for i, line in enumerate(lines)
                 if 'return self._hook_stage_failure(' in line]
        self.assertEqual(len(sites), 3, 'expected three hook-failure returns')
        for site in sites:
            self.assertEqual(lines[site - 1].strip(), 'self._pending_wait = None',
                             'hook-failure return at line %d keeps a stale '
                             'pending wait' % (site + 1))


if __name__ == '__main__':
    unittest.main()
