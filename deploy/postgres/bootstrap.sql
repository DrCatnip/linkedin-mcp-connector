\set ON_ERROR_STOP on
BEGIN;

SELECT 'CREATE ROLE publisher_clients NOLOGIN'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'publisher_clients')
\gexec
SELECT 'CREATE ROLE publisher_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'publisher_owner')
\gexec
SELECT 'CREATE ROLE publisher_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'publisher_app')
\gexec

GRANT publisher_clients TO publisher_owner, publisher_app;
ALTER DATABASE publisher OWNER TO publisher_owner;
REVOKE ALL ON DATABASE publisher FROM PUBLIC;
GRANT CONNECT ON DATABASE publisher TO publisher_app;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO publisher_app;
COMMIT;
