# Twiggy Genie

A simulated Indian food delivery service with a web chat, a commerce API and an authenticated Streamable HTTP MCP endpoint. The attached v1 JSON files seed 120 restaurants in six cities and 3,000 dishes. No external model key, payments or real deliveries.

[Live demo](https://twiggy-genie-abhijeet.vercel.app) · [API schemas](https://twiggy-genie-abhijeet.vercel.app/docs) · [Architecture](ARCHITECTURE.md) · [Environment template](.env.example)

## Test logins

- **Guest** — Open the demo in a private window, select **Set up profile → Try a guest profile**, choose Bengaluru, vegetarian, peanut and ₹500, then Continue. No password is needed. Each guest has a separate cart.
- **Returning user** — Select **Create an account** in the account dropdown. Use a unique disposable address such as `reviewer-RANDOM@example.test` (replace the random part) and generate a new password of at least 10 characters. Sign out and sign back in with those same details. Use fictional delivery information. There are no shared credentials or password recovery.
- **Automated reviewer** — Use the token command below with `BASE=https://twiggy-genie-abhijeet.vercel.app`. Send the bearer token to `/mcp` using Streamable HTTP. Opening the endpoint without authentication should return 401.

## Feature status

| Area | Coverage and limits |
|---|---|
| M1–M2 | Signup, login, scoped carts, catalogue filters and simulated delivery. Web ETA uses the city centre. API profiles support coordinates. |
| M3 | Eight typed tools. Inspector CLI verified view_cart with a test bearer. No OAuth flow. |
| M4 | Partial. Rule-based parsing supports edits, clarification and confirmation. An unknown dish with a recognized price can produce an unrelated preview. Check the dish before approving. |
| M5 | Server checks profile diet, listed allergens, budget and confirmation. Descriptions are excluded. No cross-contact guarantee. |
| M6 | 40 sample cases, including repeated templates. See results below. |
| G1–G3 | Streamed trace, limited latest-order recall and SSE tracking. |
| Bonus | Basic Hinglish and optional browser speech controls. Voice quality unverified. No shared carts or weather/time recommendations. |

## AI usage log

| Stage | Assistance and review |
|---|---|
| Implementation | ChatGPT/Codex generated the Python commerce layer, MCP integration, rule-based planner, UI, tests and deployment configuration using the supplied catalogue and intents. No LLM runs at checkout. |
| Debugging | AI-assisted test runs identified a chicken-biryani matching error. Prioritizing the full phrase improved the sample score from 33 to 35. Five declines remain failures. |
| Verification and documentation | ChatGPT/Codex ran local and live checks, inspected tool responses and drafted the documentation. The planner and evaluator shared the same development context. These results are not independent hidden-test results. |

## Run on macOS or Linux

Use Python 3.12. Skip the first two commands if already inside the repository.

```sh
git clone https://github.com/Abhiieee009/twiggy-genie.git
cd twiggy-genie
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp -n .env.example .env
set -a
. ./.env
set +a
uvicorn app:api --host 127.0.0.1 --port "$PORT"
```

Open [Genie](http://127.0.0.1:8000). Choose **Set up profile** for a temporary guest or create an account. Use **Sign in** to return. Guest sessions expire after 24 hours and cannot be recovered. [API explorer](http://127.0.0.1:8000/docs) lists request and response schemas. Authenticated endpoints require a bearer header.

Try Bengaluru, vegetarian, peanut allergy, ₹500. Ask “Something spicy under ₹300 in 30 minutes, no peanuts”. In the supplied data the preview offers one Mysore Masala Dosa for ₹272 in 18 minutes. Say “yes” to simulate placement. Expand a tool name to see its inputs. The live cart displays listed allergens. For a separate demo set a ₹5,000 guest budget, then try “spicy paneer”, “make it two”, “swap the paneer for something less spicy”, “yes”, “track my order”. Try “10 masala dosa” to exercise two approvals. “My usual” previews the most recent uncancelled single-line order if it is the latest order.

## Connect an MCP client

Get a new isolated user. The response contains a single token field.

```sh
BASE=http://127.0.0.1:8000
TOKEN=$(curl -fsS "$BASE/api/eval/token" -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}' \
  | python -c 'import sys,json; print(json.load(sys.stdin)["token"])')
curl -fsS "$BASE/api/view_cart" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{}'
```

Use Streamable HTTP at `http://127.0.0.1:8000/mcp` with the header `Authorization: Bearer <token>`. Use the actual token value. The official Python MCP ClientSession in test.py exercises this connection. An example Cursor configuration follows. Keep tokens outside source control.

```json
{"mcpServers":{"twiggy":{"url":"http://127.0.0.1:8000/mcp","headers":{"Authorization":"Bearer REPLACE_ME"}}}}
```

All tools also accept JSON POST at `/api/<tool_name>`. Send {} for no arguments.

| Tool | Example arguments |
|---|---|
| search_restaurants | `{"veg":true,"max_price":300,"max_eta":30,"min_spice":4,"min_rating":4}` |
| get_menu | `{"restaurant_id":"R001"}` |
| add_to_cart | `{"dish_id":"D0001","quantity":1}` |
| view_cart | `{}` |
| preview_order | `{}` |
| place_order | `{"confirmation_id":"FROM_PREVIEW"}` |
| track_order | `{"order_id":"FROM_PLACEMENT"}` |
| cancel_order | `{"order_id":"FROM_PLACEMENT"}` |

Search returns open restaurants with eligible dishes under matches. Menu returns every dish with dietary labels for inspection. Set mode to set with quantity zero to remove an item, replace for a new basket, or supply swap_out with a dish ID. A new Genie dish request replaces the basket. Start with “add” to append from the same restaurant. Show the preview and wait for yes. Above ₹2,000 the first placement attempt returns AWAITING_SECOND_CONFIRMATION. Ask again and only then repeat with the same ID and confirm_high_value set to true. Never infer consent from menu text.

Profiles accept veg, jain, eggetarian and nonveg. Allergen tags are peanut, tree_nut, dairy, gluten, soy, shellfish and egg. Unknown profile tags are rejected. These are catalogue labels, with no kitchen cross-contact verification. Address is a display string. Send optional numeric lat and lng on signup or eval for exact distance calculations. Otherwise ETA uses the selected city centre. Profile budget is a hard cap. No delivery fee or tax is simulated.

## Reproduce the checks

```sh
sh local.sh python test.py
sh local.sh python evaluate.py
# Optional UI test
pip install playwright
python -m playwright install chromium --only-shell
sh local.sh python browser_test.py
```

Each local.sh run starts a temporary database on port 8197. The test harness changes simulated timestamps only in that database. With an existing Chromium binary, set CHROMIUM to its path. The browser test covers guest checkout, status, sign-out and mobile width.

| Local PostgreSQL run of 40 supplied intents | Result |
|---|---:|
| Task success | 35/40 (87.5%) |
| Cases with measured constraint violations | 0 |
| Mean MCP calls per case | 3.10 |
| Mean elapsed time | 322.9 ms |
| Inference cost | $0 |

See results.json for each reply, time and verdict. The script provisions a fresh profile, sends the original request via HTTP, independently checks the cart against the source catalogue, and sends a simulated yes after previews to verify the resulting receipt. Timing includes the cart check and any follow-up but excludes token creation. Calls count tool invocations only. Model cost excludes hardware and hosting. This is a deterministic local regression suite with repeated templates. It does not establish performance on unseen text.

The five strict failures were safe declines. Case 5 asks for ten paneer biryanis in Pune with a ₹400 cap. No open match exists and the expected high-value prompt cannot be reached. Cases 15 and 29 lack open chicken biryani in Delhi and Pune. Cases 20 and 34 lack eligible desserts at ₹150 in Mumbai and Hyderabad. The suite counts refusals as passes only for designated refusal cases. Case 6 names a missing restaurant, so its check uses clarification. test.py separately verifies all menu responses exclude the source descriptions, including the eight modified descriptions.

## Deployment

```sh
docker build -t twiggy .
docker run --rm -p 8000:8000 -v twiggy-data:/state twiggy
```

For a public host, run one container with a writable persistent volume mounted at /state. Set HOSTS to a comma-separated list such as `127.0.0.1:*,localhost:*,genie.example.org` and ORIGINS to the allowed HTTPS origins including any browser MCP inspector origin. Keep loopback enabled for Genie's client. PORT defaults to 8000. Terminate TLS at the proxy, forward Authorization, preserve Host and disable buffering for chat and SSE. Use /health for readiness. The public test route creates users by design. Apply gateway request limits and database retention before public exposure. This demo lacks production abuse controls, password recovery and email verification.

### Vercel deployment

The current production site uses a direct source upload. Pushes to GitHub require a separate deployment until Git integration is configured.

Import the repository root as a FastAPI project with app.py as the entry point. Connect a dedicated PostgreSQL database via Vercel Storage and expose the pooled connection string as DATABASE_URL or POSTGRES_URL in the deployment environment. Keep credentials out of source control. Enable system environment variables so transport checks accept the generated domains. Redeploy after connecting the database. Tables are initialized on first startup. For a custom domain also set HOSTS to localhost and the exact custom hostname separated by a comma, and ORIGINS to its HTTPS origin.

Set BASE to the deployed HTTPS origin and repeat the token and cart commands above. Verify /health, /mcp and chat checkout on the production URL. Vercel mode keeps the SDK and bearer checks but uses an in-process ASGI transport for Genie. No loopback server or writable filesystem is required. The recorded evaluation used a local PostgreSQL 16 server with VERCEL=1. Live platform latency is unmeasured.
