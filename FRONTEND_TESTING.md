# Frontend verification
Use the Windows demonstration described in [LOCAL_DEMONSTRATION.md](LOCAL_DEMONSTRATION.md). The browser suite requires the existing synthetic Pro fixture and simulator callback. Keep the simulator on localhost. Never point these tests at another deployment.

~~~powershell
npm.cmd --prefix frontend ci --ignore-scripts
Push-Location frontend
npx.cmd playwright install chromium --only-shell
npm.cmd run typecheck
npm.cmd run lint
npm.cmd test
npm.cmd run build
npm.cmd audit
Pop-Location
.\.venv\Scripts\python.exe -B verify_tests.py
$demo = Join-Path $env:LOCALAPPDATA 'LinkedInPublisherDemo'
.\.venv\Scripts\python.exe -B "$demo/demo.py" start
Push-Location frontend
npm.cmd run e2e
node qa/capture.mjs final
Pop-Location
git diff --check
~~~

Use `npm.cmd --prefix frontend run dev` for same-origin watch builds. Reload the browser after changes and restart the demo after server/template edits. Use `verify_tests.py --postgres` only with the dedicated disposable stage6_ci / stage6_test loopback server as described in DEPLOYMENT.md. It creates separate case databases. Never reuse the demo or an application DSN for this suite.

Playwright blocks foreign origins, checks the local simulator before acting and creates a unique test member for destructive actions. It confirms immediate publication, schedule edit, cancellation, worker publication, PKCE consent, token rotation, revocation, download, second-session invalidation and deletion. Other checks exercise filters, synthetic payment history, Free and Pro views, invalid input, busy state, mobile navigation, theme persistence, escape/focus, axe and same-session screenshots. Token values stay in memory. Failure traces are disabled. Generated screenshots, reports, test results and local build outputs are ignored.

Repeated sign-ins can consume the account limit within 15 minutes. Let the window expire. Do not relax limits. For isolated reruns on this workstation copy just demo.py and walkthrough.py to a fresh temporary folder, set the copied launcher ports to 18765 and 55439, start it, run its walkthrough.py seed and set ISOLATED_DEMO=1 for Playwright. Stop that copy after testing. The harness accepts only these two fixed localhost origins.

For Lighthouse, from frontend set CHROME_PATH to the isolated Playwright chrome-headless-shell.exe and run

~~~powershell
npx.cmd lighthouse http://127.0.0.1:8765/ --only-categories=performance,accessibility,best-practices --output=json --output-path=qa/output/lighthouse.json --quiet --chrome-flags="--headless --disable-background-networking --disable-sync --no-first-run"
~~~

## Local results on 12 December 2026

144 SQLite tests including the new throttling regression and 16 PostgreSQL tests passed. The original 159 remain intact. All 9 Vitest and 5 Playwright tests passed. No final failures, errors or skips. Earlier runs identified an incorrect test expectation about the success wording and a shared fixture rate limit. The latter produced three failed browser cases in a repeated run. Added explicit route/status assertions to prevent accessibility checks from accepting a login redirect. The final run used a fresh seeded simulator and normal limits. Its temporary services were stopped.

Type checks cover the client, tests and TypeScript configs. ESLint covers src. A clean npm ci and build, npm audit with zero reported vulnerabilities, Python syntax checks and git diff --check passed. CI definitions and native container checks await a separately approved checkpoint.
