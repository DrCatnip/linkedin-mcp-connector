"""Browser-owned billing flows. Payment credentials and checkout are never MCP tools."""

from datetime import UTC, datetime
from html import escape
import os

from flask import abort, redirect, request, url_for

import billing
import entitlements
import payment_inbox
from database import DATABASE_ERRORS
from payment_provider import ProviderError, configured_provider
from launch_web import metadata
from operational_health import log_event
import logging


def money(amount, currency):
    # INR checkout is the default. Display exact minor units even for custom currencies.
    digits = {"JPY": 0, "KRW": 0, "BHD": 3, "KWD": 3, "OMR": 3,
              "INR": 2, "USD": 2, "EUR": 2, "GBP": 2, "SGD": 2, "MYR": 2}.get(currency)
    if digits is None:
        return f"{currency} {amount:,} minor units"
    if not digits:
        return f"{currency} {amount:,}"
    whole, minor = divmod(amount, 10 ** digits)
    prefix = "₹" if currency == "INR" else currency + " "
    return f"{prefix}{whole:,}.{minor:0{digits}d}"


def commercial_details():
    tax = {
        "inclusive": "Displayed prices include applicable tax.",
        "exclusive": "Displayed prices exclude applicable tax.",
        "pending": "Tax and invoice treatment are awaiting approval.",
    }.get(os.getenv("BILLING_TAX_DISPLAY", "pending"), "Tax and invoice treatment are awaiting approval.")
    contact = os.getenv("BILLING_SUPPORT_CONTACT", "")[:254]
    merchant = os.getenv("BILLING_MERCHANT_NAME", "")[:180]
    address = os.getenv("BILLING_ADDRESS_POLICY", "pending")
    address_note = "Billing address requirements are awaiting review." if address == "pending" else (
        "The approved checkout may request a billing address." if address == "provider" else ""
    )
    return "".join(f"<p>{escape(value)}</p>" for value in (tax, merchant, contact, address_note) if value)


def register_billing(app, csrf, current_user, page, csrf_field):
    def provider_if_available():
        try:
            return configured_provider()
        except ProviderError:
            return None

    @app.get("/pricing")
    def pricing():
        provider = provider_if_available()
        table = ""
        for key, plan in entitlements.plans().items():
            history = f"{plan.history_days} days" if plan.history_days is not None else "Full history"
            action = ""
            if key != "free" and provider:
                action = f"""<form method="post" action="{url_for('billing_checkout')}">{csrf_field()}
                    <button name="plan" value="{escape(key)}">Open test checkout</button></form>"""
            table += f"""<section class="history-item">
                <h2>{escape(plan.name)}</h2><p><strong>{escape(money(plan.price_minor, plan.currency))} / month</strong></p>
                <ul><li>{plan.posts} posts per monthly usage period</li>
                <li>{plan.pending} pending scheduled posts</li>
                <li>{plan.accounts} connected LinkedIn account{'s' if plan.accounts != 1 else ''}</li>
                <li>{escape(history)}</li><li>ChatGPT MCP {'included' if plan.mcp_access else 'unavailable'}</li></ul>
                {action}</section>"""
        mode = "Razorpay test mode. No real charges." if provider else "Proposed pricing. Payments are disabled."
        return page("Pricing", f'<h1>Pricing</h1><p>{mode}</p>{commercial_details()}{table}<p><a href="/billing">View billing</a></p>',
                    head=metadata("Pricing | Social Publisher", "/pricing"))

    @app.get("/billing")
    def billing_page():
        user = current_user()
        if user is None:
            return redirect(url_for("login"))
        usage, current, payments = billing.billing_details(user["id"])
        plan = entitlements.plans()[usage["plan"]]
        price = ((current["amount_minor"], current["currency"]) if usage["plan"] != "free"
                 else (plan.price_minor, plan.currency))
        rows = "".join(
            f'<li>{escape(entitlements.plans()[item["plan"]].name)} · '
            f'{escape(money(item["amount_minor"], item["currency"]))} · '
            f'{datetime.fromtimestamp(item["received_at"], UTC):%Y-%m-%d} UTC · '
            f'{escape(item["payment_id"])}</li>' for item in payments
        )
        action = ""
        paid_date = (
            f'<p>Paid access ends {datetime.fromtimestamp(current["paid_until"], UTC):%Y-%m-%d %H:%M} UTC.</p>'
            if current and usage["plan"] != "free" else ""
        )
        mode = provider_if_available()
        if mode and current and current["open_slot"] and current["state"] not in ("cancelled", "expired"):
            if current["cancel_requested"]:
                action = "<p>Cancellation requested. Provider confirmation may take time.</p>"
            elif current["provider_id"]:
                action = f'<p>Cancellation stops future renewals. Verified paid access continues through its paid period.</p><form method="post" action="/billing/cancel">{csrf_field()}<button>Cancel test subscription or checkout</button></form>'
            elif current["state"] == "pending_payment":
                action = "<p>Checkout is awaiting provider reconciliation. Contact the operator before retrying.</p>"
        return page("Billing", f"""
            <h1>Billing</h1><p>{'Test mode. No real charges.' if mode else 'Payments disabled.'}</p>
            <p>Plan <strong>{escape(plan.name)}</strong> · {escape(usage["status"].replace("_", " "))}</p>
            <p>Monthly price {escape(money(*price))}</p>
            <p>Publishing allowance {usage["posts_remaining"]} remaining of {usage["posts_limit"]}</p>
            <p>Pending schedules {usage["pending"]} of {usage["pending_limit"]}</p>
            <p>Usage resets {escape(usage["reset_at"])}</p>
            {paid_date}{action}<p><a href="/pricing">Compare plans</a> · <a href="/dashboard">Back to dashboard</a></p>
            <h2>Payment history</h2><p>Payment summary for your records. Tax invoices are currently unavailable.</p>
            {f"<ul>{rows}</ul>" if rows else "<p>No payments recorded.</p>"}
        """)

    def error_page(error, status):
        return page("Billing request", f'<h1>Billing request</h1><p>{escape(str(error))}</p><p><a href="/billing">Back to billing</a></p>'), status

    @app.post("/billing/checkout")
    def billing_checkout():
        user = current_user()
        if user is None:
            return redirect(url_for("login"))
        provider = provider_if_available()
        if provider is None:
            abort(404)
        try:
            return redirect(billing.start_checkout(user["id"], request.form.get("plan", ""), provider), code=303)
        except billing.BillingError as error:
            return error_page(error, 409)
        except (ProviderError, *DATABASE_ERRORS):
            return error_page("Checkout could not be verified. Check Billing before trying again.", 503)

    @app.post("/billing/cancel")
    def billing_cancel():
        user = current_user()
        if user is None:
            return redirect(url_for("login"))
        provider = provider_if_available()
        if provider is None:
            abort(404)
        try:
            billing.cancel_subscription(user["id"], provider)
        except billing.BillingError as error:
            return error_page(error, 409)
        except (ProviderError, *DATABASE_ERRORS):
            return error_page("Cancellation could not be confirmed. Check Billing before trying again.", 503)
        return redirect(url_for("billing_page"), code=303)

    @app.post("/billing/webhooks/razorpay")
    @csrf.exempt
    def billing_webhook():
        provider = provider_if_available()
        if provider is None:
            abort(404)
        request.max_content_length = 65_536
        try:
            payment_inbox.accept(request.get_data(cache=False), request.headers.get("X-Razorpay-Signature"),
                                 request.headers.get("X-Razorpay-Event-Id"), provider)
        except billing.BillingError:
            return {"error": "invalid_event"}, 400
        except (ProviderError, *DATABASE_ERRORS):
            log_event(app.logger, logging.WARNING, "payment_webhook_storage_unavailable")
            return {"error": "temporarily_unavailable"}, 503
        return "", 204
