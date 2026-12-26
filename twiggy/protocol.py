"""A stateless Streamable HTTP server and Genie's SDK client."""
import os
from contextlib import asynccontextmanager
from typing import Literal

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field

from . import commerce as shop
from . import store
from .catalog import Diet, Filters, Menu, Price, Quantity, Results, Spice, menu, search

_EXTRA_HOSTS = [h.strip() for h in os.getenv("EXTRA_HOSTS", "").split(",") if h.strip()]
_EXTRA_ORIGINS = [o.strip() for o in os.getenv("EXTRA_ORIGINS", "").split(",") if o.strip()]

ALLOWED_HOSTS = ["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*", "[::1]", "[::1]:*", *_EXTRA_HOSTS]
ALLOWED_ORIGINS = [
    "http://127.0.0.1", "http://127.0.0.1:*",
    "http://localhost", "http://localhost:*",
    "http://[::1]", "http://[::1]:*",
    "https://127.0.0.1", "https://127.0.0.1:*",
    "https://localhost", "https://localhost:*",
    "https://[::1]", "https://[::1]:*",
    *_EXTRA_ORIGINS,
]

# Both the outer ASGI Boundary middleware and FastMCP validate Host and Origin.
mcp = FastMCP("Twiggy Genie", stateless_http=True, json_response=True,
              log_level="WARNING", max_request_body_size=65536,
              transport_security=TransportSecuritySettings(
                  enable_dns_rebinding_protection=True,
                  allowed_hosts=ALLOWED_HOSTS,
                  allowed_origins=ALLOWED_ORIGINS,
              ),
              instructions="Use search then add. Show every preview, wait for explicit consent, "
                           "and ask again on RECONFIRM_REQUIRED. All amounts in INR.")


def user(ctx):
    return ctx.request_context.request.state.uid


@mcp.tool()
def search_restaurants(ctx: Context, query: str = "", dish_only: bool | None = None, city: str | None = None,
                       cuisine: str | None = None, diet: Diet | None = None,
                       veg: bool | None = None, veg_type: Literal["veg","egg","nonveg"] | None = None, max_price: Price | None = None,
                       min_rating: float = Field(default=0, ge=0, le=5),
                       max_eta_minutes: int | None = None, min_spice: Spice = 0,
                       max_spice: Spice = 5, exclude_allergens: list[str] | None = None,
                       restaurant_id: str | None = None,
                       sort_by: Literal["rating", "price", "eta"] = "rating",
                       limit: int = Field(default=12, ge=1, le=20)) -> Results:
    """Open restaurants in your city with up to 4 matching dishes each. All filters intersect.
    Food terms match dishes by default. Use dish_only=false to include kitchens. IDs are supported. Price is per portion. min_rating is restaurant rating.
    veg=true restricts to vegetarian. Profile rules cannot be relaxed."""
    f = Filters(query=query, dish_only=dish_only, city=city, cuisine=cuisine, diet=diet, veg=veg, veg_type=veg_type, max_price=max_price,
                min_rating=min_rating, max_eta_minutes=max_eta_minutes, min_spice=min_spice,
                max_spice=max_spice, exclude_allergens=exclude_allergens or [],
                restaurant_id=restaurant_id, sort_by=sort_by, limit=limit)
    with store.transaction(False) as db:
        return search(store.profile(db, user(ctx)), f)


@mcp.tool()
def get_menu(ctx: Context, restaurant_id: str) -> Menu:
    """List dishes allowed by your profile at a local kitchen, including its open flag."""
    with store.transaction(False) as db:
        return menu(store.profile(db, user(ctx)), restaurant_id)


@mcp.tool()
def add_to_cart(ctx: Context, dish_id: str, quantity: Quantity = 1,
                mode: Literal["add", "set", "replace"] = "add",
                replace_dish_id: str | None = None, expected_revision: int | None = None) -> shop.Cart:
    """Add portions. Set with quantity 0 removes. Replace swaps replace_dish_id atomically.
    One kitchen per cart. Include expected_revision to guard against concurrent edits."""
    return shop.edit(user(ctx), dish_id, quantity, mode, replace_dish_id, expected_revision)


@mcp.tool()
def view_cart(ctx: Context) -> shop.Cart:
    """Read your current items, delivery details, total and remaining budget information."""
    return shop.view(user(ctx))


@mcp.tool()
def preview_order(ctx: Context, expected_revision: int | None = None) -> shop.Preview:
    """Create an expiring, single-use confirmation_id. Show the user all items, total and address.
    Ask for consent before calling place_order. Replaces earlier previews."""
    return shop.preview(user(ctx), expected_revision)


@mcp.tool()
def place_order(ctx: Context, confirmation_id: str) -> shop.Checkout:
    """Only after user approval. For RECONFIRM_REQUIRED ask again before using the new id.
    No order exists until status is PLACED."""
    return shop.place(user(ctx), confirmation_id)


@mcp.tool()
def track_order(ctx: Context, order_id: str) -> shop.Order:
    """Track your own order by its TW- identifier."""
    return shop.track(user(ctx), order_id)


@mcp.tool()
def cancel_order(ctx: Context, order_id: str) -> shop.Order:
    """Cancel an explicitly requested order before PREPARING."""
    return shop.track(user(ctx), order_id, cancel=True)


server = mcp.streamable_http_app()


@asynccontextmanager
async def client(token: str, app=None, base="http://127.0.0.1:8000"):
    """Genie uses loopback ASGI. Omit app for a real network client."""
    transport = httpx.ASGITransport(app=app) if app else None
    async with httpx.AsyncClient(transport=transport, timeout=20, trust_env=False,
                                 headers={"Authorization": "Bearer " + token}) as http:
        async with streamable_http_client(base.rstrip("/") + "/mcp", http_client=http,
                                          terminate_on_close=False) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                yield session
