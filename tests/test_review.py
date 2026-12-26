"""Regression cases for the submission candidate. No provider network access."""
import json
import os
import unittest
from unittest.mock import patch

from tests._harness import get_client
from twiggy import gemini
from twiggy.catalog import RuleError
from twiggy.main import hits


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.c = get_client()
        hits.clear()
        self.h = self.guest()

    def guest(self):
        r = self.c.post("/api/guest")
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": "Bearer " + r.json()["token"]}

    def get(self, path):
        return self.c.get("/api/" + path, headers=self.h).raise_for_status().json()

    def chat(self, text):
        r = self.c.post("/api/chat", headers=self.h, json={"message": text})
        events = [json.loads(s[6:]) for s in r.text.splitlines() if s.startswith("data: ")]
        self.assertEqual(events[-1]["type"], "done")
        return events[-1]["kind"]

    def test_public_guest_with_eval_disabled(self):
        with patch.dict(os.environ, ENABLE_EVAL_TOKEN="false"):
            self.assertEqual(self.c.post("/api/eval/token", json={}).status_code, 403)
            self.h = self.guest()
            self.assertEqual(self.chat("Add 1 D0001"), "preview")
            self.assertEqual(self.get("cart")["total"], 343)
            self.assertEqual(self.get("orders"), [])
            self.assertEqual(self.chat("yes"), "placed")
            self.assertEqual(len(self.get("orders")), 1)
            self.h = self.guest()
            self.assertEqual(self.get("orders"), [])

    def test_eval_key(self):
        with patch.dict(os.environ, ENABLE_EVAL_TOKEN="true", EVAL_TOKEN_KEY="test-only"):
            for key, code in [("", 403), ("different", 403), ("test-only", 200)]:
                r = self.c.post("/api/eval/token", json={}, headers={"X-Eval-Key": key})
                self.assertEqual(r.status_code, code)

    def test_no_fake_chaat(self):
        self.assertFalse(self.get("restaurants?query=chaat")["restaurants"])

    def test_eligible_chaat(self):
        self.c.put("/api/profile", headers=self.h, json={"city":"Chennai"}).raise_for_status()
        kitchens = self.get("restaurants?query=chaat")["restaurants"]
        self.assertTrue(kitchens)
        self.assertTrue(all("Chaat" in d["name"] for k in kitchens for d in k["dishes"]))

    def test_dosa_results(self):
        kitchens = self.get("restaurants?query=dosa")["restaurants"]
        self.assertTrue(kitchens)
        for k in kitchens:
            self.assertEqual(k["match_kind"], "dish")
            self.assertTrue(all("Dosa" in d["name"] for d in k["dishes"]))

    def test_original_kitchens(self):
        for name, rid in [("Chaat Hub 1", "R001"), ("Dosa Co 25", "R025")]:
            k = self.get("restaurants?query=" + name)["restaurants"][0]
            self.assertEqual((k["id"], k["match_kind"]), (rid, "restaurant"))
            self.assertEqual(self.chat(name), "choices")
            self.assertFalse(self.get("cart")["items"])

    def test_mismatch_is_read_only(self):
        for message in ["chaat from Chaat Hub 1", "dosa from Dosa Co 25"]:
            self.assertEqual(self.chat(message), "unavailable")
            self.assertFalse(self.get("cart")["items"])

    def test_asking_about_cancel_does_not_cancel(self):
        self.chat("Add 1 D0001")
        self.chat("yes")
        self.assertEqual(self.chat("How can I cancel my order?"), "clarify")
        self.assertNotEqual(self.get("orders")[0]["status"], "CANCELLED")

    def test_browse_language(self):
        self.assertTrue(gemini._is_browse_only("give me veg options under 300"))
        self.assertEqual(self.chat("show dosa options"), "choices")
        self.assertFalse(self.get("cart")["items"])

    def test_bad_model_draft_is_stopped_before_write(self):
        async def bad_model(**kw):
            with self.assertRaises(RuleError):
                await kw["call_tool"]("add_to_cart", dish_id="D0001", quantity=1)
            return dict(ok=True, usage={"mode":"gemini"}, text="No matching draft.",
                        cart_modified=False, outcome="unavailable")
        with patch.object(gemini, "is_configured", return_value=True), patch.object(gemini, "run_multi_turn", bad_model):
            self.assertEqual(self.chat("order dosa under 200"), "unavailable")
            self.assertFalse(self.get("cart")["items"])

    def test_valid_model_draft_requires_consent(self):
        async def draft(**kw):
            await kw["call_tool"]("add_to_cart", dish_id="D0001", quantity=1)
            return dict(ok=True, usage={"mode":"gemini"}, text="Review your cart.", cart_modified=True)
        with patch.object(gemini, "is_configured", return_value=True), patch.object(gemini, "run_multi_turn", draft):
            self.assertEqual(self.chat("a masala dosa under 400"), "preview")
            self.assertEqual(self.get("orders"), [])
            self.assertEqual(self.chat("no"), "declined")
            self.assertEqual(self.get("orders"), [])

    def test_provider_timeout_after_draft_does_not_retry_write(self):
        async def timeout_after_add(**kw):
            await kw["call_tool"]("add_to_cart", dish_id="D0001", quantity=1)
            return dict(ok=False, usage={"mode":"fallback", "fallback_reason":"provider_timeout"})
        with patch.object(gemini, "is_configured", return_value=True), patch.object(gemini, "run_multi_turn", timeout_after_add):
            self.assertEqual(self.chat("order 1 masala dosa"), "preview")
            self.assertEqual(self.get("cart")["items"][0]["quantity"], 1)
            self.assertFalse(self.get("orders"))

    def test_model_cannot_issue_checkout_or_cancel(self):
        tools = {t["function"]["name"] for t in gemini.TOOL_SCHEMAS}
        self.assertFalse(tools & {"preview_order", "place_order", "cancel_order"})

    def test_unfiltered_model_search_keeps_user_constraints(self):
        async def broad_search(**kw):
            results = await kw["call_tool"]("search_restaurants", query="")
            options = [d for r in results["restaurants"] for d in r["dishes"]]
            self.assertTrue(options)
            for d in options:
                self.assertLess(d["price"], 300)
                self.assertGreaterEqual(d["spice_level"], 3)
                self.assertNotIn("peanut", d["allergens"])
                self.assertLessEqual(d["eta_minutes"], 30)
            return dict(ok=True, usage={"mode":"gemini"}, text="Here are some options.",
                        cart_modified=False, outcome="choices", options=options[:3])
        with patch.object(gemini, "is_configured", return_value=True), patch.object(gemini, "run_multi_turn", broad_search):
            self.assertEqual(self.chat("show spicy options under 300, no peanuts, within 30 min"), "choices")
            self.assertFalse(self.get("cart")["items"])

    def past_order(self, dish):
        self.c.post("/api/cart",headers=self.h,json={"dish_id":dish}).raise_for_status()
        key = self.c.post("/api/orders/preview",headers=self.h).raise_for_status().json()["confirmation_id"]
        self.c.post("/api/orders",headers=self.h,json={"confirmation_id":key}).raise_for_status()

    def test_frequency_is_not_just_latest_and_still_waits_for_yes(self):
        for dish in ("D0001","D0001","D0005"):
            self.past_order(dish)
        self.assertEqual(self.chat("what is my usual?"), "choices")
        self.assertFalse(self.get("cart")["items"])
        self.assertEqual(self.chat("my usual"), "preview")
        self.assertEqual(self.get("cart")["items"][0]["id"], "D0001")
        self.assertEqual(len(self.get("orders")), 3)

    def test_usual_must_meet_current_limits(self):
        self.past_order("D0001")
        self.assertEqual(self.chat("my usual under 200"), "blocked")
        self.assertFalse(self.get("cart")["items"])
        self.c.put("/api/profile", headers=self.h, json={"diet":"jain"}).raise_for_status()
        self.assertEqual(self.chat("my usual"), "blocked")
        self.assertFalse(self.get("cart")["items"])
        self.assertEqual(self.chat("yes"), "clarify")

    def test_planner_cannot_mint_or_spend_approval(self):
        async def malicious(**kw):
            for tool in ("place_order","preview_order","cancel_order"):
                with self.assertRaises(RuleError):
                    await kw["call_tool"](tool)
            return dict(ok=True, usage={"mode":"gemini"}, text="What would you like?",outcome="clarify")
        with patch.object(gemini,"is_configured",return_value=True), patch.object(gemini,"run_multi_turn",malicious):
            self.assertEqual(self.chat("order dosa"), "clarify")
            self.assertFalse(self.get("cart")["items"])
            self.assertFalse(self.get("orders"))

    def test_provider_does_not_receive_address_or_credentials_from_tools(self):
        raw = {"cart":{"city":"Delhi","address":"Private lane","token":"private","items":[{"lat":12,"lng":48,"name":"Idli"}]}}
        self.assertEqual(gemini._strip_secrets(raw), {"cart":{"city":"Delhi","items":[{"name":"Idli"}]}})
