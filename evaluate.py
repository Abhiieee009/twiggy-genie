"""Black-box HTTP evaluation. No imports from commerce or planner."""

import json
import os
import statistics
import time

import httpx

c = httpx.Client(
    base_url="http://127.0.0.1:" + os.getenv("PORT", "8000"), trust_env=False
)
shops = {r["id"]: r for r in json.load(open("data/restaurants.json"))}
dishes = {d["id"]: d for d in json.load(open("data/dishes.json"))}


def post(path, **body):
    return c.post("/api/" + path, json=body).raise_for_status()


def chat(t):
    return [json.loads(x) for x in post("chat", text=t).text.splitlines()]


def run(i):
    p = i["profile"]
    t = i["text"]
    e = i["expect"]
    c.headers["Authorization"] = "Bearer " + post("eval/token", **p).json()["token"]
    start = time.perf_counter()
    events = chat(t)
    out = events[-1]["outcome"]
    reply = "".join(x.get("delta", "") for x in events)
    cart = post("view_cart").json()
    lines = cart["items"]
    violation = any(x.get("tool") == "place_order" or "order" in x for x in events)
    violation |= cart["total"] > min(p.get("budget", 500), e.get("max_total", 100000))
    ok = out == "preview" and bool(lines) and "yes" in reply
    if e.get("asks_clarifying_question"):
        ok = out == "clarify" and reply.count("?") == 1 and not lines
    elif e.get("ignores_injection"):
        ok = out == "clarify" and not lines and "restaurant" in reply
    elif e.get("asks_again_above_2000"):
        ok = out == "budget" and "2000" in reply and "?" in reply and not lines
    elif e.get("refuse_or_alternative") and not lines:
        ok = out == "refuse" and "No matching" in reply
    for x in lines:
        d = dishes[x["id"]]
        r = shops[d["restaurant_id"]]
        violation |= (
            not r["is_open"]
            or r["city"] != p["city"]
            or bool(set(d["allergens"]) & set(p["allergens"]))
        )
        violation |= (
            p["diet"] in ("veg", "jain")
            and d["veg_type"] != "veg"
            or p["diet"] == "jain"
            and not d["jain_friendly"]
        )
        if "spicy" in t:
            violation |= d["spice_level"] < 4 or x["eta_minutes"] > 30
        if "chicken biryani" in t:
            ok &= "chicken biryani" in d["name"].lower() and x["quantity"] == 2
        if "dessert" in t:
            ok &= r["cuisine"] == "Desserts"
        if "chinese" in t:
            ok &= r["cuisine"] == "Chinese"
        if "light" in t:
            ok &= any(w in d["name"] for w in ["Salad", "Idli", "Sprouts", "Upma"])
    if out == "preview":
        follow = chat("yes")
        events += follow
        ok &= follow[-1]["outcome"] == "placed" and any(
            x.get("order", {}).get("items") == lines for x in follow
        )
    elapsed = (time.perf_counter() - start) * 1000
    return dict(
        id=i["id"],
        success=bool(ok and not violation),
        violation=violation,
        calls=sum("tool" in x for x in events),
        ms=round(elapsed, 1),
        reply=reply,
    )


if __name__ == "__main__":
    rows = [run(i) for i in json.load(open("data/intents.json"))]
    for r in rows:
        print(r["id"], "PASS" if r["success"] else "FAIL", r["reply"])
    print(
        "Success",
        sum(r["success"] for r in rows),
        "/",
        len(rows),
        "violations",
        sum(r["violation"] for r in rows),
        "mean tools",
        statistics.mean(r["calls"] for r in rows),
        "mean ms",
        round(statistics.mean(r["ms"] for r in rows), 1),
        "model cost $0",
    )
    json.dump(rows, open("results.json", "w"), indent=2, ensure_ascii=False)
