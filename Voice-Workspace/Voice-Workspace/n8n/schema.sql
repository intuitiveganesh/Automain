-- Delivery claims for the "Voice: post-call entry" workflow. Run once in the Postgres database n8n's
-- "Postgres (voice receiver)" credential points at. Holds action ids and times only, no personal data.
CREATE TABLE IF NOT EXISTS voice_deliveries (
  action_id  text PRIMARY KEY,           -- the app's job id: the unique key lets only one execution claim it
  claimed_at timestamptz,                -- set while a write is in flight; NULL after a failed write
  done_at    timestamptz,                -- set once the destination write succeeded; never cleared
  attempts   integer NOT NULL DEFAULT 1  -- how many times it was claimed
);
