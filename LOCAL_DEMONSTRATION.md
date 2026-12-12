# Local product demonstration

Open [Social Publisher](http://127.0.0.1:8765/). The demo uses the actual
development dashboard, remote MCP server and scheduling worker from this
checkout. PostgreSQL listens on 127.0.0.1:55437 and uses a separate local
cluster. Docker Engine was unavailable. The demo uses the existing Python
environment and portable PostgreSQL installation. Caddy is not part of
this run.

## Start, check and stop

Run these commands from the repository in a VS Code PowerShell terminal.
The demo preserves synthetic data across restarts. Before first launch from a fresh
checkout run `npm.cmd --prefix frontend ci --ignore-scripts` and
`npm.cmd --prefix frontend run build`. For editing use
`npm.cmd --prefix frontend run dev` and reload the same localhost URL.
See [frontend verification](FRONTEND_TESTING.md) for browser and unit commands.

~~~powershell
$demo = Join-Path $env:LOCALAPPDATA 'LinkedInPublisherDemo'
.\.venv\Scripts\python.exe -B "$demo/demo.py" start
.\.venv\Scripts\python.exe -B "$demo/demo.py" status
.\.venv\Scripts\python.exe -B "$demo/demo.py" operations
.\.venv\Scripts\python.exe -B "$demo/demo.py" stop
~~~

Keep using the dedicated demo launcher. It sets a fresh development
environment, disables dotenv loading, limits listeners to loopback, and
intercepts LinkedIn and Razorpay in the demo processes. The checkout
simulator stays on localhost, collects no payment details, and exercises
the application's signed webhook and payment worker.

## Try the workflows

Use **publisher-demo@example.test** with **Demo-Only-2026!Orbit** at
[Log in](http://127.0.0.1:8765/login). This is a synthetic fixture. To try
registration and the Free plan yourself, create a different synthetic
account at [Sign up](http://127.0.0.1:8765/signup). Avoid real personal
data or payment information.

1. From Integrations, choose **Connect LinkedIn** or **Connect or reconnect LinkedIn** and approve consent.
   The browser goes through the local provider simulator and returns through
   the application's OAuth callback. The seeded account is already connected.
2. Open [Post studio](http://127.0.0.1:8765/dashboard?view=write), write a post,
   choose **Review post** and verify the profile and text in the confirmation dialog.
   Only **Publish to LinkedIn** sends it to the local simulator. Posts show mock identifiers and
   remain in the disposable history.
3. Open [Schedule](http://127.0.0.1:8765/schedule) and set a future local
   time and timezone. Use the confirmation control to save. Use **Cancel**
   on the dashboard to cancel a pending item. The seeded account has a
   future schedule, a cancelled schedule, and a rehearsal dispatched by
   the worker through the simulator.
4. Visit [Pricing](http://127.0.0.1:8765/pricing) on a new Free account.
   Select a test checkout and confirm the simulated payment. The worker
   updates [Billing](http://127.0.0.1:8765/billing) after processing the
   signed event. The seeded Pro account has sample usage and one payment.
5. See [MCP integration](http://127.0.0.1:8765/integrations/mcp) and run
   the loopback MCP client command below for consent, PKCE token exchange,
   refresh rotation, tool discovery, and preview. The script revokes its
   own test session afterward.
6. Open [Account](http://127.0.0.1:8765/account) to change a password or
   export your data. Try deletion with a new fixture account without a
   subscription. This preserves the seeded walkthrough.

~~~powershell
$demo = Join-Path $env:LOCALAPPDATA 'LinkedInPublisherDemo'
.\.venv\Scripts\python.exe -B "$demo/walkthrough.py" verify
.\.venv\Scripts\python.exe -B "$demo/walkthrough.py" mcp
~~~

The MCP server is at [localhost /mcp](http://127.0.0.1:8765/mcp).
Check [web readiness](http://127.0.0.1:8765/health/ready) and
[MCP readiness](http://127.0.0.1:8765/health/mcp). The local operations
command reports PostgreSQL, worker heartbeat, queue and disk status.

## Windows measurements

These measurements used the running Windows demo and its synthetic data.
Working sets are summed by service and include shared pages. Private
memory is shown separately. CPU activity is relative to one logical core
during a short idle sample. A second, disposable run on alternate
loopback ports verified clean initial setup and orderly shutdown.

| Service | Working set | Private memory | Idle CPU |
| --- | ---: | ---: | ---: |
| Web and MCP | 124.82 MiB | 103.12 MiB | 0.35% |
| PostgreSQL | 125.64 MiB | 29.84 MiB | 0.14% |
| Scheduling worker | 118.71 MiB | 97.96 MiB | 0.28% |

PostgreSQL used 48.07 MiB of disk. The demo directory used 48.10 MiB at
measurement time, excluding the existing repository, Python environment
and portable PostgreSQL executables. Startup to ready took 18.79 seconds
from an empty directory, or 6.60 seconds with PostgreSQL already running.
Twelve loopback samples per route gave median times of 21.39 ms for
landing, 9.45 ms for readiness, 12.36 ms for MCP health and 7.34 ms for
MCP metadata.

This idle footprint is small relative to the proposed 2 OCPU / 12 GB
Oracle VM. Linux ARM64 container overhead, TLS proxying, loaded throughput,
database storage growth, and external request timing still need measurement
on the authorized VM.

## Troubleshooting

- If localhost does not load, run the status command and check web.log,
  worker.log and postgres.log in the demo directory. Use the supplied stop
  and start commands. Keep both ports on loopback and diagnose any port
  conflict before restarting.
- If Billing shows a pending result, wait for the worker and refresh
  Billing. The operations command reports whether the inbox event is done.
- If you lose the fixture login, register a fresh synthetic account. Leave
  demo-state.json private in the local directory and keep it out of Git.
- If portable PostgreSQL is no longer under the recorded Windows temp
  path, point the launcher to the existing portable tools before starting.
  Do not point the launcher at an existing PostgreSQL data directory.

## Production readiness and Oracle

The [per-CVE review](DEPLOYMENT_HIGH_CVE_REVIEW.md) excludes eight of the 28
reviewed High findings from the configured production paths and leaves
20 open. No production packages or application source changed. The
PostgreSQL libxml2 decision remains pending. [Owner decision sheet](DEPLOYMENT_OWNER_DECISIONS.md)

The existing OCI monitor restarted with a valid browser session. Its
13:34:10 IST capacity report on 12 December 2026 found no host capacity
in Mumbai for A1 2 OCPUs / 12 GB, 1 / 6 GB, 2 / 8 GB or 1 / 4 GB. It checks
about every 30 minutes, shows a desktop alert when capacity appears, and
stops when authentication expires. The instructions are in
%LOCALAPPDATA%\OCI-CLI-Stage6B\CAPACITY_MONITOR.md. Use Oracle browser
sign-in privately to renew. Even with available capacity, verify the
complete ₹0 estimate and obtain separate approval before provisioning.
