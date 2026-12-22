import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import price_monitor_mcp as m


class Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()
        self.api = m.build(self.root)

    async def call(self, tool, **args):
        result = await self.api.call_tool(tool, args)
        self.assertFalse(result.is_error)
        return json.loads(result.content[0].text)

    async def observe(self, sample, **changes):
        args = dict(watch="fixture", sample=sample, currency="EUR", amount="4.20",
                    available=True, target="4.20", direction="at_most")
        args.update(changes)
        return await self.call("observe", **args)

    async def test_catalog(self):
        self.assertEqual({t.name for t in await self.api.list_tools()}, {"observe","history","spot"})

    async def test_persist_and_deduplicate(self):
        self.assertTrue((await self.observe("a"))["alert"])
        self.api = m.build(self.root)
        self.assertFalse((await self.observe("a"))["alert"])
        self.assertFalse((await self.observe("b"))["alert"])
        self.assertFalse((await self.observe("c",available=False))["alert"])
        self.assertTrue((await self.observe("d"))["alert"])
        self.assertEqual(len((await self.call("history",watch="fixture"))["samples"]), 4)

    async def test_bad_inputs(self):
        for change in [{"amount":"NaN"},{"amount":"-1"},{"watch":"../bad"},{"currency":"aa"}]:
            self.assertEqual((await self.observe("a", **change))["status"],"rejected")

    async def test_reject_contract_changes(self):
        await self.observe("x")
        for change in [{"target":"5"},{"amount":"8"},{"currency":"USD"},{"direction":"at_least"}]:
            self.assertEqual((await self.observe("x", **change))["status"],"rejected")

    async def test_reverse(self):
        self.assertTrue((await self.observe("x",direction="at_least",amount="4.21"))["alert"])
        self.assertFalse((await self.observe("y",direction="at_least",amount="4.19"))["matched"])

    async def test_invalid_pair(self):
        with patch.object(m.httpx,"Client") as client:
            self.assertEqual(await self.call("spot", pair="https://invalid.example/"), {"status":"unavailable"})
            client.assert_not_called()

    async def test_world_readable(self):
        self.root.chmod(0o755)
        self.assertEqual((await self.observe("a"))["status"],"rejected")
