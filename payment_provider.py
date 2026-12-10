"""Razorpay's test API and signed webhook boundary."""

import hashlib
import hmac
import os
import re

import requests


class ProviderError(RuntimeError):
    pass


class CheckoutNotStarted(ProviderError):
    """No subscription-creation request was sent."""


def identifier(value, prefix):
    return isinstance(value, str) and re.fullmatch(prefix + r"[A-Za-z0-9]{1,80}", value) is not None


def hosted_checkout(value):
    if not isinstance(value, str) or not re.fullmatch(r"https://(?:rzp\.io|rzp\.in)/[A-Za-z0-9/_-]{1,200}", value):
        raise ProviderError("The provider could not return a trusted checkout link.")
    return value


class RazorpayTest:
    def __init__(self, key_id, secret, webhook_secret, merchant, price_ids):
        if (not identifier(key_id, "rzp_test_") or not secret or not webhook_secret
            or secret == webhook_secret or not identifier(merchant, "acc_")
            or not all(identifier(value, "plan_") for value in price_ids.values())
            or len(set(price_ids.values())) != len(price_ids)):
            raise ProviderError("Razorpay test-mode settings are incomplete or invalid.")
        self._auth = (key_id, secret)
        self._webhook_secret = webhook_secret.encode()
        self.merchant = merchant
        self.price_ids = price_ids

    def verify_signature(self, raw, signature):
        if not isinstance(signature, str) or re.fullmatch(r"[0-9a-f]{64}", signature) is None:
            return False
        return hmac.compare_digest(hmac.new(self._webhook_secret, raw, hashlib.sha256).hexdigest(), signature)

    def _request(self, method, path, data=None):
        try:
            response = requests.request(
                method, "https://api.razorpay.com/v1/" + path, json=data,
                auth=self._auth, allow_redirects=False, timeout=(5, 12),
            )
            if 200 <= response.status_code < 300:
                result = response.json()
                if isinstance(result, dict):
                    return result
        except (requests.RequestException, ValueError):
            pass
        raise ProviderError("Razorpay test service could not verify the request.")

    def create_checkout(self, price_id, amount, currency, reference, deadline):
        try:
            item = self._request("GET", "plans/" + price_id)
        except ProviderError as error:
            raise CheckoutNotStarted(str(error)) from None
        pricing = item.get("item")
        if (item.get("id") != price_id or item.get("period") != "monthly" or item.get("interval") != 1
            or not isinstance(pricing, dict) or pricing.get("amount") != amount or pricing.get("currency") != currency):
            raise CheckoutNotStarted("The provider plan price or billing interval does not match.")
        result = self._request("POST", "subscriptions", {
            "plan_id": price_id, "total_count": 12, "quantity": 1, "customer_notify": False,
            "expire_by": deadline, "notes": {"app_checkout": reference},
        })
        if not identifier(result.get("id"), "sub_") or not same_subscription(result, price_id, reference):
            raise ProviderError("Razorpay returned an unexpected subscription.")
        return result["id"], hosted_checkout(result.get("short_url"))

    def get_subscription(self, reference):
        if not identifier(reference, "sub_"):
            raise ProviderError("Invalid provider subscription reference.")
        return self._request("GET", "subscriptions/" + reference)

    def cancel(self, reference, *, at_period_end):
        if not identifier(reference, "sub_"):
            raise ProviderError("Invalid provider subscription reference.")
        result = self._request("POST", "subscriptions/" + reference + "/cancel",
                               {"cancel_at_cycle_end": at_period_end})
        if result.get("id") != reference:
            raise ProviderError("The provider could not confirm cancellation.")
        return result


def same_subscription(entity, price_id, reference):
    notes = entity.get("notes")
    return (entity.get("plan_id") == price_id and type(entity.get("quantity")) is int
            and entity["quantity"] == 1 and isinstance(notes, dict) and notes.get("app_checkout") == reference)


def configured_provider(environ=None):
    values = os.environ if environ is None else environ
    mode = values.get("BILLING_MODE", "disabled")
    if mode == "disabled":
        return None
    if mode != "razorpay_test":
        raise ProviderError("Only Razorpay test mode can be enabled.")
    if values.get("APP_ENV", "development").strip().lower() != "development":
        raise ProviderError("Razorpay test mode requires an isolated development deployment.")
    return RazorpayTest(
        values.get("RAZORPAY_TEST_KEY_ID", ""), values.get("RAZORPAY_TEST_KEY_SECRET", ""),
        values.get("RAZORPAY_TEST_WEBHOOK_SECRET", ""), values.get("RAZORPAY_TEST_ACCOUNT_ID", ""),
        {plan: values.get(f"RAZORPAY_TEST_{plan.upper()}_PLAN", "") for plan in ("pro", "business")},
    )
