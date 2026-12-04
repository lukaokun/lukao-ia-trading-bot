import json
import tempfile
import unittest
from pathlib import Path
from smart_money_pipeline import SmartMoneyPipeline
from solana_swap_decoder import USDC, USDT
from solana_test_utils import test_pubkey


FIXTURES = Path(__file__).with_name("fixtures")
PIPPIN = json.loads((FIXTURES / "transacao_sol_5K5c73.json").read_text(encoding="utf-8-sig"))
PIPPIN = PIPPIN.get("result") or PIPPIN
FAILED = json.loads((FIXTURES / "round2" /
    "2ZBp8Dvgf8WXDHWkCFSDd6vR3F12XEJe71rK8yU2Whwf7YLUEfAThVtfu8vnneJg724CJsTuS72DWs11mFvQfMd9.json"
).read_text(encoding="utf-8-sig"))["result"]


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pipeline = SmartMoneyPipeline(str(Path(self.tmp.name) / "ledger.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_unknown_fee_and_price_preserve_valid_swap(self):
        events = self.pipeline.ingest_transaction(PIPPIN)
        self.assertEqual(len(events), 1)
        self.assertIsNone(events[0]["fee_usd"])
        self.assertIsNone(events[0]["quote_usd"])
        self.assertEqual(events[0]["quote_amount"], 16.197291)
        report = self.pipeline.wallet_report(events[0]["wallet"])
        self.assertEqual(report["swaps_confirmados"], 1)
        self.assertEqual(report["swaps_sem_preco_usd"], 1)
        self.assertEqual(report["swaps_sem_taxa_usd"], 1)
        with self.pipeline.tracker._db() as db:
            row = db.execute("SELECT quote_usd,fee_usd,quote_amount,quote_mint FROM swaps").fetchone()
        self.assertEqual(row, (None, None, 16.197291, USDT))

    def test_duplicate_pipeline_ingestion_does_not_duplicate_event(self):
        first = self.pipeline.ingest_transaction(PIPPIN)
        second = self.pipeline.ingest_transaction(PIPPIN)
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])
        with self.pipeline.tracker._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM swaps").fetchone()[0], 1)

    def test_zero_quote_price_is_stored_distinct_from_unknown(self):
        # Zero is an explicit test input, not a claim about historical market price.
        events = self.pipeline.ingest_transaction(PIPPIN, quote_prices_usd={USDT: 0.0})
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["quote_usd"], 0.0)
        self.assertIsNone(events[0]["fee_usd"])
        with self.pipeline.tracker._db() as db:
            row = db.execute("SELECT quote_usd,fee_usd FROM swaps").fetchone()
        self.assertEqual(row, (0.0, None))

    def test_failed_transaction_is_audited_without_swaps(self):
        self.assertEqual(self.pipeline.ingest_transaction(FAILED), [])
        sig = FAILED["transaction"]["signatures"][0]
        audit = self.pipeline.tracker.get_transaction_audit(sig)
        self.assertEqual(audit["status"], "failed")
        self.assertIsNotNone(audit["raw_tx"]["meta"]["err"])
        with self.pipeline.tracker._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM swaps").fetchone()[0], 0)

    def test_unsupported_transaction_is_saved_and_can_be_reprocessed(self):
        tx = json.loads(json.dumps(PIPPIN))
        sig = tx["transaction"]["signatures"][0]
        self.pipeline.tracker.record_transaction_status(
            signature=sig, status="obtained_unsupported", raw_tx=tx,
            reason="unsupported by previous decoder")
        result = self.pipeline.reprocess_transaction(sig)
        self.assertEqual(len(result), 1)
        self.assertEqual(self.pipeline.reprocess_transaction(sig), [])
        audit = self.pipeline.tracker.get_transaction_audit(sig)
        self.assertEqual(audit["status"], "obtained_decoded")
        self.assertEqual(audit["attempts"], 3)

    def test_obtained_unsupported_transaction_is_identified_and_saved(self):
        tx = {
            "blockTime": 1000,
            "transaction": {"signatures": ["unsupported-sig"], "message": {
                "accountKeys": [],
                "instructions": [{"programId": "UnknownProgram", "data": "abc"}] }},
            "meta": {"err": None, "preTokenBalances": [], "postTokenBalances": []}
        }
        self.assertEqual(self.pipeline.ingest_transaction(tx), [])
        audit = self.pipeline.tracker.get_transaction_audit("unsupported-sig")
        self.assertEqual(audit["status"], "obtained_unsupported")
        self.assertEqual(audit["raw_tx"], tx)
        self.assertTrue(audit["reason"])

    def test_unavailable_transaction_can_be_reprocessed_when_rpc_returns_it(self):
        from solana_swap_decoder import decode_swaps
        wallet = decode_swaps(PIPPIN)[0]["wallet"]
        sig = PIPPIN["transaction"]["signatures"][0]
        self.pipeline.record_unavailable(signature=sig, wallet=wallet,
                                         reason="RPC devolveu null", rpc_endpoint="public-rpc")
        audit = self.pipeline.tracker.get_transaction_audit(sig, wallet)
        self.assertEqual(audit["status"], "unavailable")
        result = self.pipeline.ingest_transaction(
            PIPPIN, wallet_filter={wallet}, signature=sig, rpc_endpoint="public-rpc")
        self.assertEqual(len(result), 1)
        audit = self.pipeline.tracker.get_transaction_audit(sig, wallet)
        self.assertEqual(audit["status"], "obtained_decoded")
        self.assertIsNotNone(audit["raw_tx"])
        self.assertEqual(audit["attempts"], 2)

    def test_invalid_transaction_data_is_audited_and_rejected(self):
        tx = json.loads(json.dumps(PIPPIN))
        sig = tx["transaction"]["signatures"][0]
        tx["meta"]["preTokenBalances"][0]["uiTokenAmount"]["amount"] = "not-an-integer"
        self.assertEqual(self.pipeline.ingest_transaction(tx), [])
        audit = self.pipeline.tracker.get_transaction_audit(sig)
        self.assertEqual(audit["status"], "rejected_invalid")
        self.assertIn("amount", audit["reason"])
        self.assertEqual(audit["raw_tx"]["meta"]["preTokenBalances"][0]["uiTokenAmount"]["amount"],
                         "not-an-integer")

    def test_ambiguous_or_missing_signature_is_audited_as_invalid(self):
        tx = json.loads(json.dumps(PIPPIN))
        tx["transaction"]["signatures"] = []
        self.assertEqual(self.pipeline.ingest_transaction(tx), [])
        audit = self.pipeline.tracker.get_transaction_audit(None)
        self.assertIsNone(audit)
        with self.pipeline.tracker._db() as db:
            row = db.execute("SELECT status,raw_json FROM transaction_audit WHERE signature IS NULL").fetchone()
        self.assertEqual(row[0], "rejected_invalid")
        self.assertIsNotNone(row[1])


if __name__ == "__main__":
    unittest.main()
