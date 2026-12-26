# How an order moves through Twiggy

A customer can start in an external assistant and inspect the same cart through the commerce API with the same bearer. The web chat opens an MCP SDK session against the same ASGI application. A separate HTTP client exercises the mounted endpoint over TCP in the integration checks.

```mermaid
flowchart TD
    A["External MCP client"] -->|Bearer| M["Streamable HTTP /mcp"]
    W["Genie web app"] -->|Chat over SSE| G["Turn controller"]
    G -->|Constrained proposal| P["Local rules or Gemini"]
    P -->|Candidate action| G
    G -->|Official SDK| M
    W -->|Profiles and cart events| R["Commerce REST API"]
    F["Friend with private link"] --> R
    M --> C["Catalogue and commerce rules"]
    R --> C
    C --> S["SQLite locally or PostgreSQL on Render"]
    C --> V["Constraint checks"]
    V --> D["Official JSON catalogue"]
    C --> D
```

## Who can act

- The boundary in `twiggy/main.py` checks Host, browser Origin, request size and rate limits. Each protected API or MCP request resolves a bearer token to a user ID. Tool parameters cannot pick a different user. Public guest and evaluation routes mint distinct identities.
- `twiggy/protocol.py` declares the eight typed tools. They reuse the same catalogue, commerce and persistence functions as REST. No duplicate model-owned cart exists.
- `twiggy/language.py` extracts food terms, named kitchens, quantities, exclusions, timing and spend limits. A dish query searches actual dish tokens. Exact kitchen names and IDs retain their original menus. A kitchen named Chaat Hub can legitimately serve South Indian food.
- `twiggy/agent.py` decides whether to clarify, browse, draft, edit, check status, cancel or act on consent. The rules handle explicit approval, denials, direct item IDs and quantity edits. The optional Gemini path has a bounded loop of up to six model steps and eight tool calls. Its tool set excludes preview, checkout and cancellation. Before a model-requested addition, the controller checks quantity, query, kitchen, rating, spice and effective constraints. A committed write takes precedence over a later provider error so fallback cannot duplicate it.
- `twiggy/trust.py` produces evidence for each preview. It recomputes amounts, availability, diet, allergens and ETA and reports authorization separately. An unknown label stays unknown. Restaurant descriptions are discarded at ingestion. Instructions in those descriptions never reach discovery, the model or a checkout decision.
- `web/app.js` renders tool events, text chunks, preview evidence, cart revisions and status transitions. The Inspector shows a short trace. The final response streams as chunks after planning. Tool events can arrive while planning is in progress. The client disables old approval buttons. The server independently rejects stale approvals.

## What the database remembers

| Storage table | Keys and purpose |
| --- | --- |
| users | Integer primary key, optional unique email, salted scrypt password hash, validated profile JSON and revision |
| sessions | Digest of random bearer, owner, expiry and dialogue state. A pending chat approval can be held in this private server-side dialogue. Protect the DB and backups accordingly. |
| lines | Composite user and dish key, quantity 1–50, at most one kitchen enforced by commerce |
| previews | One row per user, confirmation digest, cart revision, exact serialized snapshot, stage and expiry |
| orders | Random order ID, user, creation time, frozen cart and optional cancellation time |
| invitations | One per host, secret digest, session foreign key with cascade on logout, expiry and captured request limits |

Catalogue IDs are stable keys into the JSON maps loaded at startup. CSV is a cross-check. No intent file is used during ordering. The local SQLite backend uses WAL and short write transactions. When DATABASE_URL is set, the server uses the twiggy schema in PostgreSQL. A transaction-level advisory lock serializes writes across connections to preserve the same cart and approval guarantees. Reads use repeatable snapshots, timestamps use double precision and an identity column preserves line order. Each transaction sets its own schema search path so pooled Neon connections are safe to reuse. No provider call runs inside a database transaction.

## Consent and retries

```mermaid
stateDiagram-v2
    [*] --> Draft
    Draft --> Preview: Reprice and verify
    Preview --> Draft: Edit or expiry
    Preview --> Placed: Approve up to INR 2000
    Preview --> SecondReview: Approve above INR 2000
    SecondReview --> Draft: Edit or expiry
    SecondReview --> Placed: Approve new ID
    Placed --> [*]
```

`commerce.preview` validates the current snapshot before issuing an ID. `commerce.place` checks the owner, expiry, digest, revision and exact snapshot under a write lock. A first approval above ₹2,000 rotates the ID without creating an order. Final placement creates the order, empties the cart and invalidates approvals in one transaction. Retried requests cannot create a second order. On an uncertain response the client should read its orders before retrying.

Genie stores the approval privately and passes it back only for an affirmative reply. Declining drops the pending chat approval and retains the cart. External MCP clients receive the ID in the tool result and must show the preview and collect consent themselves. The server can establish that an authorized client presented the ID. It cannot establish that a third-party UI showed the user a particular screen.

## Groups, memory and tracking

A host adds the first dish and requests a 15-minute invitation. Its random secret is in the URL fragment. The friend opens the app with an independent session. The app clears the fragment and posts the secret in the request body. Only the host's selected kitchen, eligible dishes and revision are shared. Each add checks the current revision, both profiles, exclusions, remaining budget and host timing limits under the same write lock. Changing the host cart directly, opening a preview, closing the link or logging out of the issuing session ends collaboration. A friend cannot read the host's orders or use the link as a bearer. Anyone with the link and a session may contribute until revocation or expiry. Share it privately.

“My usual” counts single-dish, non-cancelled orders among the latest 30. Newest wins ties. A repeat checks today's catalogue, current profile and requested limits, then requires a new preview. A question about the usual is read-only. A multi-item repeat needs clarification.

The simulator derives the state from elapsed time since placement. Every `STEP_SECONDS` it progresses through PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED. Cancellation is allowed through ACCEPTED. `/api/events` streams changed order states and cart revisions. The simulation survives a restart with a persistent DB.

## Limits and decisions

- Address coordinates determine haversine distance. Without a coordinate pair Twiggy uses the selected city centre. Travel is rounded up at 24 km/h. Cart ETA uses the longest prep time plus one trip. The simulator's accelerated clock is independent of this estimate.
- The profile budget is a hard cap. An explicit limit in the conversation can tighten it. Prices are integer rupees. Delivery fees and taxes are zero in this simulation. A one-kitchen cart makes the travel and billing model explainable.
- `is_open` is the organizer's availability flag. The app never silently rewrites restaurant mappings or infers hours from the machine clock. Label checks cannot verify a kitchen's ingredients or cross-contact.
- The read-only catalogue fits in memory. Use one app instance with either storage backend. Turn locks and rate limits are in process. Scaling out would require coordinated limits and a shared event system.
- Optional model calls can transmit message text, recent context, city, diet, budget, allergens and filtered tool results to the configured provider. Tool responses sent to the model omit address fields, credentials and approval IDs. Users can still type private information into messages. Use synthetic test details.
- Planning ambiguity, unknown menu items and quota errors remain measurable risks. The local path is reproducible. It handles a constrained English and Hinglish vocabulary. It does not understand every paraphrase.
