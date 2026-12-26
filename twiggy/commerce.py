"""The single write path for REST, MCP, and Genie."""
import os
import re
import secrets
import time
from typing import Literal

from . import store, trust
from .catalog import (
    DISHES,
    RESTAURANTS,
    InvalidInputError,
    Model,
    NotFoundError,
    Option,
    RuleError,
    check_dish,
    distance,
    option,
)

STEP = max(1, int(os.getenv("STEP_SECONDS", "20")))
TTL = max(1, int(os.getenv("PREVIEW_TTL", "180")))
STATES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
Status = Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]
ORDER_ID_PATTERN = re.compile(r"^TW-[A-F0-9]{12}$")


class Line(Option):
    quantity: int
    subtotal: int


class Cart(Model):
    items: list[Line]
    total: int
    eta_minutes: int
    budget: int
    city: str
    address: str
    revision: int


class Preview(Cart):
    confirmation_id: str
    expires_at: float
    requires_second_confirmation: bool
    proof: trust.ProofBundle | None = None


class Order(Model):
    order_id: str
    status: Status
    created_at: float
    cart: Cart


class Checkout(Model):
    status: Literal["PLACED", "RECONFIRM_REQUIRED"]
    order_id: str | None = None
    confirmation_id: str | None = None
    expires_at: float | None = None
    message: str
    cart: Cart
    proof: trust.ProofBundle | None = None


def snapshot(db, uid):
    p = store.profile(db, uid)
    revision = db.execute("SELECT revision FROM users WHERE id=?", (uid,)).fetchone()["revision"]
    rows = db.execute("SELECT dish,qty FROM lines WHERE uid=? ORDER BY rowid", (uid,))
    items = []
    for row in rows:
        qty = row["qty"]
        d = DISHES[row["dish"]]
        check_dish(p, d)
        r = RESTAURANTS[d.restaurant_id]
        dish = option(d, r, distance(p, r)[1])
        items.append(Line(**dish.model_dump(), quantity=qty, subtotal=qty * d.price))
    total = sum(item.subtotal for item in items)
    if total > p.budget:
        raise RuleError(f"₹{total} exceeds your ₹{p.budget} budget. Reduce quantity or edit Profile.")
    return Cart(items=items, total=total, budget=p.budget, city=p.city, address=p.address,
                eta_minutes=max((i.eta_minutes for i in items), default=0), revision=revision)


def view(uid):
    with store.transaction(False) as db:
        return snapshot(db, uid)


def edit(uid, dish_id, quantity=1, mode="add", replace_dish_id=None, expected_revision=None):
    with store.transaction() as db:
        return edit_in_transaction(db, uid, dish_id, quantity, mode, replace_dish_id, expected_revision)


def edit_in_transaction(db, uid, dish_id, quantity, mode, replace_dish_id, expected_revision, *, guest_add=False):
    """Caller owns the write lock. Both ordinary and shared additions use identical checks."""
    before = snapshot(db, uid)
    if expected_revision is not None and before.revision != expected_revision:
        raise RuleError("Your cart changed. Review it before editing.")
    if dish_id not in DISHES:
        raise NotFoundError("Unknown dish ID.")
    if mode not in ("add", "set", "replace") or type(quantity) is not int:
        raise InvalidInputError("Invalid cart operation.")
    if quantity < 0 or (quantity == 0 and mode != "set"):
        raise InvalidInputError("Use a positive quantity or set to zero to remove.")
    if mode == "replace":
        removed = db.execute("DELETE FROM lines WHERE uid=? AND dish=?",
                             (uid, replace_dish_id)).rowcount
        if not removed:
            raise RuleError("Choose an existing cart item to swap.")
    current = {r["dish"]: r["qty"] for r in db.execute("SELECT dish,qty FROM lines WHERE uid=?", (uid,))}
    if mode != "set":
        quantity += current.get(dish_id, 0)
    if quantity > 50:
        raise RuleError("Maximum 50 portions per dish.")
    if quantity:
        d = DISHES[dish_id]
        check_dish(store.profile(db, uid), d)
        if any(DISHES[k].restaurant_id != d.restaurant_id for k in current):
            raise RuleError("One kitchen per cart. Clear this cart or choose from the same restaurant.")
        db.execute("""INSERT INTO lines(uid,dish,qty) VALUES(?,?,?) ON CONFLICT(uid,dish)
                      DO UPDATE SET qty=excluded.qty""", (uid, dish_id, quantity))
    else:
        if dish_id not in current:
            raise RuleError("That dish isn't in your cart.")
        db.execute("DELETE FROM lines WHERE uid=? AND dish=?", (uid, dish_id))
    store.invalidate(db, uid, guest_add=guest_add)
    # An exception here rolls back everything, including removal in a swap.
    return snapshot(db, uid)


def issue_preview(db, uid, cart, stage):
    db.execute("DELETE FROM invitations WHERE uid=?", (uid,))
    confirmation = secrets.token_urlsafe(32)
    expires = time.time() + TTL
    db.execute("""INSERT INTO previews VALUES (?,?,?,?,?,?)
                  ON CONFLICT(uid) DO UPDATE SET digest=excluded.digest,
                  revision=excluded.revision, expires=excluded.expires,
                  stage=excluded.stage, snapshot=excluded.snapshot""",
               (uid, store.digest(confirmation), cart.revision, expires, stage, cart.model_dump_json()))
    return confirmation, expires


def preview(uid, expected_revision=None):
    with store.transaction() as db:
        p = store.profile(db, uid)
        cart = snapshot(db, uid)
        if not cart.items:
            raise RuleError("Your cart is empty.")
        if expected_revision is not None and expected_revision != cart.revision:
            raise RuleError("Your cart changed. Ask to review it again.")
        proof = trust.verify_cart(p, cart, authorization="pending")
        if proof.overall == "blocked":
            raise RuleError("Cart failed deterministic safety verification.")
        key, expires = issue_preview(db, uid, cart, 1)
        return Preview(**cart.model_dump(), confirmation_id=key, expires_at=expires,
                       requires_second_confirmation=cart.total > 2000, proof=proof)


def place(uid, confirmation_id):
    expired = False
    result = None
    with store.transaction() as db:
        row = db.execute("SELECT * FROM previews WHERE uid=?", (uid,)).fetchone()
        now = time.time()
        if row and now >= row["expires"]:
            # Commit purge outside exception rollback so expired tokens are removed immediately.
            store.purge_expired_previews(db, uid)
            expired = True
        else:
            if (not row or not confirmation_id or not isinstance(confirmation_id, str)
                    or row["stage"] not in (1, 2)
                    or not secrets.compare_digest(row["digest"], store.digest(confirmation_id))):
                raise RuleError("Invalid or expired confirmation. Preview the cart again.")
            p = store.profile(db, uid)
            cart = snapshot(db, uid)
            if (not cart.items or row["revision"] != cart.revision
                    or row["snapshot"] != cart.model_dump_json()):
                raise RuleError("Cart or prices changed. Preview again.")
            if cart.total > 2000 and row["stage"] == 1:
                proof = trust.verify_cart(p, cart, authorization="reconfirm_required")
                if proof.overall == "blocked":
                    raise RuleError("Cart failed deterministic safety verification.")
                key, expires = issue_preview(db, uid, cart, 2)
                result = Checkout(status="RECONFIRM_REQUIRED", confirmation_id=key,
                                  expires_at=expires, cart=cart, proof=proof,
                                  message=f"₹{cart.total} exceeds ₹2,000. Confirm this total a second time?")
            else:
                proof = trust.verify_cart(p, cart, authorization="confirmed")
                if proof.overall == "blocked":
                    raise RuleError("Cart failed deterministic safety verification.")
                oid = "TW-" + secrets.token_hex(6).upper()
                db.execute("INSERT INTO orders VALUES(?,?,?,?,NULL)",
                           (oid, uid, now, cart.model_dump_json()))
                db.execute("DELETE FROM lines WHERE uid=?", (uid,))
                store.invalidate(db, uid)
                result = Checkout(status="PLACED", order_id=oid, cart=cart, proof=proof,
                                  message=f"Order {oid} placed for ₹{cart.total}. I'll track it here.")
    if expired:
        raise RuleError("Confirmation expired. Preview the cart again.")
    return result


def as_order(row):
    elapsed = max(0, time.time() - row["created"])
    stage = min(len(STATES)-1, int(elapsed // STEP))
    return Order(order_id=row["id"], status="CANCELLED" if row["cancelled"] else STATES[stage],
                 cart=Cart.model_validate_json(row["snapshot"]), created_at=row["created"])


def history(uid):
    with store.transaction(False) as db:
        return [as_order(row) for row in db.execute(
            "SELECT * FROM orders WHERE uid=? ORDER BY created DESC LIMIT 30", (uid,))]


def track(uid, order_id, cancel=False):
    normalized_id = order_id.strip().upper() if isinstance(order_id, str) else ""
    if not ORDER_ID_PATTERN.fullmatch(normalized_id):
        raise InvalidInputError("Invalid order ID format. Expected TW- followed by 12 hex characters.")
    with store.transaction(cancel) as db:
        row = db.execute("SELECT * FROM orders WHERE uid=? AND id=?", (uid, normalized_id)).fetchone()
        if not row:
            raise NotFoundError("Order not found.")
        result = as_order(row)
        if cancel and result.status != "CANCELLED":
            if result.status not in ("PLACED", "ACCEPTED"):
                raise RuleError("This order is already being prepared or has left the kitchen.")
            db.execute("UPDATE orders SET cancelled=? WHERE uid=? AND id=?", (time.time(), uid, normalized_id))
            result.status = "CANCELLED"
        return result
