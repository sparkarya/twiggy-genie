"""Group invites must never transfer ownership or confer checkout rights."""
import unittest
from tests._harness import get_client
from twiggy.main import hits
from twiggy import store


class GroupTests(unittest.TestCase):
    def diner(self, **overrides):
        data = {"city": "Bengaluru", "diet": "veg", "budget": 1200, **overrides}
        token = self.c.post("/api/eval/token", json=data).raise_for_status().json()["token"]
        return {"Authorization": "Bearer " + token}

    def setUp(self):
        self.c = get_client()
        hits.clear()
        self.host = self.diner(address="Private host address")
        self.friend = self.diner(city="Chennai", allergens=["tree_nut"])
        self.c.post("/api/cart", headers=self.host, json={"dish_id":"D0001"}).raise_for_status()

    def invite(self):
        return self.c.post("/api/group/invite", headers=self.host).raise_for_status().json()["invite"]

    def menu(self, invite, member=None):
        return self.c.post("/api/group/menu", headers=member or self.friend, json={"invite":invite})

    def add(self, invite, revision, dish="D0001", **other):
        return self.c.post("/api/group/add", headers=self.friend, json={
            "invite":invite, "dish_id":dish, "revision":revision, **other})

    def test_private_single_serving_and_stale_click(self):
        link = self.invite()
        menu = self.menu(link).raise_for_status()
        self.assertNotIn("Private host", menu.text)
        self.assertNotIn(self.host["Authorization"].split()[1], menu.text)
        self.assertEqual(set(menu.json()), {"kitchen","revision","dishes"})
        rev = menu.json()["revision"]
        self.assertEqual(self.add(link, rev, quantity=2).status_code, 422)
        self.assertEqual(self.add(link, rev).json(), {"added":"D0001", "quantity":1})
        self.assertEqual(self.add(link, rev).status_code, 409)
        self.assertEqual(self.c.get("/api/cart",headers=self.host).json()["total"],686)
        self.assertEqual(self.c.get("/api/cart",headers=self.friend).json()["total"],0)
        self.assertEqual(self.c.post("/api/orders/preview",headers=self.friend).status_code,409)
        self.assertGreater(self.menu(link).json()["revision"],rev)

    def test_both_diets_allergens_and_kitchen(self):
        link = self.invite()
        data = self.menu(link).json()
        ids = {d["id"] for d in data["dishes"]}
        self.assertIn("D0001",ids)
        for dish in ["D0002", "D0003", "D2114"]:
            self.assertNotIn(dish, ids)
            self.assertEqual(self.add(link, data["revision"], dish).status_code, 409)
        self.assertNotIn("D0002", {d["id"] for d in self.menu(link, self.diner(diet="nonveg")).json()["dishes"]})
        self.assertNotIn("D0001", {d["id"] for d in self.menu(link, self.diner(diet="jain")).json()["dishes"]})

    def test_link_is_not_a_session(self):
        link = self.invite()
        self.assertEqual(self.c.post("/api/group/menu", json={"invite":link}).status_code,401)
        self.assertEqual(self.menu(link, {"Authorization":"Bearer "+link}).status_code,401)
        self.assertEqual(self.menu(link,self.host).status_code,409)
        self.assertEqual(self.menu("x"*43).status_code,409)
        self.assertEqual(self.c.post("/api/group/invite", headers=self.friend).status_code,409)

    def test_revokes_old_approval_and_closes_at_new_review(self):
        old = self.c.post("/api/orders/preview", headers=self.host).json()["confirmation_id"]
        link = self.invite()
        self.assertEqual(self.c.post("/api/orders", headers=self.host, json={"confirmation_id":old}).status_code,409)
        self.add(link,self.menu(link).json()["revision"]).raise_for_status()
        new = self.c.post("/api/orders/preview", headers=self.host).json()["confirmation_id"]
        self.assertEqual(self.menu(link).status_code,409)
        self.assertEqual(self.c.post("/api/orders", headers=self.friend,json={"confirmation_id":new}).status_code,409)
        self.assertEqual(self.c.post("/api/orders", headers=self.host,json={"confirmation_id":new}).json()["status"],"PLACED")

    def test_expiry_revocation_replacement_and_logout(self):
        link = self.invite()
        with store.transaction() as db:
            db.execute("UPDATE invitations SET expires=0 WHERE secret=?", (store.digest(link),))
        self.assertEqual(self.menu(link).status_code,409)
        link, second = self.invite(), self.invite()
        self.assertEqual(self.menu(link).status_code,409)
        self.c.delete("/api/group/invite", headers=self.host).raise_for_status()
        self.assertEqual(self.menu(second).status_code,409)
        link = self.invite()
        self.c.post("/api/logout", headers=self.host).raise_for_status()
        self.assertEqual(self.menu(link).status_code,409)

    def test_host_budget_and_host_edits(self):
        link = self.invite()
        for _ in range(2):
            self.add(link,self.menu(link).json()["revision"]).raise_for_status()
        data = self.menu(link).json()
        self.assertTrue(all(d["price"]<=171 for d in data["dishes"]))
        self.assertEqual(self.add(link,data["revision"]).status_code,409)
        self.c.post("/api/cart", headers=self.host, json={"dish_id":"D0001","mode":"set","quantity":1}).raise_for_status()
        self.assertEqual(self.menu(link).status_code,409)

    def test_host_dialogue_cap(self):
        store.dialogue(self.host["Authorization"].split()[1], {"policy":{"max_total":500}})
        link = self.invite()
        data = self.menu(link).json()
        self.assertTrue(all(d["price"]<=157 for d in data["dishes"]))
        self.assertEqual(self.add(link,data["revision"]).status_code,409)
