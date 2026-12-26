"""Short-lived, add-only group links. Checkout always belongs to the host."""
import json
import secrets
import time

from fastapi import APIRouter, Request
from pydantic import Field

from . import catalog, commerce, store, trust
from .catalog import Model, RuleError

router = APIRouter(prefix="/api/group")
LINK_SECONDS = 900


class Invitation(Model):
    invite: str = Field(min_length=32, max_length=80)


class Addition(Invitation):
    dish_id: str = Field(pattern=r"^D[0-9]{4}$")
    revision: int = Field(ge=0, strict=True)


def keep_policy(db, session, policy):
    db.execute("UPDATE sessions SET dialogue=? WHERE digest=?",
               (json.dumps({"policy": policy}), session))


@router.post("/invite")
def invite(request: Request):
    uid = request.state.uid
    sid = store.digest(request.state.token)
    link = secrets.token_urlsafe(32)
    with store.transaction() as db:
        cart = commerce.snapshot(db, uid)
        if not cart.items:
            raise RuleError("Add the first dish to pick a kitchen before inviting friends.")
        session = db.execute("SELECT dialogue,expires FROM sessions WHERE digest=?", (sid,)).fetchone()
        policy = json.loads(session["dialogue"]).get("policy", {})
        expires = min(session["expires"], time.time() + LINK_SECONDS)
        # Opening collaboration cancels any prior consent, including a second confirmation.
        store.invalidate(db, uid)
        keep_policy(db, sid, policy)
        db.execute("INSERT INTO invitations VALUES(?,?,?,?,?)",
                   (uid, store.digest(link), sid, expires, json.dumps(policy)))
    return {"invite": link, "expires": expires, "kitchen": cart.items[0].restaurant_name}


@router.delete("/invite")
def close(request: Request):
    with store.transaction() as db:
        db.execute("DELETE FROM invitations WHERE uid=?", (request.state.uid,))
    return {"ok": True}


def eligible(db, member, secret):
    row = db.execute("SELECT * FROM invitations WHERE secret=? AND expires>?",
                     (store.digest(secret), time.time())).fetchone()
    if not row:
        raise RuleError("This invite is closed or expired. Ask the host for a new link.")
    host = row["uid"]
    if host == member:
        raise RuleError("This is your own invitation. Send the link to another diner.")
    profile = store.profile(db, host)
    diner = store.profile(db, member)
    cart = commerce.snapshot(db, host)
    policy = json.loads(row["policy"])
    kitchen = cart.items[0].restaurant_id
    remaining = min(profile.budget, policy.get("max_total", profile.budget)) - cart.total
    options = []
    for dish in catalog.MENUS[kitchen]:
        try:
            catalog.check_dish(profile, dish)
            # Delivery is to the host. Each diner still keeps their own diet and exclusions.
            catalog.check_dish(diner.model_copy(update={"city": profile.city}), dish)
        except RuleError:
            continue
        if dish.price > min(remaining, diner.budget):
            continue
        if policy.get("diet") and not catalog.allowed(dish, policy["diet"]):
            continue
        if set(policy.get("exclude_allergens", [])).intersection(dish.allergens + catalog.suspicious_allergens(dish)):
            continue
        restaurant = catalog.RESTAURANTS[kitchen]
        item = catalog.option(dish, restaurant, catalog.distance(profile, restaurant)[1])
        if policy.get("max_eta_minutes") is not None and item.eta_minutes > policy["max_eta_minutes"]:
            continue
        # Do not return the host's address, distance, ETA, profile or session.
        options.append(dish)
    return row, cart, options


@router.post("/menu")
def menu(request: Request, body: Invitation):
    with store.transaction(False) as db:
        _, cart, options = eligible(db, request.state.uid, body.invite)
        return {"kitchen": cart.items[0].restaurant_name, "revision": cart.revision, "dishes": options}


@router.post("/add")
def add(request: Request, body: Addition):
    with store.transaction() as db:
        row, cart, options = eligible(db, request.state.uid, body.invite)
        if cart.revision != body.revision:
            raise RuleError("The group cart changed. Refresh the menu to try again.")
        if not any(d.id == body.dish_id for d in options):
            raise RuleError("This item is unavailable for this group.")
        updated = commerce.edit_in_transaction(db, row["uid"], body.dish_id, 1, "add",
                                              None, body.revision, guest_add=True)
        policy = json.loads(row["policy"])
        if trust.verify_cart(store.profile(db, row["uid"]), updated, policy=policy).overall == "blocked":
            raise RuleError("This addition conflicts with the host's request.")
        keep_policy(db, row["session"], policy)
    return {"added": body.dish_id, "quantity": 1}
