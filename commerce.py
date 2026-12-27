import hashlib
import json
import math
import os
import secrets
from storage import db
import time

from contextvars import ContextVar
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field, field_validator, model_validator

centres = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.076, 72.8777),
    "Chennai": (13.0827, 80.2707),
    "Hyderabad": (17.385, 78.4867),
    "Pune": (18.52, 73.8567),
    "Delhi": (28.614, 77.209),
}
foods = {d["id"]: d for d in json.load(open("data/dishes.json"))}
shops = {
    r["id"]: {k: v for k, v in r.items() if k != "description"}
    for r in json.load(open("data/restaurants.json"))
}
diet = Literal["veg", "nonveg", "eggetarian", "jain"]
tags = {"peanut", "tree_nut", "egg", "shellfish", "gluten", "dairy", "soy"}


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def normalize(values):
    result = set()
    for v in values:
        v = v.strip().lower().replace(" ", "_").replace("-", "_")
        if v in ("nuts", "nut"):
            result.update(("peanut", "tree_nut"))
            continue
        v = {
            "peanuts": "peanut",
            "tree_nuts": "tree_nut",
            "milk": "dairy",
            "eggs": "egg",
            "soya": "soy",
            "groundnut": "peanut",
        }.get(v, v)
        check(v in tags, "Unsupported allergen: " + v)
        result.add(v)
    return sorted(result)


class Profile(BaseModel):
    city: str
    address: str = Field(default="City centre", max_length=240)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    diet: diet
    allergens: list[str] = []
    budget: int = Field(500, gt=0, le=100000)

    @field_validator("allergens")
    @classmethod
    def validate_tags(cls, v):
        return normalize(v)

    @model_validator(mode="after")
    def validate_location(self):
        check(self.city in centres, "Unsupported city")
        check((self.lat is None) == (self.lng is None), "Provide both coordinates")
        return self


uid = ContextVar("user")


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


with db() as c:
    c.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,email TEXT UNIQUE,password TEXT,profile TEXT NOT NULL,cart TEXT DEFAULT '{}',ticket TEXT,expires REAL,second INTEGER DEFAULT 0,dialog TEXT DEFAULT '{}');
CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY,user INTEGER REFERENCES users,expires REAL);
CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,user INTEGER REFERENCES users,receipt TEXT,created REAL,cancelled INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS history ON orders(user,created);
""")


def user(c):
    return c.execute("select * from users where id=?", (uid.get(),)).fetchone()


def profile(row):
    return Profile.model_validate_json(row["profile"])


def travel(p, r):
    lat, lng = centres[p.city] if p.lat is None else (p.lat, p.lng)
    a = (
        math.sin(math.radians(lat - r["lat"]) / 2) ** 2
        + math.cos(math.radians(lat))
        * math.cos(math.radians(r["lat"]))
        * math.sin(math.radians(lng - r["lng"]) / 2) ** 2
    )
    return math.ceil(2 * 6371 * math.asin(math.sqrt(min(1, a))) * 60 / 25)


def allowed(d, kind):
    return (
        kind == "nonveg"
        or (kind == "eggetarian" and d["veg_type"] != "nonveg")
        or (d["veg_type"] == "veg" and (kind != "jain" or d["jain_friendly"]))
    )


def safe(p, d):
    return allowed(d, p.diet) and not set(p.allergens).intersection(d["allergens"])


class Dish(BaseModel):
    id: str
    restaurant_id: str
    name: str
    price: int
    rating: float
    veg_type: str
    allergens: list[str]
    jain_friendly: bool
    spice_level: int
    prep_minutes: int
    eta_minutes: int
    restaurant: str
    quantity: int = 1


def item(d, p, n=1):
    r = shops[d["restaurant_id"]]
    return Dish(
        **d,
        restaurant=r["name"],
        eta_minutes=travel(p, r) + d["prep_minutes"],
        quantity=n,
    )


class Restaurant(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    matches: list[Dish]


class Search(BaseModel):
    restaurants: list[Restaurant]


class Cart(BaseModel):
    items: list[Dish]
    total: int
    budget: int
    eta_minutes: int
    address: str


class Preview(Cart):
    confirmation_id: str
    expires_at: float
    requires_double_confirmation: bool


class Order(Cart):
    order_id: str
    status: str


domains = [os.environ[k] for k in ("VERCEL_URL","VERCEL_PROJECT_PRODUCTION_URL","VERCEL_BRANCH_URL") if os.getenv(k)]
security = TransportSecuritySettings(
    allowed_hosts=os.getenv(
        "HOSTS", "localhost:*,127.0.0.1:*,localhost,127.0.0.1"
    ).split(",") + domains,
    allowed_origins=os.getenv("ORIGINS", "http://localhost:*,http://127.0.0.1:*").split(
        ","
    ) + ["https://" + d for d in domains],
)
mcp = FastMCP(
    "Twiggy",
    stateless_http=True,
    json_response=True,
    streamable_http_path="/mcp",
    transport_security=security,
)
actions = {}


def tool(f):
    actions[f.__name__] = f
    mcp.tool()(f)
    return f


@tool
def search_restaurants(
    query: str = "",
    cuisine: str = "",
    veg: bool = False,
    max_price: int | None = None,
    min_rating: float = 0,
    max_eta: int | None = None,
    min_spice: int = 1,
    max_spice: int = 5,
    exclude_allergens: list[str] | None = None,
    diet_filter: diet = "nonveg",
    restaurant_id: str = "",
) -> Search:
    """Open restaurants in your city with profile-compatible dishes. Price per serving, restaurant rating, ETA in minutes, spice 1–5."""
    with db() as c:
        p = profile(user(c))
    groups = {}
    banned = set(normalize(exclude_allergens or []))
    for d in foods.values():
        r = shops[d["restaurant_id"]]
        if r["city"] != p.city or not r["is_open"] or r["rating"] < min_rating:
            continue
        if restaurant_id and r["id"] != restaurant_id:
            continue
        if (
            cuisine.lower() not in r["cuisine"].lower()
            or query.lower()
            not in (r["name"] + " " + d["name"] + " " + r["cuisine"]).lower()
        ):
            continue
        if (
            (veg and d["veg_type"] != "veg")
            or not safe(p, d)
            or not allowed(d, diet_filter)
            or banned.intersection(d["allergens"])
        ):
            continue
        if (
            d["price"] > min(p.budget, max_price if max_price is not None else p.budget)
            or not min_spice <= d["spice_level"] <= max_spice
        ):
            continue
        x = item(d, p)
        if max_eta is None or x.eta_minutes <= max_eta:
            groups.setdefault(r["id"], []).append(x)
    return Search(
        restaurants=[
            Restaurant(
                **shops[k],
                matches=sorted(v, key=lambda i: (-i.rating, i.eta_minutes)),
            )
            for k, v in groups.items()
        ]
    )


@tool
def get_menu(restaurant_id: str) -> Restaurant:
    """Full menu with dietary labels, including unavailable dishes. Check is_open and use search for eligible matches."""
    check(restaurant_id in shops, "Unknown restaurant")
    with db() as c:
        p = profile(user(c))
    return Restaurant(
        **shops[restaurant_id],
        matches=[
            item(d, p) for d in foods.values() if d["restaurant_id"] == restaurant_id
        ],
    )


def build(p, basket):
    lines = []
    for k, n in basket.items():
        check(k in foods and 1 <= n <= 100, "Invalid dish or quantity")
        d = foods[k]
        r = shops[d["restaurant_id"]]
        check(safe(p, d), "Dish conflicts with diet or allergens")
        check(r["is_open"] and r["city"] == p.city, "Closed or outside delivery city")
        lines.append(item(d, p, n))
    check(len({x.restaurant_id for x in lines}) <= 1, "One restaurant per cart")
    total = sum(x.price * x.quantity for x in lines)
    check(total <= p.budget, f"₹{total} exceeds your ₹{p.budget} budget")
    return Cart(
        items=lines,
        total=total,
        budget=p.budget,
        eta_minutes=max((x.eta_minutes for x in lines), default=0),
        address=p.address + ", " + p.city,
    )


@tool
def add_to_cart(
    dish_id: str,
    quantity: int = Field(default=1, ge=0, le=100),
    mode: Literal["add", "set", "replace"] = "add",
    swap_out: str | None = None,
) -> Cart:
    """Add servings, set absolute quantity (zero removes), replace the basket or swap out one line atomically. Invalidates previews."""
    with db() as c:
        row = user(c)
        b = {} if mode == "replace" else json.loads(row["cart"])
        check(dish_id in foods, "Unknown dish")
        if swap_out:
            check(b.pop(swap_out, None), "Missing swap target")
        if not quantity:
            check(
                mode == "set" and b.pop(dish_id, None),
                "Use set with an existing dish to remove",
            )
        else:
            b[dish_id] = quantity + (b.get(dish_id, 0) if mode == "add" else 0)
        cart = build(profile(row), b)
        c.execute(
            "update users set cart=?,ticket=NULL,second=0 where id=?",
            (json.dumps(b), uid.get()),
        )
        return cart


def current(row):
    return build(profile(row), json.loads(row["cart"]))


@tool
def view_cart() -> Cart:
    """Read your active basket."""
    with db() as c:
        return current(user(c))


@tool
def preview_order() -> Preview:
    """Show this quote before asking for affirmative consent. A new preview replaces the old one for five minutes."""
    with db() as c:
        cart = current(user(c))
        check(cart.items, "Empty cart")
        token = secrets.token_urlsafe(32)
        expiry = time.time() + 300
        c.execute(
            "update users set ticket=?,expires=?,second=0 where id=?",
            (digest(token), expiry, uid.get()),
        )
        return Preview(
            **cart.model_dump(),
            confirmation_id=token,
            expires_at=expiry,
            requires_double_confirmation=cart.total > 2000,
        )


states = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]


def status(row):
    return (
        "CANCELLED"
        if row["cancelled"]
        else states[
            max(
                0,
                min(
                    4,
                    int(
                        (time.time() - row["created"])
                        / float(os.getenv("STEP_SECONDS", "20"))
                    ),
                ),
            )
        ]
    )


@tool
def place_order(confirmation_id: str, confirm_high_value: bool = False) -> Order:
    """Only after explicit yes. If AWAITING_SECOND_CONFIRMATION, ask again and repeat with confirm_high_value true."""
    with db() as c:
        row = user(c)
        check(
            row["ticket"]
            and secrets.compare_digest(row["ticket"], digest(confirmation_id))
            and row["expires"] > time.time(),
            "Missing, stale or expired preview",
        )
        cart = current(row)
        check(cart.items, "Empty cart")
        if cart.total > 2000 and not (row["second"] and confirm_high_value):
            c.execute("update users set second=1 where id=?", (uid.get(),))
            return Order(
                **cart.model_dump(), order_id="", status="AWAITING_SECOND_CONFIRMATION"
            )
        oid = secrets.token_hex(10)
        c.execute(
            "insert into orders values(?,?,?,?,0)",
            (oid, uid.get(), cart.model_dump_json(), time.time()),
        )
        c.execute(
            "update users set cart='{}',ticket=NULL,second=0 where id=?", (uid.get(),)
        )
        return Order(**cart.model_dump(), order_id=oid, status="PLACED")


def receipt(oid, cancel=False):
    with db() as c:
        row = c.execute(
            "select * from orders where user=? and (?='' or id=?) order by created desc limit 1",
            (uid.get(), oid, oid),
        ).fetchone()
        check(row, "No matching order")
        s = status(row)
        if cancel:
            check(s in states[:2], "Cancellation window closed")
            c.execute("update orders set cancelled=1 where id=?", (row["id"],))
            s = "CANCELLED"
        return Order(**json.loads(row["receipt"]), order_id=row["id"], status=s)


@tool
def track_order(order_id: str = "") -> Order:
    """Track your order. Defaults to latest."""
    return receipt(order_id)


@tool
def cancel_order(order_id: str) -> Order:
    """Cancel your placed or accepted order."""
    check(order_id, "Order ID required")
    return receipt(order_id, True)
