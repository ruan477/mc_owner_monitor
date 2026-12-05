"""Offline tests for the internal mc session bridge (identity / injection / outbound)."""
import asyncio
import importlib
import json
import os
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "mc_owner_monitor_session_offline"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT)]
sys.modules[PACKAGE] = package
S = importlib.import_module(PACKAGE + ".mc_session")
C = importlib.import_module(PACKAGE + ".channel")


class IdentityTests(unittest.TestCase):
    def test_explicit_rows(self):
        cfg = {"player_identities": ["Steve=1000000000", "  Alex =10001 ", "bad-row"], "default_identity": ""}
        mapping = S.identity_map(cfg)
        self.assertEqual(mapping["steve"], "1000000000")
        self.assertEqual(mapping["alex"], "10001")
        self.assertNotIn("*", mapping)

    def test_star_fallback(self):
        cfg = {"player_identities": ["*=1000000000"], "default_identity": ""}
        self.assertEqual(S.identity_for(cfg, "Anyone"), "1000000000")

    def test_default_identity_beats_star(self):
        cfg = {"player_identities": ["*=1"], "default_identity": "2"}
        self.assertEqual(S.identity_for(cfg, "Steve"), "2")

    def test_unmapped_falls_back_to_mc_name(self):
        cfg = {"player_identities": [], "default_identity": ""}
        self.assertEqual(S.identity_for(cfg, "Steve"), "mc:Steve")

    def test_case_insensitive(self):
        cfg = {"player_identities": ["Steve=42"], "default_identity": ""}
        self.assertEqual(S.identity_for(cfg, "STEVE"), "42")

    def test_blank_and_non_list_inputs(self):
        self.assertEqual(S.identity_map({}), {})
        self.assertEqual(S.identity_map({"player_identities": None}), {})
        self.assertEqual(S.identity_map({"player_identities": [1, None, "=x"]}), {})


class ChainTextTests(unittest.TestCase):
    class E:
        def __init__(self, text=None):
            if text is not None:
                self.text = text

    def test_joins_text_only(self):
        chain = [self.E("hi"), self.E(), self.E("there")]
        self.assertEqual(S.chain_text(chain), "hi there")

    def test_empty_inputs(self):
        self.assertEqual(S.chain_text(None), "")
        self.assertEqual(S.chain_text([]), "")

    def test_collapses_whitespace(self):
        self.assertEqual(S.chain_text([self.E("  a  b  ")]), "a b")


class SessionConstantsTests(unittest.TestCase):
    def test_sid_is_independent_mc_session(self):
        self.assertEqual(S.SID, "mc:gm:server")
        parts = S.SID.split(":")
        self.assertEqual(len(parts), 3)
        self.assertEqual(parts[0], "mc")
        self.assertEqual(parts[1], "gm")


class ChannelTests(unittest.IsolatedAsyncioTestCase):
    async def test_without_sink_is_silent(self):
        C.set_outbound_sink(None)
        await C.emit_outbound(S.SID, [])

    async def test_sink_receives_chain(self):
        got = []

        async def sink(sid, chain):
            got.append((sid, chain))

        C.set_outbound_sink(sink)
        try:
            await C.emit_outbound(S.SID, ["x"])
        finally:
            C.set_outbound_sink(None)
        self.assertEqual(got, [(S.SID, ["x"])])


class AdapterModuleTests(unittest.TestCase):
    def test_manifest_is_internal_adapter(self):
        data = json.load(io_open(ROOT / "adapter" / "manifest.json"))
        self.assertEqual(data["name"], "mc")

    def test_adapter_module_loads_or_skips(self):
        try:
            module = importlib.import_module(PACKAGE + ".adapter.adapter")
        except Exception as exc:  # framework not importable offline: probe only
            print("adapter probe skipped:", type(exc).__name__)
            return
        self.assertEqual(module.NAME, "mc")
        self.assertEqual(module.McAdapter.NAME, "mc")
        self.assertEqual(module.McIMCapability._SUPPORTED_ELEMENTS, ["text"])


class SettingsTests(unittest.TestCase):
    def test_normalizes_identity_rows_and_flag(self):
        settings = importlib.import_module(PACKAGE + ".settings")
        cfg = settings.normalize_config({
            "player_identities": ["Steve=1", "no-equals", 5, "  "],
            "mirror_to_game": "yes",
        })
        self.assertEqual(cfg["player_identities"], ["Steve=1"])
        self.assertIs(cfg["mirror_to_game"], True)
        self.assertIs(settings.DEFAULTS["mirror_to_game"], True)
        self.assertEqual(cfg["default_identity"], "")

    def test_identity_rows_survive_roundtrip(self):
        settings = importlib.import_module(PACKAGE + ".settings")
        cfg = settings.normalize_config({"player_identities": ["Steve=1", "Steve=1"]})
        self.assertEqual(cfg["player_identities"], ["Steve=1"])


def io_open(path):
    import io
    return io.open(str(path), encoding="utf-8")


if __name__ == "__main__":
    unittest.main(verbosity=2)
