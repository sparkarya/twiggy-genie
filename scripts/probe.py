"""Test a Twiggy deployment you control. Uses two fresh guests and one simulated order."""
import asyncio
import json
import sys
from urllib.parse import urlsplit

import httpx

from twiggy.protocol import client

EXPECTED = {"search_restaurants", "get_menu", "view_cart", "add_to_cart",
            "preview_order", "place_order", "track_order", "cancel_order"}


def require(value, message):
    if not value:
        raise RuntimeError(message)


async def main(base):
    url = urlsplit(base)
    require(url.scheme == "https" or (url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost", "::1"}),
            "Use HTTPS for remote deployments.")
    async with httpx.AsyncClient(base_url=base, timeout=30, trust_env=False) as http:
        health = (await http.get("/api/health")).raise_for_status().json()
        require((health["restaurants"], health["dishes"]) == (120, 3000), "Check seed files.")
        require((await http.get("/api/cart")).status_code == 401, "Cart requires a session.")
        require((await http.post("/mcp", json={})).status_code == 401, "MCP requires a session.")

        async def guest():
            return (await http.post("/api/guest")).raise_for_status().json()["token"]

        # The competition harness must work without a second secret.
        profile = {"city": "Bengaluru", "diet": "veg", "allergens": ["peanut"], "budget": 500}
        issued = (await http.post("/api/eval/token", json=profile)).raise_for_status().json()
        require(set(issued) == {"token"}, "Unexpected token contract.")
        token = issued["token"]
        other = (await http.post("/api/eval/token", json=profile)).raise_for_status().json()["token"]
        require(token != other, "Test profiles must be isolated.")
        require((await http.get("/api/profile", headers={"Authorization":"Bearer "+await guest()})).status_code == 200,
                "Incognito guest failed.")
        auth = {"Authorization": "Bearer " + token}
        other_auth = {"Authorization": "Bearer " + other}

        async def read(path, headers=auth):
            return (await http.get("/api/" + path, headers=headers)).raise_for_status().json()

        async def chat(message):
            r = await http.post("/api/chat", headers=auth, json={"message": message})
            r.raise_for_status()
            require("text/event-stream" in r.headers["content-type"], "Chat must use SSE.")
            events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
            require("confirmation_id" not in r.text and token not in r.text, "Sensitive field in chat.")
            require(events[-1]["type"] == "done" and any(e["type"] == "delta" for e in events), "Incomplete stream.")
            return events[-1], [e["name"] for e in events if e["type"] == "tool"]

        async with client(token, base=base) as session:
            tools = (await session.list_tools()).tools
            require({t.name for t in tools} == EXPECTED and all(t.inputSchema and t.outputSchema for t in tools),
                    "Unexpected MCP contract.")
            seen = set()

            async def call(name, **kwargs):
                result = await session.call_tool(name, kwargs)
                require(not result.isError, "Tool failed: " + name)
                if name not in seen:
                    print(name, "OK")
                seen.add(name)
                return result.structuredContent

            res = await call("search_restaurants", query="dosa", dish_only=True, max_price=350)
            rows = [d for r in res["restaurants"] for d in r["dishes"]]
            require(rows and all("dosa" in d["name"].casefold() and d["price"] <= 350 for d in rows),
                    "A kitchen name was confused with a dish.")
            menu = await call("get_menu", restaurant_id="R001")
            require(any(d["id"] == "D0001" and d["price"] == 343 for d in menu["dishes"]), "Menu differs from seed.")
            cart = await call("add_to_cart", dish_id="D0001")
            require((await read("cart")) == cart and not (await read("cart", other_auth))["items"], "Cart isolation.")
            async with http.stream("GET", "/api/events", headers=auth) as stream:
                stream.raise_for_status()
                lines = stream.aiter_lines()
                event = await asyncio.wait_for(anext(lines), timeout=10)
                require(event.startswith("data: ") and json.loads(event[6:])["cart"] == cart, "SSE cart differs.")
                await call("add_to_cart", dish_id="D0001", mode="set", quantity=0)
                async with asyncio.timeout(12):
                    async for line in lines:
                        if line.startswith("data: ") and not json.loads(line[6:])["cart"]["items"]:
                            break
                    else:
                        raise RuntimeError("Cart stream ended before update.")
            # Direct catalogue IDs bypass remote model calls, even when Gemini is configured.
            draft, trace = await chat("Add 1 D0001")
            live = await call("view_cart")
            require(draft["kind"] == "preview" and draft["cart"] == live and live["total"] == 343, "Cart drift.")
            require("add_to_cart" in trace and "preview_order" in trace and "place_order" not in trace,
                    "Draft should not place an order.")
            require(not await read("orders"), "Premature order.")
            decline, _ = await chat("no")
            require(decline["kind"] == "declined" and not await read("orders"), "Decline failed.")
            preview = await call("preview_order", expected_revision=live["revision"])
            key = preview["confirmation_id"]
            # Script is an approving test client for this one simulated order only.
            order = await call("place_order", confirmation_id=key)
            require(order["status"] == "PLACED", "Simulated placement failed.")
            oid = order["order_id"]
            require((await call("track_order", order_id=oid))["cart"] == live, "Order drift.")
            require(not await read("orders", other_auth), "Order isolation.")
            require((await call("cancel_order", order_id=oid))["status"] == "CANCELLED", "Cancel failed.")
            require((await read("orders"))[0]["status"] == "CANCELLED", "Cancellation did not sync.")
            require(seen == EXPECTED, "Missing call.")
            print("PASS | 8 tools | REST, external MCP and chat agree | live cart event | isolated users | consent | cancellation")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1].rstrip("/") if len(sys.argv)>1 else "http://127.0.0.1:8000"))
