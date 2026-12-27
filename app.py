import asyncio
import hashlib
import json
import logging
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager
from inspect import signature
from weakref import WeakValueDictionary

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, create_model

import genie
from commerce import Profile, actions, db, digest, mcp, profile, track_order, uid, user

locks = WeakValueDictionary()
remote = mcp.streamable_http_app()


@asynccontextmanager
async def lifespan(app):
    async with mcp.session_manager.run():
        yield


api = FastAPI(lifespan=lifespan)


class Auth:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] in (
            "/",
            "/api/eval/token",
            "/api/signup",
            "/api/login",
            "/health",
            "/docs",
            "/openapi.json",
        ):
            return await self.app(scope, receive, send)
        auth = Request(scope).headers.get("Authorization", "")
        with db() as c:
            row = c.execute(
                "select user from sessions where hash=? and expires>?",
                (digest(auth[7:]), time.time()),
            ).fetchone()
        if auth[:7].lower() != "bearer " or not row:
            return await JSONResponse(
                {"detail": "Sign in required"},
                401,
                headers={"WWW-Authenticate": "Bearer"},
            )(scope, receive, send)
        token = uid.set(row["user"])
        try:
            await self.app(scope, receive, send)
        finally:
            uid.reset(token)


api.add_middleware(Auth)


@api.get("/")
def home():
    return FileResponse("index.html")


@api.get("/health")
def health():
    return {"ok": True}


class Credentials(BaseModel):
    email: str = Field(pattern=r"^\S+@\S+\.\S+$", max_length=254)
    password: str = Field(min_length=10, max_length=128)


class Signup(Credentials):
    profile: Profile


def password(secret, salt):
    return (
        salt
        + ":"
        + hashlib.scrypt(
            secret.encode(), salt=salt.encode(), n=2**15, r=8, p=3, maxmem=67108864
        ).hex()
    )


def session(c, id):
    t = secrets.token_urlsafe(32)
    c.execute(
        "insert into sessions values(?,?,?)", (digest(t), id, time.time() + 86400)
    )
    return {"token": t}


def create(p, email=None, pw=None):
    try:
        with db() as c:
            id = c.execute(
                "insert into users(email,password,profile) values(?,?,?) returning id",
                (email, pw, p.model_dump_json()),
            ).fetchone()["id"]
            return session(c, id)
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Account exists")


@api.post("/api/eval/token")
def fresh(p: Profile):
    return create(p)


@api.post("/api/signup")
def signup(a: Signup):
    return create(
        a.profile, a.email.lower(), password(a.password, secrets.token_hex(16))
    )


@api.post("/api/login")
def login(a: Credentials):
    with db() as c:
        r = c.execute(
            "select * from users where email=?", (a.email.lower(),)
        ).fetchone()
    saved = r["password"] if r else "0" * 32 + ":"
    if not secrets.compare_digest(password(a.password, saved.split(":")[0]), saved):
        raise HTTPException(401, "Invalid sign-in")
    with db() as c:
        return session(c, r["id"])


@api.post("/api/logout")
def logout(request: Request):
    with db() as c:
        c.execute(
            "delete from sessions where hash=?",
            (digest(request.headers["authorization"][7:]),),
        )
    return {"ok": True}


@api.get("/api/profile")
def me():
    with db() as c:
        return profile(user(c))


def register(name, action):
    schema = create_model(
        name + "Input",
        **{
            k: (v.annotation, ... if v.default is v.empty else v.default)
            for k, v in signature(action).parameters.items()
        },
    )

    def execute(body: schema):
        try:
            return action(**body.model_dump())
        except ValueError as e:
            raise HTTPException(400, str(e))

    api.post("/api/" + name, response_model=signature(action).return_annotation)(
        execute
    )


for name, action in actions.items():
    register(name, action)


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=600)


@api.post("/api/chat")
async def chat(request: Request, msg: Message):
    q = asyncio.Queue()

    async def worker():
        try:
            async with locks.setdefault(uid.get(), asyncio.Lock()):
                with db() as c:
                    state = json.loads(user(c)["dialog"])
                kind, answer = await genie.run(
                    request.headers["authorization"], msg.text, state, q.put_nowait, api
                )
                with db() as c:
                    c.execute(
                        "update users set dialog=? where id=?",
                        (json.dumps(state), uid.get()),
                    )
                for word in answer.split(" "):
                    q.put_nowait({"delta": word + " "})
                    await asyncio.sleep(0)
                q.put_nowait({"outcome": kind})
        except Exception:
            logging.exception("Agent unavailable")
            q.put_nowait(
                {
                    "delta": "Connection interrupted. Check your cart and order status before retrying.",
                    "outcome": "error",
                }
            )
        finally:
            q.put_nowait(None)

    async def stream():
        task = asyncio.create_task(worker())
        try:
            while (event := await q.get()) is not None:
                yield json.dumps(event) + "\n"
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        stream(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"}
    )


@api.get("/api/events/{oid}")
async def events(oid: str):
    async def stream():
        prev = ""
        for _ in range(120):
            try:
                s = track_order(oid).status
            except ValueError:
                return
            if s != prev:
                yield "data: " + s + "\n\n"
            if s in ("CANCELLED", "DELIVERED"):
                return
            prev = s
            await asyncio.sleep(1)

    return StreamingResponse(stream(), media_type="text/event-stream")


api.mount("/", remote)

app = api
