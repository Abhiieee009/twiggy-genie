"""Small deterministic slot-filling agent. All commerce actions go through MCP."""

import os
import re

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from commerce import check, foods, normalize, shops

names = sorted(
    {d["name"].lower().split(" (")[0] for d in foods.values()}
    | {
        "dosa",
        "chicken biryani",
        "biryani",
        "fried rice",
        "noodles",
        "paneer",
        "rice",
        "salad",
        "chicken",
        "idli",
        "thali",
        "chaat",
        "paratha",
        "brownie",
        "khichdi",
        "prawn",
        "fish",
    },
    key=len,
    reverse=True,
)
numbers = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "ten": 10,
    "do": 2,
    "ek": 1,
}


def number(s):
    return numbers.get(s) or int(s)


def constraints(t):
    f = {}
    for pattern, key in [
        (
            r"(?:under|below|within|max|budget|less than|up to)\s*(?:rs\.?|₹)?\s*(\d+)(?!\d|\s*min)",
            "max_price",
        ),
        (r"(\d+)\s*min", "max_eta"),
    ]:
        m = re.search(pattern, t)
        if m:
            f[key] = int(m[1])
    if re.search(r"\b(mild|less spicy|not spicy|kam teekha)\b", t):
        f["max_spice"] = 2
    elif re.search(r"\b(spicy|hot|teekha|tikha)\b", t):
        f["min_spice"] = 4
    if "jain" in t:
        f["diet_filter"] = "jain"
    elif re.search(
        r"\b(veg|vegetarian|shakahari)\b",
        t.replace("non veg", "nonveg").replace("non-veg", "nonveg"),
    ):
        f["veg"] = True
    exclusions = []
    for match in re.finditer(
        r"\b(tree nuts?|peanuts?|groundnut|dairy|milk|eggs?|soy|gluten|shellfish|nuts?)\b",
        t,
    ):
        if re.search(
            r"\b(no|without|allergic|avoid|exclude|allergy|bina)\b",
            t[max(0, match.start() - 32) : match.start()],
        ) or re.match(r"[- ]*(free|allergy|nahi)", t[match.end() :]):
            exclusions.append(match[1])
    if exclusions:
        f["exclude_allergens"] = normalize(exclusions)
    return f


def summary(cart):
    return (
        ", ".join(f"{d['quantity']} × {d['name']}" for d in cart["items"])
        + f" from {cart['items'][0]['restaurant']} · ₹{cart['total']} · {cart['eta_minutes']} min · {cart['address']}"
    )


async def decide(t, state, call):
    t = t.lower().strip().strip(".!").replace("biryanis", "biryani")
    t = re.sub(r"(?<=\d),(?=\d{3})", "", t)
    t = re.sub(r"(\d+)\s*(?:rupaye|rupees|rs)?\s*ke andar", r"under \1", t)
    t = (
        t.replace("moongfali", "peanuts")
        .replace("mujhe ", "")
        .replace("chahiye", "")
        .strip()
    )
    key = state.pop("ticket", None)
    second = state.pop("second", False)
    if t in ("yes", "yes please", "haan", "ha", "confirm", "place it", "place order"):
        if not key:
            return "clarify", "Which dish should I preview first?"
        order = await call(
            "place_order", confirmation_id=key, confirm_high_value=second
        )
        if order["status"] == "AWAITING_SECOND_CONFIRMATION":
            state.update(ticket=key, second=True)
            return (
                "again",
                f"₹{order['total']} is above ₹2,000. Say yes again to place this order?",
            )
        state.clear()
        return "placed", "Order placed! " + summary(order)
    if t in ("no", "nah", "nahi", "stop"):
        return "paused", "I haven’t placed anything. Your cart is unchanged."
    if "track" in t or "status" in t:
        order = await call("track_order")
        return "tracking", order["status"] + " · " + summary(order)
    if t in ("cancel order", "cancel my order", "cancel last order"):
        order = await call("track_order")
        await call("cancel_order", order_id=order["order_id"])
        return "cancelled", "Order cancelled."
    cart = await call("view_cart")
    lines = cart["items"]

    async def quote():
        q = await call("preview_order")
        state["ticket"] = q["confirmation_id"]
        return "preview", summary(q) + ". " + (
            "Two approvals required. " if q["requires_double_confirmation"] else ""
        ) + "Place this order? Reply yes."

    if t in ("preview", "checkout", "show cart", "view cart") and lines:
        return await quote()
    if t in ("clear", "clear cart", "empty cart"):
        for d in lines:
            await call("add_to_cart", dish_id=d["id"], quantity=0, mode="set")
        state.clear()
        return "cleared", "Cart cleared."
    if t in ("usual", "my usual", "reorder", "order my usual", "repeat my last order"):
        past = await call("track_order")
        check(
            past["status"] != "CANCELLED" and len(past["items"]) == 1,
            "Only single-item, uncancelled orders can be repeated.",
        )
        d = past["items"][0]
        await call(
            "add_to_cart", dish_id=d["id"], quantity=d["quantity"], mode="replace"
        )
        state.clear()
        return await quote()
    m = re.search(
        r"\b(?:make (?:it|that)|change to|for|quantity)\s+(\d+|one|two|three|four|five|ten|do|ek)\b|\b(\d+|one|two|three|four|five|ten|do|ek)\s+(?=(?:portions?|plates?|chicken|paneer|veg|dosa|biryani|egg|masala|idli|prawn|thali|rice)\b)",
        t,
    )
    n = number(m[1] or m[2]) if m else 1
    check(1 <= n <= 100, "Choose 1 to 100 servings.")
    if re.search(r"\b(vegan|lactose|sesame|mustard|celery|sulphite)\b", t):
        return "refuse", "I can’t verify that restriction with these menu labels."
    f = constraints(t)
    if re.search("allerg|without|\\bno ", t) and not f.get("exclude_allergens"):
        return "refuse", "I can’t verify that exclusion from the menu labels."
    swap = bool(re.search(r"\b(swap|replace|less spicy|instead)\b", t))
    edit = t.startswith(("make it", "make that", "change to", "quantity "))
    if edit or swap or t.startswith("remove"):
        target = (
            [d for d in lines if any(w in t.split() for w in d["name"].lower().split())]
            if len(lines) > 1
            else lines
        )
        if len(target) != 1:
            state["quantity"] = n
            return "clarify", "Which dish do you mean?"
        old = target[0]
        if t.startswith("remove"):
            await call("add_to_cart", dish_id=old["id"], quantity=0, mode="set")
            return "removed", "Removed " + old["name"] + "."
        prior = state.get("filters", {})
        if prior.get("exclude_allergens"):
            f["exclude_allergens"] = sorted(
                set(prior["exclude_allergens"] + f.get("exclude_allergens", []))
            )
        f = {**prior, **f}
        if not swap and m:
            check(
                not any(
                    set(x["allergens"]).intersection(f.get("exclude_allergens", []))
                    or (f.get("veg") and x["veg_type"] != "veg")
                    or (f.get("diet_filter") == "jain" and not x["jain_friendly"])
                    for x in lines
                ),
                "Please choose a new dish for those restrictions.",
            )
            check(
                old["price"] * n + cart["total"] - old["price"] * old["quantity"]
                <= f.get("max_price", cart["budget"]),
                "That quantity exceeds your spending limit.",
            )
            await call("add_to_cart", dish_id=old["id"], quantity=n, mode="set")
            return await quote()
        swap = True
        n = old["quantity"]
        if "less spicy" in t:
            f.pop("min_spice", None)
            f["max_spice"] = old["spice_level"] - 1
        t = re.split(r"\b(?:for|with)\b", t)[-1]
    elif not m:
        n = state.pop("quantity", 1)
    query = next((s for s in names if re.search(r"\b" + re.escape(s) + r"\b", t)), None)
    cuisine = next(
        (r["cuisine"] for r in shops.values() if r["cuisine"].lower().rstrip("s") in t),
        None,
    )
    if cuisine and (cuisine != "Biryani" or query == "biryani"):
        f["cuisine"] = cuisine
    if "from " in t:
        r = next(
            (
                r
                for r in shops.values()
                if re.search(r"\b" + re.escape(r["name"].lower()) + r"\b", t)
            ),
            None,
        )
        if not r:
            return (
                "clarify",
                "I couldn’t find that restaurant. Which other restaurant should I try?",
            )
        f["restaurant_id"] = r["id"]
        query = None if not t.split("from")[0].strip(" order") else query
    if query:
        f["query"] = query
    if (
        not f
        and not swap
        and not re.search(
            r"\b(lunch|dinner|breakfast|surprise me|recommend|hungry|kuch)\b", t
        )
    ):
        return "clarify", "What dish or cuisine are you craving?"
    adding = t.startswith("add ") and bool(lines)
    if adding or (swap and len(lines) > 1):
        f["restaurant_id"] = lines[0]["restaurant_id"]
    remaining = (
        cart["total"]
        if adding
        else cart["total"] - old["price"] * old["quantity"]
        if swap
        else 0
    )
    limit = min(cart["budget"], f.get("max_price", cart["budget"])) - remaining
    results = await call("search_restaurants", **f)
    candidates = [
        d
        for r in results["restaurants"]
        for d in r["matches"]
        if not swap or d["id"] != old["id"]
    ]
    if not candidates and n > 1:
        return (
            "budget",
            f"No eligible match for {n} servings at ₹{limit // n} each in your city. Your total limit is ₹{limit}. Would you like a different dish?",
        )
    if not candidates:
        return (
            "refuse",
            "No matching open kitchen meets your food, price and delivery constraints. Try another dish?",
        )
    choices = [d for d in candidates if d["price"] * n <= limit]
    if not choices:
        amount = min(d["price"] for d in candidates) * n
        return (
            "budget",
            f"These options cost at least ₹{amount} for {n}, above your remaining ₹{limit} limit. Would you like fewer servings?",
        )
    d = min(
        choices,
        key=lambda x: (
            0
            if "light" not in t or re.search("Salad|Idli|Upma|Sprouts", x["name"])
            else 1,
            -x["rating"],
            x["eta_minutes"],
            x["price"],
        ),
    )
    await call(
        "add_to_cart",
        dish_id=d["id"],
        quantity=n,
        mode="add" if adding else "replace" if not swap else "set",
        swap_out=old["id"] if swap else None,
    )
    state["filters"] = {
        k: v for k, v in f.items() if k not in ("query", "restaurant_id", "cuisine")
    }
    return await quote()


async def run(token, text, state, emit, api):
    url = os.getenv("MCP_URL", "http://127.0.0.1:" + os.getenv("PORT", "8000") + "/mcp")
    transport = None
    if os.getenv("VERCEL"):
        transport = httpx.ASGITransport(app=api)
        url = "http://localhost/mcp"
    async with (
        httpx.AsyncClient(transport=transport,headers={"Authorization": token}, trust_env=False) as client,
        streamable_http_client(url, http_client=client) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()

        async def call(name, **args):
            emit(
                {
                    "tool": name,
                    "args": {k: v for k, v in args.items() if k != "confirmation_id"},
                }
            )
            result = await session.call_tool(name, args)
            check(not result.isError, result.content[0].text)
            value = result.structuredContent
            if name in ("view_cart", "add_to_cart", "preview_order"):
                emit({"cart": {k: value[k] for k in ("items", "total", "eta_minutes")}})
            if (
                name in ("track_order", "cancel_order", "place_order")
                and value["order_id"]
            ):
                emit({"order": value})
            return value

        try:
            return await decide(text, state, call)
        except ValueError as e:
            return "refuse", str(e).split(": ", 1)[-1]
