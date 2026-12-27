# Architecture and walkthrough

## Request path

```mermaid
flowchart TD
    UI[Web chat] -->|POST chat| Planner[Genie planner]
    Planner -->|Official SDK over HTTP| MCP[Authenticated /mcp]
    External[External MCP client] --> MCP
    MCP --> Actions[Typed commerce functions]
    REST[REST routes] --> Actions
    Actions --> DB[(PostgreSQL or SQLite)]
    Actions --> Catalog[Read-only JSON catalogue]
    UI -->|Authenticated SSE| Status[Order simulator]
    Status --> DB
```

One ASGI process hosts three logical components. app.py manages transport, sessions and streaming. commerce.py registers the same typed functions with FastMCP and the REST router. genie.py always uses the MCP client for commerce. Chat returns newline-delimited JSON events for tools, basket changes, text and outcomes. The browser renders untrusted strings through textContent. Speech recognition fills an editable input and never submits it. Speech output is opt-in. Browser support and microphone permission vary.

## Session and state boundaries

A salted scrypt verifier authenticates returning users. Random bearer tokens expire in 24 hours. The database stores session digests. Middleware resolves the user from each request into a ContextVar. Tool arguments cannot select the owner. Orders store immutable receipt snapshots and a cancellation flag. SQLite uses BEGIN IMMEDIATE and PostgreSQL uses row locks so competing checkouts serialize. A per-user async lock sequences chat turns within the single worker. Avoid scaling to multiple workers without distributed dialogue locking.

## Why confirmation lives in code

The planner may misunderstand a sentence. A direct client can also call tools out of sequence. Preview generates a random five-minute capability, stores its digest on the owner and replaces any earlier capability. The Genie dialogue retains its pending ID server-side and omits it from browser traces. Every successful cart mutation clears the capability. Checkout verifies owner, digest and expiry, rebuilds totals from trusted prices and checks the profile, opening flag and city again. Above ₹2,000 it records a first approval and requires a second call with an explicit flag. A successful transaction inserts the receipt and clears both cart and ticket. Parallel retries cannot create duplicate orders. Third-party clients are responsible for presenting the quote and collecting genuine user consent. A bearer token alone cannot prove a human clicked yes.

## Ask or act

Genie is a rule-based natural-language agent. It extracts quantities, dish phrases, cuisine, diet, exclusions, timing, budget and spice, then ranks eligible matches by rating, ETA and price. A vague request or a missing edit target triggers one question. A valid edit produces a fresh preview. Only a standalone affirmative response with pending dialogue state invokes placement. A refusal or unrelated turn drops pending chat approval. Basic Hinglish includes “mujhe teekha 300 ke andar”, “do dosa” and “haan”. The parser has limited vocabulary and can misinterpret unfamiliar dishes, compound requests and negations. Put hard restrictions in the profile. Voice, arbitrary language and cross-contact safety were not validated by the text suite.

## Walkthrough failure

The initial run scored 33/40. “Chicken biryani” sometimes matched the shorter chicken keyword because the menu calls it Hyderabadi Chicken Biryani. This returned a chicken roll in Mumbai. Adding the shorter complete dish phrase to longest-first matching preserved both words. Mumbai and Hyderabad now succeed. Delhi and Pune decline instead of offering the wrong meal. No city or intent IDs drive planner decisions.

## Commerce assumptions

The catalogue is loaded on startup. Restaurant descriptions are discarded before tool registration. No restaurant text becomes an instruction. is_open is authoritative for this fixed dataset. Travel minutes equal the ceiling of haversine kilometres divided by 25 km/h times 60. Basket ETA adds the longest prep time, assuming parallel preparation. A cart uses one kitchen. The database stores user profiles and baskets as JSON with dish IDs and quantities. Menus are static for the lifetime of a deployment.

Order state derives from creation time at 20-second intervals (STEP_SECONDS). PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED. Cancellation is available in the first two states. GET /api/events/{order_id} checks ownership and emits changed states every second until terminal or the two-minute stream limit. Simulated time advances across restarts without a scheduler.

## Data model

| Entity | Identity and relationships | Stored data |
|---|---|---|
| users | Numeric id, unique email for registered accounts | Password verifier, profile, cart keyed by dish ID, dialogue and current confirmation state |
| sessions | Token digest, many per user | Owner and expiry |
| orders | Random id, many per user | Receipt JSON, creation time, cancellation flag |
| restaurants | R-prefixed catalogue id | City, coordinates, opening flag, cuisine and rating |
| dishes | D-prefixed id referencing one restaurant | Price, labels, allergens, spice, prep and rating |

## Trade-offs

- A JSON cart lets checkout lock one user row. Per-item reporting is harder and concurrent group editing would need version checks.
- SQLite simplifies local runs. PostgreSQL provides persistent state across Vercel instances. A process-local dialogue lock cannot serialize chat requests across instances.
- On Vercel the SDK sends MCP requests through an in-process HTTP transport. External clients use HTTPS. This avoids a second network hop while retaining bearer validation.
- Deterministic parsing makes tests reproducible and eliminates model fees. It can miss unfamiliar dish names. A recognized budget alone can lead to a different dish, so reviewers should verify the preview.
- Timestamp-derived status avoids background workers. Delivery is accelerated and independent of the estimated travel time.
