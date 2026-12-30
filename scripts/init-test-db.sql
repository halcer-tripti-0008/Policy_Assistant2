-- Runs automatically once when the PostgreSQL volume is initialized.
-- Enables pgvector on the primary database and creates a dedicated test database.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE DATABASE policy_assistant_test;

\connect policy_assistant_test
CREATE EXTENSION IF NOT EXISTS vector;
