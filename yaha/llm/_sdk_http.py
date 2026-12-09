# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

"""The HTTP stack the INSTALLED OpenAI SDK actually speaks.

openai 3.x replaced its transport: ``openai-3.66.0.dist-info/METADATA`` declares
``Requires-Dist: httpx2<3,>=2.12.0`` and no ``httpx`` at all, and
``openai/_base_client.py`` starts with ``import httpx2``.  A ``Timeout`` built
from the unrelated ``httpx`` package is then a foreign type and the SDK refuses
to build a client at all - before any request is made:

    TypeError: Invalid timeout: expected a number, `None`, a tuple or
    `httpx2.Timeout`, got <class 'httpx.Timeout'>.

(``httpx2/_config.py`` raises it during ``OpenAI(...)`` construction, and the
half-built object then also trips ``AttributeError: ... no attribute '_state'``
in ``__del__``, which is what makes the report look unrelated to timeouts.)

openai 2.x uses ``httpx`` itself.  Rather than guess from a version string, ask
the SDK which module it imported, so the Timeout we hand it is always its own
type on both lineages.
"""


def sdk_http_module():
    """Return the httpx-shaped module the installed OpenAI SDK imported."""
    try:
        from openai._base_client import httpx2 as module   # openai >= 3
        return module
    except ImportError:
        pass
    try:
        from openai._base_client import httpx as module    # openai < 3
        return module
    except ImportError:
        pass
    # The SDK moved its module again: fall back to whichever fork is present.
    try:
        import httpx2 as module
        return module
    except ImportError:
        import httpx as module
        return module


def request_timeout():
    """Per-socket request timeout, built from the SDK's own HTTP lineage.

    The OpenAI SDK default read timeout is 600s, so a silently stalled stream
    freezes a run for ten minutes per attempt.  With streaming the read timeout
    applies per socket read (per chunk), so a model that keeps emitting tokens
    never trips it while a dead connection fails fast enough for yaha's own
    retry loop to take over.
    """
    module = sdk_http_module()
    return module.Timeout(connect=10.0, read=120.0, write=60.0, pool=10.0)
