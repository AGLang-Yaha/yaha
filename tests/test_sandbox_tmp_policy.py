# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

'''Pins the macOS sandbox temp-write policy.

Why this exists: the sandbox profile allows `file-write*` only inside the
workspace root, inside the per-user temp dir (`$TMPDIR`, on macOS
`/private/var/folders/.../T`) and inside the paths listed in
`~/.yaha/security/fs_whitelist.md`.  The shared `/tmp` (a symlink to
`/private/tmp`) is deliberately NOT writable - it is a world-writable namespace
with predictable names, so it is a symlink-race and collision hazard between
agents - and every write there falls through to the blanket
`(deny file-write* (subpath "/"))`.  Users keep rediscovering this as a
mysterious `Operation not permitted`; the docs now say it plainly, and these
tests keep the policy from drifting silently.

These assertions read the generated PROFILE STRING, so they need no
`sandbox-exec` and run on Linux CI as well (`platform.system` is patched).
On Linux `tempfile.gettempdir()` IS `/tmp`, which is why the /tmp-specific
assertions are macOS-guarded rather than absolute.
'''

import os
import platform
import re
import tempfile
import unittest
from unittest.mock import patch

from yaha.core.access import AccessController

_ALLOW_WRITE_SUBPATH = re.compile(r'\(allow file-write\* \(subpath "([^"]+)"\)\)')


class TestSandboxTempPolicy(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.mkdtemp(prefix="yaha_tmp_policy_")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.workspace,
                                                            ignore_errors=True))
        self.ac = AccessController(workspace_root=self.workspace, yes_for_all=True)
        # Deterministic: ignore whatever the developer really has in
        # ~/.yaha/security/fs_whitelist.md.
        self.ac.fs_whitelist = set()

    def _profile(self, system="Darwin"):
        with patch("platform.system", return_value=system):
            return self.ac.get_sandbox_command("echo hi")

    def _allow_subpaths(self, profile):
        return _ALLOW_WRITE_SUBPATH.findall(profile)

    def test_blanket_write_deny_present(self):
        '''Writes are deny-by-default; every allow below is an exception.'''
        profile = self._profile()
        self.assertIn('(deny file-write* (subpath "/"))', profile)

    def test_allows_only_workspace_and_per_user_tempdir(self):
        '''Without a whitelist: workspace (+ its two agent-owned areas) and $TMPDIR.'''
        profile = self._profile()
        allowed = set(self._allow_subpaths(profile))
        yaha_dir = os.path.join(self.workspace, ".yaha")
        self.assertEqual(allowed, {
            os.path.realpath(self.workspace),
            os.path.realpath(tempfile.gettempdir()),
            # The two agent-owned re-allows documented in get_sandbox_command().
            os.path.realpath(os.path.join(yaha_dir, "memory")),
            os.path.realpath(os.path.join(yaha_dir, "ext")),
        })

    def test_whitelist_entry_becomes_a_write_allow(self):
        '''The documented opt-in: one line in fs_whitelist.md opens a path.'''
        self.ac.fs_whitelist = {"/private/tmp"}
        allowed = set(self._allow_subpaths(self._profile()))
        self.assertIn("/private/tmp", allowed)

    @unittest.skipUnless(platform.system() == "Darwin",
                         "the shared-/tmp split is a macOS layout fact")
    def test_shared_tmp_is_not_writable_on_macos(self):
        '''$TMPDIR is allowed; /tmp (-> /private/tmp) must not be.'''
        allowed = set(self._allow_subpaths(self._profile()))
        self.assertNotIn("/tmp", allowed)
        self.assertNotIn("/private/tmp", allowed)
        self.assertFalse([path for path in allowed
                          if path.startswith("/private/tmp/")],
                         "no /tmp descendant may be writable by default")
        # The reason it is refused rather than merely absent from this list.
        self.assertIn('(deny file-write* (subpath "/"))', self._profile())

    def test_non_darwin_returns_cmdline_unchanged(self):
        '''sandbox-exec is macOS only; elsewhere the command runs as given.'''
        self.assertEqual(self._profile(system="Linux"), "echo hi")


if __name__ == "__main__":
    unittest.main()