"""Public product information and explicit launch gates."""

from html import escape
from os import getenv
from urllib.parse import urlsplit

from linkedin_client import MAX_POST_LENGTH
from flask import render_template, abort, current_app, request, Response

from security_controls import enabled, indexing_enabled

DESCRIPTION = "Draft, confirm, and schedule member posts for LinkedIn with Social Publisher."


def registration_open():
    if current_app.config["APP_ENV"] == "production":
        return getenv("PUBLIC_REGISTRATION") == "true"
    return enabled("PUBLIC_REGISTRATION", default=current_app.config["APP_ENV"] == "development")


def origin():
    redirect = urlsplit(current_app.config["LINKEDIN_REDIRECT_URI"])
    return f"{redirect.scheme}://{redirect.netloc}"


def metadata(title, path):
    result = f'<meta name="description" content="{DESCRIPTION}"><meta property="og:title" content="{escape(title)}">'
    result += f'<meta property="og:description" content="{DESCRIPTION}"><meta property="og:type" content="website">'
    if indexing_enabled():
        canonical = escape(origin() + path)
        result += f'<link rel="canonical" href="{canonical}"><meta property="og:url" content="{canonical}">'
    return result


def landing(page):
    mcp = ("An approved private MCP client can prepare posts and schedules. You confirm each action on this site."
           if current_app.config.get("REMOTE_MCP") else
           "ChatGPT connection is available in approved private configurations. It is disabled in this environment.")
    content = render_template("home.html", mcp=mcp, signup=registration_open(), limit=MAX_POST_LENGTH)
    return page("LinkedIn publishing", content, layout="landing",
                head=metadata("LinkedIn publishing | Social Publisher", "/"))


def register_launch_pages(app, page):
    @app.get("/robots.txt")
    def robots():
        if not indexing_enabled():
            return Response("User-agent: *\nDisallow: /\n", mimetype="text/plain")
        return Response("User-agent: *\nAllow: /$\nAllow: /pricing$\nDisallow: /\nSitemap: " +
                        origin() + "/sitemap.xml\n", mimetype="text/plain")

    @app.get("/sitemap.xml")
    def sitemap():
        if not indexing_enabled():
            abort(404)
        base = escape(origin())
        return Response(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                        f'<url><loc>{base}/</loc></url><url><loc>{base}/pricing</loc></url></urlset>',
                        mimetype="application/xml")

    @app.get("/onboarding")
    def onboarding():
        return page("Onboarding", """<h1>Set up Social Publisher</h1>
            <ol><li>Sign in to your Free account.</li><li>Connect LinkedIn in the dashboard.</li>
            <li>If available, connect the approved private ChatGPT client from the integration page.</li>
            <li>Preview your first post. Confirm to publish now or choose a schedule.</li>
            <li>Review the outcome, remaining usage, and any subscriptions under Billing.</li></ol>
            <h2>Troubleshooting</h2><dl>
              <dt>LinkedIn expired or disconnected</dt><dd>Reconnect LinkedIn and check which schedules became due.</dd>
              <dt>MCP authorization expired or revoked</dt><dd>Reconnect the client. Workspace administrators may need to enable private MCP.</dd>
              <dt>Publishing failed or uncertain</dt><dd>Read the dashboard result. If delivery is uncertain, verify on LinkedIn before trying again.</dd>
              <dt>Publishing limit</dt><dd>Billing shows your allowance and UTC reset date.</dd>
            </dl><a href="/dashboard">Open dashboard</a>""")

    @app.get("/legal/drafts")
    def legal_drafts():
        if current_app.config["APP_ENV"] != "development":
            abort(404)
        return page("Policy drafts", """<h1>Draft policies for review</h1>
            <p><strong>Unapproved and unpublished. Owner and professional review required.</strong></p>
            <h2>Privacy</h2><p>We use account information and your authorized LinkedIn profile to operate the service.
            We store posts, schedules, authorization and billing records. Export and deletion are available in account settings.
            Limited financial records and encrypted backups can remain after deletion.</p>
            <h2>Terms and acceptable use</h2><p>Review content before approving publication.
            You must have permission to publish the content. Spam, impersonation, and attempts to evade platform controls are prohibited.</p>
            <h2>Subscriptions and cancellation</h2><p>Development prices are proposed. Cancellation stops future renewals when confirmed.
            Verified paid access lasts through the paid period.</p>
            <h2>Refunds and disputes</h2><p>Eligibility, procedures, and statutory rights require owner and professional review.</p>
            <p>Operator, privacy and grievance contacts, and support channels are awaiting owner approval.</p>""")
