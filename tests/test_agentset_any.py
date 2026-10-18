# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

"""`Agentset: ANY` removes the spawn-authorization constraint.

ANY bypasses only the membership check: unknown classes still fail to resolve,
and the toolset privilege cap still applies.
"""
import shutil
import tempfile
import unittest
from pathlib import Path

from yaha.core.engine import YAHAEngine

HOME = Path(__file__).resolve().parent.parent
TMP = HOME / 'tmp'

FIXTURE = '''
## AnyParent
- **Inherited:** None
- **Code:** Anp
- **Model:** m
- **Toolset:**
    - bash_tool
- **Preamble:**
    > go
- **Aftermath:**
    > done

### Agentset
- ANY

## StrictParent
- **Inherited:** None
- **Code:** Stp
- **Model:** m
- **Toolset:**
    - bash_tool
- **Preamble:**
    > go
- **Aftermath:**
    > done

### Agentset
- ChildOnly

## ChildOnly
- **Inherited:** None
- **Code:** Cho
- **Model:** m
- **Toolset:**
    - bash_tool
- **Preamble:**
    > child
- **Aftermath:**
    > done

## OtherClass
- **Inherited:** None
- **Code:** Oth
- **Model:** m
- **Toolset:**
    - bash_tool
- **Preamble:**
    > other
- **Aftermath:**
    > done

## BroadChild
- **Inherited:** None
- **Code:** Brd
- **Model:** m
- **Toolset:**
    - bash_tool
    - read_file
- **Preamble:**
    > broad
- **Aftermath:**
    > done

## AnyInheritor
- **Inherited:** AnyParent
- **Code:** Ain
- **Preamble:**
    > inheritor
- **Aftermath:**
    > done

### Agentset
- **Inherited:** All
'''


def _make_engine():
    TMP.mkdir(parents=True, exist_ok=True)
    ws = Path(tempfile.mkdtemp(prefix='yaha_any_', dir=str(TMP)))
    yh = ws / '.yaha'
    yh.mkdir(parents=True)
    for sub in ('memory', 'ext', 'logs'):
        (yh / sub).mkdir()
    (yh / 'tool-schema.md').write_text('[]')
    (yh / 'AgentClass.md').write_text(FIXTURE)
    (yh / 'Model.md').write_text('')
    return YAHAEngine(workspace_dir=str(ws)), ws


class AgentsetAnyTests(unittest.TestCase):
    def setUp(self):
        self.engine, self.ws = _make_engine()

    def tearDown(self):
        shutil.rmtree(self.ws, ignore_errors=True)

    def _agent(self, class_name):
        return self.engine._make_agent(
            self.engine.agent_classes[class_name], caller_id=None, recursion_depth=0)

    def test_any_allows_any_existing_class_and_code(self):
        cfg = self.engine.agent_classes['AnyParent']
        self.assertIn('ANY', cfg.agentset)
        self.assertTrue(self.engine._agentset_allows(cfg, 'OtherClass'))
        self.assertTrue(self.engine._agentset_allows(cfg, 'Oth'))
        self.assertTrue(self.engine._agentset_allows(cfg, 'AnyParent'))

    def test_strict_parent_only_allows_listed_classes(self):
        cfg = self.engine.agent_classes['StrictParent']
        self.assertTrue(self.engine._agentset_allows(cfg, 'ChildOnly'))
        self.assertTrue(self.engine._agentset_allows(cfg, 'Cho'))
        self.assertTrue(self.engine._agentset_allows(cfg, 'StrictParent'))
        self.assertFalse(self.engine._agentset_allows(cfg, 'OtherClass'))
        self.assertFalse(self.engine._agentset_allows(cfg, 'Oth'))

    def test_class_is_authorized_honours_any(self):
        any_cfg = self.engine.agent_classes['AnyParent']
        strict_cfg = self.engine.agent_classes['StrictParent']
        other_cfg = self.engine.agent_classes['OtherClass']
        self.assertTrue(self.engine._class_is_authorized(any_cfg, other_cfg))
        self.assertFalse(self.engine._class_is_authorized(strict_cfg, other_cfg))

    def test_spawn_frame_respects_any(self):
        child = self._agent('AnyParent').yaha_spawn_frame('OtherClass')
        self.assertNotIsInstance(child, str, child)
        self.assertEqual(child.config.name, 'OtherClass')

        refused = self._agent('StrictParent').yaha_spawn_frame('OtherClass')
        self.assertIsInstance(refused, str)
        self.assertIn('not authorized', refused)

    def test_toolset_cap_still_applies_under_any(self):
        refused = self._agent('AnyParent').yaha_spawn_frame('BroadChild')
        self.assertIsInstance(refused, str)
        self.assertIn('unauthorized tools', refused)

    def test_unknown_class_under_any_still_fails(self):
        refused = self._agent('AnyParent').yaha_spawn_frame('NoSuchClass')
        self.assertIsInstance(refused, str)
        self.assertIn('not found', refused)

    def test_agentset_any_inherits_additively(self):
        cfg = self.engine.agent_classes['AnyInheritor']
        self.assertIn('ANY', cfg.agentset)

    def test_prompt_surface_mentions_any(self):
        prompt = self._agent('AnyParent').build_system_prompt()
        self.assertIn('ANY  (no Agentset constraint', prompt)
        strict = self._agent('StrictParent').build_system_prompt()
        self.assertIn('You can ONLY spawn sub-agents', strict)
        self.assertNotIn('no Agentset constraint', strict)


if __name__ == '__main__':
    unittest.main()