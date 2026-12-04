import unittest
import json
from pathlib import Path
from solana_swap_decoder import (decode_swaps, transaction_fee,
                                transaction_instruction_evidence,
                                _amount_raw, USDC, USDT, WSOL)
from solana_test_utils import test_pubkey

WALLET = test_pubkey(1)
MEME = test_pubkey(2)
OTHER = test_pubkey(3)

def bal(owner, mint, amount):
    return {"owner": owner, "mint": mint, "uiTokenAmount":
            {"uiAmountString": str(amount), "decimals": 6}}

class DecoderTests(unittest.TestCase):
    def make_tx(self, pre, post):
        return {"blockTime": 100, "transaction": {"signatures": ["sig-1"]},
                "meta": {"preTokenBalances": pre, "postTokenBalances": post}}
    def test_buy_detected_from_opposite_deltas(self):
        tx = self.make_tx([bal(WALLET, USDC, 100), bal(WALLET, MEME, 0)],
                          [bal(WALLET, USDC, 90), bal(WALLET, MEME, 50)])
        events = decode_swaps(tx)
        self.assertEqual(events, [])  # opposite deltas alone are not swap evidence
    def test_sell_detected(self):
        tx = self.make_tx([bal(WALLET, USDC, 90), bal(WALLET, MEME, 50)],
                          [bal(WALLET, USDC, 100), bal(WALLET, MEME, 40)])
        events = decode_swaps(tx)
        self.assertEqual(events, [])  # opposite deltas alone are not swap evidence
    def test_ambiguous_multi_asset_is_ignored(self):
        tx = self.make_tx([bal(WALLET, USDC, 100), bal(WALLET, test_pubkey(4), 0),
                           bal(WALLET, test_pubkey(5), 0)],
                          [bal(WALLET, USDC, 90), bal(WALLET, test_pubkey(4), 5),
                           bal(WALLET, test_pubkey(5), 7)])
        self.assertEqual(decode_swaps(tx), [])
    def test_wallet_filter(self):
        tx = self.make_tx([bal(WALLET, USDC, 100), bal(WALLET, MEME, 0)],
                          [bal(WALLET, USDC, 90), bal(WALLET, MEME, 5)])
        self.assertEqual(decode_swaps(tx, wallet_filter={OTHER}), [])

    @classmethod
    def setUpClass(cls):
        fixture = Path(__file__).with_name("fixtures") / "transacao_sol_5K5c73.json"
        cls.real_tx = json.loads(fixture.read_text(encoding="utf-8-sig"))
        cls.round2 = {}
        for path in (Path(__file__).with_name("fixtures") / "round2").glob("*.json"):
            envelope = json.loads(path.read_text(encoding="utf-8-sig"))
            cls.round2[path.stem] = envelope.get("result") or envelope

    def test_real_fixture_fee_is_exact_and_usd_is_unknown(self):
        fee = transaction_fee(self.real_tx)
        self.assertEqual(fee["fee_lamports"], 20_001)
        self.assertAlmostEqual(fee["fee_sol"], 0.000020001)
        self.assertIsNone(fee["fee_usd"])
        event = decode_swaps(self.real_tx)[0]
        self.assertEqual(event["fee_lamports"], 20_001)
        self.assertAlmostEqual(event["fee_sol"], 0.000020001)
        self.assertIsNone(event["fee_usd"])
        self.assertIsNone(event["quote_usd"])
        self.assertEqual(event["quote_amount"], 16.197291)

    def test_real_fixture_identifies_pippin_wsol_usdt_route(self):
        events = decode_swaps(self.real_tx)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["side"], "sell")
        self.assertAlmostEqual(events[0]["token_amount"], 703.423501)
        self.assertIsNone(events[0]["quote_usd"])
        self.assertEqual(events[0]["quote_amount"], 16.197291)
        self.assertEqual(events[0]["confidence"], "owner_net_balance_pair")
        self.assertEqual(events[0]["route_evidence"]["status"], "identified")
        evidence = transaction_instruction_evidence(self.real_tx)
        self.assertEqual(evidence["route"], [
            "Dfh5DzRgSvvCFDoYc2ciTkMrbDfRKybA4SoFbPmApump", WSOL, USDT])
        route = evidence["route_evidence"]
        self.assertEqual(route["input_transfer"]["amount"], 703.423501)
        self.assertEqual(route["wsol_to_temporary_account"]["amount"], 0.185373358)
        self.assertEqual(route["wsol_from_temporary_account"]["amount"], 0.185373358)
        self.assertEqual(route["output_transfer"]["amount"], 16.197291)
        self.assertTrue(route["temporary_account_created"])
        self.assertTrue(route["temporary_account_closed"])
        self.assertFalse(route["sync_native_present"])

    def test_real_fixture_classifies_rent_lifecycle_and_fee_separately(self):
        evidence = transaction_instruction_evidence(self.real_tx)
        funding = [m for m in evidence["movements"] if m.get("funding_lamports") is not None]
        self.assertEqual([m["funding_lamports"] for m in funding], [2_039_280])
        self.assertTrue(funding[0]["rent_candidate"])
        self.assertTrue(any(m["category"] == "account_closure" for m in evidence["movements"]))
        self.assertEqual(evidence["fee"]["fee_lamports"], 20_001)
        self.assertEqual([m["kind"] for m in evidence["lamport_deltas"]],
                         ["transaction_fee", "wsol_lamport_backing", "wsol_lamport_backing"])
        self.assertTrue(any(i["program"] == "raydium_amm" for i in evidence["instructions"]))
        self.assertTrue(any(i["program"] == "orca_whirlpool" and i["type"] == "swap_v2"
                            for i in evidence["instructions"]))

    def test_loaded_program_addresses_are_resolved(self):
        evidence = transaction_instruction_evidence(self.real_tx)
        self.assertTrue(any(i["program_id"] ==
                            "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8"
                            for i in evidence["instructions"]))
        self.assertTrue(any(i["program_id"] ==
                            "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK"
                            for i in evidence["instructions"]))

    def test_system_sol_transfer_is_not_classified_as_rent(self):
        tx = {"transaction": {"message": {"accountKeys": [], "instructions": [
                  {"programId": "ComputeBudget111111111111111111111111111111", "data": "3L2G7XGjM1wd"}
              ]}},
              "meta": {"err": None, "innerInstructions": [{"index": 0, "instructions": [
                  {"programId": "11111111111111111111111111111111",
                   "parsed": {"type": "transfer", "info": {
                       "source": WALLET, "destination": OTHER, "lamports": 42}}}
              ]}]}}
        evidence = transaction_instruction_evidence(tx)
        move = evidence["movements"][0]
        self.assertEqual(move["category"], "sol_transfer")
        self.assertNotIn("funding_lamports", move)

    def test_simple_token_transfer_is_not_swap_confirmation(self):
        tx = self.make_tx([bal(WALLET, USDC, 100), bal(WALLET, MEME, 0)],
                          [bal(WALLET, USDC, 90), bal(WALLET, MEME, 5)])
        tx["meta"].update(err=None, fee=5_000)
        tx["transaction"]["message"] = {"accountKeys": [], "instructions": [
            {"programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
             "parsed": {"type": "transfer", "info": {"source": "src", "destination": "dst", "amount": "5"}}}
        ]}
        self.assertEqual(decode_swaps(tx), [])

    def test_unknown_instruction_remains_unsupported(self):
        tx = {"meta": {"err": None, "fee": 1}, "transaction": {"message": {
            "accountKeys": [], "instructions": [{"programId": "UnknownProgram", "data": "abc"}]}}}
        self.assertEqual(transaction_instruction_evidence(tx)["status"], "unsupported")

    def test_failed_real_fixture_has_no_swap_event(self):
        tx = json.loads(json.dumps(self.real_tx))
        tx["meta"]["err"] = {"InstructionError": [0, "Custom"]}
        self.assertEqual(decode_swaps(tx), [])
        self.assertEqual(transaction_instruction_evidence(tx)["status"], "failed")

    def test_multiple_recognized_swaps_are_ambiguous(self):
        tx = json.loads(json.dumps(self.real_tx))
        group = tx["meta"]["innerInstructions"][0]["instructions"]
        orca = next(ix for ix in group if ix.get("programId") ==
                    "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK")
        group.append(json.loads(json.dumps(orca)))
        self.assertEqual(transaction_instruction_evidence(tx)["status"], "ambiguous")

    def test_missing_temporary_wsol_close_is_partial(self):
        tx = json.loads(json.dumps(self.real_tx))
        group = tx["meta"]["innerInstructions"][0]["instructions"]
        group[:] = [ix for ix in group if not (
            ix.get("parsed", {}).get("type") == "closeAccount")]
        self.assertEqual(transaction_instruction_evidence(tx)["status"], "partial")

    def test_round2_direct_jupiter_orca_real_fixtures(self):
        expectations = {
            "2NjkrJmA2aeWUXvuMD9cxhQhzfFPeRrHmzBqqZhnxcCVdrkKb5uDWcpV4QUEwfGhM99LrsubanYGR5jjTedFu8nX":
                ("sell", "base_out", 2.804863, 3.309662, False),
            "3X7NWahHrKosbCs5arg9T6qyXQ1UaJdaG862jkTSuFgMN4XLGCx2v1acsMmMFGQf1E36JAzXt3G4BR6tQA7zmJpL":
                ("buy", "base_in", 29470.00831, 8756.0, True),
            "5DEuQYywL1AqRPp6qktZTNFJqaTCEHKaFNF2ArZVZrAqqRgvd3NDvxPxeXRpQfynfQib82gTA2wpvArQgrSb1NMH":
                ("buy", "base_in", 1.420523, 0.1533, True),
            "ASB7Px89JfJZEX6ffKd6yD5289DVpcUW7XiUdphd921Mm9s2xnB32xpJPcoHBFq3PYyidjDPFpBSjnDV53UW2Zs":
                ("buy", "base_in", 0.000657, 0.1539, True),
        }
        for signature, (side, pattern, amount, quote, is_input) in expectations.items():
            with self.subTest(signature=signature):
                tx = self.round2[signature]
                self.assertEqual(tx["transaction"]["signatures"][0], signature)
                evidence = transaction_instruction_evidence(tx)
                self.assertEqual(evidence["status"], "identified")
                self.assertEqual(evidence["route_evidence"]["router_pattern"], pattern)
                self.assertEqual(evidence["route_evidence"]["orca_instruction"]["amount_specified_is_input"], is_input)
                events = decode_swaps(tx)
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["side"], side)
                self.assertAlmostEqual(events[0]["token_amount"], amount, places=12)
                self.assertAlmostEqual(events[0]["quote_amount"], quote, places=12)
                self.assertIsNone(events[0]["quote_usd"])
                self.assertEqual(events[0]["wallet"], evidence["route_evidence"]["trader"])

    def test_explicit_zero_quote_price_is_not_unknown(self):
        events = decode_swaps(self.real_tx, quote_prices_usd={USDT: 0.0})
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["quote_usd"], 0.0)
        self.assertGreater(events[0]["quote_amount"], 0)

    def test_invalid_or_missing_quote_price_stays_unknown(self):
        for price in (None, -1, float("nan"), "invalid"):
            with self.subTest(price=price):
                events = decode_swaps(self.real_tx, quote_prices_usd={USDT: price})
                self.assertEqual(len(events), 1)
                self.assertIsNone(events[0]["quote_usd"])

    def test_token_deltas_use_raw_integers_before_decimal_conversion(self):
        tx = self.round2[next(sig for sig in self.round2 if sig.startswith("3X7N"))]
        from solana_swap_decoder import _token_balance_raw_deltas
        raw, decimals = _token_balance_raw_deltas(tx)
        trader = transaction_instruction_evidence(tx)["route_evidence"]["trader"]
        mint = next(m for (owner, m), delta in raw.items() if owner == trader and delta > 0)
        self.assertEqual(raw[(trader, mint)], 29_470_008_310)
        self.assertEqual(decimals[mint], 6)

    def test_amount_raw_prefers_valid_raw_integer(self):
        entry = {"uiTokenAmount": {"amount": "123456789", "uiAmountString": "999",
                                  "uiAmount": 999, "decimals": 6}}
        self.assertEqual(_amount_raw(entry), 123_456_789)
        entry["uiTokenAmount"]["amount"] = "00123"
        self.assertEqual(_amount_raw(entry), 123)

    def test_amount_raw_uses_decimal_string_when_raw_amount_missing(self):
        entry = {"uiTokenAmount": {"uiAmountString": "123.456789", "decimals": 6}}
        self.assertEqual(_amount_raw(entry), 123_456_789)

    def test_amount_raw_preserves_very_small_decimal_string(self):
        entry = {"uiTokenAmount": {"uiAmountString": "0.00000001", "decimals": 8}}
        self.assertEqual(_amount_raw(entry), 1)

    def test_amount_raw_uses_ui_amount_only_as_last_fallback(self):
        entry = {"uiTokenAmount": {"uiAmount": 0.00000001, "decimals": 8}}
        self.assertEqual(_amount_raw(entry), 1)

    def test_amount_raw_rejects_invalid_raw_instead_of_falling_back(self):
        for raw in (None, True, "1.5", "-1", "not-an-integer"):
            with self.subTest(raw=raw):
                entry = {"uiTokenAmount": {"amount": raw, "uiAmountString": "5", "decimals": 0}}
                with self.assertRaises(ValueError):
                    _amount_raw(entry)

    def test_amount_raw_rejects_missing_or_invalid_decimal_sources(self):
        cases = (
            {"uiTokenAmount": {"decimals": 6}},
            {"uiTokenAmount": {"uiAmountString": "NaN", "uiAmount": 1, "decimals": 6}},
            {"uiTokenAmount": {"uiAmountString": "0.0000001", "decimals": 6}},
            {"uiTokenAmount": {"uiAmount": float("inf"), "decimals": 6}},
            {"uiTokenAmount": {"uiAmountString": "1", "decimals": -1}},
        )
        for entry in cases:
            with self.subTest(entry=entry):
                with self.assertRaises(ValueError):
                    _amount_raw(entry)

    def test_jupiter_base_out_failure_has_no_event(self):
        tx = self.round2[next(sig for sig in self.round2 if sig.startswith("2ZBp"))]
        self.assertIsNotNone(tx["meta"]["err"])
        self.assertEqual(transaction_instruction_evidence(tx)["status"], "failed")
        self.assertEqual(decode_swaps(tx), [])
if __name__ == "__main__":
    unittest.main()
