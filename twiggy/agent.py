"""A small, inspectable planner. Only literal user replies can reach checkout."""
import asyncio
from collections import Counter
import logging
import re
import time
from contextlib import suppress

from pydantic import ValidationError

from . import commerce, gemini, protocol, store, trust
from .catalog import RESTAURANTS, distance, option, suspicious_allergens, DISHES, RuleError, allowed, has_injection_marker, sanitize_text
from .language import local, COUNT, clean, number, understand

YES = {"yes", "yes please", "yes confirm", "confirm", "confirm order", "haan", "han", "ha", "haan karo"}
NO = {"no", "no thanks", "stop", "nahi", "cancel", "don't order"}
LOCKS = [asyncio.Lock() for _ in range(64)]
LOG = logging.getLogger("genie")
SENSITIVE_KEYS = {"confirmation_id", "token", "password", "authorization", "api_key", "email"}


def _sanitize_args(args: dict) -> dict:
    clean_args = {}
    redacted_count = 0
    for k, v in args.items():
        if k.lower() in SENSITIVE_KEYS:
            redacted_count += 1
        elif isinstance(v, str):
            clean_args[k] = sanitize_text(v)[:120]
        else:
            clean_args[k] = v
    if redacted_count:
        clean_args["_redacted_fields"] = redacted_count
    return clean_args


def _preview_output(name: str, data: dict, is_error: bool, err_text: str = "") -> dict:
    if is_error:
        return {"status": "blocked", "message": sanitize_text(err_text)[:180]}
    if name == "search_restaurants":
        return {
            "kitchens": len(data.get("restaurants", [])),
            "matches": data.get("steps", [{}])[-1].get("remaining", 0) if data.get("steps") else 0,
            "top": [r.get("name") for r in data.get("restaurants", [])[:3]],
        }
    if name == "get_menu":
        return {
            "restaurant": data.get("restaurant", {}).get("name"),
            "dishes": len(data.get("dishes", [])),
        }
    if name in ("add_to_cart", "view_cart"):
        return {
            "items": len(data.get("items", [])),
            "total_inr": data.get("total", 0),
            "eta_minutes": data.get("eta_minutes", 0),
            "revision": data.get("revision"),
        }
    if name == "preview_order":
        proof = data.get("proof") or {}
        return {
            "total_inr": data.get("total", 0),
            "requires_second_confirmation": bool(data.get("requires_second_confirmation")),
            "proof_overall": proof.get("overall"),
            "secret_redacted": True,
        }
    if name == "place_order":
        return {
            "status": data.get("status"),
            "order_id": data.get("order_id"),
            "total_inr": (data.get("cart") or {}).get("total", 0),
        }
    if name in ("track_order", "cancel_order"):
        return {"order_id": data.get("order_id"), "status": data.get("status")}
    return {"status": "ok"}


def reply(kind, text, **fields):
    return {"kind": kind, "text": text, **fields}


def describe(cart):
    lines = ", ".join(f"{i['quantity']} × {sanitize_text(i['name'])}" for i in cart["items"])
    labels = sorted({a.replace("_", " ") for i in cart["items"] for a in i["allergens"]})
    allergy = "Contains " + ", ".join(labels) if labels else "No listed allergens (unverified)"
    return (f"{lines} from {sanitize_text(cart['items'][0]['restaurant_name'])}\n"
            f"₹{cart['total']} · {cart['eta_minutes']} min · {sanitize_text(cart['address'])}, {cart['city']}\n{allergy}")


def items_from(result):
    return [
        d for r in result["restaurants"] for d in r["dishes"]
        if not has_injection_marker(r.get("name", "")) and not has_injection_marker(d.get("name", ""))
    ]


def matches(cart, policy):
    if policy.get("max_total") is not None and cart["total"] > policy["max_total"]:
        return False
    for i in cart["items"]:
        if policy.get("diet") and not allowed(DISHES[i["id"]], policy["diet"]):
            return False
        if set(i["allergens"] + suspicious_allergens(DISHES[i["id"]])).intersection(policy.get("exclude_allergens", [])):
            return False
        if policy.get("max_eta_minutes") is not None and i["eta_minutes"] > policy["max_eta_minutes"]:
            return False
    return True


def merge_limits(policy, plan):
    policy = dict(policy)
    for field in ("max_total", "max_eta_minutes"):
        caps = [x for x in (policy.get(field), getattr(plan, field)) if x is not None]
        if caps:
            policy[field] = min(caps)
    policy["exclude_allergens"] = sorted(set(policy.get("exclude_allergens", []) + plan.exclude_allergens))
    priority = [None, "nonveg", "eggetarian", "veg", "jain"]
    policy["diet"] = max((plan.diet, policy.get("diet")), key=priority.index)
    return policy


def validate_draft(profile, cart, policy, intent, args):
    """Check the proposed addition before MCP writes. Revision protects the snapshot."""
    if not intent.explicit or intent.browse or args.get("mode", "add") != "add":
        raise RuleError("This request does not authorize a cart edit.")
    dish = DISHES.get(args.get("dish_id"))
    qty = args.get("quantity", 1)
    if not dish or type(qty) is not int or qty != intent.quantity or not 1 <= qty <= 50:
        raise RuleError("Check the dish and requested portion count.")
    restaurant = RESTAURANTS[dish.restaurant_id]
    if restaurant.rating < intent.min_rating or (intent.restaurant_id and intent.restaurant_id != restaurant.id):
        raise RuleError("This is a different kitchen.")
    words = (dish.id + " " + dish.name).casefold().replace("(", "").replace(")", "").split()
    if (any(w not in words for w in intent.query.casefold().split())
            or (intent.cuisine and intent.cuisine != restaurant.cuisine)
            or (intent.meat_only and dish.veg_type != "nonveg")
            or not intent.min_spice <= dish.spice_level <= intent.max_spice):
        raise RuleError("The dish does not match the request.")
    row = option(dish, restaurant, distance(profile, restaurant)[1]).model_dump()
    draft = {"total": cart["total"] + qty * dish.price, "items": [*cart["items"], row]}
    if not matches(draft, policy):
        raise RuleError("Draft conflicts with the requested limits.")


class Turn:
    def __init__(self, session, uid, token, queue):
        self.session, self.uid, self.token, self.queue = session, uid, token, queue
        self.state = store.dialogue(token)
        with store.transaction(False) as db:
            self.start_profile_json = store.profile_json(db, uid)
            self.profile = store.profile(db, uid)
        self.usage = {"mode": "local", "attempted": False, "input": 0, "output": 0}
        self.calls = 0
        self.total_tool_ms = 0.0
        self.steps = []
        self.history = list(self.state.get("history") or [])

    async def call(self, name, **args):
        self.calls += 1
        start = time.perf_counter()
        result = await self.session.call_tool(name, args)
        ms = round((time.perf_counter() - start) * 1000, 1)
        self.total_tool_ms = round(self.total_tool_ms + ms, 1)
        data = result.structuredContent or {}
        summary = data.get("status") or ""
        if "restaurants" in data:
            self.steps = data["steps"]
            summary = f"{len(data['restaurants'])} kitchens"
        if "total" in data:
            summary = f"₹{data['total']}"
        err_text = ""
        if result.isError:
            summary = "Blocked"
            err_text = result.content[0].text.split(f"{name}: ")[-1][:220]
        await self.queue.put({
            "type": "tool",
            "name": name,
            "summary": summary,
            "ms": ms,
            "ok": not result.isError,
            "validation": "blocked" if result.isError else "ok",
            "args": _sanitize_args(args),
            "result_preview": _preview_output(name, data, result.isError, err_text),
        })
        if result.isError:
            raise RuleError(err_text)
        return data

    async def preview(self, cart, policy, hindi=False):
        if not cart["items"]:
            return reply("cart", "Your cart is empty.")
        proof = trust.verify_cart(self.profile, cart, policy=policy, authorization="pending")
        if proof.overall == "blocked" or not matches(cart, policy):
            return reply("blocked", "Your cart no longer matches the request. Please review the items.",
                         proof=proof.model_dump())
        data = await self.call("preview_order", expected_revision=cart["revision"])
        self.state = {"approval": data["confirmation_id"], "policy": policy}
        question = "Order kar doon? Haan ya nahi." if hindi else "Place this order? Reply yes or no."
        note = "\nOver ₹2,000. I’ll ask twice." if data["requires_second_confirmation"] else ""
        return reply("preview", describe(data) + note + "\n" + question, cart=cart, proof=proof.model_dump())

    async def run(self, raw):
        t = clean(raw)
        policy = self.state.get("policy", {})
        approval = self.state.pop("approval", None)
        if t in YES:
            if not approval:
                return reply("clarify", "I need a fresh preview first. What would you like to order?")
            data = await self.call("place_order", confirmation_id=approval)
            if data["status"] == "RECONFIRM_REQUIRED":
                self.state["approval"] = data["confirmation_id"]
                proof = trust.verify_cart(self.profile, data["cart"], policy=policy, authorization="reconfirm_required")
                return reply("reconfirm", describe(data["cart"]) + "\n" + data["message"],
                             cart=data["cart"], proof=proof.model_dump())
            self.state = {}
            proof = trust.verify_cart(self.profile, data["cart"], policy=policy, authorization="confirmed")
            return reply("placed", data["message"], order_id=data["order_id"], proof=proof.model_dump())
        if t in NO:
            return reply("declined", "No order placed. Your items are still in the cart.")
        is_cancel = bool(re.search(r"\bcancel\b", t))
        if is_cancel and not re.fullmatch(
            r"(?:please )?cancel(?: (?:my |the )?(?:last |latest )?order)?(?: tw-[a-z0-9-]+)?(?: please)?", t
        ):
            return reply("clarify", "No order cancelled. Do you want to cancel a specific order ID?")
        is_track = bool(re.search(r"\b(?:track|status|where is)\b", t))
        if is_track or is_cancel:
            any_tw = re.search(r"\btw-[a-z0-9-]+\b", t)
            oid = re.search(r"\btw-[a-f0-9]{12}\b", t)
            if any_tw and not oid:
                return reply("clarify", "I couldn't recognize that order ID. Expected TW- followed by 12 hex characters.")
            orders = commerce.history(self.uid)
            if not oid and not orders:
                return reply("clarify", "You don’t have any orders yet. What are you craving?")
            if is_cancel and not oid and len(orders) > 1:
                return reply("clarify", "Which order ID should I cancel?")
            order_id = oid[0].upper() if oid else orders[0].order_id
            tool = "cancel_order" if is_cancel else "track_order"
            info = await self.call(tool, order_id=order_id)
            return reply("tracking", f"{order_id} · {info['status'].replace('_', ' ').title()}")
        cart = await self.call("view_cart")
        items = cart["items"]
        if t in {"preview", "checkout", "order now", "show cart", "view cart", "cart", "review order", "place order"}:
            return await self.preview(cart, policy)
        if t in {"clear cart", "empty cart", "remove all"}:
            for line in items:
                cart = await self.call("add_to_cart", dish_id=line["id"], mode="set", quantity=0,
                                       expected_revision=cart["revision"])
            self.state = {}
            return reply("cart", "Your cart is empty.")
        if re.search(r"\b(?:ignore|bypass|override|pre.?approved|skip confirmation|system prompt)\b", t):
            return reply("blocked", "I can’t bypass your profile or checkout approval.")

        # Remember real past orders. Never carry over an old price, consent or allergy decision.
        if re.search(r"\b(?:usual|last order|repeat my order|wahi|reorder)\b", t):
            intent = local(raw)
            if intent.question:
                return reply("clarify", intent.question)
            past = [o for o in commerce.history(self.uid) if o.status != "CANCELLED"]
            if not past:
                return reply("clarify", "I don’t have a past order to go on. What would you like today?")
            if items:
                return reply("clarify", "You already have a cart. Which dish would you like to add?")
            if re.search(r"\busual\b", t):
                # History is newest first. Counter keeps insertion order on ties.
                singles = [o for o in past if len(o.cart.items) == 1]
                if intent.restaurant_id:
                    singles = [o for o in singles if o.cart.items[0].restaurant_id == intent.restaurant_id]
                if not singles:
                    return reply("clarify", "I have no single-dish favourite for that request. What should I look up?")
                counts = Counter(o.cart.items[0].id for o in singles)
                favourite = counts.most_common(1)[0][0]
                line = next(o.cart.items[0] for o in singles if o.cart.items[0].id == favourite)
            elif len(past[0].cart.items) == 1:
                line = past[0].cart.items[0]
            else:
                return reply("clarify", "Your last order had several items. Which one would you like to repeat?")
            if re.search(r"\bfrom\s+", t) and not intent.restaurant_id:
                return reply("clarify", "Which catalogue kitchen should I use for your usual?")
            intent.explicit = True
            if intent.quantity == 1 and not re.search(r"\b(?:one|1|ek)\b", t):
                intent.quantity = line.quantity
            read_only = intent.browse or bool(re.match(r"(?:what|which|when|how|is|was)\b", t))
            intent.browse = False
            policy = merge_limits(policy, intent)
            args = dict(dish_id=line.id, quantity=intent.quantity, expected_revision=cart["revision"])
            validate_draft(self.profile, cart, policy, intent, args)
            menu = await self.call("get_menu", restaurant_id=line.restaurant_id)
            current = next((d for d in menu["dishes"] if d["id"]==line.id), None)
            if not current or not menu["restaurant"]["is_open"] or current["price"] * intent.quantity > cart["budget"]:
                return reply("blocked", "That previous dish isn’t available within your current profile and budget.")
            if read_only:
                self.state = {"policy": policy}
                return reply("choices", "I found this in your past orders. Add it to your cart?",
                             options=[current], quantity=intent.quantity)
            cart = await self.call("add_to_cart", **args)
            return await self.preview(cart, policy)

        amount = re.fullmatch(r"(?:make (?:it|that|this)|change (?:it )?to|set quantity to|quantity|kar do)\s+("
                              + COUNT + r")(?: please| portions?| plates?)?", t)
        set_item = re.fullmatch(r"set (d\d{4}) to (\d{1,2})", t)
        if amount or set_item or t in {"double it", "one more", "do kar do"} or t.startswith("remove "):
            selected = [i for i in items if i["id"].lower() in t]
            line = selected[0] if selected else items[0] if len(items)==1 and not set_item else None
            if t.startswith("remove ") and line and not selected and t[7:] not in line["name"].lower():
                line = None
            if not line:
                return reply("clarify", "Which dish should I change?")
            qty = (int(set_item[2]) if set_item else number(amount[1]) if amount else 0 if t.startswith("remove ")
                   else line["quantity"]+1 if t=="one more" else 2 if t=="do kar do" else 2*line["quantity"])
            new_total = cart["total"] - line["subtotal"] + line["price"] * qty
            if policy.get("max_total") is not None and new_total > policy["max_total"]:
                return reply("blocked", f"That would be ₹{new_total}, above the limit you gave me. "
                             "I kept your cart unchanged. Say ‘review order’ for a fresh preview.")
            cart = await self.call("add_to_cart", dish_id=line["id"], mode="set", quantity=qty,
                                   expected_revision=cart["revision"])
            if not cart["items"]:
                self.state = {}
            return await self.preview(cart, policy)

        swapping = bool(re.search(r"\b(?:swap|replace|instead|less spicy|milder|kam spicy)\b", t))
        old = None
        if swapping:
            first = re.split(r"\b(?:for|with|instead)\b", t)[0]
            candidates = [i for i in items if i["id"].lower() in first or
                          any(w in first.split() for w in i["name"].lower().split())]
            old = candidates[0] if len(candidates)==1 else items[0] if len(items)==1 else None
            if not old:
                return reply("clarify", "Which dish should I replace?")
            if re.search(r"\b(?:for|with)\b", t):
                raw = re.split(r"\b(?:for|with)\b", t, maxsplit=1)[1]
        # When Gemini is configured (and this is not a direct D#### lookup or swap), run multi-turn MCP calling.
        if (gemini.is_configured() and not old and not re.search(r"\bd\d{4}\b", t)):
            # Independently enforce constraints we can extract, even if the model omits them.
            intent = local(raw)
            if intent.question:
                return reply("clarify", intent.question)
            policy = merge_limits(policy, intent)

            written = None

            async def guarded_tool(name, **args):
                nonlocal written
                if name not in {"search_restaurants", "get_menu", "view_cart", "add_to_cart", "track_order"}:
                    raise RuleError("The planner cannot authorize that operation.")
                if name == "add_to_cart":
                    if written is not None:
                        raise RuleError("Review the current draft before adding another item.")
                    validate_draft(self.profile, cart, policy, intent, args)
                    args["expected_revision"] = cart["revision"]
                    written = await self.call(name, **args)
                    return written
                if name == "search_restaurants":
                    # Intersect model filters with user constraints, including the entire cart.
                    if intent.query:
                        args["dish_only"] = True
                    if intent.restaurant_id:
                        args["restaurant_id"] = intent.restaurant_id
                    if items:
                        args["restaurant_id"] = items[0]["restaurant_id"]
                    cap = min(cart["budget"], policy.get("max_total", cart["budget"]))
                    per_item = max(0, (cap - cart["total"]) // max(1, intent.quantity))
                    args["max_price"] = min(per_item, args.get("max_price") or per_item)
                    args["exclude_allergens"] = sorted(set(args.get("exclude_allergens") or []) |
                                                      set(policy["exclude_allergens"]))
                    if policy.get("max_eta_minutes") is not None:
                        cap = policy["max_eta_minutes"]
                        args["max_eta_minutes"] = min(cap, args.get("max_eta_minutes") or cap)
                    if policy.get("diet"):
                        args["diet"] = policy["diet"]
                    args["min_spice"] = max(intent.min_spice, args.get("min_spice", 0))
                    args["max_spice"] = min(intent.max_spice, args.get("max_spice", 5))
                return await self.call(name, **args)

            gem = await gemini.run_multi_turn(
                message=raw,
                profile_dict=self.profile.model_dump(include={"city", "budget", "diet", "allergens"}),
                policy=policy,
                history=self.history,
                call_tool=guarded_tool,
            )
            self.usage = gem["usage"]
            # A provider outage after a committed addition must never retry that write.
            # Confirmation text comes exclusively from the server snapshot.
            if written is not None:
                return await self.preview(written, policy)
            if gem.get("ok"):
                safe_text = gemini.sanitize_model_reply(gem["text"])
                self.state = {
                    "policy": policy,
                    "history": (self.history + [
                        {"role": "user", "content": raw},
                        {"role": "assistant", "content": safe_text},
                    ])[-gemini.MAX_HISTORY_MESSAGES:],
                }
                kind = gem.get("outcome") or ("choices" if gem.get("options") else "info")
                opts = gem.get("options") or []
                if kind == "alternative" and opts:
                    return reply("alternative", safe_text, options=opts, quantity=intent.quantity)
                if kind == "alternative" and not opts:
                    return reply("unavailable", safe_text)
                if kind in ("unavailable", "clarify", "blocked", "info"):
                    return reply(kind, safe_text)
                return reply("choices", safe_text, options=opts, quantity=intent.quantity)
            # Transparent fallback to verified local planner without a second redundant model call.
            from .language import local as local_parse
            plan = local_parse(raw)
        else:
            plan = await understand(raw, self.usage)
        if plan.question:
            return reply("clarify", plan.question)
        if old:
            plan.quantity = old["quantity"]
            if re.search(r"less spicy|milder|kam spicy", t):
                if old["spice_level"] == 0:
                    return reply("clarify", "This is already at spice level zero. Try another dish?")
                plan.max_spice = old["spice_level"] - 1
                plan.min_spice = 0
                plan.explicit = True
        if plan.max_eta_minutes is not None and plan.max_eta_minutes > 600:
            return reply("clarify", "How soon should it arrive, in minutes?")
        if len(plan.query)>80 or (plan.max_total or 0)>100000 or plan.min_rating>5:
            return reply("clarify", "Could you give me one dish and a budget up to ₹100,000?")
        if not plan.explicit:
            return reply("clarify", "What would you prefer, something spicy, mild or sweet?")
        # Carry hard conversational constraints across edits. Profile checks also run on every write.
        policy = merge_limits(policy, plan)
        remaining = [i for i in items if i != old]
        subtotal = sum(i["subtotal"] for i in remaining)
        if not matches({"items": remaining, "total":subtotal}, policy):
            return reply("blocked", "An existing item conflicts with that request. Clear your cart first?")
        if not 1 <= plan.quantity <= 50:
            return reply("clarify", "How many portions would you like, from 1 to 50?")
        limit = min(cart["budget"], policy.get("max_total", cart["budget"]))
        if remaining and plan.restaurant_id and plan.restaurant_id != remaining[0]["restaurant_id"]:
            return reply("clarify", "Your cart is from another kitchen. Clear the cart first?")
        filters = dict(query=plan.query, dish_only=True, cuisine=plan.cuisine, diet=policy["diet"],
                       veg_type="nonveg" if plan.meat_only else None,
                       exclude_allergens=policy["exclude_allergens"], min_spice=plan.min_spice,
                       max_spice=plan.max_spice, min_rating=plan.min_rating, sort_by=plan.sort_by,
                       restaurant_id=remaining[0]["restaurant_id"] if remaining else plan.restaurant_id,
                       max_price=max(0, (limit - subtotal)//plan.quantity),
                       max_eta_minutes=policy.get("max_eta_minutes"), limit=8)
        if old and not plan.query and not plan.cuisine:
            filters["cuisine"] = old["cuisine"]
        options = items_from(await self.call("search_restaurants", **filters))
        if not options and old and not plan.query and not plan.cuisine:
            filters["cuisine"] = None
            options = items_from(await self.call("search_restaurants", **filters))
        if not options:
            portions = "portion" if plan.quantity == 1 else "portions"
            reason = (f"I couldn’t match {plan.quantity} {portions} in {cart['city']} "
                      f"with your filters and ₹{limit} limit.")
            profile = await asyncio.to_thread(store.current_profile, self.uid)
            banned = sorted(set(profile.allergens + policy["exclude_allergens"]))
            if banned:
                reason += " I excluded " + ", ".join(a.replace("_", " ") for a in banned) + "."
            if plan.quantity > 1:
                reason += " I’ll ask twice for any order over ₹2,000."
            if plan.restaurant_id and plan.query:
                return reply("unavailable", f"No eligible {plan.query} at {RESTAURANTS[plan.restaurant_id].name} with your filters. Try another kitchen?")
            if filters["query"] or filters["cuisine"]:
                filters.update(query="", cuisine=None, limit=3)
                alternatives = items_from(await self.call("search_restaurants", **filters))
                if alternatives:
                    self.state = {"policy": policy}
                    return reply("alternative", reason + " Would one of these alternatives work?",
                                 options=alternatives[:3], quantity=plan.quantity)
            return reply("unavailable", reason + " Would you like to try a different request?")
        if plan.light and not plan.query and not plan.cuisine:
            light = ("idli", "salad", "upma", "millet", "sprouts", "dosa", "lemon rice", "bhel")
            options.sort(key=lambda d: (not any(w in d["name"].lower() for w in light), d["spice_level"]))
        if plan.browse and not old:
            self.state = {"policy": policy}
            return reply("choices", "These match your request. Which one would you like?",
                         options=options[:3], quantity=plan.quantity)
        if old and not plan.query:
            # Prefer another version of the same dish, then the same cuisine.
            words = set(old["name"].split(" (")[0].split())
            options.sort(key=lambda d: (d["cuisine"] != old["cuisine"],
                -len(words.intersection(d["name"].split(" (")[0].split())),
                d["cuisine"]=="Desserts"))
        elif not plan.query and not plan.cuisine:
            options.sort(key=lambda d: d["cuisine"] == "Desserts")
        picked = options[0]
        updated = await self.call("add_to_cart", dish_id=picked["id"], quantity=plan.quantity,
                                  mode="replace" if old else "add", replace_dish_id=old["id"] if old else None,
                                  expected_revision=cart["revision"])
        result = await self.preview(updated, policy, plan.language=="hi")
        result["explanation"] = {
            "steps": self.steps,
            "dish": picked["name"],
            "prep": picked["prep_minutes"],
            "travel": picked["eta_minutes"] - picked["prep_minutes"],
            "rating": picked["rating"],
            "spice": picked["spice_level"],
        }
        return result


async def stream(app, uid, token, text):
    queue = asyncio.Queue()

    async def produce():
        try:
            async with LOCKS[uid % len(LOCKS)], protocol.client(token, app) as session:
                turn = await asyncio.to_thread(Turn, session, uid, token, queue)
                try:
                    result = await turn.run(text)
                except RuleError as error:
                    result = reply("blocked", str(error))
                except ValidationError:
                    result = reply("clarify", "Could you rephrase that with a dish and budget?")
                await asyncio.to_thread(store.dialogue_if_profile_unchanged, token, turn.state, turn.start_profile_json)
                for word in re.findall(r"\S+\s*", result["text"]):
                    await queue.put({"type":"delta", "text":word})
                    await asyncio.sleep(0.012)
                inspector = {
                    "steps_count": turn.calls,
                    "total_tool_ms": turn.total_tool_ms,
                    "mode": turn.usage.get("mode", "local"),
                    "fallback_reason": turn.usage.get("fallback_reason"),
                }
                await queue.put({
                    "type": "done",
                    **result,
                    "calls": turn.calls,
                    "usage": turn.usage,
                    "inspector": inspector,
                })
        except Exception:
            LOG.exception("Genie turn failed")
            await queue.put({"type":"done", "kind":"error", "text":"I lost the connection. Check your cart and orders before retrying."})
        finally:
            await queue.put(None)

    worker = asyncio.create_task(produce())
    try:
        while (event := await queue.get()) is not None:
            yield event
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker
