-- Extensions are also created by the Alembic migration; this only covers the
-- case where the application role is not allowed to create them.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS citext;
