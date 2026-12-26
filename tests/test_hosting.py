"""Deployment settings and transactions shared by SQLite and PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
import os
import unittest
from unittest.mock import patch

from tests._harness import get_client
from twiggy import commerce, hosting, store
from twiggy.catalog import Profile, RuleError
from twiggy.postgres import connection_options


class HostingTests(unittest.TestCase):
    def test_render_needs_a_database(self):
        with patch.dict(os.environ, RENDER="true", DATABASE_URL=""):
            with self.assertRaisesRegex(RuntimeError, "DATABASE_URL"):
                store.init()

    def test_render_origin_is_specific(self):
        with patch.dict(os.environ, RENDER_EXTERNAL_HOSTNAME="twiggy-test.onrender.com",
                        EXTRA_ORIGINS="", EXTRA_HOSTS=""):
            self.assertEqual(hosting.extra_hosts(), ["twiggy-test.onrender.com"])
            self.assertEqual(hosting.extra_origins(), {"https://twiggy-test.onrender.com"})
        with patch.dict(os.environ, RENDER_EXTERNAL_HOSTNAME="*.onrender.com"):
            with self.assertRaises(ValueError):
                hosting.extra_hosts()

    def test_remote_database_requires_tls(self):
        url = "postgresql://user@db.example.invalid/demo"
        with self.assertRaises(ValueError):
            connection_options(url + "?sslmode=disable")
        options = connection_options(url + "?sslmode=require&channel_binding=require")
        self.assertEqual(options["channel_binding"], "require")
        self.assertEqual(options["sslmode"], "require")

    def test_bad_database_uri_redacts_input(self):
        with self.assertRaises(ValueError) as exc:
            connection_options("bad-uri-with-placeholder")
        self.assertNotIn("placeholder", str(exc.exception))


class TransactionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        get_client()

    def setUp(self):
        self.uid = store.identify(store.register(Profile(budget=5000)))
        commerce.edit(self.uid, "D0001")

    def test_concurrent_approval_only_places_once(self):
        approval = commerce.preview(self.uid).confirmation_id

        def checkout(_):
            try:
                return commerce.place(self.uid, approval).status
            except RuleError:
                return "rejected"

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(checkout, range(2)))
        self.assertCountEqual(outcomes, ["PLACED", "rejected"])
        self.assertEqual(len(commerce.history(self.uid)), 1)

    def test_cart_rollback_and_stable_item_order(self):
        first = commerce.view(self.uid)
        with self.assertRaises(RuntimeError):
            with store.transaction() as db:
                db.execute("DELETE FROM lines WHERE uid=?", (self.uid,))
                raise RuntimeError("abort test transaction")
        self.assertEqual(commerce.view(self.uid), first)
        commerce.edit(self.uid, "D0005")
        commerce.edit(self.uid, "D0001")
        self.assertEqual([row.id for row in commerce.view(self.uid).items], ["D0001", "D0005"])
