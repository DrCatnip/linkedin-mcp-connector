# Rendering decision and contract
Keep Flask route ownership. Jinja autoescapes typed view data and wraps existing audited HTML fragments. A Vite TypeScript entry adds native DOM behavior. A full React migration would require duplicate form contracts, client state reconciliation and JSON endpoints for sensitive data. Neither a router nor a remote data cache is needed. Flask serves built assets through existing Caddy gates, avoiding a public static exception or a second deploy. No runtime Node, SPA fallback or Vite server.

|Route|Contract|
|---|---|
|/ /pricing /onboarding /legal/drafts|Public information subject to existing registration, commercial, indexing and draft gates|
|/signup /login /logout|Existing email/password forms and logout POST|
|/dashboard?view=write, queue, history or integrations|Authenticated GET views with overview default. Same user-scoped data and history policy|
|/publish /schedule /schedule/&lt;id&gt;/edit or cancel|Existing POST, CSRF, UUID for creation, explicit confirmation on publish and schedule. GET for scheduling and edits|
|/connect/linkedin /redirect /disconnect/&lt;id&gt;|Consent then OAuth callback, disconnect by POST|
|/integrations/mcp and consent or approve children|Existing client permissions, revocation and action approval|
|/billing plus checkout and cancel|Server-authorized test transactions only|
|/account plus password, export, delete|Existing CSRF, password and retention rules|

Machine routes including health, discovery, OAuth, MCP and webhook responses stay outside the page shell. No browser persistence of content or auth material. Only the theme is stored locally.

## Limits and recovery

Server HTML owns each full page. The overview includes the original quick composer inside a disclosure and preserves attempts and warnings. The dedicated studio uses the same macro. The unsubmitted example has no form. No drafts are saved. A rejected immediate submission may require re-entry. History pagination covers eight rows at a time within the latest 50 authorized attempts. Weekly dates use each scheduled wall time and the browser date for Today. The original UTC instant and offset rules remain on the server.

Only presentation behavior is added to browser throttling. The HTML variant returns 429 and Retry-After. JSON clients retain their response. Templates are packaged with the app and Flask serves /static/ui. The generated entry names are stable for nonce-restricted script loading. Revalidate them on release. Fingerprinted fonts and the illustration are built locally.

Rollback instructions are in DEPLOYMENT.md. For an isolated local comparison, use a separate checkout of bf1f8da with its own test configuration. No database downgrade is necessary.
