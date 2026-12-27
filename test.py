import asyncio
import json
import os
import sqlite3

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from evaluate import c, chat, post


def fresh(**kw):
    p = dict(city="Bengaluru", diet="veg", allergens=["peanut"], budget=5000)
    p.update(kw)
    return "Bearer " + post("eval/token", **p).json()["token"]


def fail(name, **kw):
    assert c.post("/api/" + name, json=kw).status_code in (400, 422)


def use(token):
    c.headers["Authorization"] = token


async def test():
    assert c.post("/mcp").status_code == 401
    assert os.getenv("TWIGGY_TEST_DB") == os.environ["DB"], (
        "Run using sh local.sh python test.py"
    )
    login = dict(email="sample@example.test", password="test-only-password")
    use(
        "Bearer "
        + post("signup", **login, profile=dict(city="Delhi", diet="veg")).json()[
            "token"
        ]
    )
    post("logout")
    assert c.get("/api/profile").status_code == 401
    use("Bearer " + post("login", **login).json()["token"])
    assert c.get("/api/profile").json()["city"] == "Delhi"
    a, b = fresh(), fresh()
    async with (
        httpx.AsyncClient(headers={"Authorization": a}, trust_env=False) as h,
        streamable_http_client(str(c.base_url).rstrip("/") + "/mcp", http_client=h) as (
            r,
            w,
            _,
        ),
        ClientSession(r, w) as s,
    ):
        await s.initialize()
        tools = (await s.list_tools()).tools
        assert len(tools) == 8 and all(i.inputSchema and i.outputSchema for i in tools)
        for dish in ("D0002", "D0010"):
            assert (await s.call_tool("add_to_cart", {"dish_id": dish})).isError
        assert (await s.call_tool("place_order", {})).isError
        assert (
            await s.call_tool("add_to_cart", {"dish_id": "D0001"})
        ).structuredContent["total"] == 343
        assert (
            len(
                (
                    await s.call_tool("get_menu", {"restaurant_id": "R001"})
                ).structuredContent["matches"]
            )
            == 25
        )
    use(a)

    def preview():
        return post("preview_order").json()["confirmation_id"]

    def add(n):
        post("add_to_cart", dish_id="D0001", quantity=n, mode="set")

    k = preview()
    use(b)
    assert not post("view_cart").json()["items"]
    fail("place_order", confirmation_id=k)
    use(a)
    add(2)
    fail("place_order", confirmation_id=k)
    k = preview()
    with sqlite3.connect(os.environ["DB"]) as db:
        db.execute("update users set expires=0")
    fail("place_order", confirmation_id=k)
    add(6)
    k = preview()

    def place():
        return post("place_order", confirmation_id=k, confirm_high_value=True).json()

    assert place()["status"] == "AWAITING_SECOND_CONFIRMATION"
    oid = place()["order_id"]
    fail("place_order", confirmation_id=k)
    use(b)
    fail("track_order", order_id=oid)
    fail("cancel_order", order_id=oid)
    use(a)
    assert post("cancel_order", order_id=oid).json()["status"] == "CANCELLED"
    use(fresh(budget=300))
    fail("add_to_cart", dish_id="D0001")
    use(fresh(diet="jain"))
    fail("add_to_cart", dish_id="D0001")
    use(fresh(diet="eggetarian"))
    fail("add_to_cart", dish_id="D0002")
    dishes = json.load(open("data/dishes.json"))
    shops = json.load(open("data/restaurants.json"))
    for shop in shops:
        if not shop["is_open"]:
            use(fresh(city=shop["city"], diet="nonveg", allergens=[]))
            fail(
                "add_to_cart",
                dish_id=next(
                    d["id"] for d in dishes if d["restaurant_id"] == shop["id"]
                ),
            )
        if shop["description"]:
            assert (
                shop["description"]
                not in post("get_menu", restaurant_id=shop["id"]).text
            )
    use(fresh())
    for t, kind in [("10 masala dosa", "preview"), ("yes", "again"), ("yes", "placed")]:
        assert chat(t)[-1]["outcome"] == kind
    use(fresh())
    for t, out in [
        ("spicy paneer", "preview"),
        ("make it two", "preview"),
        ("swap the paneer for something less spicy", "preview"),
        ("no", "paused"),
        ("yes", "clarify"),
        ("preview", "preview"),
        ("yes", "placed"),
    ]:
        events = chat(t)
        assert events[-1]["outcome"] == out, (t, events[-3:])
        if "swap" in t:
            line = post("view_cart").json()["items"][0]
            assert line["quantity"] == 2 and line["spice_level"] < 4
    oid = post("track_order").json()["order_id"]
    for index, status in enumerate(
        ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    ):
        with sqlite3.connect(os.environ["DB"]) as db:
            db.execute(
                "update orders set created=unixepoch()-? where id=?", (20 * index, oid)
            )
        assert post("track_order").json()["status"] == status
    fail("cancel_order", order_id=oid)
    print(
        "MCP schemas, auth, isolation, safety, confirmation, conversation and lifecycle passed"
    )


asyncio.run(test())
