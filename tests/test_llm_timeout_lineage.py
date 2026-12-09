# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

'''Regression tests: the OpenAI request timeout must come from the SDK's own
HTTP lineage.

Bug: yaha/llm/openai_compat.py and yaha/llm/deepseek.py built their timeout with
`httpx.Timeout(...)` from the standalone httpx package and handed it to
`OpenAI(timeout=...)`.  openai 3.x replaced its transport with a vendored
`httpx2` fork (METADATA: `Requires-Dist: httpx2<3,>=2.12.0`, no httpx at all),
so that object is a foreign type and the SDK refuses to build a client at all:

    TypeError: Invalid timeout: expected a number, `None`, a tuple or
    `httpx2.Timeout`, got <class 'httpx.Timeout'>.

These tests pin the invariant (the Timeout instance is the SDK's own class) and
the observable contract (an OpenAI client can be built with it, offline).
'''

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import openai
import openai._base_client as sdk_base

from yaha.llm import deepseek as deepseek_mod
from yaha.llm import openai_compat as compat_mod
from yaha.llm._sdk_http import request_timeout, sdk_http_module

_OPENAI_MAJOR = int(str(openai.__version__).split(".")[0])


def _installed_lineage():
    '''The HTTP module the installed SDK actually imported.'''
    return getattr(sdk_base, "httpx2", None) or getattr(sdk_base, "httpx", None)


class _SentinelTimeout:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


class TestSdkHttpLineage(unittest.TestCase):
    def test_timeout_matches_the_installed_sdk_lineage(self):
        expected = _installed_lineage()
        self.assertIsNotNone(expected)
        self.assertIs(sdk_http_module(), expected)
        for module in (compat_mod, deepseek_mod):
            self.assertIs(type(module._REQUEST_TIMEOUT), expected.Timeout)

    def test_sdk_lineage_beats_the_other_fork(self):
        '''A 3.x-style SDK layout wins over the plain-import fallbacks.

        Injects the `httpx2` module attribute openai 3.x exposes, simulating
        that SDK on this interpreter: the timeout must be built from it.
        '''
        sentinel = SimpleNamespace(Timeout=_SentinelTimeout)
        with patch.object(sdk_base, "httpx2", sentinel, create=True):
            self.assertIs(sdk_http_module(), sentinel)
            timeout = request_timeout()
        self.assertIs(type(timeout), _SentinelTimeout)
        self.assertEqual(timeout.kwargs["read"], 120.0)
        self.assertEqual(timeout.kwargs["connect"], 10.0)

    def test_sdk_client_accepts_our_timeout(self):
        '''The exact construction that raised TypeError on openai 3.x.

        No network: the client is only built, never used.
        '''
        client = openai.OpenAI(api_key="sk-test",
                               base_url="http://127.0.0.1:9/v1",
                               max_retries=0,
                               timeout=compat_mod._REQUEST_TIMEOUT)
        self.assertIsNotNone(client)

    def test_both_providers_construct_their_client(self):
        env = {"BD_API_KEY": "sk-test", "MOONSHOT_API_KEY": "sk-test",
               "DEEPSEEK_API_KEY": "sk-test"}
        with patch.dict(os.environ, env):
            compat_cfg = SimpleNamespace(provider="ark", model="doubao-x",
                                         base_url=None, max_tokens=16,
                                         context_size=1000, api_key=None)
            self.assertIsNotNone(compat_mod.OpenAICompatProvider(compat_cfg).client)
            deepseek_cfg = SimpleNamespace(provider="deepseek",
                                           model="deepseek-chat", base_url=None,
                                           max_tokens=16, context_size=1000,
                                           api_key=None)
            self.assertIsNotNone(deepseek_mod.DeepSeekProvider(deepseek_cfg).client)

    @unittest.skipUnless(_OPENAI_MAJOR >= 3, "openai 2.x on this interpreter")
    def test_real_openai3_accepts_our_timeout(self):
        '''Documented contract on a real 3.x install (skipped on 2.x).'''
        self.assertIs(sdk_http_module(), getattr(sdk_base, "httpx2", None))
        client = openai.OpenAI(api_key="sk-test",
                               base_url="http://127.0.0.1:9/v1",
                               max_retries=0,
                               timeout=compat_mod._REQUEST_TIMEOUT)
        self.assertIsNotNone(client)


if __name__ == "__main__":
    unittest.main()
