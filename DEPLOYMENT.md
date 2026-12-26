# Deploy Twiggy on Render Free with Neon Postgres

## First deployment

1. Sign in to the [Neon console](https://console.neon.tech/) and create an empty **Free** project named `twiggy-genie` in **AWS Singapore**. Use synthetic data for this demo.
2. Click **Connect**, select the intended branch, database and role, and enable pooling. Copy just the PostgreSQL connection URI, keeping its TLS parameters. It contains a password. Never put it in chat, screenshots, code, logs or the repository.
3. Open [Deploy Twiggy on Render](https://render.com/deploy?repo=https://github.com/sparkarya/twiggy-genie). Alternatively, choose **New → Blueprint** on the [Render dashboard](https://dashboard.render.com/). Authorize only `sparkarya/twiggy-genie` on GitHub. Select branch `main` and the root `render.yaml`.
4. Paste the URI directly into the **DATABASE_URL** secret field. Review the plan. It should list one **Free** Docker web service in Singapore, with no Render database and no disk. Stop if the screen asks for a card or shows a charge.
5. Choose **Deploy Blueprint**. Once live, open the assigned HTTPS URL and its `/api/health` endpoint. Expect `ok` to be true with 120 restaurants and 3,000 dishes. Test a login and a saved cart across a restart. Later pushes require a manual app deploy because the template disables automatic code deploys.

Render can put the service to sleep after 15 idle minutes. Allow about a minute for a cold start. Neon stores the app state separately from the container. The first start creates the tables in the `twiggy` schema. Existing local SQLite data stays on the local machine. Keep the same Neon database and branch when redeploying.

## Runtime

Run one Python 3.12 process. The Dockerfile and Render template use port 8000. The service loads the exact Render hostname and HTTPS origin from `RENDER_EXTERNAL_HOSTNAME` for both the API and MCP. A missing database URL stops startup on Render to prevent accidental writes to ephemeral storage. Local launches without a database URL continue to use SQLite.

| Setting | Value for judging |
| --- | --- |
| DATABASE_URL | Neon pooled PostgreSQL URI for a dedicated database, set only in Render |
| TWIGGY_DB | Local SQLite file path, ignored when PostgreSQL is configured |
| EXTRA_HOSTS | Leave blank on Render unless adding an exact custom hostname |
| EXTRA_ORIGINS | Leave blank unless adding a trusted browser origin, including scheme |
| ENABLE_EVAL_TOKEN | `true` allows anyone to mint a fresh simulator session for judging |
| EVAL_TOKEN_KEY | Leave empty for the judging contract. Disable the route or require a key after judging. |
| STEP_SECONDS, PREVIEW_TTL | `20`, `180` |
| MODEL_NAME, MODEL_KEY | Leave both empty for local planning with no model charges |

Use the hosting service's environment settings. Running Uvicorn directly does not read a local .env file automatically. Pass Host and Authorization headers unchanged and preserve long-lived SSE connections. Keep the repository private during setup. Review any competition visibility requirement separately before submission.

## Release checks on your own deployed simulator

1. Verify the GitHub repo's actual creation date is after the brief unlock and that it opens signed out. Review the entire Git history for secrets, along with staged changes and ignored files. Keep credentials, local databases, downloaded ZIPs and client config containing tokens out of Git. Rotate exposed credentials if necessary.
2. Open the HTTPS root in a new incognito session. Check discovery, sign-up, profile editing, logout and login. Verify the profile survives a restart. Use synthetic details only.
3. From a Python environment with this project's dependencies, run both commands below. They mint fresh users and create simulated orders. Keep the target limited to your own simulator.

```sh
python -m scripts.probe https://YOUR-HOST
python -m scripts.contract_checks https://YOUR-HOST
```

4. Use the README token flow in a separate MCP client. Select Streamable HTTP, set the `/mcp` URL and Bearer header, then list tools. Save evidence of the full eight-tool exchange with all tokens and IDs used for confirmation redacted. The web app's Inspector and the standalone MCP Inspector are different clients.
5. Test the demo from WALKTHROUGH.md on desktop and a phone. Confirm that the tool trace appears, the cart updates, old approval buttons deactivate, and live tracking appears in chat. Test speech with browser permission. Open the invite from a second device or independent browser session, add one dish and review as host.
6. Check `/api/status` for the active planner. If enabling Gemini, review provider cost and quota first. Benchmark the live configuration separately before attributing the local results to it. Use server-side spending controls. The public evaluation endpoint intentionally mints fresh users during judging.
7. Verify the service will stay available through **31 January 2027**. Monitor health, Neon usage, Render quotas and HTTPS. Keep the judge token contract accessible throughout the testing period. After judging, disable it or require a private key if appropriate.
8. Confirm the repository and live URL from a signed-out browser before submitting. The dashboard lists **27 December 2026, 11:59 PM IST** as the deadline and states that links lock at submission. Only attest to work you understand and can explain.

## Diagnosing a launch

| Symptom | Check |
| --- | --- |
| 421 on health or tools | Exact public Host, including port only if the proxy sends one |
| 403 on the token route | ENABLE_EVAL_TOKEN and EVAL_TOKEN_KEY, plus allowed Origin |
| 401 at /mcp | Fresh bearer on every request, including initialization |
| UI changes arrive all at once | Proxy buffering and streaming timeouts |
| Cart disappears on redeploy | Same Neon project, branch and database, plus the same signed-in user |
| Empty search | Active city, diet, allergens, budget, static availability and real dish names |
