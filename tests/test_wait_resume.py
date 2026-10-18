# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

"""Issue #2: a wait must not restart the stage's bookkeeping."""
import unittest

from yaha.core import agent as agent_module
from yaha.core.agent import Agent
from yaha.core.runtime import AgentRuntime


def _bare_agent():
    agent = object.__new__(Agent)
    agent._stage_peak_ratio = 0.0
    agent._stage_resume = None
    return agent


class StageProgressSnapshotTests(unittest.TestCase):
    def test_remember_then_take_round_trips_and_clears(self):
        agent = _bare_agent()
        agent._stage_peak_ratio = 0.42

        agent._remember_stage_progress('Build', 7, {'edit_file'}, 3, 2)
        snapshot = agent._take_stage_progress('Build', 7)

        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot['stage'], 'Build')
        self.assertEqual(snapshot['turn'], 7)
        self.assertEqual(snapshot['tools_called'], {'edit_file'})
        self.assertEqual(snapshot['stage_turn'], 3)
        self.assertEqual(snapshot['claim_bounces'], 2)
        self.assertAlmostEqual(snapshot['peak'], 0.42)
        self.assertIsNone(agent._stage_resume, 'the snapshot is one-shot')

    def test_take_is_one_shot(self):
        agent = _bare_agent()
        agent._remember_stage_progress('Build', 7, set(), 0, 0)

        self.assertIsNotNone(agent._take_stage_progress('Build', 7))
        self.assertIsNone(agent._take_stage_progress('Build', 7))

    def test_take_without_a_snapshot_is_none(self):
        self.assertIsNone(_bare_agent()._take_stage_progress('Build', 1))

    def test_a_different_stage_does_not_consume_the_snapshot(self):
        agent = _bare_agent()
        agent._remember_stage_progress('Build', 7, {'finish'}, 1, 0)

        self.assertIsNone(agent._take_stage_progress('Review', 7))
        self.assertIsNotNone(agent._stage_resume,
                             'a foreign stage must leave it alone')
        self.assertIsNotNone(agent._take_stage_progress('Build', 7))

    def test_a_different_turn_does_not_consume_the_snapshot(self):
        agent = _bare_agent()
        agent._remember_stage_progress('Build', 7, {'finish'}, 1, 0)

        self.assertIsNone(agent._take_stage_progress('Build', 8))
        self.assertIsNotNone(agent._take_stage_progress('Build', 7))

    def test_required_tool_survives_the_wait(self):
        agent = _bare_agent()
        agent._remember_stage_progress('Build', 4, {'edit_file', 'bash_tool'}, 2, 0)

        snapshot = agent._take_stage_progress('Build', 4)

        self.assertIn('edit_file', snapshot['tools_called'])
        self.assertIn('bash_tool', snapshot['tools_called'])

    def test_tools_called_is_copied_not_shared(self):
        agent = _bare_agent()
        live = {'edit_file'}
        agent._remember_stage_progress('Build', 4, live, 2, 0)
        live.add('finish')

        snapshot = agent._take_stage_progress('Build', 4)

        self.assertNotIn('finish', snapshot['tools_called'],
                         'the snapshot must be a copy of the live set')

    def test_zero_initial_state_still_round_trips(self):
        agent = _bare_agent()
        agent._remember_stage_progress('Build', 0, set(), 0, 0)

        snapshot = agent._take_stage_progress('Build', 0)

        self.assertEqual(snapshot['stage_turn'], 0)
        self.assertEqual(snapshot['claim_bounces'], 0)
        self.assertEqual(snapshot['tools_called'], set())


class LoopEntryWiringTests(unittest.TestCase):
    """The loop entry must honour the snapshot and must not while compressing."""

    def test_entry_consults_compressing_before_taking_the_snapshot(self):
        import inspect

        source = inspect.getsource(Agent._run_react_loop)
        gate = source.index('if not self._compressing:')
        take = source.index('_take_stage_progress')
        self.assertLess(gate, take,
                        'the resume must be gated by _compressing')

    def test_entry_raises_the_peak_instead_of_resetting_it(self):
        import inspect

        source = inspect.getsource(Agent._run_react_loop)
        self.assertIn('max(self._stage_peak_ratio', source)

    def test_every_wait_return_snapshots_first(self):
        import inspect

        source = inspect.getsource(Agent._run_react_loop).splitlines()
        returns = [i for i, line in enumerate(source) if 'WAIT:%s:%s' in line]
        self.assertEqual(len(returns), 3, 'expected three WAIT returns')
        for site in returns:
            self.assertIn('_remember_stage_progress', source[site - 1],
                          'the WAIT return at relative line %d has no snapshot'
                          % (site + 1))


class DetachedHandlerTests(unittest.TestCase):
    """Issue #3: a compression handler must never be able to park."""

    def _wait_agent(self, runtime=None, compressing=False):
        agent = object.__new__(Agent)
        agent.runtime = runtime
        agent._pending_wait = None
        agent._compressing = compressing
        return agent

    def test_latched_event_is_refused_while_compressing(self):
        runtime = AgentRuntime()
        runtime.set_event('go')
        agent = self._wait_agent(runtime=runtime, compressing=True)

        result = agent.wait_tool('go', timeout=5)

        self.assertIn('unavailable inside a detached compression handler', result)
        self.assertIsNone(agent._pending_wait)
        self.assertTrue(runtime.event_is_set('go'),
                        'the refused call leaves the latch alone')

    def test_a_runtime_wait_is_refused_while_compressing(self):
        agent = self._wait_agent(runtime=AgentRuntime(), compressing=True)

        result = agent.wait_tool('go', timeout=1)

        self.assertIn('unavailable inside a detached compression handler', result)
        self.assertIsNone(agent._pending_wait, 'no snapshot may be left behind')

    def test_a_normal_wait_is_unaffected(self):
        runtime = AgentRuntime()
        runtime.set_event('go')
        agent = self._wait_agent(runtime=runtime, compressing=False)

        result = agent.wait_tool('go', timeout=5)

        self.assertEqual(result, "event 'go' fired (already latched).")

    def test_both_detached_handlers_report_a_park_attempt(self):
        import inspect
        text = inspect.getsource(agent_module)

        self.assertEqual(text.count('detached handlers cannot'), 2,
                         'both the Snap and the L2 site must report a park')


if __name__ == '__main__':
    unittest.main()