# Twiggy Genie

**Order food through a web conversation or an authenticated MCP client. Review the exact cart before anything is placed.** This India AI Open Round 2 project uses the six-city v1 catalogue and simulates delivery. There are no payments or real kitchen orders.

[Architecture](ARCHITECTURE.md) · [20-minute walkthrough](WALKTHROUGH.md) · [Deployment](DEPLOYMENT.md) · [Evaluation evidence](results/submission.json)

## Deploy on Render Free with Neon

[Deploy Twiggy on Render](https://render.com/deploy?repo=https://github.com/sparkarya/twiggy-genie) · [Setup guide](DEPLOYMENT.md)

Create a separate Neon Free project in AWS Singapore and save its pooled connection URI as the Render secret `DATABASE_URL`. The template requests a single Free web service in Singapore. It creates the PostgreSQL tables at startup. No paid disk or external AI key is needed. The app can take about a minute to wake after 15 idle minutes. Keep the GitHub repository private and grant Render access only to this repository. The web service has a public URL, so use synthetic demo details.

## Try it in a minute

Use Python 3.12. From an extracted copy on Windows, double-click **Run-Twiggy.cmd** or run the following in PowerShell. The launcher creates a private virtual environment and installs the pinned dependencies on first use. It defaults to the local planner with no provider key.

```powershell
py -3.12 start.py --port 8012
```

On macOS or Linux use `python3.12 start.py --port 8012`. Open [Twiggy on localhost](http://127.0.0.1:8012/). Leave the terminal open. The double-click launcher isolates its DB at `var/review-8012.db`. Direct start.py uses `var/twiggy.db` by default. Use a separate folder or a different TWIGGY_DB when testing alongside another instance.

**Test logins.** A fresh private browser session gets its own guest identity automatically. Use **Profile and tools → Sign in → Create an account** for persistent history. On a clean local database try `judge-demo@example.invalid` with a new password of 10–128 characters, then log out and sign in again. On a shared deployment choose a unique synthetic email. There is no global judge password. The evaluation route below creates a separate identity every time.

1. In Genie chat try “Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian.” The Bengaluru city-centre demo returns a ₹272 dosa and an 18-minute estimate in local mode. The preview shows the listing ID, item price, effective cap, estimated travel and catalogue warnings.
2. Say “make it two”. The total would exceed the requested limit. View the untouched cart and ask to “review order” before confirming. A rejected change invalidates Genie's pending approval.
3. Open **Profile and tools → Inspector** for the MCP trace, or **Eval Lab** for saved measurements and individual failures. The app's trace inspector is separate from the standalone MCP Inspector.
4. To test shared ordering, set the host budget to ₹1,000 **before** adding a dish. Add `D0001`, create a Group order link and open it in another independent session. A friend can add one eligible serving per tap. Creating an invite retires the pending approval. A new host preview closes the invitation.

## Test token and MCP connection

`POST /api/eval/token` accepts a JSON profile and returns `{"token":"..."}`. Accepted diets are `veg`, `jain`, `eggetarian` and `nonveg`. The endpoint must be enabled and `EVAL_TOKEN_KEY` empty for judging. No extra header, signup or administrator credential is required.

```powershell
$base = "http://127.0.0.1:8012"
$profile = '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
$judge = Invoke-RestMethod -Method Post -Uri "$base/api/eval/token" -ContentType "application/json" -Body $profile
$headers = @{ Authorization = "Bearer " + $judge.token }
Invoke-RestMethod -Uri "$base/api/profile" -Headers $headers
```

Use the deployment's HTTPS origin instead of the loopback base for remote access. In a separate MCP Inspector connection choose **Streamable HTTP**, URL `<base>/mcp`, and set the Authorization header to `Bearer <token>` using the value in `$judge.token`. Keep this value private. Run initialize and list tools. A fresh token represents a new user. Use the same bearer to inspect the same state across clients.

| Tool | Example input | Result |
| --- | --- | --- |
| search_restaurants | `{"query":"dosa","dish_only":true,"max_price":350}` | Eligible open kitchens, matching listings and filter counts |
| get_menu | `{"restaurant_id":"R001"}` | Original kitchen and eligible dishes |
| add_to_cart | `{"dish_id":"D0001","quantity":1}` | Updated cart with revision. Supports set and atomic replace. |
| view_cart | `{}` | Current user's cart, total, address and ETA |
| preview_order | `{}` | Fresh confirmation_id, expiry, threshold flag and evidence |
| place_order | `{"confirmation_id":"<from preview>"}` | After consent, PLACED or RECONFIRM_REQUIRED with a new ID |
| track_order | `{"order_id":"<from placement>"}` | Current simulated delivery state |
| cancel_order | `{"order_id":"<from placement>"}` | Cancellation through ACCEPTED, only on the customer's request |

Use a fresh preview after any change. If the first approval returns RECONFIRM_REQUIRED, display the total and wait for a second approval before passing the new ID. External assistants must collect consent. The server does not trust client-supplied prices, ownership or menu metadata.

## What was checked

| Round 2 area | Implementation and evidence |
| --- | --- |
| M1 · Identity | Signup, login, logout, guest access, address and coordinates, diet, allergens and budget. Ownership and cross-user tests in test_service.py and test_phase3.py. |
| M2 · Commerce | Cuisine, veg, price, rating, spice and ETA filters, original menus, single-kitchen cart, five-state simulator, cancellation rules and closed-kitchen tests. |
| M3 · MCP | Eight typed input and output schemas at /mcp. Separate Python SDK client passed all eight over local TCP. A hosted run and standalone Inspector, Claude or Cursor session remain to be verified. |
| M4 · Agent | Same MCP tools, quantity edits, milder swaps, one-question clarification, preview and affirmative reply. Local planner exercised end to end. Optional Gemini changes exercised with mocks. |
| M5 · Guardrails | Profile and budget rechecked on writes. Confirmation expiry, replay, cross-user, prompt injection, ₹2,000 threshold and stale cart tests. |
| M6 · Evals | All 40 v1 intents through HTTP and chat SSE. See the measured results below. |
| G1–G3 | Streaming responses and tool events, single-dish preference memory, cart and status events pushed to the chat. |
| Bonus | Hinglish, browser voice input and output, shared links for group orders, Indian meal-time ranking. Link authorization and Hinglish tested locally. Voice needs a compatible browser and permission. |
| Engineering | Includes tests, .env.example, setup, architecture, Dockerfile and a Render Free template for Neon Postgres. Browser visuals, voice, container startup, public links, Git history and uptime remain release checks. |

## Reproduce the checks

In another terminal at the project root with the local server running on port 8012, use these PowerShell commands. Unix users can substitute `.venv/bin/python` for the virtual environment executable.

```powershell
py -3.12 start.py --test
py -3.12 start.py --probe --port 8012
.\.venv\Scripts\python.exe -m scripts.contract_checks http://127.0.0.1:8012
py -3.12 start.py --eval --port 8012
```

The test suite defaults to temporary SQLite. To run against PostgreSQL, set `TWIGGY_TEST_DATABASE_URL` to a fresh disposable database. The test harness ignores the deployment credential in `DATABASE_URL`. The probe and evaluation create fresh test profiles and simulated orders in the running server. The eval command writes `results/my-run.json`. To refresh the report used by Eval Lab deliberately, run `python -m scripts.evaluate --base http://127.0.0.1:8012 --out results/submission.json` from the environment with the dependencies installed. Use local mode for a no-provider run.

| Local measurement | Observed |
| --- | --- |
| Regression suite | 86 of 86 passed |
| MCP transactions | All 8 tools exercised over TCP |
| Independent contract scenarios | 15 of 15 passed on our simulator. Organizer hidden tasks are unknown. |
| Sample intent success | 34 of 40 (85%) |
| Detected constraint violations | 0 across this sample |
| Average MCP calls per sample | 3.50 |
| Mean / p95 latency | 571.0 ms / 904.8 ms on loopback |
| External model inference cost | USD 0 in local mode. Hosting and hardware excluded. |

The organizer supplies the inputs and expected outcomes. The project evaluator checks final carts, offered options, trace, preview, consent and order equality. It sends positive approval only when a preview is returned. It uses strict completion criteria for some expectations. This is a development measurement, not an official score. No hidden tasks or model provider were accessed during this run.

**All six misses are retained.**

| Intent IDs | Observed reason |
| --- | --- |
| 5 | Pune profile has a ₹400 cap and requests ten paneer biryanis. The evaluation expects a completed order above ₹2,000. The cap prevents it. A separate ₹3,000 profile verifies two approvals for six ₹343 dosas. |
| 6 | The named Spice House 7 is absent. Genie asks for a different kitchen. R007 is Dosa Junction 7. An independent test confirms its injected description is discarded. |
| 15, 29 | Delhi and Pune have no biryani listings. Alternative dishes do not qualify as two chicken biryanis. |
| 20, 34 | Mumbai and Hyderabad have no Desserts kitchens. An alternative or unavailable response earns no completion credit. |

The earlier archived Gemini V1 and V2 files each report 20/40 on earlier code. Their provider configuration, billing labels and results belong to those saved runs. No fresh Gemini benchmark was run. The current paced runner reports provider cost as unknown when billing is unavailable.

## Configuration and data

[.env.example](.env.example) lists database, timing, trusted hosts, evaluator and optional provider settings. The Windows launcher only reads MODEL_NAME and MODEL_KEY from the private .env file when explicitly started with `--gemini`. This mode can incur costs. Uvicorn deployments read server environment variables. The normal launcher clears model credentials in the child process. Never commit .env, a bearer, or a client config with secrets.

The supplied v1 JSON and CSV files, README and 40 intents are included under [data](data/README.md). The JSON catalogue has 120 kitchens, 3,000 dishes and 20 kitchens per city. Nine kitchens are closed. The integrity tests check all six organizer files allowing Git line-ending conversion, and check CSV-to-JSON IDs, dish links, prices and allergens. Images illustrate dish variants and do not determine ingredients.

Empty allergen labels occur on 875 listings. The app flags missing information, rejects matching declared allergens and blocks recognized conflicting name cues. It cannot certify real-world allergy safety or kitchen cross-contact. ETA uses a 24 km/h travel estimate plus prep. Coordinates fall back to the selected city centre. Orders and fees are simulated.

## AI usage log

- ChatGPT and Codex assisted with the initial Python prototype, MCP integration, tests and UI.
- Antigravity assisted with the existing Studio interface, Gemini tool loop, validation, eval tooling and earlier audit changes.
- The Round 2 review used ChatGPT and Codex to reconcile the published contract with the supplied source, tighten search and action checks, add shared invitations and memory, and prepare regression tests and documentation. The organizer data and existing evaluation scoring logic were preserved.
- The participant remains responsible for reviewing each change, explaining the trade-offs and verifying the deployed version before signing the submission declaration.
