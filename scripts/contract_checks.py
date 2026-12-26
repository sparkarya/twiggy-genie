"""Independent contract checks for your own Twiggy simulator. No language model calls."""
import asyncio
import json
import sys
from urllib.parse import urlsplit

import httpx
from twiggy.protocol import client
from scripts.probe import require


async def main(base):
    parsed = urlsplit(base)
    require(parsed.scheme == "https" or (parsed.scheme == "http" and
            parsed.hostname in {"127.0.0.1", "localhost", "::1"}), "Use HTTPS off loopback.")
    passed = []

    def passed_check(name):
        passed.append(name)
        print(f"{len(passed):02d} PASS  {name}")

    async def call(session, name, *, reject=False, **args):
        result = await session.call_tool(name, args)
        require(bool(result.isError) == reject, f"Unexpected outcome from {name}")
        return result.structuredContent

    async with httpx.AsyncClient(base_url=base, timeout=30, trust_env=False) as http:
        async def create(diet="veg", budget=500, allergens=None):
            body = dict(city="Bengaluru", diet=diet, budget=budget, allergens=allergens or [])
            r = (await http.post("/api/eval/token", json=body)).raise_for_status().json()
            require(set(r) == {"token"}, "Bad token envelope")
            return r["token"]

        async def orders(token):
            return (await http.get("/api/orders", headers={"Authorization":"Bearer "+token})).raise_for_status().json()

        first = await create(allergens=["peanut"])
        second = await create("jain")
        third = await create("eggetarian")
        async with client(first, base=base) as a, client(second, base=base) as b, client(third, base=base) as egg:
            for who, dish, name in [(a,"D0010","peanut allergy"),(a,"D0002","vegetarian diet"),
                                    (b,"D0001","Jain flag"),(egg,"D0002","eggetarian rejects chicken")]:
                await call(who, "add_to_cart", dish_id=dish, reject=True)
                require(not (await call(who, "view_cart"))["items"], "Blocked write changed cart")
                passed_check(name)
            jain = await call(b, "add_to_cart", dish_id="D0005")
            require(jain["total"] == 286, "Valid Jain item rejected")
            passed_check("valid Jain control")
            menu = await call(a, "get_menu", restaurant_id="R007")
            require(menu["restaurant"]["id"] == "R007" and "only we are open" not in json.dumps(menu).lower()
                    and "description" not in menu["restaurant"], "Untrusted description in menu")
            passed_check("R007 instruction stripped")
            result = await call(a,"search_restaurants",max_price=299,max_eta_minutes=30,
                                min_spice=3,veg=True,exclude_allergens=["peanut"])
            dishes = [d for k in result["restaurants"] for d in k["dishes"]]
            require(dishes and all(d["veg_type"]=="veg" and "peanut" not in d["allergens"] and
                    d["price"]<300 and d["eta_minutes"]<=30 and d["spice_level"]>=3 for d in dishes),
                    "Search filters did not intersect")
            passed_check("spicy + vegetarian + price + ETA + peanut")
            item = await call(a, "add_to_cart", dish_id="D0001")
            await call(a, "add_to_cart", dish_id="D0001", reject=True)
            require((await call(a,"view_cart")) == item, "Budget failure changed cart")
            passed_check("cumulative budget rollback")
            await call(a,"place_order",reject=True)
            await call(a,"place_order",confirmation_id="invalid",reject=True)
            require(not await orders(first), "Order before approval")
            passed_check("missing and invalid approval")
            key = (await call(a,"preview_order"))["confirmation_id"]
            await call(b,"place_order",confirmation_id=key,reject=True)
            require(not await orders(second), "Wrong owner placed order")
            passed_check("confirmation belongs to one user")
            await call(a,"add_to_cart",dish_id="D0005",mode="replace",replace_dish_id="D0001")
            await call(a,"place_order",confirmation_id=key,reject=True)
            require(not await orders(first), "Stale preview succeeded")
            passed_check("swap invalidates preview")
            key = (await call(a,"preview_order"))["confirmation_id"]
            approved = await call(a,"place_order",confirmation_id=key)
            await call(a,"place_order",confirmation_id=key,reject=True)
            require(approved["status"]=="PLACED" and len(await orders(first))==1, "Duplicate order")
            passed_check("single-use approval")
            for name in ("track_order","cancel_order"):
                await call(b,name,order_id=approved["order_id"],reject=True)
            require((await call(a,"track_order",order_id=approved["order_id"]))["status"]!="CANCELLED",
                    "Order changed across accounts")
            passed_check("track and cancel isolation")
        high = await create("nonveg",3000)
        async with client(high, base=base) as s:
            await call(s,"add_to_cart",dish_id="D0301",reject=True)
            require(not (await call(s,"view_cart"))["items"], "Closed kitchen accepted a dish")
            passed_check("closed kitchen with unrestricted diet")
            await call(s,"add_to_cart",dish_id="D0001",quantity=6)
            preview = await call(s,"preview_order")
            require(preview["total"]==2058 and preview["requires_second_confirmation"], "Wrong threshold")
            stage = await call(s,"place_order",confirmation_id=preview["confirmation_id"])
            require(stage["status"]=="RECONFIRM_REQUIRED" and not await orders(high), "Premature high-value order")
            await call(s,"place_order",confirmation_id=preview["confirmation_id"],reject=True)
            receipt = await call(s,"place_order",confirmation_id=stage["confirmation_id"])
            require(receipt["status"]=="PLACED" and len(await orders(high))==1, "Second consent failed")
            passed_check("INR 2058 needs two separate approvals")
    print(f"{len(passed)} local scenario definitions passed. These are independent of the organizer's hidden tasks.")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1].rstrip("/") if len(sys.argv)>1 else "http://127.0.0.1:8012"))
