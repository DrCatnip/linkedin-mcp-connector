\set ON_ERROR_STOP on
BEGIN;
GRANT SELECT, INSERT ON public.users TO publisher_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.linkedin_connections TO publisher_app;
GRANT SELECT, INSERT, UPDATE ON public.linkedin_posts TO publisher_app;
GRANT SELECT ON public.alembic_version TO publisher_app;
GRANT USAGE ON SEQUENCE public.users_id_seq, public.linkedin_connections_id_seq,
    public.linkedin_posts_id_seq TO publisher_app;
COMMIT;
