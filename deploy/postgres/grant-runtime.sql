\set ON_ERROR_STOP on
BEGIN;
GRANT SELECT, INSERT ON public.users TO publisher_app;
GRANT UPDATE (password_hash), DELETE ON public.users TO publisher_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.linkedin_connections TO publisher_app;
GRANT SELECT, INSERT, UPDATE ON public.linkedin_posts TO publisher_app;
GRANT SELECT ON public.alembic_version TO publisher_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.mcp_oauth_codes TO publisher_app;
GRANT SELECT, INSERT, DELETE ON public.mcp_access_tokens TO publisher_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.mcp_action_approvals TO publisher_app;
GRANT SELECT, INSERT, UPDATE ON public.billing_subscriptions TO publisher_app;
GRANT SELECT, INSERT ON public.billing_payments TO publisher_app;
GRANT SELECT, INSERT, UPDATE ON public.billing_webhook_events TO publisher_app;
GRANT SELECT, INSERT, DELETE ON public.publishing_usage TO publisher_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.mcp_refresh_families TO publisher_app;
GRANT SELECT, INSERT, UPDATE ON public.mcp_refresh_tokens TO publisher_app;
GRANT SELECT, INSERT ON public.mcp_family_access TO publisher_app;
GRANT SELECT, INSERT, UPDATE ON public.account_security TO publisher_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.security_rate_limits TO publisher_app;
GRANT SELECT, INSERT ON public.retained_financial_records TO publisher_app;
GRANT SELECT, INSERT, UPDATE ON public.payment_event_inbox TO publisher_app;
GRANT SELECT, INSERT ON public.financial_review_events TO publisher_app;
GRANT USAGE ON SEQUENCE public.users_id_seq, public.linkedin_connections_id_seq,
    public.linkedin_posts_id_seq TO publisher_app;
COMMIT;
