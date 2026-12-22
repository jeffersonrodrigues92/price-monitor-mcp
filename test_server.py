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
        self.assertEqual({t.name for t in await self.api.list_tools()}, {"observe","history","spot","current_prices","list_monitors"})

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

    async def test_spot_precision(self):
        # Reproduce the provider response without network traffic or real accounts.
        amount = '1234.123456789012345678'
        data = {"base": "ETH", "currency": "BRL", "amount": amount}
        with patch.object(m.httpx, "Client") as client:
            response = client.return_value.__enter__.return_value.stream.return_value.__enter__.return_value
            response.headers = {}
            response.iter_bytes.side_effect = lambda: [json.dumps({"data": data}).encode()]
            result = await self.call("spot", pair="ETH-BRL")
            self.assertEqual(result["amount"], amount)
            self.assertEqual(result["source"], "https://api.coinbase.com/v2/prices/ETH-BRL/spot")
            for value in ("0", "1e4", "-1", "Infinity", "NaN", "00.3", amount + "9", 12.5):
                data["amount"] = value
                self.assertEqual(await self.call("spot", pair="ETH-BRL"), {"status": "unavailable"})
            data.update(currency="USD", amount="1.99")
            self.assertEqual(await self.call("spot", pair="ETH-BRL"), {"status": "unavailable"})
            data["currency"] = "BRL"
            response.headers = {"age": "121"}
            self.assertEqual(await self.call("spot", pair="ETH-BRL"), {"status": "unavailable"})
        self.assertEqual((await self.observe("a", amount=amount))["status"], "rejected")

    async def test_live_inventory_and_partial_batch(self):
        rows = [{"pair": "ETH-USD"}, {"pair": "ETH-EUR"}]
        self.api = m.build(self.root, monitors=lambda: {"status": "ok", "monitors": rows})
        def fetch(pair):
            if pair == "ETH-USD":
                raise ValueError
            return {"amount": "2.10", "currency": "EUR", "source": "example", "retrieved_at": "time"}
        with patch.object(m, "quote", side_effect=fetch) as getter:
            self.assertEqual((await self.call("list_monitors"))["monitors"], rows)
            getter.assert_not_called()
            results = await self.call("current_prices")
            self.assertEqual(results["status"], "partial")
            self.assertEqual(results["quotes"]["ETH-USD"], {"status": "unavailable"})
            self.assertEqual(results["quotes"]["ETH-EUR"]["amount"], "2.10")
            rows.clear()
            self.assertEqual((await self.call("current_prices"))["quotes"], {})
            self.assertEqual(getter.call_count, 2)
        self.assertFalse(list(self.root.iterdir()))

    async def test_untrusted_inventory(self):
        with patch.object(m, "quote") as fetch:
            for pair in ("https://invalid.example", "ETH-USD/...", "eth-usd"):
                self.api = m.build(self.root, monitors=lambda: {"status":"ok","monitors":[{"pair":pair}]})
                self.assertEqual((await self.call("current_prices"))["status"], "unavailable")
            fetch.assert_not_called()
