# Round 2 deployment checklist

The package includes a single-instance template. Publishing, paying for hosting, and submitting locked links remain separate decisions.

## Runtime

Use one Python 3.12 process behind HTTPS with a writable persistent volume. Install `requirements.txt` and start from the repository root. The Dockerfile uses port 8000 and writes to `/var/data`. The Python service template in `render.yaml` uses the host's assigned port. **The Render Starter template and its persistent disk are paid resources.** Do not apply the template without checking its cost.

```sh
python -m uvicorn twiggy.main:app --host 0.0.0.0 --port "$PORT" --timeout-graceful-shutdown 5 --no-access-log
```

| Setting | Value for judging |
| --- | --- |
| TWIGGY_DB | A writable path on the persistent disk, e.g. `/var/data/twiggy.db` |
| EXTRA_HOSTS | The exact public hostname, without scheme or slash. Example `twiggy.example.org` |
| EXTRA_ORIGINS | The full public browser origin, e.g. `https://twiggy.example.org`. Add a separate trusted Inspector origin only if needed. |
| ENABLE_EVAL_TOKEN | `true` |
| EVAL_TOKEN_KEY | Leave unset or empty. The judges supply a profile without a shared key. |
| STEP_SECONDS, PREVIEW_TTL | `20`, `180` |
| MODEL_NAME, MODEL_KEY | Leave both empty for the measured local mode. A Gemini deployment needs a valid model name and server-side secret. |

Use the hosting service's environment settings. Running Uvicorn directly does not read a local .env file automatically. Enter the assigned hostname and HTTPS origin before testing the public URL. Both the app middleware and MCP SDK check them. A wrong host can fail even the health check. Pass the Host and Authorization headers unchanged. Disable proxy buffering for SSE and preserve long-lived connections.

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
7. Verify the service will stay available through **31 January 2027**. Monitor health, disk usage, provider quota and HTTPS. Keep the judge token contract accessible throughout the testing period. After judging, disable it or require a private key if appropriate.
8. Confirm the repository and live URL from a signed-out browser before submitting. The dashboard lists **27 December 2026, 11:59 PM IST** as the deadline and states that links lock at submission. Only attest to work you understand and can explain.

## Diagnosing a launch

| Symptom | Check |
| --- | --- |
| 421 on health or tools | Exact public Host, including port only if the proxy sends one |
| 403 on the token route | ENABLE_EVAL_TOKEN and EVAL_TOKEN_KEY, plus allowed Origin |
| 401 at /mcp | Fresh bearer on every request, including initialization |
| UI changes arrive all at once | Proxy buffering and streaming timeouts |
| Cart disappears on redeploy | Mount path, file ownership and whether the volume persists |
| Empty search | Active city, diet, allergens, budget, static availability and real dish names |
