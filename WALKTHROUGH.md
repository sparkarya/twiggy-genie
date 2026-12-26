# Twiggy Genie · 20-minute walkthrough

Use your own words. Keep the project open next to the browser so you can show each claim in code. All orders are simulated.

## Suggested three-line submission

Twiggy Genie lets people order from six cities through chat or any authenticated MCP client, with a live cart and a review before checkout.
FastAPI and eight typed tools share one checkout path that checks diet, allergens, price and consent. The local planner completed 34 of 40 sample tasks with zero detected violations.
Next I would improve ambiguous and unavailable requests, then test the same cases across more models and clients.

## Rehearsal

| Time | Show | Explain |
| --- | --- | --- |
| 0–3 min | Fresh Bengaluru guest. Ask for spicy vegetarian food under ₹300, within 30 minutes, no peanuts. Open the trace and proof panel. | For the measured local run, 500 nearby city listings narrow to 11 candidates. The ₹272 dosa has an 18-minute ETA. Missing labels remain unverified. |
| 3–6 min | “Make it two” then “yes”. Observe the blocked edit and lack of placement. Clear the cart and raise the profile budget to ₹1,000. Try “add paneer”, “make it two”, “swap the paneer for something less spicy”. | Quantity and constraints survive edits. The swap runs in one transaction. Explain why a rejected edit forces a fresh review. |
| 6–9 min | Set budget to ₹3,000 and add “Add 6 D0001”. Say “yes”, inspect orders, then say “yes” again. Show live status. | ₹2,058 triggers a new ID on first approval. A repeated old ID cannot place a duplicate. Show commerce.py, issue_preview and place. |
| 9–12 min | Open an external client, mint a separate judge profile, inspect the schemas and retrieve R007. | Chat uses the same SDK and underlying functions. The catalogue loader strips all restaurant descriptions. The original injection remains in the data file for audit. |
| 12–15 min | Set budget to ₹1,000. Add D0001. Create a link, add D0005 from an independent session, and review as host. | The combined total is ₹629. The first preview dies when the invite is created. Guest edits have no checkout privilege. Refreshing the invite after review fails. |
| 15–18 min | Eval Lab, current local run, failed IDs, archived Gemini run and one regression test. | Discuss the difference between successful completion and recorded constraints. A missing kitchen cannot be fixed by silently changing its ID. |
| 18–20 min | ARCHITECTURE.md and the deployment checklist. | Discuss single-instance storage with local SQLite or hosted Postgres, simulated time, missing labels, optional model dependence, and what would change for multiple replicas. |

## Questions to practice

**Why put confirmation in code?** A model can misunderstand text and a client can retry a request. Under a database write lock I verify ownership, expiry, the digest of the supplied ID, revision and cart contents. A successful transaction consumes approval. The second stage above ₹2,000 rotates the key. In a third-party client the human consent screen is still that client's responsibility.

**When do you ask versus act?** “I’m hungry” has no concrete preference, so ask one question. “Show dosa options” is a read. A specific request can produce a reversible cart draft. “Yes” without a pending approval cannot place anything. A missing kitchen gets a question. A dish missing at a named kitchen produces an explanation.

**Name an evaluation failure and what changed.** In the saved Gemini V2 run, intent 13 asked for a dessert under ₹150 and got options. The evaluator required a preview and approval. The updated rules separate specific noun phrases from browse requests. The controller independently enforces quantity and limits before a write. Show test_phase3.py's noun-phrase and browse tests and test_review.py's bad-model-draft case. The local run passes 13. The changed Gemini behavior has only been tested with mocks, so do not claim a new live Gemini result.

**Why did six remain red?** Look at the profile, real city inventory and expected outcome for each row. Explain the incompatible budget in case 5. Then show scripts/contract_checks.py's ₹2,058 path to exercise the same guard on a feasible order.

**What makes the group feature useful?** A friend gets a short-lived way to add a dish and cannot see the address. Editing the host cart or reviewing it closes the link. The host sees the final amount and is the sole person able to confirm.

**What would you change for a larger deployment?** Use shared transactional state, coordinated rate limits, an event service, privacy retention rules and independent provider cost controls. Replace simulated routing and static labels with verified operational data before considering real orders.

## Code reading order

1. Read data/README.md and find R001, D0001 and R007 in the JSON.
2. Follow the /api/eval/token handler through store.register, store.issue and the request boundary. Find the user ID in the MCP context.
3. Follow Turn.run → Turn.call → protocol.add_to_cart → commerce.edit_in_transaction → snapshot. Find the write rollback and revision check.
4. Trace Turn.preview and the two branches of commerce.place. Walk through the concurrent replay test.
5. Inspect groups.eligible and the invite-expiry tests. Trace web/group.js from the fragment to a single add.
6. Compare scripts/evaluate.py with results/submission.json. Point out exactly what is counted, what is missed, and why the 15 custom checks are separate.
