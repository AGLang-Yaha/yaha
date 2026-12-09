# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

"""The model-facing `load_class` tool: load a class file at runtime, then spawn it."""
import shutil
import tempfile
import unittest
from pathlib import Path

from yaha.core.agent import Agent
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
    - load_class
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
    - load_class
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
'''

EXTRA = '''
## Loaded
- **Inherited:** None
- **Code:** Ldd
- **Model:** m
- **Toolset:**
    - bash_tool
- **Preamble:**
    > loaded
- **Aftermath:**
    > done
'''


def _make_engine():
    TMP.mkdir(parents=True, exist_ok=True)
    ws = Path(tempfile.mkdtemp(prefix='yaha_load_class_', dir=str(TMP)))
    yh = ws / '.yaha'
    yh.mkdir(parents=True)
    for sub in ('memory', 'ext', 'logs'):
        (yh / sub).mkdir()
    (yh / 'tool-schema.md').write_text('[]')
    (yh / 'AgentClass.md').write_text(FIXTURE)
    (yh / 'Model.md').write_text('')
    extra = ws / 'ExtraClasses.md'
    extra.write_text(EXTRA, encoding='utf-8')
    return YAHAEngine(workspace_dir=str(ws)), ws, extra


class LoadClassToolTests(unittest.TestCase):
    def setUp(self):
        self.engine, self.ws, self.extra = _make_engine()

    def tearDown(self):
        shutil.rmtree(self.ws, ignore_errors=True)

    def _agent(self, class_name):
        return self.engine._make_agent(
            self.engine.agent_classes[class_name], caller_id=None, recursion_depth=0)

    def test_load_adds_the_class(self):
        before = set(self.engine.agent_classes)
        result = self._agent('AnyParent').load_class_tool(str(self.extra))
        self.assertIn('Loaded', result)
        self.assertIn('added: 1', result)
        self.assertIn('Loaded', self.engine.agent_classes)
        self.assertGreater(len(self.engine.agent_classes), len(before) - 1)

    def test_second_load_reports_update_not_duplicate(self):
        agent = self._agent('AnyParent')
        agent.load_class_tool(str(self.extra))
        count = len(self.engine.agent_classes)
        result = agent.load_class_tool(str(self.extra))
        self.assertEqual(len(self.engine.agent_classes), count)
        self.assertIn('added: 0', result)
        self.assertIn('Loaded', result)

    def test_missing_file_is_reported_as_text(self):
        result = self._agent('AnyParent').load_class_tool(
            str(self.ws / 'nope.md'))
        self.assertIn('not found', result)

    def test_no_loader_is_graceful(self):
        agent = self._agent('AnyParent')
        agent.yaha_load_classes = None
        result = agent.load_class_tool(str(self.extra))
        self.assertIn('not available', result)

    def test_path_outside_workspace_is_denied(self):
        result = self._agent('AnyParent').load_class_tool('/etc/hosts')
        self.assertIn('access denied', result.lower())

    def test_any_parent_can_load_then_spawn_the_new_class(self):
        agent = self._agent('AnyParent')
        agent.load_class_tool(str(self.extra))
        child = agent.yaha_spawn_frame('Loaded')
        self.assertNotIsInstance(child, str, child)
        self.assertEqual(child.config.name, 'Loaded')

    def test_strict_parent_cannot_spawn_the_loaded_class(self):
        agent = self._agent('StrictParent')
        agent.load_class_tool(str(self.extra))
        refused = agent.yaha_spawn_frame('Loaded')
        self.assertIsInstance(refused, str)
        self.assertIn('not authorized', refused)

    def test_dispatch_and_schema_fallback(self):
        agent = self._agent('AnyParent')
        self.assertIn('load_class', agent.tool_map)
        prompt = agent.build_system_prompt()
        self.assertIn('"name": "load_class"', prompt)


if __name__ == '__main__':
    unittest.main()