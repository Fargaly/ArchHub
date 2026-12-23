"""SQLite DAO for the ArchHub Cloud backend.

Schema matches docs/BACKEND_SPEC.md:
  users     — one row per signed-up email
  codes     — one-time sign-in codes minted by Google sign-in (5 min TTL)
  tokens    — bearer tokens issued after exchange
  usage_log — one row per chat turn for billing audit

Single-file SQLite is the right call at <10K users. Migrating to
Postgres later is a sed-style schema lift; the DAO surface stays
identical.

NOT thread-safe by default — every coroutine that wants the
connection grabs it via `connect()` which returns a fresh one
(SQLite handles per-conn locking). Concurrency is fine at hundreds
of req/sec on a single instance.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import Iterable, Optional

import config


# Bearer-token lifetime. One shared constant: auth.exchange_code
# returns this same value to the client as `expires_at`, and
# issue_token stamps `tokens.expires_at = created_at + TOKEN_TTL_SECONDS`
# so the client's expiry and the server's enforced expiry AGREE.
# A token past this is rejected by user_for_token (server-side enforced).
TOKEN_TTL_SECONDS = 90 * 24 * 3600   # 90 days


# ---------------------------------------------------------------------------
# Test / seed account predicate  (founder-cockpit honesty, 2026-06-22)
# ---------------------------------------------------------------------------
# Automated smoke / live-verify probes (scripts/reality_smoke.py) historically
# POSTed throwaway signups to the LIVE registration endpoint, polluting the
# production users table with synthetic rows shaped like
#   reality+smoketest<unix-ts>@archhub.io
# The cockpit counted these honestly, so every users / MRR / signups number was
# junk. `is_test_account_email` is the ONE predicate that recognises such a
# synthetic row so the cockpit can report REAL business numbers (test accounts
# surfaced separately, never silently dropped) and the founder-gated purge can
# delete exactly — and only — these rows.
#
# Precision matters: archhub.io is ArchHub's OWN domain, so a blanket
# "@archhub.io is a test account" rule would wrongly flag a genuine staff
# mailbox (e.g. staff@archhub.io). The synthetic accounts ALWAYS carry a
# tell-tale local-part marker — a "+smoketest"/"+test" sub-address, or a
# "reality+" / "smoketest" / "test" prefix — so we require BOTH the internal
# domain AND a synthetic-looking local part before excluding on the domain
# alone. The sub-address markers ("+smoketest", "+test", "reality+") match on
# ANY domain (a probe could target a different host), but a plain personal
# Gmail with no marker is never touched.
#
# The founder's own address (a plain mailbox) has no marker and a
# non-internal domain → never matched. Genuine staff like staff@archhub.io →
# no synthetic local-part marker → never matched.
_TEST_ACCOUNT_INTERNAL_DOMAIN = "archhub.io"

# Sub-address markers anywhere in the email (case-insensitive). A '+tag' style
# address used by the probes — unambiguous, never a real customer login.
_TEST_ACCOUNT_SUBSTRINGS = ("+smoketest", "+test")

# Local-part prefixes that only a synthetic probe account uses.
_TEST_ACCOUNT_LOCALPART_PREFIXES = ("reality+", "smoketest", "test+", "test@")

# Throwaway / disposable domains that are ONLY ever used for test or seed
# accounts — a registration on one of these is synthetic on its face,
# regardless of the local part. Includes the public throwaway providers plus
# the cockpit test-suite's own domain. Unifying the two cockpit features that
# each grew their own marker list, this is the single canonical set.
_TEST_ACCOUNT_DOMAINS = frozenset({
    "example.com",
    "test.com",
    "mailinator.com",
    "example.org",
    "archhub-cockpit-test.com",
})


def _norm_email(email: Optional[str]) -> str:
    """Lower-cased + trimmed email, matching how the DB stores it."""
    return (email or "").strip().lower()


def _protected_emails() -> set:
    """Emails that MUST NEVER be classified as a test account or purged
    regardless of marker / domain match — first and foremost the configured
    founder, so 'purge test users' can never delete the operator's own account
    even if their address happens to match a test pattern (e.g. the founder
    signs in with a throwaway-domain address in the cockpit test-suite)."""
    try:
        return set(config.founder_emails())
    except Exception:
        return set()


def is_test_account_email(email: Optional[str]) -> bool:
    """True iff `email` is a synthetic test/seed account (a smoke-probe row),
    NOT a genuine user or staff mailbox.

    Matches (case-insensitive):
      * a '+smoketest' or '+test' sub-address on ANY domain
      * a local part starting 'reality+' / 'smoketest' / 'test+' (the probe
        shapes) on ANY domain
      * a throwaway / disposable domain (example.com, test.com, mailinator.com,
        example.org, archhub-cockpit-test.com) — synthetic regardless of the
        local part
      * the internal '@archhub.io' domain WHEN the local part also looks
        synthetic (contains '+' or starts reality/smoketest/test) — so a
        genuine staff '@archhub.io' mailbox is NOT flagged.

    A protected email (the configured founder) is NEVER flagged, even if it
    matches a pattern above — so the operator's own account is always treated
    as a real user and can never be purged.
    """
    e = _norm_email(email)
    if not e or "@" not in e:
        return False
    # The founder (and any other protected mailbox) is never a test account.
    if e in _protected_emails():
        return False
    local, _, domain = e.partition("@")
    # Sub-address markers — unambiguous on any domain.
    for s in _TEST_ACCOUNT_SUBSTRINGS:
        if s in e:
            return True
    # Probe local-part prefixes — synthetic on any domain.
    for p in _TEST_ACCOUNT_LOCALPART_PREFIXES:
        if local.startswith(p) or e.startswith(p):
            return True
    # Throwaway / disposable domains — synthetic on their face.
    if domain in _TEST_ACCOUNT_DOMAINS:
        return True
    # Internal domain: flag ONLY when the local part is itself synthetic, so
    # real staff @archhub.io are never excluded.
    if domain == _TEST_ACCOUNT_INTERNAL_DOMAIN:
        if ("+" in local
                or local.startswith("reality")
                or local.startswith("smoketest")
                or local.startswith("test")):
            return True
    return False


# SQL fragment + params that reproduce `is_test_account_email` inside a
# WHERE clause, so the count/aggregate helpers can exclude (or isolate) test
# rows in a single query instead of pulling every row into Python. Kept in
# lock-step with the function above — the test-suite asserts they AGREE on a
# representative sample so the two never drift.
#   `col` is the email column name (already lower-cased in storage; we LOWER()
#   defensively in case a legacy row was inserted un-normalised).
def _test_account_sql(col: str = "email") -> tuple[str, list]:
    c = f"LOWER({col})"
    clauses = [
        f"{c} LIKE '%+smoketest%'",
        f"{c} LIKE '%+test%'",
        f"{c} LIKE 'reality+%'",
        f"{c} LIKE 'smoketest%'",
        f"{c} LIKE 'test+%'",
        # internal domain with a synthetic local part
        f"({c} LIKE '%@{_TEST_ACCOUNT_INTERNAL_DOMAIN}' AND ("
        f"  {c} LIKE '%+%@{_TEST_ACCOUNT_INTERNAL_DOMAIN}'"
        f"  OR {c} LIKE 'reality%@{_TEST_ACCOUNT_INTERNAL_DOMAIN}'"
        f"  OR {c} LIKE 'smoketest%@{_TEST_ACCOUNT_INTERNAL_DOMAIN}'"
        f"  OR {c} LIKE 'test%@{_TEST_ACCOUNT_INTERNAL_DOMAIN}'"
        f"))",
    ]
    # Throwaway / disposable domains — synthetic on their face, any local part.
    for d in sorted(_TEST_ACCOUNT_DOMAINS):
        clauses.append(f"{c} LIKE '%@{d}'")
    matcher = "(" + " OR ".join(clauses) + ")"
    # A protected email (the founder) is NEVER a test account — exclude it so
    # the SQL stays in lock-step with `is_test_account_email`.
    protected = sorted(_protected_emails())
    if protected:
        ph = ",".join("?" for _ in protected)
        return f"({matcher} AND {c} NOT IN ({ph}))", list(protected)
    return matcher, []


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            TEXT PRIMARY KEY,
    email         TEXT UNIQUE NOT NULL,
    created_at    INTEGER NOT NULL,
    plan          TEXT NOT NULL DEFAULT 'trial',
    stripe_id     TEXT,
    period_end    INTEGER,
    msg_limit     INTEGER NOT NULL DEFAULT 30,
    msg_used      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS watch_grants (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL REFERENCES users(id),
    grantee_id TEXT NOT NULL REFERENCES users(id),
    session_id TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL,
    revoked_at REAL,
    updated_at REAL,
    projection TEXT,
    CHECK (owner_id != grantee_id)
);
CREATE INDEX IF NOT EXISTS watch_by_owner ON watch_grants(owner_id);
CREATE INDEX IF NOT EXISTS watch_by_grantee ON watch_grants(grantee_id);
CREATE INDEX IF NOT EXISTS watch_expiry ON watch_grants(expires_at) WHERE projection IS NOT NULL;

CREATE TABLE IF NOT EXISTS codes (
    code            TEXT PRIMARY KEY,
    user_id         TEXT NOT NULL,
    code_challenge  TEXT NOT NULL,
    expires_at      INTEGER NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS social_oauth_states (
    nonce          TEXT PRIMARY KEY,
    user_id        TEXT NOT NULL,
    device_id      TEXT NOT NULL,
    session_digest TEXT NOT NULL,
    provider       TEXT NOT NULL,
    return_url     TEXT NOT NULL,
    created_at     INTEGER NOT NULL,
    expires_at     INTEGER NOT NULL,
    used_at        INTEGER,
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS social_oauth_grants (
    handle          TEXT PRIMARY KEY,
    user_id         TEXT NOT NULL,
    device_id       TEXT NOT NULL,
    session_digest  TEXT NOT NULL,
    provider        TEXT NOT NULL,
    account_id      TEXT NOT NULL,
    name            TEXT NOT NULL,
    encrypted_payload TEXT NOT NULL,
    created_at      INTEGER NOT NULL,
    expires_at      INTEGER NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id)
);

-- Meta inbox (Page Messenger, Instagram DMs): which ArchHub account connected a
-- Meta account id (a Page id or an Instagram account id; Meta graph ids never
-- collide), written when its grant is consumed, and the bounded message copy
-- Meta's webhooks deliver for it. phone_number_id holds that receiving account id.
-- The table names and 'whatsapp' column default predate D-075 (WhatsApp Business
-- removed); they are kept so no stored row is dropped.
CREATE TABLE IF NOT EXISTS whatsapp_numbers (
    phone_number_id TEXT PRIMARY KEY,
    user_id         TEXT NOT NULL,
    linked_at       INTEGER NOT NULL,
    network         TEXT NOT NULL DEFAULT 'whatsapp',
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS whatsapp_messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         TEXT NOT NULL,
    phone_number_id TEXT NOT NULL,
    wamid           TEXT NOT NULL,
    direction       TEXT NOT NULL,
    contact         TEXT NOT NULL,
    contact_name    TEXT NOT NULL,
    kind            TEXT NOT NULL,
    text            TEXT NOT NULL,
    sent_at         INTEGER NOT NULL,
    received_at     INTEGER NOT NULL,
    network         TEXT NOT NULL DEFAULT 'whatsapp',
    UNIQUE (phone_number_id, wamid)
);
CREATE INDEX IF NOT EXISTS idx_whatsapp_messages_user ON whatsapp_messages(user_id, id);

CREATE TABLE IF NOT EXISTS tokens (
    token         TEXT PRIMARY KEY,   -- token_digest(bearer), never the bearer
    user_id       TEXT NOT NULL,
    created_at    INTEGER NOT NULL,
    last_used_at  INTEGER,
    -- Absolute server-side expiry (epoch seconds). A token whose
    -- expires_at is in the past fails auth in user_for_token — the
    -- 90-day lifetime is enforced HERE, not just promised client-side.
    expires_at    INTEGER,
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS usage_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT NOT NULL,
    ts          INTEGER NOT NULL,
    model       TEXT NOT NULL,
    input_toks  INTEGER NOT NULL,
    output_toks INTEGER NOT NULL,
    cost_micros INTEGER NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_codes_user ON codes(user_id);
CREATE INDEX IF NOT EXISTS idx_tokens_user ON tokens(user_id);
CREATE INDEX IF NOT EXISTS idx_usage_user_ts ON usage_log(user_id, ts);

-- Companies / multi-seat -------------------------------------------------
-- A "company" is a billing + membership unit. The Studio ($79) and Firm
-- ($299) plans pay per company and ship N seats. Solo users continue to
-- bill on the legacy `users.plan` column — they don't need a company row.
CREATE TABLE IF NOT EXISTS companies (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    slug            TEXT UNIQUE,
    owner_user_id   TEXT NOT NULL,
    plan            TEXT NOT NULL DEFAULT 'studio',
    seat_limit      INTEGER NOT NULL DEFAULT 5,
    billing_email   TEXT,
    stripe_customer_id  TEXT,
    stripe_subscription_id TEXT,
    period_end      INTEGER,
    created_at      INTEGER NOT NULL,
    FOREIGN KEY (owner_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS company_members (
    company_id      TEXT NOT NULL,
    user_id         TEXT NOT NULL,
    role            TEXT NOT NULL DEFAULT 'member',
    joined_at       INTEGER NOT NULL,
    invited_by_user_id  TEXT,
    PRIMARY KEY (company_id, user_id),
    FOREIGN KEY (company_id) REFERENCES companies(id),
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS company_invites (
    token           TEXT PRIMARY KEY,
    company_id      TEXT NOT NULL,
    email           TEXT NOT NULL,
    role            TEXT NOT NULL DEFAULT 'member',
    invited_by_user_id TEXT NOT NULL,
    expires_at      INTEGER NOT NULL,
    accepted_at     INTEGER,
    FOREIGN KEY (company_id) REFERENCES companies(id)
);

CREATE INDEX IF NOT EXISTS idx_companies_owner ON companies(owner_user_id);
CREATE INDEX IF NOT EXISTS idx_company_members_user ON company_members(user_id);

-- Community membership, recorded ONLY from a join-code the cloud verified
-- against the community owner's key. A community key named on the wire is a
-- claim; a row here is a membership. Gates both read and write of the shared
-- community replica, exactly as company_members gates the firm replica.
CREATE TABLE IF NOT EXISTS community_members (
    community_id    TEXT NOT NULL,
    user_id         TEXT NOT NULL,
    role            TEXT NOT NULL DEFAULT 'member',
    owner_pub       TEXT NOT NULL,
    joined_at       INTEGER NOT NULL,
    -- How this membership was established: 'join' (a join-code verified against the enrolled owner),
    -- 'create' (the cloud allocated the community to this creator) or 'platform' (the default community
    -- at sign-in). NULL = a row recorded before owners were enrolled; it is kept but grants nothing.
    verified_by     TEXT,
    PRIMARY KEY (community_id, user_id),
    FOREIGN KEY (user_id) REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS idx_community_members_user ON community_members(user_id);
-- The community's owner, enrolled on the cloud independently of any join-code:
-- a join-code is checked against THIS key, never against the key it carries.
-- Rows come only from an authoritative record: a community the cloud allocated to
-- its signed-in creator, a founder recovery bound to a real account, or the
-- platform's own default community (owner_user_id NULL). Old membership rows are
-- never a source: they only repeat what self-asserted join-codes claimed.
CREATE TABLE IF NOT EXISTS community_owners (
    community_id    TEXT PRIMARY KEY,
    owner_user_id   TEXT,
    owner_pub       TEXT NOT NULL,
    enrolled_at     INTEGER NOT NULL
);
-- The founder review of the Community Brain (ADGR-0004): one row per version
-- (hlc) of a community fragment a member contributed. Other members pull a
-- version only once it is admitted; the contributor always sees their own.
CREATE TABLE IF NOT EXISTS community_reviews (
    community_id    TEXT NOT NULL,
    fragment_id     TEXT NOT NULL,
    hlc             TEXT NOT NULL,
    contributor     TEXT NOT NULL,
    text            TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    submitted_at    INTEGER NOT NULL,
    decided_by      TEXT,
    decided_at      INTEGER,
    PRIMARY KEY (community_id, fragment_id, hlc)
);
CREATE INDEX IF NOT EXISTS idx_community_reviews_status ON community_reviews(status);
-- A member who left a community stays out: sign-in never re-adds them.
CREATE TABLE IF NOT EXISTS community_optouts (
    community_id    TEXT NOT NULL,
    user_id         TEXT NOT NULL,
    left_at         INTEGER NOT NULL,
    PRIMARY KEY (community_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_company_invites_company ON company_invites(company_id);
CREATE INDEX IF NOT EXISTS idx_company_invites_email ON company_invites(email);

-- Hosted-AI credit grants (Model C, founder 2026-05-31) -----------------
-- Each purchased credit pack ($10 = 1,000 messages) inserts ONE row.
-- `remaining` decrements one-per-message while the workspace is in
-- `hosted` AI mode; `expires_at` is granted_at + CREDIT_PACK.rollover_days
-- (60 days) so unused credits roll over then lapse. The live balance is
-- SUM(remaining) over rows with expires_at > now (see credit_balance()).
-- Exactly one of (user_id, company_id) identifies the owning workspace:
-- solo/trial actors grant on user_id; company workspaces on company_id —
-- mirroring the msg_used billing-actor split.
CREATE TABLE IF NOT EXISTS credit_grants (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT,
    company_id  TEXT,
    messages    INTEGER NOT NULL,       -- size of the pack as purchased
    remaining   INTEGER NOT NULL,       -- decremented per hosted message
    source      TEXT NOT NULL DEFAULT 'credit_pack',
    stripe_event_id TEXT,               -- idempotency for webhook replays
    granted_at  INTEGER NOT NULL,
    expires_at  INTEGER NOT NULL,       -- granted_at + rollover_days
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (company_id) REFERENCES companies(id)
);

CREATE INDEX IF NOT EXISTS idx_credit_grants_user ON credit_grants(user_id, expires_at);
CREATE INDEX IF NOT EXISTS idx_credit_grants_company ON credit_grants(company_id, expires_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_credit_grants_event ON credit_grants(stripe_event_id);

-- Marketplace v1 ----------------------------------------------------------
-- Architects upload signed skill packs (zip + Ed25519 signature). Packs
-- start as 'pending_review'; an admin approves before they appear in the
-- public listing. The signed zip is stored as a blob in
-- marketplace_pack_files so we don't depend on external object storage
-- for v1. (S3/R2 migration is Phase 2 — the column shape stays the same;
-- swap the BLOB for an `object_url TEXT`.)
CREATE TABLE IF NOT EXISTS marketplace_packs (
    id              TEXT PRIMARY KEY,
    slug            TEXT UNIQUE NOT NULL,
    title           TEXT NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    version         TEXT NOT NULL DEFAULT '0.1.0',
    category        TEXT NOT NULL DEFAULT '',
    author_user_id  TEXT NOT NULL,
    manifest_json   TEXT NOT NULL,
    signature       TEXT NOT NULL,
    pubkey          TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending_review',
    download_count  INTEGER NOT NULL DEFAULT 0,
    created_at      INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL,
    approved_at     INTEGER,
    approved_by     TEXT,
    rejected_reason TEXT,
    FOREIGN KEY (author_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS marketplace_pack_files (
    pack_id     TEXT PRIMARY KEY,
    content     BLOB NOT NULL,
    sha256      TEXT NOT NULL,
    size_bytes  INTEGER NOT NULL,
    created_at  INTEGER NOT NULL,
    FOREIGN KEY (pack_id) REFERENCES marketplace_packs(id)
);

CREATE TABLE IF NOT EXISTS marketplace_reports (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    pack_id           TEXT NOT NULL,
    reporter_user_id  TEXT NOT NULL,
    reason            TEXT NOT NULL,
    created_at        INTEGER NOT NULL,
    FOREIGN KEY (pack_id) REFERENCES marketplace_packs(id),
    FOREIGN KEY (reporter_user_id) REFERENCES users(id)
);

-- Community Gallery (final self-extension rung) ---------------------------
-- The one-vote-per-user spine. The composite PRIMARY KEY (pack_id,
-- voter_user_id) is what enforces ONE vote per user per pack: a re-vote is
-- an UPSERT that flips the same row, never a second row. The denormalised
-- up_votes/down_votes counters on marketplace_packs are recomputed from
-- SUM(vote) over THIS ledger on every write (honest-from-ledger, mirroring
-- the credit_balance cache pattern) so the cache can never disagree with the
-- vote rows. `vote` is +1 (up) or -1 (down); a cleared vote DELETEs the row.
CREATE TABLE IF NOT EXISTS marketplace_pack_votes (
    pack_id        TEXT NOT NULL,
    voter_user_id  TEXT NOT NULL,
    vote           INTEGER NOT NULL,        -- +1 up | -1 down
    created_at     INTEGER NOT NULL,
    updated_at     INTEGER NOT NULL,
    PRIMARY KEY (pack_id, voter_user_id),
    FOREIGN KEY (pack_id) REFERENCES marketplace_packs(id),
    FOREIGN KEY (voter_user_id) REFERENCES users(id)
);

-- ── Memory architecture (ADR-002, v1.3.4+) ──────────────────────────
--
-- Five tiers; this DB layer implements three of them:
--
--   EPISODIC   = training_samples (already above)
--   SEMANTIC   = memory_facts + memory_facts_fts (below)
--   COLLECTIVE = collective_memory (below)
--
-- HOT lives in-process on the desktop; PROCEDURAL is the LoRA-trained
-- apprentice that ships when ADR-001 Stack A pivot point hits.
--
-- Every write to memory_facts is logged in memory_op_log so the user
-- can audit "why does ArchHub remember X?" and rewind.

CREATE TABLE IF NOT EXISTS memory_facts (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id             TEXT NOT NULL,
    company_id          TEXT,
    project_id          TEXT,
    -- 'user' | 'project' | 'company' | 'global'
    scope               TEXT NOT NULL DEFAULT 'user',
    -- 'private' | 'shared_company' | 'shared_public'
    visibility          TEXT NOT NULL DEFAULT 'private',
    -- Triple form (sparse — text is the canonical form)
    subject             TEXT NOT NULL DEFAULT '',
    predicate           TEXT NOT NULL DEFAULT '',
    object              TEXT NOT NULL DEFAULT '',
    -- Canonical denormalised form for FTS5 + display
    text                TEXT NOT NULL,
    -- 0.0 - 1.0, raised by reinforce
    confidence          REAL NOT NULL DEFAULT 0.7,
    -- Provenance: which approved sample this came from (NULL when manual)
    source_sample_id    INTEGER,
    -- Temporal validity. valid_until=NULL means current.
    valid_from          INTEGER NOT NULL,
    valid_until         INTEGER,
    created_at          INTEGER NOT NULL,
    last_reinforced_at  INTEGER NOT NULL,
    reinforce_count     INTEGER NOT NULL DEFAULT 1,
    -- Optional sentence-transformer embedding (384-dim MiniLM) as BLOB
    embedding           BLOB,
    embedding_model     TEXT,
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (source_sample_id) REFERENCES training_samples(id)
);

-- ── Unified per-user brain (cloud-brain-unify 2026-05-31) ────────────
-- ONE canonical per-user store: the replica `fragments` table
-- (brain_replica.py → data/replicas/<user_id>/brain.db). A "memory fact"
-- IS a fragment. `memory_facts` above is RETAINED for audit + as the
-- one-time migration source, but the /v1/memory DAO no longer reads/writes
-- it — it reads/writes the user's replica fragments so a fact added via
-- /v1/memory and a fragment synced via /v1/brain/sync share one table.
--
-- `memory_fact_index` is the DERIVED index over those fragments, not a
-- second content store: it mints the global-unique INTEGER fact-id the
-- /v1/memory/facts/{id} API has always exposed, maps it to the per-user
-- replica fragment (user_id, frag_id), and carries the optional embedding.
-- The fragment content (text/scope/visibility/confidence/valid_until/...)
-- lives in the fragment; this table is the lookup + search spine only.
CREATE TABLE IF NOT EXISTS memory_fact_index (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         TEXT NOT NULL,
    frag_id         TEXT NOT NULL,      -- fragment id in the user's replica
    embedding       BLOB,
    embedding_model TEXT,
    created_at      INTEGER NOT NULL,
    UNIQUE (user_id, frag_id)
);
CREATE INDEX IF NOT EXISTS idx_mfi_user ON memory_fact_index(user_id);

-- Migration / schema markers (mirrors the per-replica meta table). One row
-- per one-time migration so a re-run is a guarded no-op.
CREATE TABLE IF NOT EXISTS schema_meta (
    key     TEXT PRIMARY KEY,
    value   TEXT NOT NULL
);

-- FTS5 index over the canonical fragment text, keyed on the index id (the
-- public fact-id). Contentless external-content table — we own the rows
-- explicitly from the DAO (insert/update/delete), so no triggers on the
-- legacy memory_facts table. Keeps search fast on pure-SQLite deploys
-- until pgvector lands (ADR-002 §"revisit").
CREATE VIRTUAL TABLE IF NOT EXISTS memory_facts_fts USING fts5(
    text,
    content='',
    content_rowid='id'
);

-- Per arXiv 2505.18279 Collaborative Memory. Anonymised + redacted
-- patterns promoted from private memory_facts. Searchable by everyone
-- subject to access_policy.
CREATE TABLE IF NOT EXISTS collective_memory (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    text                    TEXT NOT NULL,
    domain                  TEXT NOT NULL DEFAULT 'aec.general',
    -- Provenance audit. user_id kept on contributor side, NOT exposed in queries.
    contributing_user_id    TEXT NOT NULL,
    contributing_company_id TEXT,
    source_fact_id          INTEGER,
    redaction_policy        TEXT NOT NULL DEFAULT 'transform',
    -- 'public' | 'architects_only' | 'studio_tier+'
    access_policy           TEXT NOT NULL DEFAULT 'public',
    confidence              REAL NOT NULL DEFAULT 0.7,
    upvotes                 INTEGER NOT NULL DEFAULT 0,
    downvotes               INTEGER NOT NULL DEFAULT 0,
    promoted_at             INTEGER NOT NULL,
    embedding               BLOB,
    FOREIGN KEY (contributing_user_id) REFERENCES users(id),
    FOREIGN KEY (source_fact_id) REFERENCES memory_facts(id)
);

-- Mem0-style op log. Every write to memory_facts (ADD/UPDATE/DELETE/NOOP)
-- gets one row here. Lets the user audit "what did ArchHub learn from
-- session X" and rewind.
CREATE TABLE IF NOT EXISTS memory_op_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         TEXT NOT NULL,
    fact_id         INTEGER,
    op              TEXT NOT NULL,         -- 'ADD' | 'UPDATE' | 'DELETE' | 'NOOP'
    source_sample_id INTEGER,
    rationale       TEXT NOT NULL DEFAULT '',
    before_text     TEXT,
    after_text      TEXT,
    ts              INTEGER NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id)
);

-- Per arXiv 2505.18279 audit log. Every READ of a non-private fact
-- gets recorded so reviews can trace which user pulled which fact.
CREATE TABLE IF NOT EXISTS memory_access_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    reader_user_id TEXT NOT NULL,
    fact_id     INTEGER,                   -- NULL for collective_memory reads
    collective_id INTEGER,                 -- NULL for memory_facts reads
    purpose     TEXT NOT NULL DEFAULT 'retrieve',
    ts          INTEGER NOT NULL,
    FOREIGN KEY (reader_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS training_samples (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         TEXT NOT NULL,
    company_id      TEXT,                  -- NULL for solo / pre-team capture
    role            TEXT NOT NULL,         -- 'user' | 'assistant' | 'tool'
    content         TEXT NOT NULL,
    tool_trace      TEXT NOT NULL DEFAULT '[]',
                                            -- JSON array of {name, args, result}
    intent          TEXT NOT NULL DEFAULT '',
    stage           TEXT NOT NULL DEFAULT 'captured',
                                            -- captured | redacted | judged | rejected | approved
    judge_score     REAL,                  -- 0..1 from instructor model
    redacted_at     INTEGER,
    judged_at       INTEGER,
    created_at      INTEGER NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id)
);

-- Founder cockpit: persisted config flags the founder can toggle from the
-- cockpit command surface (e.g. the free-default flag). A tiny key/value
-- store separate from schema_meta (which holds internal migration markers) so
-- founder-controlled runtime behaviour never collides with schema bookkeeping.
CREATE TABLE IF NOT EXISTS founder_config (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  INTEGER NOT NULL,
    updated_by  TEXT
);

-- Founder cockpit: an append-only audit log of every command the founder
-- executes through the cockpit. Every real action (purge, set-plan, toggle,
-- agent-direction) writes one row BEFORE/AFTER it runs, so the cockpit's
-- authority is accountable + reviewable. Never deleted from app code.
-- Signed-in devices (founder cockpit P6b). One row per account and device:
-- the device's own id, a label, the digest of the session it last spoke with
-- (never the bearer), and its last heartbeat. Disconnect revokes that session.
CREATE TABLE IF NOT EXISTS devices (
    user_id          TEXT NOT NULL,
    device_id        TEXT NOT NULL,
    name             TEXT NOT NULL DEFAULT '',
    token_digest     TEXT NOT NULL,
    first_seen       INTEGER NOT NULL,
    last_heartbeat   INTEGER NOT NULL,
    disconnected_at  INTEGER,
    PRIMARY KEY (user_id, device_id)
);

-- Stripe events the founder must see (cockpit P4): failed payments and
-- refunds, as the webhook reported them. Amounts in the currency's minor unit.
CREATE TABLE IF NOT EXISTS payment_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            INTEGER NOT NULL,
    kind          TEXT NOT NULL,          -- payment_failed | refund
    user_id       TEXT,
    stripe_object TEXT,
    amount        INTEGER,
    currency      TEXT,
    detail        TEXT NOT NULL DEFAULT ''
);

-- A founder refund waits for its confirmation here (cockpit P4b): the preview
-- issues a single-use token (stored as its digest), valid five minutes, bound
-- to the founder, the payment and the amount.
CREATE TABLE IF NOT EXISTS refund_confirmations (
    token_digest   TEXT PRIMARY KEY,
    founder_id     TEXT NOT NULL,
    payment_intent TEXT NOT NULL,
    amount         INTEGER NOT NULL,
    currency       TEXT NOT NULL,
    expires_at     INTEGER NOT NULL,
    used           INTEGER NOT NULL DEFAULT 0
);

-- Founder cockpit errors, kept across restarts (the in-memory ring was lost
-- on every deploy). Bounded like the ring: the newest 100 rows are kept.
CREATE TABLE IF NOT EXISTS cockpit_error_log (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       INTEGER NOT NULL,
    at       TEXT NOT NULL,
    kind     TEXT NOT NULL,
    message  TEXT NOT NULL,
    status   INTEGER
);

CREATE TABLE IF NOT EXISTS founder_action_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          INTEGER NOT NULL,
    actor       TEXT NOT NULL,         -- founder email that ran the command
    command     TEXT NOT NULL,         -- the raw typed instruction
    action      TEXT NOT NULL,         -- resolved action id (set_plan, purge_test_users, ...)
    target      TEXT,                  -- e.g. user email / flag name / task id
    result      TEXT NOT NULL DEFAULT '',  -- JSON summary of the real effect
    ok          INTEGER NOT NULL DEFAULT 1
);

-- Founder cockpit -> AGENT DIRECTION. A real durable task queue the
-- founder fills by typing a directive in the cockpit; the app-side agent
-- loop (composer/ambient self-extension) picks rows up and works them.
-- Enqueuing a row IS the real "started" effect for the agent-direction
-- command — it is observable state the agent reads, not a no-op.
CREATE TABLE IF NOT EXISTS agent_tasks (
    id          TEXT PRIMARY KEY,
    created_at  INTEGER NOT NULL,
    created_by  TEXT NOT NULL,         -- founder email
    kind        TEXT NOT NULL DEFAULT 'self_extend',  -- self_extend | task | workflow
    directive   TEXT NOT NULL,         -- what the agent should build/do
    status      TEXT NOT NULL DEFAULT 'queued',  -- queued | claimed | running | done | failed
    claimed_by  TEXT,
    claimed_at  INTEGER,
    finished_at INTEGER,
    result      TEXT NOT NULL DEFAULT ''
);

-- What people tell ArchHub from the app and the website (owner: feedback.py).
CREATE TABLE IF NOT EXISTS feedback (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL,
    type        TEXT NOT NULL DEFAULT 'idea',   -- bug | idea | praise
    text        TEXT NOT NULL,
    source      TEXT NOT NULL DEFAULT 'app',    -- app | site
    status      TEXT NOT NULL DEFAULT 'new',    -- new | planned | doing | shipped | declined
    plan_row    TEXT NOT NULL DEFAULT '',
    merged_into TEXT,
    replies     TEXT NOT NULL DEFAULT '[]',     -- JSON [{at, by, subject, text}]
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS idx_feedback_status ON feedback(status, created_at);

-- One row per confirmed Cockpit action (founder_cockpit._guarded): claimed before
-- the effect, finished with its result; a repeat of the key returns the row.
CREATE TABLE IF NOT EXISTS founder_action_keys (
    key         TEXT PRIMARY KEY,
    founder     TEXT NOT NULL,
    route       TEXT NOT NULL,
    target      TEXT NOT NULL,
    body_hash   TEXT NOT NULL,
    state       TEXT NOT NULL,          -- claimed | done | uncertain | resolved_sent | resolved_not_sent
    hold        TEXT,                   -- "refund:<payment>": never released for an unresolved refund (unique, see init_schema)
    correlation TEXT,                   -- non-secret id sent to Stripe as refund metadata (archhub_action)
    context     TEXT,                   -- JSON {payment, amount, currency, customer}: server-derived, written once
    status      INTEGER,
    result      TEXT,
    claimed_at  INTEGER NOT NULL,
    finished_at INTEGER
);

-- A write an agent asked for through the Cockpit MCP: held with its preview until the founder approves it in the
-- Cockpit (cockpit_mcp.py). Nothing changes while it is pending; approve runs it once, reject or expiry ends it.
CREATE TABLE IF NOT EXISTS founder_agent_approvals (
    id          TEXT PRIMARY KEY,
    created_at  INTEGER NOT NULL,
    asked_by    TEXT NOT NULL,         -- the founder account whose token the agent used
    tool        TEXT NOT NULL,         -- a cockpit_agent write tool
    args        TEXT NOT NULL,         -- JSON
    preview     TEXT NOT NULL,         -- JSON from the tool's preview()
    state       TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | rejected | expired
    decided_at  INTEGER,
    result      TEXT NOT NULL DEFAULT ''
);

-- Members the founder stopped from sharing to communities (reversible).
CREATE TABLE IF NOT EXISTS community_bans (
    user_id   TEXT PRIMARY KEY,
    reason    TEXT NOT NULL,
    banned_at INTEGER NOT NULL,
    banned_by TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_agent_tasks_status ON agent_tasks(status, created_at);
CREATE INDEX IF NOT EXISTS idx_founder_action_ts ON founder_action_log(ts);
CREATE INDEX IF NOT EXISTS idx_packs_status ON marketplace_packs(status);
CREATE INDEX IF NOT EXISTS idx_packs_author ON marketplace_packs(author_user_id);
CREATE INDEX IF NOT EXISTS idx_reports_pack ON marketplace_reports(pack_id);
CREATE INDEX IF NOT EXISTS idx_pack_votes_pack ON marketplace_pack_votes(pack_id);
CREATE INDEX IF NOT EXISTS idx_training_user_stage ON training_samples(user_id, stage);
CREATE INDEX IF NOT EXISTS idx_training_created ON training_samples(created_at);
CREATE INDEX IF NOT EXISTS idx_memory_user_scope ON memory_facts(user_id, scope, valid_until);
CREATE INDEX IF NOT EXISTS idx_memory_visibility ON memory_facts(visibility);
CREATE INDEX IF NOT EXISTS idx_memory_project ON memory_facts(project_id);
CREATE INDEX IF NOT EXISTS idx_memory_op_user ON memory_op_log(user_id, ts);
CREATE INDEX IF NOT EXISTS idx_memory_access_reader ON memory_access_log(reader_user_id, ts);
CREATE INDEX IF NOT EXISTS idx_collective_domain ON collective_memory(domain);

"""


@contextmanager
def connect():
    """Yield a SQLite connection. Caller MUST use a context manager:
        with connect() as con: ..."""
    con = sqlite3.connect(config.DATABASE_URL,
                           detect_types=sqlite3.PARSE_DECLTYPES)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init_schema() -> None:
    """Apply schema. Idempotent — safe to call on every startup."""
    with connect() as con:
        # WAL: readers never block the one writer (persistent on the file).
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
        # is_admin was added in v0.40 for marketplace review. ALTER TABLE
        # is wrapped in try/except so the SCHEMA above stays declarative
        # for fresh databases while existing deployments self-migrate.
        try:
            con.execute(
                "ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0"
            )
        except sqlite3.OperationalError:
            # Column already exists — idempotent re-run.
            pass
        # Multi-seat: which company is the user operating under in the
        # desktop app right now? NULL for solo users.
        for ddl in (
            "ALTER TABLE users ADD COLUMN current_company_id TEXT",
            # Customer-profile fields captured at signup / dashboard edit.
            "ALTER TABLE users ADD COLUMN full_name TEXT",
            # The account picture from Google sign-in (the OIDC `picture` claim); the desktop shows it as the avatar.
            "ALTER TABLE users ADD COLUMN picture_url TEXT",
            "ALTER TABLE users ADD COLUMN firm_name TEXT",
            "ALTER TABLE users ADD COLUMN aec_role TEXT",
            "ALTER TABLE users ADD COLUMN aec_discipline TEXT",
            "ALTER TABLE users ADD COLUMN firm_size TEXT",
            "ALTER TABLE users ADD COLUMN country TEXT",
            "ALTER TABLE users ADD COLUMN signup_source TEXT",
            "ALTER TABLE users ADD COLUMN landing_variant TEXT",
            # Founder cockpit suspend/restore: a suspended account holds no
            # working session anywhere (user_for_token refuses it).
            "ALTER TABLE users ADD COLUMN suspended_at INTEGER",
            "ALTER TABLE users ADD COLUMN suspended_reason TEXT",
            # Founder cockpit "Delete account": the account is closed (sessions
            # stop, sign-in refused through the suspension check); the rows stay.
            "ALTER TABLE users ADD COLUMN deleted_at INTEGER",
            # v1.3.3: per-company quota tracking. Studio plan seeds 2000,
            # Firm plan seeds 1_000_000 (fair-use, throttled by per-min
            # rate limit). Webhook + create_company set the right value.
            "ALTER TABLE companies ADD COLUMN msg_limit INTEGER NOT NULL DEFAULT 2000",
            "ALTER TABLE companies ADD COLUMN msg_used INTEGER NOT NULL DEFAULT 0",
            # Server-side token expiry. Pre-expiry deploys created the
            # tokens table without this column; add it here for them.
            # (Fresh DBs already have it from SCHEMA above — the
            # try/except makes the duplicate add a no-op.)
            "ALTER TABLE tokens ADD COLUMN expires_at INTEGER",
            # COMMUNITYJOINTRUST: membership provenance. Existing rows stay NULL (unverified, no grant)
            # until a validated rejoin, an owner create or the default sign-in upgrades them.
            "ALTER TABLE community_members ADD COLUMN verified_by TEXT",
            # Model C (founder 2026-05-31): AI mode + hosted credit
            # balance per workspace. `ai_mode` is 'byo_key' (default,
            # launch-cheap — user's own key, no hosted limit) or
            # 'hosted' (we run the LLM, metered against credit_grants).
            # `credit_balance` is a denormalised cache of the live
            # SUM(remaining) over non-expired credit_grants — kept in
            # sync by grant_credits / consume_credit so a hot read
            # (the per-message gate) avoids the aggregate query.
            "ALTER TABLE companies ADD COLUMN ai_mode TEXT NOT NULL DEFAULT 'byo_key'",
            "ALTER TABLE companies ADD COLUMN credit_balance INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE users ADD COLUMN ai_mode TEXT NOT NULL DEFAULT 'byo_key'",
            "ALTER TABLE users ADD COLUMN credit_balance INTEGER NOT NULL DEFAULT 0",
            # MAKE-IT-REAL (founder 2026-05-31): every account gets a brain
            # slot. `brain_id` is the explicit, queryable link from a users
            # row to its per-user cloud brain replica (brain_replica.py →
            # <replicas_root>/<brain_id>/brain.db). It equals users.id (the
            # replica dir is keyed on the user id) so the mapping is 1:1 and
            # derivable, but storing it turns "does this account have a
            # brain?" into a column lookup. Fresh DBs get it from the
            # backfill below; existing deployments self-migrate via this
            # ALTER. Nullable because ALTER can't add a NOT NULL column with
            # a per-row default — the backfill fills it immediately after.
            "ALTER TABLE users ADD COLUMN brain_id TEXT",
            # Community Gallery (final self-extension rung): turn the existing
            # marketplace into a voted, source-tagged gallery. Additive only —
            # defaults make every existing pack row safe (an already-uploaded
            # pack is source='user', a skill, at_own_risk=1, zero votes). The
            # gallery EXTENDS the marketplace; it is not a parallel store.
            #
            #   source     — user | agent | official. 'agent' = published by the
            #                self-extend loop (the agent BUILT it); 'official' =
            #                founder-promoted (the existing approved/seed tier).
            #   pack_type  — skill | connector | node | widget (the four
            #                self-extend artifact classes). `category` stays as a
            #                freeform sub-tag.
            #   up_votes / down_votes — denormalised counters, recomputed from
            #                SUM over marketplace_pack_votes on every vote write
            #                (mirrors the credit_balance honest-from-ledger cache).
            #   at_own_risk — 1 for unreviewed community (user/agent) packs,
            #                flipped to 0 when a founder promotes to official.
            #                Drives the adopt warning.
            #   promoted_at / promoted_by — when/who lifted user|agent → official
            #                (parallels approved_at/approved_by for the official
            #                tier).
            "ALTER TABLE marketplace_packs ADD COLUMN source TEXT NOT NULL DEFAULT 'user'",
            "ALTER TABLE marketplace_packs ADD COLUMN pack_type TEXT NOT NULL DEFAULT 'skill'",
            "ALTER TABLE marketplace_packs ADD COLUMN up_votes INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE marketplace_packs ADD COLUMN down_votes INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE marketplace_packs ADD COLUMN at_own_risk INTEGER NOT NULL DEFAULT 1",
            "ALTER TABLE marketplace_packs ADD COLUMN promoted_at INTEGER",
            "ALTER TABLE marketplace_packs ADD COLUMN promoted_by TEXT",
            # BABOOM recipient encryption keys are independent from the DPoP
            # signing identity and remain nullable for legacy metadata-only
            # device enrollments.
            "ALTER TABLE baboom_devices ADD COLUMN recipient_public_jwk_json TEXT",
            "ALTER TABLE baboom_devices ADD COLUMN recipient_thumbprint TEXT",
            # Universal Device Custody uses a distinct DPoP key.  The relay
            # records only its public identity and proof-bound thumbprint.
            "ALTER TABLE baboom_devices ADD COLUMN universal_device_public_jwk_json TEXT",
            "ALTER TABLE baboom_devices ADD COLUMN universal_device_thumbprint TEXT",
            "ALTER TABLE baboom_enrollment_challenges ADD COLUMN recipient_public_jwk_json TEXT",
            "ALTER TABLE baboom_enrollment_challenges ADD COLUMN recipient_thumbprint TEXT",
            "ALTER TABLE baboom_enrollment_challenges ADD COLUMN universal_device_public_jwk_json TEXT",
            "ALTER TABLE baboom_enrollment_challenges ADD COLUMN universal_device_thumbprint TEXT",
            "ALTER TABLE founder_action_keys ADD COLUMN hold TEXT",
            "ALTER TABLE founder_action_keys ADD COLUMN correlation TEXT",
            "ALTER TABLE founder_action_keys ADD COLUMN context TEXT",
            # One Meta inbox: Messenger and Instagram rows beside WhatsApp's.
            "ALTER TABLE whatsapp_numbers ADD COLUMN network TEXT NOT NULL DEFAULT 'whatsapp'",
            "ALTER TABLE whatsapp_messages ADD COLUMN network TEXT NOT NULL DEFAULT 'whatsapp'",
        ):
            try:
                con.execute(ddl)
            except sqlite3.OperationalError:
                # Column already exists — idempotent re-run.
                pass
        # One unresolved refund per payment, enforced by the database itself:
        # a second claim on the same hold fails in the one INSERT that makes it.
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_founder_action_hold "
                    "ON founder_action_keys(hold) WHERE hold IS NOT NULL")
        # Backfill: any existing token row with a NULL expires_at (rows
        # issued before this migration, when tokens were immortal) gets
        # a real expiry of created_at + the 90-day TTL. After this runs
        # once, every token has an enforced expiry — no immortal tokens
        # survive the upgrade. Idempotent: only touches NULL rows.
        con.execute(
            "UPDATE tokens SET expires_at = created_at + ? "
            "WHERE expires_at IS NULL",
            (TOKEN_TTL_SECONDS,),
        )
        # Bearer tokens are kept only as their SHA-256 digest. Rows written
        # before that held the raw "ah_live_..." value; replace each with its
        # digest in place, so every session keeps working and nobody is
        # signed out. Idempotent: a digest row never starts with "ah_live_".
        legacy = con.execute(
            "SELECT token FROM tokens WHERE substr(token, 1, 8) = 'ah_live_'"
        ).fetchall()
        for row in legacy:
            con.execute("UPDATE tokens SET token = ? WHERE token = ?",
                        (token_digest(row["token"]), row["token"]))
        # Model C backfill: re-derive each workspace's cached
        # credit_balance from the live (non-expired) credit_grants so the
        # denormalised column can never disagree with the grant ledger
        # after an upgrade. Same idempotent shape as the token backfill —
        # safe on every boot. Workspaces with no grants settle to 0.
        now = int(time.time())
        con.execute(
            "UPDATE users SET credit_balance = COALESCE("
            "  (SELECT SUM(remaining) FROM credit_grants g"
            "   WHERE g.user_id = users.id AND g.expires_at > ?), 0)",
            (now,),
        )
        con.execute(
            "UPDATE companies SET credit_balance = COALESCE("
            "  (SELECT SUM(remaining) FROM credit_grants g"
            "   WHERE g.company_id = companies.id AND g.expires_at > ?), 0)",
            (now,),
        )
        # brain_id backfill: every EXISTING user gets their brain link set to
        # their own id (the replica is keyed on users.id). Pre-MAKE-IT-REAL
        # rows had brain_id NULL; after this runs once every account has a
        # populated brain slot — no account is left without a brain link on
        # upgrade. Idempotent: only touches NULL rows, so a returning user is
        # never re-stamped. (provision_brain at exchange time also sets this
        # for new sign-ins; this backfill covers users who never re-login.)
        con.execute(
            "UPDATE users SET brain_id = id WHERE brain_id IS NULL")
        # Community Gallery backfill: any pack whose slug is the offline
        # OFFICIAL-seed namespace ('official.*' — see app/payload/marketplace/
        # catalog.json) is the official tier → source='official', not at-own-
        # risk. Idempotent: only restamps rows still on the 'user' default, so
        # a later founder demotion (if ever added) is never clobbered.
        con.execute(
            "UPDATE marketplace_packs SET source = 'official', at_own_risk = 0"
            " WHERE slug LIKE 'official.%' AND source = 'user'")
        # Re-derive the denormalised up/down vote counters from the vote
        # ledger so the cache can never disagree with the rows after an
        # upgrade (same honest-from-ledger shape as the credit_balance
        # backfill above). Packs with no votes settle to 0.
        con.execute(
            "UPDATE marketplace_packs SET"
            "  up_votes = COALESCE((SELECT COUNT(*) FROM marketplace_pack_votes v"
            "                       WHERE v.pack_id = marketplace_packs.id"
            "                         AND v.vote > 0), 0),"
            "  down_votes = COALESCE((SELECT COUNT(*) FROM marketplace_pack_votes v"
            "                         WHERE v.pack_id = marketplace_packs.id"
            "                           AND v.vote < 0), 0)")
        # cloud-brain-unify (2026-05-31): the FTS index is now a CONTENTLESS
        # external table owned explicitly by the DAO (keyed on the public
        # fact-id), not auto-synced from the legacy memory_facts table.
        # Existing DBs created the old `content='memory_facts'` FTS + its
        # three triggers — drop them and rebuild the contentless table so
        # search runs against the unified store. A fresh DB already has the
        # right shape from SCHEMA; these statements are then no-ops.
        for legacy_trigger in (
            "memory_facts_ai", "memory_facts_ad", "memory_facts_au",
        ):
            try:
                con.execute(f"DROP TRIGGER IF EXISTS {legacy_trigger}")
            except sqlite3.OperationalError:
                pass
        # If the FTS table was created with external content (old shape), its
        # schema string names content='memory_facts'. Rebuild only then.
        try:
            ddl = con.execute(
                "SELECT sql FROM sqlite_master WHERE type='table'"
                " AND name='memory_facts_fts'"
            ).fetchone()
            if ddl and ddl["sql"] and "content='memory_facts'" in ddl["sql"]:
                con.execute("DROP TABLE IF EXISTS memory_facts_fts")
                con.execute(
                    "CREATE VIRTUAL TABLE memory_facts_fts USING fts5("
                    " text, content='', content_rowid='id')")
        except sqlite3.OperationalError:
            pass
    # One-time data migration: fold legacy memory_facts rows into the
    # canonical per-user replica fragments. Runs AFTER the schema connection
    # closes (it opens its own replica connections) and is marker-guarded +
    # idempotent, so it's safe on every boot.
    try:
        migrate_memory_facts_to_fragments()
    except Exception:
        # A migration failure must not block boot / break /healthz. The
        # marker isn't written on failure, so the next boot retries.
        import sys as _sys
        print("migrate_memory_facts_to_fragments deferred (will retry next "
              "boot)", file=_sys.stderr)


# ---------------------------------------------------------------------------
# Customer profile
# ---------------------------------------------------------------------------
# Whitelist for update_user_profile. Anything not in this set is silently
# ignored — prevents an attacker from setting `is_admin = 1` or smuggling
# raw SQL through unknown keys.
PROFILE_FIELDS = frozenset({
    "full_name",
    "picture_url",
    "firm_name",
    "aec_role",
    "aec_discipline",
    "firm_size",
    "country",
    "signup_source",
    "landing_variant",
})


def update_user_profile(user_id: str, **fields) -> None:
    """Write whitelisted profile fields onto the users row.

    Unknown keys are dropped (no error). Empty / None values are skipped
    so partial updates don't blank a previously-set value.
    """
    sets: list[str] = []
    vals: list = []
    for k, v in fields.items():
        if k not in PROFILE_FIELDS:
            continue
        if v is None:
            continue
        sets.append(f"{k} = ?")
        vals.append(v)
    if not sets:
        return
    vals.append(user_id)
    with connect() as con:
        con.execute(
            f"UPDATE users SET {', '.join(sets)} WHERE id = ?",
            vals,
        )


def get_user_with_profile(user_id: str) -> Optional[dict]:
    """Return the user row including every profile column."""
    return get_user(user_id)


# ---------------------------------------------------------------------------
def _ulid() -> str:
    """Lexicographic-sortable id without external dep."""
    return f"u_{int(time.time()*1000):x}_{uuid.uuid4().hex[:12]}"


def get_or_create_user(email: str) -> dict:
    """Return user row by email; insert with default trial plan if absent."""
    email = email.strip().lower()
    with connect() as con:
        r = con.execute("SELECT * FROM users WHERE email = ?",
                         (email,)).fetchone()
        if r is not None:
            return dict(r)
        uid = _ulid()
        now = int(time.time())
        con.execute(
            "INSERT INTO users (id, email, created_at, plan, msg_limit, msg_used)"
            " VALUES (?, ?, ?, 'trial', ?, 0)",
            (uid, email, now, config.PLAN_QUOTAS["trial"]),
        )
        return {
            "id": uid, "email": email, "created_at": now,
            "plan": "trial", "stripe_id": None, "period_end": None,
            "msg_limit": config.PLAN_QUOTAS["trial"], "msg_used": 0,
        }


def get_user(user_id: str) -> Optional[dict]:
    with connect() as con:
        r = con.execute("SELECT * FROM users WHERE id = ?",
                         (user_id,)).fetchone()
        return dict(r) if r else None


def get_user_by_email(email: str) -> Optional[dict]:
    with connect() as con:
        r = con.execute("SELECT * FROM users WHERE email = ?",
                         (email.strip().lower(),)).fetchone()
        return dict(r) if r else None


def get_user_by_stripe_id(stripe_id: str) -> Optional[dict]:
    with connect() as con:
        r = con.execute("SELECT * FROM users WHERE stripe_id = ?",
                         (stripe_id,)).fetchone()
        return dict(r) if r else None


def set_user_brain_id(user_id: str, brain_id: str) -> None:
    """Record the user's brain replica identity on the users row.

    Called from auth.provision_brain at first login so `users.brain_id`
    is the explicit, queryable link to the per-user cloud brain replica.
    Idempotent + write-once-stable: only writes when the stored value
    differs (a returning user whose brain_id already equals brain_id is a
    no-op), so re-provisioning on every sign-in never churns the row.
    """
    if not user_id or not brain_id:
        return
    with connect() as con:
        con.execute(
            "UPDATE users SET brain_id = ? WHERE id = ? "
            "AND (brain_id IS NULL OR brain_id != ?)",
            (brain_id, user_id, brain_id),
        )


def update_user_plan(user_id: str, *, plan: str,
                      stripe_id: Optional[str] = None,
                      period_end: Optional[int] = None) -> None:
    msg_limit = config.PLAN_QUOTAS.get(plan, config.PLAN_QUOTAS["trial"])
    with connect() as con:
        # Reset msg_used when plan changes (new billing period).
        con.execute(
            "UPDATE users SET plan = ?, stripe_id = COALESCE(?, stripe_id),"
            " period_end = ?, msg_limit = ?, msg_used = 0 WHERE id = ?",
            (plan, stripe_id, period_end, msg_limit, user_id),
        )


def increment_usage(user_id: str, n: int = 1) -> int:
    """Decrement remaining quota by `n`. Returns the NEW remaining
    count. Atomic — uses a single UPDATE."""
    with connect() as con:
        con.execute(
            "UPDATE users SET msg_used = msg_used + ? WHERE id = ?",
            (n, user_id),
        )
        r = con.execute(
            "SELECT msg_limit, msg_used FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    if r is None:
        return 0
    return max(0, int(r["msg_limit"]) - int(r["msg_used"]))


def quota_remaining_for_actor(user: dict) -> int:
    """Resolve quota for the right billing actor: company if the user
    is operating under a company context, user otherwise.

    Studio + Firm plan seats share one company-level quota bucket.
    Solo + trial users have their own user-level bucket.
    """
    if not isinstance(user, dict):
        return 0
    cid = user.get("current_company_id") or None
    # WIRE-settings
    if cid and get_membership(cid, user['id']) is None:
        cid = None
    # WIRE-settings end
    if cid:
        with connect() as con:
            r = con.execute(
                "SELECT msg_limit, msg_used FROM companies WHERE id = ?",
                (cid,),
            ).fetchone()
        if r is not None:
            return max(0, int(r["msg_limit"]) - int(r["msg_used"]))
        # Company row missing — fall through to user quota so the user
        # isn't locked out by a stale current_company_id pointer.
    return quota_remaining(user["id"])


def increment_usage_for_actor(user: dict, n: int = 1) -> int:
    """Bump usage on the right billing actor. Returns NEW remaining."""
    if not isinstance(user, dict):
        return 0
    cid = user.get("current_company_id") or None
    # WIRE-settings
    if cid and get_membership(cid, user['id']) is None:
        cid = None
    # WIRE-settings end
    if cid:
        with connect() as con:
            con.execute(
                "UPDATE companies SET msg_used = msg_used + ? WHERE id = ?",
                (n, cid),
            )
            r = con.execute(
                "SELECT msg_limit, msg_used FROM companies WHERE id = ?",
                (cid,),
            ).fetchone()
        if r is not None:
            return max(0, int(r["msg_limit"]) - int(r["msg_used"]))
        # Company row missing — fall through to user-level.
    return increment_usage(user["id"], n)


def quota_remaining(user_id: str) -> int:
    with connect() as con:
        r = con.execute(
            "SELECT msg_limit, msg_used FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    if r is None:
        return 0
    return max(0, int(r["msg_limit"]) - int(r["msg_used"]))


# ---------------------------------------------------------------------------
# Model C — AI mode + hosted credit packs (founder 2026-05-31)
# ---------------------------------------------------------------------------
# Two concerns, both keyed on the same billing-actor split as msg_used:
#   • ai_mode — 'byo_key' (default) or 'hosted', per workspace. In
#     byo_key the user's own LLM key carries inference → no hosted limit.
#     In hosted, we run the LLM and decrement credits per message.
#   • credit packs — credit_grants ledger rows ($10 = 1,000 messages),
#     each expiring 60 days after purchase (rollover). The live balance
#     is SUM(remaining) over non-expired rows; companies/users also cache
#     it in credit_balance for a cheap hot read on the metering path.
#
# "Actor" resolution: a user operating under current_company_id bills on
# the COMPANY workspace (shared pool); solo/trial users bill on their own
# user row. ai_mode_for_actor / credit_balance_for_actor / consume_credit
# all follow that rule so the per-message gate is workspace-correct.


def _ai_mode_norm(mode: str | None) -> str:
    m = (mode or "").strip().lower()
    return m if m in config.AI_MODES else config.DEFAULT_AI_MODE


def set_company_ai_mode(company_id: str, mode: str) -> str:
    """Set a company workspace's AI mode. Returns the stored value.
    Invalid values fall back to the default (never raises)."""
    mode = _ai_mode_norm(mode)
    with connect() as con:
        con.execute("UPDATE companies SET ai_mode = ? WHERE id = ?",
                    (mode, company_id))
    return mode


def set_user_ai_mode(user_id: str, mode: str) -> str:
    """Set a solo user's AI mode. Returns the stored value."""
    mode = _ai_mode_norm(mode)
    with connect() as con:
        con.execute("UPDATE users SET ai_mode = ? WHERE id = ?",
                    (mode, user_id))
    return mode


def ai_mode_for_actor(user: dict) -> str:
    """Resolve the active AI mode for the billing actor (company if the
    user is operating under one, else the user)."""
    if not isinstance(user, dict):
        return config.DEFAULT_AI_MODE
    cid = user.get("current_company_id") or None
    # WIRE-settings
    if cid and get_membership(cid, user['id']) is None:
        cid = None
    # WIRE-settings end
    if cid:
        c = get_company(cid)
        if c is not None:
            return _ai_mode_norm(c.get("ai_mode"))
    return _ai_mode_norm(user.get("ai_mode"))


def _recache_balance(con, *, user_id: str | None,
                     company_id: str | None, now: int) -> int:
    """Recompute SUM(remaining) over non-expired grants for one actor and
    write it back to the actor's credit_balance cache. Returns the value.
    Runs inside an existing connection/transaction."""
    if company_id:
        row = con.execute(
            "SELECT COALESCE(SUM(remaining),0) AS bal FROM credit_grants"
            " WHERE company_id = ? AND expires_at > ?",
            (company_id, now),
        ).fetchone()
        bal = int(row["bal"]) if row else 0
        con.execute("UPDATE companies SET credit_balance = ? WHERE id = ?",
                    (bal, company_id))
        return bal
    row = con.execute(
        "SELECT COALESCE(SUM(remaining),0) AS bal FROM credit_grants"
        " WHERE user_id = ? AND expires_at > ?",
        (user_id, now),
    ).fetchone()
    bal = int(row["bal"]) if row else 0
    con.execute("UPDATE users SET credit_balance = ? WHERE id = ?",
                (bal, user_id))
    return bal


def grant_credits(*, messages: int,
                  user_id: str | None = None,
                  company_id: str | None = None,
                  rollover_days: int | None = None,
                  source: str = "credit_pack",
                  stripe_event_id: str | None = None,
                  now: int | None = None) -> dict:
    """Credit a workspace with `messages` hosted-AI messages.

    Inserts one credit_grants row expiring `rollover_days` (default
    CREDIT_PACK.rollover_days = 60) after now, then refreshes the cached
    balance. Exactly one of user_id / company_id must be given.

    Idempotent on stripe_event_id: a replayed webhook with the same event
    id is a no-op (the UNIQUE index would otherwise raise) — returns the
    existing balance with granted=False so double-delivery can't
    double-credit.
    """
    if bool(user_id) == bool(company_id):
        raise ValueError("grant_credits needs exactly one of user_id/company_id")
    messages = int(messages)
    if messages <= 0:
        raise ValueError("messages must be positive")
    if rollover_days is None:
        rollover_days = int(config.CREDIT_PACK["rollover_days"])
    now = int(now if now is not None else time.time())
    expires_at = now + int(rollover_days) * 86400
    with connect() as con:
        if stripe_event_id:
            dup = con.execute(
                "SELECT 1 FROM credit_grants WHERE stripe_event_id = ?",
                (stripe_event_id,),
            ).fetchone()
            if dup is not None:
                bal = _recache_balance(con, user_id=user_id,
                                       company_id=company_id, now=now)
                return {"granted": False, "balance": bal,
                        "reason": "duplicate_event"}
        con.execute(
            "INSERT INTO credit_grants (user_id, company_id, messages,"
            " remaining, source, stripe_event_id, granted_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, company_id, messages, messages, source,
             stripe_event_id, now, expires_at),
        )
        bal = _recache_balance(con, user_id=user_id,
                               company_id=company_id, now=now)
    return {"granted": True, "balance": bal, "expires_at": expires_at,
            "messages": messages}


def credit_balance(*, user_id: str | None = None,
                   company_id: str | None = None,
                   now: int | None = None) -> int:
    """Live hosted-credit balance = SUM(remaining) over non-expired
    grants for one actor. Computed from the ledger (not the cache) so it
    is always honest even if a cache write was missed."""
    now = int(now if now is not None else time.time())
    if bool(user_id) == bool(company_id):
        raise ValueError("credit_balance needs exactly one of user_id/company_id")
    col = "company_id" if company_id else "user_id"
    val = company_id or user_id
    with connect() as con:
        r = con.execute(
            f"SELECT COALESCE(SUM(remaining),0) AS bal FROM credit_grants"
            f" WHERE {col} = ? AND expires_at > ?",
            (val, now),
        ).fetchone()
    return int(r["bal"]) if r else 0


def credit_balance_for_actor(user: dict, *, now: int | None = None) -> int:
    """Hosted-credit balance for the billing actor (company if set)."""
    if not isinstance(user, dict):
        return 0
    cid = user.get("current_company_id") or None
    # WIRE-settings
    if cid and get_membership(cid, user['id']) is None:
        cid = None
    # WIRE-settings end
    if cid:
        return credit_balance(company_id=cid, now=now)
    return credit_balance(user_id=user["id"], now=now)


def consume_credit(*, n: int = 1,
                   user_id: str | None = None,
                   company_id: str | None = None,
                   now: int | None = None) -> dict:
    """Spend `n` hosted-AI credits from the oldest-expiring non-expired
    grants first (so credits closest to lapsing are used up before they
    roll off — minimises waste). Returns {consumed, balance, exhausted}.

    `consumed` is how many credits were actually deducted (may be < n if
    the balance ran out mid-spend). `exhausted` is True when the balance
    hit 0. The caller's gate decides the 402 — this just does the maths
    atomically within one transaction.
    """
    if bool(user_id) == bool(company_id):
        raise ValueError("consume_credit needs exactly one of user_id/company_id")
    n = int(n)
    now = int(now if now is not None else time.time())
    col = "company_id" if company_id else "user_id"
    val = company_id or user_id
    consumed = 0
    with connect() as con:
        # Write lock before the read: two spends can't both read the same remaining.
        con.execute("BEGIN IMMEDIATE")
        # Oldest-expiring first (FIFO on expiry) among live grants.
        rows = con.execute(
            f"SELECT id, remaining FROM credit_grants"
            f" WHERE {col} = ? AND expires_at > ? AND remaining > 0"
            f" ORDER BY expires_at ASC, id ASC",
            (val, now),
        ).fetchall()
        need = n
        for row in rows:
            if need <= 0:
                break
            take = min(int(row["remaining"]), need)
            con.execute(
                "UPDATE credit_grants SET remaining = remaining - ?"
                " WHERE id = ?",
                (take, row["id"]),
            )
            need -= take
            consumed += take
        bal = _recache_balance(con, user_id=user_id,
                               company_id=company_id, now=now)
    return {"consumed": consumed, "balance": bal, "exhausted": bal <= 0}


def consume_credit_for_actor(user: dict, n: int = 1, *,
                             now: int | None = None) -> dict:
    """Spend hosted credits on the right billing actor (company if set)."""
    cid = user.get("current_company_id") or None
    # WIRE-settings
    if cid and get_membership(cid, user['id']) is None:
        cid = None
    # WIRE-settings end
    if cid:
        return consume_credit(n=n, company_id=cid, now=now)
    return consume_credit(n=n, user_id=user["id"], now=now)


# ---------------------------------------------------------------------------
def issue_code(user_id: str, code_challenge: str,
                *, ttl_seconds: int = 300) -> str:
    code = secrets.token_urlsafe(32)
    expires_at = int(time.time()) + ttl_seconds
    with connect() as con:
        con.execute(
            "INSERT INTO codes (code, user_id, code_challenge, expires_at)"
            " VALUES (?, ?, ?, ?)",
            (code, user_id, code_challenge, expires_at),
        )
    return code


def consume_code(code: str, code_verifier: str) -> Optional[str]:
    """Verify code + PKCE verifier; if valid, delete + return user_id.
    Returns None when code is missing / expired / verifier mismatched.

    TWO deliberate paths, gated on whether the code was issued with a
    `code_challenge`:

    1. PKCE flow (DESKTOP) — `code_challenge` is NON-EMPTY. The desktop
       client generated a PKCE pair and bound the challenge to the code
       at /register time. The exchange MUST present a verifier whose
       SHA-256/base64url digest equals the stored challenge. A missing,
       empty, or mismatched verifier is REJECTED (the code is burned).
       This closes the bypass: a code that was challenged can never be
       redeemed without proving possession of the matching verifier.

    2. Browser-direct flow — `code_challenge` is EMPTY. The user signs in
       with Google from a browser with no desktop client to hold a PKCE
       secret (or the founder spends a cockpit claim code). Here the code
       itself is the only secret: one-time-use, 5-min TTL, minted only
       after a verified Google sign-in. An empty verifier is expected and
       accepted ONLY because no challenge was ever issued for this code.
    """
    with connect() as con:
        # Write lock before the read: one code is redeemed once, even by two racing exchanges.
        con.execute("BEGIN IMMEDIATE")
        r = con.execute(
            "SELECT user_id, code_challenge, expires_at FROM codes"
            " WHERE code = ?",
            (code,),
        ).fetchone()
        if r is None:
            return None
        if int(r["expires_at"]) < int(time.time()):
            con.execute("DELETE FROM codes WHERE code = ?", (code,))
            return None
        stored_challenge = r["code_challenge"] or ""
        if stored_challenge:
            # PKCE flow — desktop client must present a matching verifier.
            # Reject an absent/blank verifier up front: a challenged code
            # exchanged with no proof of the verifier is the bypass we are
            # closing. (Burn the code so it can't be retried.)
            verifier = (code_verifier or "").strip()
            if not verifier:
                con.execute("DELETE FROM codes WHERE code = ?", (code,))
                return None
            import base64
            import hashlib
            expected = base64.urlsafe_b64encode(
                hashlib.sha256(verifier.encode("ascii")).digest()
            ).rstrip(b"=").decode("ascii")
            # Constant-time compare — challenge/verifier are secrets.
            if not secrets.compare_digest(stored_challenge, expected):
                con.execute("DELETE FROM codes WHERE code = ?", (code,))
                return None
        # else: browser-direct flow — code alone is the secret.
        user_id = r["user_id"]
        con.execute("DELETE FROM codes WHERE code = ?", (code,))
        return user_id


def read_code(code: str) -> Optional[dict]:
    """{user_id, code_challenge} of a live one-time code, without spending it."""
    with connect() as con:
        r = con.execute("SELECT user_id, code_challenge FROM codes WHERE code = ? AND expires_at >= ?",
                        (code, int(time.time()))).fetchone()
    return dict(r) if r else None


def spend_code(code: str) -> bool:
    """Spend a one-time code whose holder was already checked (main.finish_browser_sign_in); True exactly once."""
    with connect() as con:
        return con.execute("DELETE FROM codes WHERE code = ? AND expires_at >= ?",
                           (code, int(time.time()))).rowcount == 1


def issue_social_oauth_state(*, nonce: str, user_id: str, device_id: str,
                             session_digest: str, provider: str,
                             return_url: str, ttl_seconds: int = 600) -> dict:
    now = int(time.time())
    expires_at = now + min(int(ttl_seconds), 600)
    with connect() as con:
        con.execute(
            "DELETE FROM social_oauth_states WHERE expires_at < ? OR used_at IS NOT NULL",
            (now,),
        )
        con.execute(
            "INSERT INTO social_oauth_states"
            " (nonce, user_id, device_id, session_digest, provider, return_url,"
            "  created_at, expires_at, used_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)",
            (nonce, user_id, device_id, session_digest, provider, return_url,
             now, expires_at),
        )
    return {"nonce": nonce, "uid": user_id, "device_id": device_id,
            "provider": provider, "created_at": now, "expires_at": expires_at}


def consume_social_oauth_state(*, nonce: str, user_id: str, device_id: str,
                               provider: str, now: int | None = None) -> Optional[dict]:
    now = int(time.time()) if now is None else int(now)
    with connect() as con:
        row = con.execute(
            "SELECT * FROM social_oauth_states WHERE nonce = ?",
            (nonce,),
        ).fetchone()
        if row is None:
            return None
        record = dict(row)
        if (record["user_id"] != user_id or record["device_id"] != device_id
                or record["provider"] != provider or record["used_at"] is not None
                or int(record["expires_at"]) < now):
            return None
        changed = con.execute(
            "UPDATE social_oauth_states SET used_at = ?"
            " WHERE nonce = ? AND user_id = ? AND device_id = ?"
            " AND provider = ? AND used_at IS NULL AND expires_at >= ?",
            (now, nonce, user_id, device_id, provider, now),
        )
        if changed.rowcount != 1:
            return None
        return record


def issue_social_oauth_grant(*, handle: str, user_id: str, device_id: str,
                             session_digest: str, provider: str,
                             account_id: str, name: str,
                             encrypted_payload: str,
                             ttl_seconds: int = 300) -> dict:
    now = int(time.time())
    expires_at = now + min(int(ttl_seconds), 300)
    with connect() as con:
        con.execute(
            "DELETE FROM social_oauth_grants WHERE expires_at < ?",
            (now,),
        )
        con.execute(
            "INSERT INTO social_oauth_grants"
            " (handle, user_id, device_id, session_digest, provider, account_id,"
            "  name, encrypted_payload, created_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (handle, user_id, device_id, session_digest, provider, account_id,
             name, encrypted_payload, now, expires_at),
        )
    return {"handle": handle, "uid": user_id, "device_id": device_id,
            "provider": provider, "account_id": account_id,
            "created_at": now, "expires_at": expires_at}


def consume_social_oauth_grant(*, handle: str, user_id: str, device_id: str,
                               session_digest: str, provider: str,
                               now: int | None = None) -> Optional[dict]:
    now = int(time.time()) if now is None else int(now)
    with connect() as con:
        row = con.execute(
            "SELECT * FROM social_oauth_grants WHERE handle = ?",
            (handle,),
        ).fetchone()
        if row is None:
            return None
        record = dict(row)
        if (record["user_id"] != user_id or record["device_id"] != device_id
                or record["session_digest"] != session_digest
                or record["provider"] != provider
                or int(record["expires_at"]) < now):
            return None
        removed = con.execute(
            "DELETE FROM social_oauth_grants"
            " WHERE handle = ? AND user_id = ? AND device_id = ?"
            " AND session_digest = ? AND provider = ? AND expires_at >= ?",
            (handle, user_id, device_id, session_digest, provider, now),
        )
        if removed.rowcount != 1:
            return None
        return record


WHATSAPP_RETENTION_SECONDS = 30 * 86400
WHATSAPP_MAX_PER_NUMBER = 5000


META_NETWORKS = ("messenger", "instagram")


def link_whatsapp_number(*, phone_number_id: str, user_id: str, network: str) -> None:
    """The account that connected this Meta account id (Page, Instagram) owns its inbox."""
    if network not in META_NETWORKS:
        raise ValueError("unknown network")
    with connect() as con:
        con.execute(
            "INSERT INTO whatsapp_numbers (phone_number_id, user_id, linked_at, network) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(phone_number_id) DO UPDATE SET user_id = excluded.user_id,"
            " linked_at = excluded.linked_at, network = excluded.network",
            (phone_number_id, user_id, int(time.time()), network),
        )


def whatsapp_number_owner(phone_number_id: str) -> Optional[str]:
    with connect() as con:
        row = con.execute("SELECT user_id FROM whatsapp_numbers WHERE phone_number_id = ?",
                          (phone_number_id,)).fetchone()
    return row["user_id"] if row else None


def store_whatsapp_messages(rows: Iterable[dict]) -> int:
    """Insert webhook messages once each (Meta redelivers), then prune to the bound."""
    now = int(time.time())
    stored, numbers = 0, set()
    with connect() as con:
        for row in rows:
            changed = con.execute(
                "INSERT OR IGNORE INTO whatsapp_messages (user_id, phone_number_id, wamid,"
                " direction, contact, contact_name, kind, text, sent_at, received_at, network)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (row["user_id"], row["phone_number_id"], row["wamid"], row["direction"],
                 row["contact"], row["contact_name"], row["kind"], row["text"],
                 int(row["sent_at"]), now, row["network"]),
            )
            stored += changed.rowcount
            numbers.add(row["phone_number_id"])
        con.execute("DELETE FROM whatsapp_messages WHERE received_at < ?",
                    (now - WHATSAPP_RETENTION_SECONDS,))
        for number in numbers:
            con.execute(
                "DELETE FROM whatsapp_messages WHERE phone_number_id = ? AND id NOT IN"
                " (SELECT id FROM whatsapp_messages WHERE phone_number_id = ?"
                "  ORDER BY id DESC LIMIT ?)",
                (number, number, WHATSAPP_MAX_PER_NUMBER),
            )
    return stored


def list_whatsapp_messages(*, user_id: str, contact: str = "", since: int = 0,
                           limit: int = 50, network: str = "") -> list[dict]:
    """One account's messages after `since`, optionally for one contact (Meta sender
    id or name) and one network ('' = Messenger and Instagram)."""
    sql = ("SELECT id, phone_number_id, wamid, direction, contact, contact_name, kind, text,"
           " sent_at, network FROM whatsapp_messages WHERE user_id = ? AND id > ?")
    args: list = [user_id, int(since)]
    # Rows left from the removed WhatsApp Business route (D-075) are never read back.
    sql += " AND network IN (" + ", ".join("?" * len(META_NETWORKS)) + ")"
    args += list(META_NETWORKS)
    if network:
        sql += " AND network = ?"
        args.append(network)
    digits = "".join(ch for ch in contact if ch.isdigit())
    if contact.strip():
        sql += " AND (" + ("contact = ? OR " if digits else "") + "lower(contact_name) LIKE ?)"
        args += ([digits] if digits else []) + ["%" + contact.strip().lower() + "%"]
    sql += " ORDER BY id LIMIT ?"
    args.append(max(1, min(int(limit), 200)))
    with connect() as con:
        return [dict(row) for row in con.execute(sql, args).fetchall()]


def token_digest(token: str) -> str:
    """What the tokens table keeps for a bearer token: its SHA-256 digest.

    The raw token is handed to the client once, at issue, and never stored,
    so a copy of the database holds no usable session."""
    return "sha256:" + hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def issue_token(user_id: str, *,
                 ttl_seconds: int = TOKEN_TTL_SECONDS) -> str:
    token = "ah_live_" + secrets.token_urlsafe(32)
    now = int(time.time())
    expires_at = now + int(ttl_seconds)
    with connect() as con:
        con.execute(
            "INSERT INTO tokens (token, user_id, created_at, expires_at)"
            " VALUES (?, ?, ?, ?)",
            (token_digest(token), user_id, now, expires_at),
        )
    return token


def refresh_token(token: str) -> Optional[int]:
    """Extend one live account session atomically; never revive a dead token."""
    now = int(time.time())
    with connect() as con:
        row = con.execute(
            "UPDATE tokens SET expires_at = MAX(expires_at, ?)"
            " WHERE token = ? AND expires_at > ?"
            " AND user_id IN (SELECT id FROM users WHERE suspended_at IS NULL)"
            " RETURNING expires_at",
            (now + TOKEN_TTL_SECONDS, token_digest(token), now),
        ).fetchone()
    return int(row["expires_at"]) if row is not None else None


def user_for_token(token: str) -> Optional[dict]:
    """Resolve a bearer token to its user, enforcing server-side expiry.

    A token whose `expires_at` is in the past (or, defensively, NULL —
    which only happens if a row dodged the backfill) does NOT
    authenticate: the JOIN's `expires_at > now` clause returns no row
    and the caller gets None → 401. This is the real teeth behind the
    90-day lifetime; the client-side expiry is now a convenience, not
    the only gate.
    """
    now = int(time.time())
    digest = token_digest(token)
    with connect() as con:
        r = con.execute(
            "SELECT u.* FROM tokens t JOIN users u ON t.user_id = u.id"
            " WHERE t.token = ?"
            "   AND t.expires_at IS NOT NULL AND t.expires_at > ?"
            # A suspended account authenticates nowhere; its tokens are kept,
            # so restoring it restores the same sessions.
            "   AND u.suspended_at IS NULL",
            (digest, now),
        ).fetchone()
        if r is None:
            return None
        # Touch last_used_at for token-rotation analytics.
        con.execute(
            "UPDATE tokens SET last_used_at = ? WHERE token = ?",
            (now, digest),
        )
        # WIRE-settings
        if r['current_company_id'] and get_membership(r['current_company_id'], r['id']) is None:
            return {**dict(r), 'current_company_id': None}
        # WIRE-settings end
        return dict(r)


def set_user_suspended(user_id: str, reason: Optional[str]) -> Optional[dict]:
    """Suspend an account (reason given) or restore it (reason None).

    Only the founder cockpit calls this. Returns the updated row, or None
    for an unknown account."""
    with connect() as con:
        if reason is None:
            con.execute("UPDATE users SET suspended_at = NULL, suspended_reason = NULL "
                        "WHERE id = ?", (user_id,))
        else:
            con.execute("UPDATE users SET suspended_at = ?, suspended_reason = ? WHERE id = ?",
                        (int(time.time()), str(reason)[:500], user_id))
    return get_user(user_id)


def set_user_deleted(user_id: str, reason: Optional[str]) -> Optional[dict]:
    """Close an account (reason given) or reopen it (reason None). A closed
    account is also suspended, so every session check already refuses it.
    Nothing is removed: the user's rows stay. Only the founder cockpit calls this."""
    with connect() as con:
        if reason is None:
            # a suspension the founder set before the delete stays
            con.execute("UPDATE users SET deleted_at = NULL WHERE id = ?", (user_id,))
            con.execute("UPDATE users SET suspended_at = NULL, suspended_reason = NULL "
                        "WHERE id = ? AND suspended_reason LIKE 'account deleted: %'", (user_id,))
        else:
            now = int(time.time())
            con.execute("UPDATE users SET deleted_at = ?, suspended_at = COALESCE(suspended_at, ?), "
                        "suspended_reason = COALESCE(suspended_reason, ?) "
                        "WHERE id = ?", (now, now, "account deleted: " + str(reason)[:480], user_id))
    return get_user(user_id)


def community_ban(user_id: str, reason: Optional[str], by: str = "") -> bool:
    """Stop (reason given) or allow again (reason None) one member's community
    shares. Returns whether the stored state changed."""
    with connect() as con:
        if reason is None:
            return con.execute("DELETE FROM community_bans WHERE user_id = ?",
                               (user_id,)).rowcount > 0
        return con.execute("INSERT OR IGNORE INTO community_bans (user_id, reason, banned_at, banned_by) "
                           "VALUES (?, ?, ?, ?)", (user_id, str(reason)[:500], int(time.time()), by)
                           ).rowcount > 0


def is_community_banned(user_id: str) -> bool:
    with connect() as con:
        return con.execute("SELECT 1 FROM community_bans WHERE user_id = ?",
                           (str(user_id or ""),)).fetchone() is not None


def community_bans() -> list[dict]:
    with connect() as con:
        rows = con.execute("SELECT b.user_id, u.email, u.full_name, b.reason, b.banned_at, b.banned_by "
                           "FROM community_bans b LEFT JOIN users u ON u.id = b.user_id "
                           "ORDER BY b.banned_at DESC").fetchall()
    return [dict(r) for r in rows]


def usage_by_day(days: int = 30, *, exclude_test: bool = True) -> list[dict]:
    """Messages a day for the last `days` days, split by model family
    (claude / gpt / other), from usage_log. Read-only."""
    since = int(time.time()) - int(days) * 86400
    frag, params = _test_account_sql("u.email")
    where = ("AND NOT " + frag) if exclude_test else ""
    with connect() as con:
        rows = con.execute(
            "SELECT (l.ts / 86400) * 86400 AS day, "
            "SUM(CASE WHEN LOWER(l.model) LIKE '%%claude%%' THEN 1 ELSE 0 END) AS claude, "
            "SUM(CASE WHEN LOWER(l.model) LIKE '%%gpt%%' OR LOWER(l.model) LIKE 'o1%%' "
            "OR LOWER(l.model) LIKE 'o3%%' THEN 1 ELSE 0 END) AS gpt, COUNT(*) AS total "
            "FROM usage_log l JOIN users u ON u.id = l.user_id WHERE l.ts >= ? %s "
            "GROUP BY day ORDER BY day" % where,
            [since] + (list(params) if exclude_test else [])).fetchall()
    return [{"day": r["day"], "claude": r["claude"], "gpt": r["gpt"],
             "other": r["total"] - r["claude"] - r["gpt"]} for r in rows]


def top_spenders(days: int = 30, limit: int = 6, *, exclude_test: bool = True) -> list[dict]:
    """The accounts with the most model spend over the last `days` days."""
    since = int(time.time()) - int(days) * 86400
    frag, params = _test_account_sql("u.email")
    where = ("AND NOT " + frag) if exclude_test else ""
    with connect() as con:
        rows = con.execute(
            "SELECT u.id, u.email, u.full_name, COUNT(*) AS calls, SUM(l.cost_micros) AS cost_micros "
            "FROM usage_log l JOIN users u ON u.id = l.user_id WHERE l.ts >= ? %s "
            "GROUP BY u.id ORDER BY cost_micros DESC LIMIT ?" % where,
            [since] + (list(params) if exclude_test else []) + [int(limit)]).fetchall()
    return [dict(r) for r in rows]


def delete_token(token: str) -> bool:
    """Revoke a single bearer token (logout of the current session).

    Returns True when a row was actually removed. After this, a call to
    user_for_token(token) returns None → the token is dead.
    """
    with connect() as con:
        cur = con.execute("DELETE FROM tokens WHERE token = ?",
                          (token_digest(token),))
        return int(cur.rowcount or 0) > 0


def delete_tokens_for_user(user_id: str) -> int:
    """Revoke ALL of a user's bearer tokens (logout everywhere / GDPR
    erasure / "sign out of all devices").

    Returns the number of tokens removed. Referenced by
    brain_replica.py's erasure note — now actually implemented.
    """
    with connect() as con:
        cur = con.execute("DELETE FROM tokens WHERE user_id = ?", (user_id,))
        return int(cur.rowcount or 0)


# ---------------------------------------------------------------------------
def log_usage(user_id: str, *, model: str, input_toks: int,
               output_toks: int, cost_micros: int) -> None:
    with connect() as con:
        con.execute(
            "INSERT INTO usage_log (user_id, ts, model, input_toks,"
            " output_toks, cost_micros) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, int(time.time()), model,
             int(input_toks), int(output_toks), int(cost_micros)),
        )


def free_messages_today(user_id: str, *, now: Optional[int] = None) -> int:
    """Count FREE-tier turns this user has used since 00:00 UTC today.

    The free path logs each served turn as a usage_log row with model
    `free:<id>` (see proxy._serve_free_default). This counts exactly those
    rows for the current UTC day — the basis for the per-user daily free cap
    that protects the shared founder key budget. Hosted / BYO turns (model
    without the `free:` prefix) are NOT counted, so the cap meters only free."""
    import datetime as _dt
    t = int(now if now is not None else time.time())
    day_start = int(
        _dt.datetime.fromtimestamp(t, _dt.timezone.utc)
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .timestamp()
    )
    with connect() as con:
        row = con.execute(
            "SELECT COUNT(*) AS n FROM usage_log"
            " WHERE user_id = ? AND ts >= ? AND model LIKE 'free:%'",
            (user_id, day_start),
        ).fetchone()
    return int(row["n"]) if row else 0


# ---------------------------------------------------------------------------
# Memory / training samples (v1.3.3)
# ---------------------------------------------------------------------------
#
# Stages a sample moves through:
#   captured  → just inserted from desktop client (raw approved turn)
#   redacted  → PII scrubbed (client names, file paths, addresses)
#   judged    → instructor model scored quality + alignment
#   rejected  → judge flagged hallucination / off-domain — never trained
#   approved  → ready for the next training batch
#
# train_ready threshold lives in cloud_backend/config (default 100).
import json as _json


def insert_training_sample(*, user_id: str, role: str, content: str,
                            tool_trace: list | None = None,
                            intent: str = "",
                            company_id: Optional[str] = None) -> int:
    """Persist one approved turn. Returns the new row id.

    `tool_trace` is JSON-serialised before storage so the SQLite column
    stays TEXT. Loose typing on the way in (list[dict] expected) lets
    the desktop forward whatever the tool engine produced without
    re-shaping it.
    """
    payload = _json.dumps(tool_trace or [], separators=(",", ":"))
    with connect() as con:
        cur = con.execute(
            "INSERT INTO training_samples ("
            " user_id, company_id, role, content, tool_trace, intent,"
            " stage, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'captured', ?)",
            (user_id, company_id, role, content, payload, intent,
             int(time.time())),
        )
        return int(cur.lastrowid or 0)


def get_training_sample(sample_id: int) -> Optional[dict]:
    with connect() as con:
        r = con.execute(
            "SELECT * FROM training_samples WHERE id = ?",
            (sample_id,),
        ).fetchone()
    return dict(r) if r else None


def memory_stats(user_id: str) -> dict:
    """Counters for the 4 pipeline stages, scoped to one user.

    `capture_today` = rows captured in the trailing 24h.
    `redact_clean` = lifetime rows that have been redacted but not yet judged.
    `judge_queued` = rows waiting on the instructor model.
    `train_ready` = True once approved samples >= TRAIN_THRESHOLD.
    """
    threshold = getattr(config, "TRAIN_READY_THRESHOLD", 100)
    day_ago = int(time.time()) - 86400
    with connect() as con:
        cap = con.execute(
            "SELECT COUNT(*) AS n FROM training_samples "
            "WHERE user_id = ? AND created_at >= ?",
            (user_id, day_ago),
        ).fetchone()
        red = con.execute(
            "SELECT COUNT(*) AS n FROM training_samples "
            "WHERE user_id = ? AND stage = 'redacted'",
            (user_id,),
        ).fetchone()
        jud = con.execute(
            "SELECT COUNT(*) AS n FROM training_samples "
            "WHERE user_id = ? AND stage = 'judged'",
            (user_id,),
        ).fetchone()
        app = con.execute(
            "SELECT COUNT(*) AS n FROM training_samples "
            "WHERE user_id = ? AND stage = 'approved'",
            (user_id,),
        ).fetchone()
    approved_count = int(app["n"]) if app else 0
    return {
        "capture_today": int(cap["n"]) if cap else 0,
        "redact_clean":  int(red["n"]) if red else 0,
        "judge_queued":  int(jud["n"]) if jud else 0,
        "approved":      approved_count,
        "train_ready":   approved_count >= int(threshold),
        "threshold":     int(threshold),
    }


# ---------------------------------------------------------------------------
# Semantic memory facts (ADR-002) — UNIFIED on the per-user brain replica
# ---------------------------------------------------------------------------
#
# cloud-brain-unify (2026-05-31): a "memory fact" IS a fragment in the user's
# replica (brain_replica.py -> data/replicas/<user_id>/brain.db). The DAO
# below reads/writes that legacy cloud-brain store so a fact added via /v1/memory and
# a fragment synced via /v1/brain/sync share ONE table — the two-brains
# duplicate is gone. `memory_fact_index` mints the global-unique INTEGER
# fact-id the /v1/memory/facts/{id} API exposes and maps it to the replica
# fragment (+ holds the FTS/embedding index). The content lives in
# the fragment, never in a second per-user table.
#
# Mem0-style ADD/UPDATE/DELETE/NOOP operations apply through memory_writer.
# Search uses FTS5 over the fragment text; vector search is best-effort via
# the index embedding BLOB (populated by an async embedding worker later).

VALID_SCOPES = ("user", "project", "company", "global")
VALID_VISIBILITY = ("private", "shared_company", "shared_public")
VALID_OPS = ("ADD", "UPDATE", "DELETE", "NOOP")

# Numeric-confidence (REAL) → fragment text-confidence label. The replica
# `fragments.confidence` column is a TEXT enum ('extracted'/'stated'/…); the
# precise 0..1 score memory facts use rides in extra_json.mf_confidence so no
# precision is lost while the fragment still carries a sensible brain label.
def _conf_label(score: float) -> str:
    s = float(score)
    if s >= 0.9:
        return "confirmed"
    if s >= 0.7:
        return "stated"
    return "extracted"


def _open_replica(user_id: str):
    """Open (creating if needed) the user's brain replica — the canonical
    per-user store. Imported lazily so db.py stays importable standalone.

    Passes NO explicit root, so it resolves through the SAME
    brain_replica.DEFAULT_REPLICAS_ROOT that main.py's /v1/brain/sync uses —
    guaranteeing the /v1/memory DAO and the /v1/brain/sync endpoint open the
    EXACT same per-user brain.db file (one store, both APIs agree). Operator
    override flows through config.REPLICAS_ROOT → DEFAULT_REPLICAS_ROOT at
    import; test isolation repoints DEFAULT_REPLICAS_ROOT."""
    import brain_replica
    return brain_replica.BrainReplica.open(user_id=user_id)


def _fragment_to_fact_row(user_id: str, fact_id: int, frag: dict) -> dict:
    """Project a replica fragment back into the memory_facts row shape every
    caller (main.py, memory_writer, memory_extractor, tests) expects. The
    integer `id` is the public fact-id from memory_fact_index; the rest is
    reconstructed from fragment columns + extra_json (mf_* keys)."""
    extra = frag.get("extra") or {}
    return {
        "id": int(fact_id),
        "user_id": user_id,
        "company_id": extra.get("mf_company_id"),
        "project_id": frag.get("project_id"),
        "scope": frag.get("scope") or "user",
        "visibility": frag.get("visibility") or "private",
        "subject": frag.get("subject") or "",
        "predicate": frag.get("predicate") or "",
        "object": frag.get("object") or "",
        "text": frag.get("text") or "",
        "confidence": float(extra.get("mf_confidence", 0.7)),
        "source_sample_id": extra.get("mf_source_sample_id"),
        "valid_from": extra.get("mf_valid_from"),
        "valid_until": frag.get("valid_until"),
        "created_at": extra.get("mf_created_at"),
        "last_reinforced_at": extra.get("mf_last_reinforced_at"),
        "reinforce_count": int(extra.get("mf_reinforce_count", 1)),
        # The underlying fragment id — internal, lets callers that already
        # have the row find the canonical fragment without a re-lookup.
        "frag_id": frag.get("id"),
    }


def _fts_insert(con, fact_id: int, text: str) -> None:
    """Add a NEW fact's text to the contentless FTS index. Must only be
    called for a rowid not already present (a 'delete' directive against an
    absent rowid corrupts a contentless fts5 table)."""
    con.execute("INSERT INTO memory_facts_fts(rowid, text) VALUES (?, ?)",
                (fact_id, text))


def _fts_delete(con, fact_id: int, old_text: str) -> None:
    """Drop a fact's text from the contentless FTS index. `old_text` MUST be
    the exact text currently indexed for this rowid (contentless fts5 needs
    the stored value to reverse the posting)."""
    con.execute("INSERT INTO memory_facts_fts(memory_facts_fts, rowid, text)"
                " VALUES('delete', ?, ?)", (fact_id, old_text))


def _fts_replace(con, fact_id: int, old_text: str, new_text: str) -> None:
    """Re-index a fact whose text changed: remove the old posting, add new."""
    _fts_delete(con, fact_id, old_text)
    _fts_insert(con, fact_id, new_text)


def _index_lookup(fact_id: int) -> Optional[dict]:
    with connect() as con:
        r = con.execute(
            "SELECT id, user_id, frag_id FROM memory_fact_index WHERE id = ?",
            (fact_id,),
        ).fetchone()
    return dict(r) if r else None


def _index_for_fragment(user_id: str, frag: dict) -> int:
    """Return the public fact-id for a fact fragment, MINTING the index row
    (+ FTS posting) on first sight.

    This is what makes the index a true *derived* view over the canonical
    fragments: a fact that arrives via /v1/brain/sync (a fragment, never
    routed through insert_memory_fact) is auto-indexed the first time
    /v1/memory lists or searches — so both APIs surface the SAME facts with
    no separate write path. Idempotent: an already-indexed fragment just
    returns its id."""
    frag_id = frag.get("id")
    created = int((frag.get("extra") or {}).get("mf_created_at")
                  or time.time())
    with connect() as con:
        row = con.execute(
            "SELECT id FROM memory_fact_index WHERE user_id = ? AND frag_id = ?",
            (user_id, frag_id),
        ).fetchone()
        if row is not None:
            return int(row["id"])
        cur = con.execute(
            "INSERT INTO memory_fact_index (user_id, frag_id, created_at)"
            " VALUES (?, ?, ?)",
            (user_id, frag_id, created),
        )
        fact_id = int(cur.lastrowid or 0)
        text = frag.get("text") or ""
        if text:
            _fts_insert(con, fact_id, text)
    return fact_id


def insert_memory_fact(*, user_id: str, text: str,
                        subject: str = "", predicate: str = "",
                        object: str = "",
                        scope: str = "user",
                        visibility: str = "private",
                        confidence: float = 0.7,
                        company_id: Optional[str] = None,
                        project_id: Optional[str] = None,
                        source_sample_id: Optional[int] = None,
                        ) -> int:
    """Insert a new fact AS A FRAGMENT in the user's replica. Returns the
    global-unique integer fact-id.

    A non-private fact is never shared from here: sharing beyond the owner is
    the reviewed Community Brain only (ADGR-0004).
    """
    if scope not in VALID_SCOPES:
        raise ValueError(f"scope must be one of {VALID_SCOPES}")
    if visibility not in VALID_VISIBILITY:
        raise ValueError(f"visibility must be one of {VALID_VISIBILITY}")
    text = (text or "").strip()
    if not text:
        raise ValueError("text required")
    now = int(time.time())
    replica = _open_replica(user_id)
    # Write the fact as a fragment in the legacy cloud-brain store. The replica's
    # secret-leak gate runs here too — /v1/memory can't smuggle a bare
    # credential past the BRAIN-FIRST contract any more than /v1/brain/sync.
    res = replica.upsert_fragment({
        "kind": "fact",
        "text": text,
        "subject": subject or None,
        "predicate": predicate or None,
        "object": object or None,
        "scope": scope,
        "visibility": visibility,
        "project_id": project_id,
        "valid_from": None,
        "valid_until": None,
        "confidence": _conf_label(confidence),
        "provenance": {"via": "v1/memory"},
        "extra": {
            "mf_confidence": float(confidence),
            "mf_company_id": company_id,
            "mf_source_sample_id": source_sample_id,
            "mf_created_at": now,
            "mf_last_reinforced_at": now,
            "mf_valid_from": now,
            "mf_reinforce_count": 1,
        },
    })
    frag_id = res["id"]
    # Mint / fetch the public integer fact-id, then index the text for FTS.
    with connect() as con:
        cur = con.execute(
            "INSERT INTO memory_fact_index (user_id, frag_id, created_at)"
            " VALUES (?, ?, ?)"
            " ON CONFLICT(user_id, frag_id) DO UPDATE SET frag_id = excluded.frag_id",
            (user_id, frag_id, now),
        )
        fact_id = int(cur.lastrowid or 0)
        if not fact_id:
            row = con.execute(
                "SELECT id FROM memory_fact_index WHERE user_id = ? AND frag_id = ?",
                (user_id, frag_id),
            ).fetchone()
            fact_id = int(row["id"]) if row else 0
        # New index row → plain FTS insert. If this (user,frag) was already
        # indexed (re-add of a fragment id), refresh by delete+insert.
        if int(cur.lastrowid or 0):
            _fts_insert(con, fact_id, text)
        else:
            try:
                _fts_delete(con, fact_id, text)
            except sqlite3.DatabaseError:
                pass
            _fts_insert(con, fact_id, text)
    return fact_id


def get_memory_fact(fact_id: int) -> Optional[dict]:
    """Resolve a fact-id to its row by reading the canonical fragment."""
    idx = _index_lookup(int(fact_id))
    if idx is None:
        return None
    frag = _open_replica(idx["user_id"]).get_fragment(idx["frag_id"])
    if frag is None:
        return None
    return _fragment_to_fact_row(idx["user_id"], int(fact_id), frag)


def list_memory_facts(*, user_id: str, scope: Optional[str] = None,
                       include_expired: bool = False,
                       limit: int = 50) -> list[dict]:
    """List a user's facts from their replica fragments (newest first),
    excluding tombstoned (valid_until set) rows unless include_expired."""
    replica = _open_replica(user_id)
    frags = replica.list_fragments(
        kind="fact", include_invalid=include_expired, limit=max(int(limit), 1))
    out: list[dict] = []
    for f in frags:
        if scope and (f.get("scope") or "user") != scope:
            continue
        # Lazily mint the public fact-id for ANY fact fragment — including
        # ones that arrived via /v1/brain/sync — so the unified store
        # presents the same facts through both APIs.
        fid = _index_for_fragment(user_id, f)
        out.append(_fragment_to_fact_row(user_id, fid, f))
        if len(out) >= int(limit):
            break
    return out


def set_company_message_limit(company_id: str, msg_limit: int) -> None:
    """Hold a company's message allowance below what its plan implies.

    The plan/quota invariant in update_company is the right default —
    paying for a tier gets that tier's quota. This is the one deliberate
    exception: a company whose payment has not cleared keeps its plan and
    seats but spends on the trial allowance until a webhook lifts it.
    """
    with connect() as con:
        con.execute(
            "UPDATE companies SET msg_limit = ? WHERE id = ?",
            (int(msg_limit), str(company_id)),
        )


def clear_current_company_if(*, user_id: str, company_id: str) -> None:
    """Drop a user's company pointer when it names the firm they just left.

    Entitlement resolution reads users.current_company_id on its own, so
    a pointer that outlives the membership row is a live entitlement an
    ex-member keeps spending.
    """
    with connect() as con:
        con.execute(
            "UPDATE users SET current_company_id = NULL"
            " WHERE id = ? AND current_company_id = ?",
            (str(user_id), str(company_id)),
        )


def _reader_company_id(user_id: str) -> Optional[str]:
    """The company this reader is actually still a member of.

    Read from the membership table, never from the caller and never from
    users.current_company_id alone -- that pointer survives removal from
    a firm, so trusting it would keep an ex-member reading the firm.
    """
    try:
        with connect() as con:
            row = con.execute(
                "SELECT m.company_id FROM company_members m"
                " JOIN users u ON u.id = m.user_id"
                " WHERE m.user_id = ? AND m.company_id = u.current_company_id",
                (str(user_id),),
            ).fetchone()
    except Exception:
        return None
    # WIRE-settings
    if row is not None and get_membership(str(row['company_id']), user_id) is None:
        return None
    # WIRE-settings end
    return str(row["company_id"]) if row is not None else None


def search_memory_facts(*, user_id: str, query: str,
                         include_shared: bool = True,
                         limit: int = 10) -> list[dict]:
    """FTS5 search over the unified fragment text. When include_shared=True
    the user also sees facts shared with their own company (shared_company).
    Results are reconstructed from the canonical fragments."""
    query = (query or "").strip()
    if not query:
        return []
    # Ensure the caller's own fact fragments are indexed before searching —
    # a fact that arrived via /v1/brain/sync is otherwise absent from the
    # FTS index until first listed. This lazy backfill keeps search honest
    # across both write paths (one store, both APIs agree). Cheap: facts
    # churn slowly and _index_for_fragment is a no-op once indexed.
    try:
        own = _open_replica(user_id).list_fragments(kind="fact", limit=500)
        for f in own:
            _index_for_fragment(user_id, f)
    except Exception:
        pass
    safe = query.replace('"', '""')
    # FTS index is keyed on the public fact-id; join back to the index to
    # get (user_id, frag_id), then read the canonical fragment.
    with connect() as con:
        hits = con.execute(
            "SELECT i.id AS id, i.user_id AS user_id, i.frag_id AS frag_id,"
            " bm25(memory_facts_fts) AS rank"
            " FROM memory_facts_fts"
            " JOIN memory_fact_index i ON i.id = memory_facts_fts.rowid"
            " WHERE memory_facts_fts MATCH ?"
            " ORDER BY rank LIMIT ?",
            (f'"{safe}"', int(limit) * 4),
        ).fetchall()
    out: list[dict] = []
    # Resolved once, server-side, from the membership table.
    reader_company = _reader_company_id(user_id) if include_shared else None
    # Cache replicas per owner so a multi-user shared search opens each once.
    replicas: dict[str, object] = {}
    for h in hits:
        owner = h["user_id"]
        rep = replicas.get(owner)
        if rep is None:
            rep = _open_replica(owner)
            replicas[owner] = rep
        frag = rep.get_fragment(h["frag_id"])
        if frag is None or frag.get("valid_until") is not None:
            continue
        vis = frag.get("visibility") or "private"
        # Own facts always visible; others only if shared + caller opted in.
        #
        # "shared_company" means shared WITH MY COMPANY, so it has to be
        # matched against the reader's company. Admitting it on the
        # visibility word alone handed one firm's private notes to every
        # signed-up stranger. "shared_public" no longer reaches anyone else
        # (2026-09-29): sharing beyond the firm is the reviewed Community
        # Brain only (ADGR-0004), never a visibility word on a fact.
        if owner == user_id:
            pass
        elif not include_shared:
            continue
        elif vis == "shared_company":
            if reader_company is None:
                continue
            owner_company = (frag.get("extra") or {}).get("mf_company_id")
            if not owner_company or str(owner_company) != reader_company:
                continue
        else:
            continue
        row = _fragment_to_fact_row(owner, int(h["id"]), frag)
        row["rank"] = h["rank"]
        out.append(row)
        if len(out) >= int(limit):
            break
    return out


def update_memory_fact(fact_id: int, *,
                        text: Optional[str] = None,
                        confidence: Optional[float] = None,
                        reinforce: bool = True) -> None:
    """Refine a fact's underlying fragment. `reinforce=True` bumps the
    reinforce_count + last_reinforced_at carried in the fragment extra."""
    idx = _index_lookup(int(fact_id))
    if idx is None:
        return
    replica = _open_replica(idx["user_id"])
    frag = replica.get_fragment(idx["frag_id"])
    if frag is None:
        return
    now = int(time.time())
    old_text = frag.get("text") or ""
    extra = dict(frag.get("extra") or {})
    patch: dict = {}
    new_text = None
    if text is not None and text.strip():
        new_text = text.strip()
        patch["text"] = new_text
    fcol = None
    if confidence is not None:
        extra["mf_confidence"] = float(confidence)
        fcol = _conf_label(confidence)
    if reinforce:
        extra["mf_reinforce_count"] = int(extra.get("mf_reinforce_count", 1)) + 1
        extra["mf_last_reinforced_at"] = now
    if not patch and confidence is None and not reinforce:
        return
    patch["extra"] = extra
    if fcol is not None:
        patch["confidence"] = fcol
    replica.patch_fragment(idx["frag_id"], **patch)
    if new_text is not None and new_text != old_text:
        with connect() as con:
            _fts_replace(con, int(fact_id), old_text, new_text)


def delete_memory_fact(fact_id: int) -> None:
    """Soft-delete: tombstone the underlying fragment (valid_until=now) so
    BOTH /v1/memory and the /v1/brain/sync export agree it's gone. The
    fragment + index row stay for audit; FTS row is dropped so it no longer
    surfaces in search."""
    idx = _index_lookup(int(fact_id))
    if idx is None:
        return
    replica = _open_replica(idx["user_id"])
    frag = replica.get_fragment(idx["frag_id"])
    if frag is None or frag.get("valid_until") is not None:
        return
    now = int(time.time())
    replica.patch_fragment(idx["frag_id"], valid_until=now)
    with connect() as con:
        try:
            _fts_delete(con, int(fact_id), frag.get("text") or "")
        except sqlite3.DatabaseError:
            pass


# ── One-time migration: legacy memory_facts rows → replica fragments ────
def migrate_memory_facts_to_fragments() -> dict:
    """Fold every LIVE legacy `memory_facts` row into its owner's replica
    `fragments` (the canonical per-user store). Idempotent + marker-guarded
    — mirrors the token/credit/brain_id backfills:

      * a per-row stable fragment id `legacy-mf-<original_id>` makes a re-run
        a no-op (upsert on the same id, never a dup),
      * a global `schema_meta.migrated_memory_facts` marker short-circuits
        the whole pass once it has run.

    Legacy rows are NOT deleted (audit), they're just no longer the source
    the DAO reads — so nothing is lost. Returns a small summary dict.
    """
    with connect() as con:
        done = con.execute(
            "SELECT value FROM schema_meta WHERE key = 'migrated_memory_facts'"
        ).fetchone()
        if done is not None:
            return {"migrated": 0, "skipped": True, "reason": "already_done"}
        # Pull every legacy row that still has live content. (We migrate all
        # rows incl. tombstoned so the audit trail's validity carries over.)
        try:
            rows = con.execute(
                "SELECT id, user_id, company_id, project_id, scope,"
                " visibility, subject, predicate, object, text, confidence,"
                " source_sample_id, valid_from, valid_until, created_at,"
                " last_reinforced_at, reinforce_count"
                " FROM memory_facts ORDER BY id ASC"
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []

    migrated = 0
    for r in rows:
        user_id = r["user_id"]
        if not user_id:
            continue
        legacy_id = int(r["id"])
        frag_id = f"legacy-mf-{legacy_id}"
        replica = _open_replica(user_id)
        # Skip if this legacy row was already folded in a prior partial run.
        if replica.get_fragment(frag_id) is not None:
            # Ensure it's indexed, then move on (idempotent).
            _ensure_indexed(user_id, frag_id, r["text"] or "",
                            int(r["created_at"] or time.time()))
            continue
        conf = float(r["confidence"] if r["confidence"] is not None else 0.7)
        try:
            replica.upsert_fragment({
                "id": frag_id,
                "kind": "fact",
                "text": r["text"] or "",
                "subject": r["subject"] or None,
                "predicate": r["predicate"] or None,
                "object": r["object"] or None,
                "scope": r["scope"] or "user",
                "visibility": r["visibility"] or "private",
                "project_id": r["project_id"],
                "valid_from": None,
                "valid_until": r["valid_until"],
                "confidence": _conf_label(conf),
                "provenance": {"via": "migrate:memory_facts",
                               "legacy_id": legacy_id},
                "extra": {
                    "mf_confidence": conf,
                    "mf_company_id": r["company_id"],
                    "mf_source_sample_id": r["source_sample_id"],
                    "mf_created_at": int(r["created_at"] or time.time()),
                    "mf_last_reinforced_at": int(
                        r["last_reinforced_at"] or time.time()),
                    "mf_valid_from": int(r["valid_from"] or time.time()),
                    "mf_reinforce_count": int(r["reinforce_count"] or 1),
                },
            })
        except ValueError:
            # A legacy row carrying a bare secret-like value is rejected by
            # the replica gate — skip it (don't leak it into the brain), it
            # stays in the legacy table for audit.
            continue
        _ensure_indexed(user_id, frag_id, r["text"] or "",
                        int(r["created_at"] or time.time()),
                        live=(r["valid_until"] is None))
        migrated += 1

    with connect() as con:
        con.execute(
            "INSERT INTO schema_meta (key, value) VALUES"
            " ('migrated_memory_facts', ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(int(time.time())),),
        )
    return {"migrated": migrated, "skipped": False}


def _ensure_indexed(user_id: str, frag_id: str, text: str,
                    created_at: int, *, live: bool = True) -> int:
    """Idempotently map (user_id, frag_id) → a public fact-id and (re)index
    its text for FTS. Returns the fact-id. Used by the migration so a
    re-run never double-indexes."""
    with connect() as con:
        cur = con.execute(
            "INSERT INTO memory_fact_index (user_id, frag_id, created_at)"
            " VALUES (?, ?, ?)"
            " ON CONFLICT(user_id, frag_id) DO NOTHING",
            (user_id, frag_id, created_at),
        )
        newly_indexed = int(cur.lastrowid or 0) and (cur.rowcount or 0) > 0
        row = con.execute(
            "SELECT id FROM memory_fact_index WHERE user_id = ? AND frag_id = ?",
            (user_id, frag_id),
        ).fetchone()
        fact_id = int(row["id"]) if row else int(cur.lastrowid or 0)
        # Only insert the FTS posting when the index row is brand-new — a
        # re-run (row already present) must NOT re-post (idempotent, and a
        # blind 'delete' on contentless fts5 would corrupt the index).
        if live and text and newly_indexed:
            _fts_insert(con, fact_id, text)
    return fact_id


def log_memory_op(*, user_id: str, op: str,
                   fact_id: Optional[int] = None,
                   source_sample_id: Optional[int] = None,
                   rationale: str = "",
                   before_text: Optional[str] = None,
                   after_text: Optional[str] = None) -> int:
    if op not in VALID_OPS:
        raise ValueError(f"op must be one of {VALID_OPS}")
    now = int(time.time())
    with connect() as con:
        cur = con.execute(
            "INSERT INTO memory_op_log (user_id, fact_id, op,"
            " source_sample_id, rationale, before_text, after_text, ts)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, fact_id, op, source_sample_id, rationale,
             before_text, after_text, now),
        )
        return int(cur.lastrowid or 0)


def list_memory_ops(*, user_id: str, limit: int = 50) -> list[dict]:
    with connect() as con:
        rows = con.execute(
            "SELECT * FROM memory_op_log WHERE user_id = ?"
            " ORDER BY ts DESC LIMIT ?",
            (user_id, int(limit)),
        ).fetchall()
    return [dict(r) for r in rows]


# ── Collective memory (community-shared, redacted) ──────────────────
def log_memory_access(*, reader_user_id: str,
                       fact_id: Optional[int] = None,
                       collective_id: Optional[int] = None,
                       purpose: str = "retrieve") -> None:
    """Per arXiv 2505.18279: record every read of a non-private fact."""
    with connect() as con:
        con.execute(
            "INSERT INTO memory_access_log ("
            " reader_user_id, fact_id, collective_id, purpose, ts)"
            " VALUES (?, ?, ?, ?, ?)",
            (reader_user_id, fact_id, collective_id, purpose,
             int(time.time())),
        )


def advance_training_sample(sample_id: int, *, stage: str,
                             judge_score: Optional[float] = None) -> None:
    """Move a sample to the next pipeline stage.

    Valid stages: 'redacted' / 'judged' / 'rejected' / 'approved'.
    The redact + judge worker jobs call this once each phase completes.
    """
    now = int(time.time())
    field_updates = ["stage = ?"]
    params: list = [stage]
    if stage == "redacted":
        field_updates.append("redacted_at = ?")
        params.append(now)
    elif stage in ("judged", "approved", "rejected"):
        field_updates.append("judged_at = ?")
        params.append(now)
        if judge_score is not None:
            field_updates.append("judge_score = ?")
            params.append(float(judge_score))
    params.append(sample_id)
    with connect() as con:
        con.execute(
            f"UPDATE training_samples SET {', '.join(field_updates)} "
            f"WHERE id = ?",
            tuple(params),
        )


# ---------------------------------------------------------------------------
# Companies
# ---------------------------------------------------------------------------
import re as _re


def _company_id() -> str:
    return f"co_{int(time.time()*1000):x}_{uuid.uuid4().hex[:12]}"


def _slugify(name: str) -> str:
    s = _re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s or "company"


def _unique_slug(base: str) -> str:
    """Find a slug not yet taken — appends -2, -3, … on collision."""
    with connect() as con:
        if not con.execute(
            "SELECT 1 FROM companies WHERE slug = ?", (base,)
        ).fetchone():
            return base
        n = 2
        while True:
            candidate = f"{base}-{n}"
            if not con.execute(
                "SELECT 1 FROM companies WHERE slug = ?", (candidate,)
            ).fetchone():
                return candidate
            n += 1


def create_company(*, name: str, owner_user_id: str,
                    plan: str = "studio",
                    seat_limit: Optional[int] = None,
                    billing_email: Optional[str] = None,
                    slug: Optional[str] = None) -> dict:
    """Insert a company + the owner row in `company_members`. Returns the
    new company dict."""
    cid = _company_id()
    now = int(time.time())
    raw_slug = slug.strip() if slug else _slugify(name)
    final_slug = _unique_slug(_slugify(raw_slug))
    # Seat + message limits both derive from the plan config
    # (config.PLAN_SEATS / config.PLAN_QUOTAS);
    # never hardcode a mirror here, it drifts. config imports only
    # os+pathlib, so there is no circular import (db imports config).
    if seat_limit is None:
        seat_limit = config.PLAN_SEATS.get(plan, 5)
    msg_limit = config.PLAN_QUOTAS.get(plan, config.PLAN_QUOTAS["trial"])
    with connect() as con:
        con.execute(
            "INSERT INTO companies (id, name, slug, owner_user_id, plan,"
            " seat_limit, msg_limit, billing_email, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (cid, name, final_slug, owner_user_id, plan,
             seat_limit, msg_limit, billing_email, now),
        )
        con.execute(
            "INSERT INTO company_members (company_id, user_id, role,"
            " joined_at) VALUES (?, ?, 'owner', ?)",
            (cid, owner_user_id, now),
        )
    return get_company(cid)


def get_company(company_id: str) -> Optional[dict]:
    with connect() as con:
        r = con.execute(
            "SELECT * FROM companies WHERE id = ?", (company_id,),
        ).fetchone()
        return dict(r) if r else None


def get_company_by_slug(slug: str) -> Optional[dict]:
    with connect() as con:
        r = con.execute(
            "SELECT * FROM companies WHERE slug = ?", (slug,),
        ).fetchone()
        return dict(r) if r else None


def get_company_by_stripe_customer(customer_id: str) -> Optional[dict]:
    with connect() as con:
        r = con.execute(
            "SELECT * FROM companies WHERE stripe_customer_id = ?",
            (customer_id,),
        ).fetchone()
        return dict(r) if r else None


def update_company(company_id: str, **fields) -> None:
    """Whitelisted update for company rows.

    Invariant: a company's `plan` always implies its `msg_limit` (from
    config.PLAN_QUOTAS). Whenever `plan` is updated — the Stripe / Polar
    webhook on a tier change is the live caller — `msg_limit` is
    re-derived and `msg_used` reset for the new billing period. A caller
    CANNOT set a new plan and leave a stale quota: the two move
    together, always. (Mirrors `update_user_plan` for the per-seat
    path. This is why the Firm tier's 1,000,000-message quota actually
    reaches the customer instead of being stuck at the 2000 default.)
    """
    allowed = {
        "name", "billing_email", "plan", "seat_limit",
        "stripe_customer_id", "stripe_subscription_id", "period_end",
        "ai_mode",
    }
    sets: list[str] = []
    vals: list = []
    for k, v in fields.items():
        if k not in allowed:
            continue
        sets.append(f"{k} = ?")
        vals.append(v)
    if "plan" in fields:
        # msg_limit is DERIVED from plan, never passed in by the caller.
        # msg_used resets to 0: a tier change opens a fresh billing
        # period (same rule as update_user_plan).
        plan = fields["plan"]
        sets.append("msg_limit = ?")
        vals.append(config.PLAN_QUOTAS.get(plan, config.PLAN_QUOTAS["trial"]))
        sets.append("msg_used = 0")
    if not sets:
        return
    vals.append(company_id)
    with connect() as con:
        con.execute(
            f"UPDATE companies SET {', '.join(sets)} WHERE id = ?",
            vals,
        )


def list_companies_for_user(user_id: str) -> list[dict]:
    """Companies the user belongs to (with their role)."""
    with connect() as con:
        rows = con.execute(
            "SELECT c.*, m.role AS member_role"
            " FROM companies c JOIN company_members m"
            " ON c.id = m.company_id"
            " WHERE m.user_id = ? ORDER BY c.created_at DESC",
            (user_id,),
        ).fetchall()
    return [dict(r) for r in rows]


# The platform owns its default community; only the server's own sign-in path records members under it.
PLATFORM_COMMUNITY_OWNER = "archhub-platform"


def community_owner(community_id: str) -> Optional[dict]:
    """The owner enrolled for this community on the cloud, or None (unenrolled: its join-codes are refused)."""
    with connect() as con:
        row = con.execute("SELECT community_id, owner_user_id, owner_pub, enrolled_at FROM community_owners"
                          " WHERE community_id = ?", (community_id,)).fetchone()
    return dict(row) if row else None


def create_community(owner_user_id: str, owner_pub: str) -> str:
    """A new community: the cloud allocates its id and binds it to the signed-in creator and key in one transaction;
    the creator is its first member."""
    community_id = "c-" + uuid.uuid4().hex
    now = int(time.time())
    with connect() as con:
        con.execute("INSERT INTO community_owners (community_id, owner_user_id, owner_pub, enrolled_at) VALUES (?, ?, ?, ?)",
                    (community_id, owner_user_id, owner_pub, now))
        con.execute("INSERT INTO community_members (community_id, user_id, role, owner_pub, joined_at, verified_by)"
                    " VALUES (?, ?, 'owner', ?, ?, 'create')", (community_id, owner_user_id, owner_pub, now))
    return community_id


def recover_community_owner(community_id: str, *, owner_user_id: str, owner_pub: str, signature: str,
                            audit: Optional[dict] = None) -> bool:
    """The explicit recovery for an existing community with no trusted owner (an operator action on the founder's
    decision): bind it to a registered account whose Ed25519 key signed this exact community and account. Possession
    of the key is required, not proof of ownership; the founder's decision is. Never replaces an enrolled owner: a
    competing enrolment returns False and changes nothing. ``audit`` (the founder_action_log fields) is written in
    the SAME transaction as the enrolment: if the audit row cannot be written, no owner is enrolled."""
    from community_join import enrol_statement, verify_signature
    if get_user(owner_user_id) is None:
        raise ValueError("recovery refused: the owner must be a registered account")
    if not verify_signature(owner_pub, enrol_statement(community_id, owner_user_id), signature):
        raise ValueError("recovery refused: the signature does not prove possession of owner_pub for this community")
    with connect() as con:  # one connection, one commit: the owner row and its audit row land together or not at all
        try:
            con.execute("INSERT INTO community_owners (community_id, owner_user_id, owner_pub, enrolled_at) VALUES (?, ?, ?, ?)",
                        (community_id, owner_user_id, owner_pub, int(time.time())))
        except sqlite3.IntegrityError:
            return False
        if audit is not None:
            _insert_founder_action(con, **audit)
    return True


def add_community_member(community_id: str, user_id: str, *, role: str, owner_pub: str) -> None:
    """Record a membership proven against the community's ENROLLED owner; anything else writes nothing.
    The row is marked with how it was proven ('platform' for the default sign-in, else 'join'). A held row from
    before enrolment (verified_by NULL) is upgraded in place by this proof; its first joined_at is kept.
    The platform marker enrols the platform as owner of a still-unowned id: only the server's sign-in path passes it,
    and no join-code can be verified against it (it is not an Ed25519 key)."""
    owner = community_owner(community_id)
    if owner is None and owner_pub == PLATFORM_COMMUNITY_OWNER:
        with connect() as con:
            con.execute("INSERT OR IGNORE INTO community_owners (community_id, owner_user_id, owner_pub, enrolled_at)"
                        " VALUES (?, NULL, ?, ?)", (community_id, owner_pub, int(time.time())))
        owner = community_owner(community_id)
    if owner is None or owner["owner_pub"] != owner_pub:
        raise ValueError("membership refused: the community has no enrolled owner with this key")
    proven = "platform" if owner_pub == PLATFORM_COMMUNITY_OWNER else "join"
    with connect() as con:
        con.execute(
            "INSERT INTO community_members"
            " (community_id, user_id, role, owner_pub, joined_at, verified_by)"
            " VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (community_id, user_id) DO UPDATE SET"
            " role = excluded.role, owner_pub = excluded.owner_pub, verified_by = excluded.verified_by",
            (community_id, user_id, role or "member", owner_pub, int(time.time()), proven),
        )


def remove_community_member(community_id: str, user_id: str) -> bool:
    """Leave a community: the membership that gates its shared replica ends."""
    with connect() as con:
        cur = con.execute(
            "DELETE FROM community_members WHERE community_id = ? AND user_id = ?",
            (community_id, user_id))
        return cur.rowcount > 0


def record_community_optout(community_id: str, user_id: str) -> None:
    with connect() as con:
        con.execute("INSERT OR REPLACE INTO community_optouts (community_id, user_id, left_at)"
                    " VALUES (?, ?, ?)", (community_id, user_id, int(time.time())))


def clear_community_optout(community_id: str, user_id: str) -> None:
    with connect() as con:
        con.execute("DELETE FROM community_optouts WHERE community_id = ? AND user_id = ?",
                    (community_id, user_id))


def has_community_optout(community_id: str, user_id: str) -> bool:
    with connect() as con:
        return con.execute("SELECT 1 FROM community_optouts WHERE community_id = ? AND user_id = ?",
                           (community_id, user_id)).fetchone() is not None


def contributed_community_versions(community_id: str, user_id: str) -> set:
    """(fragment_id, hlc) pairs this user pushed, as the cloud recorded the pusher."""
    with connect() as con:
        rows = con.execute(
            "SELECT fragment_id, hlc FROM community_reviews WHERE community_id = ? AND contributor = ?",
            (community_id, user_id)).fetchall()
    return {(str(r[0]), str(r[1])) for r in rows}


def submit_community_version(community_id: str, fragment_id: str, hlc: str, *,
                             contributor: str, text: str) -> None:
    """A member contributed this version: it waits for the founder review."""
    with connect() as con:
        con.execute(
            "INSERT OR IGNORE INTO community_reviews"
            " (community_id, fragment_id, hlc, contributor, text, status, submitted_at)"
            " VALUES (?, ?, ?, ?, ?, 'pending', ?)",
            (community_id, fragment_id, hlc, contributor, text[:4000], int(time.time())))


def admitted_community_versions(community_id: str) -> set:
    """(fragment_id, hlc) pairs the founder review admitted."""
    with connect() as con:
        rows = con.execute(
            "SELECT fragment_id, hlc FROM community_reviews"
            " WHERE community_id = ? AND status = 'admitted'", (community_id,)).fetchall()
    return {(str(r[0]), str(r[1])) for r in rows}


def community_membership_view() -> list[dict]:
    """Every community: its live members (email, role, joined) and how many left."""
    with connect() as con:
        members = con.execute(
            "SELECT m.community_id, u.email, u.full_name, m.role, m.joined_at FROM community_members m "
            "JOIN users u ON u.id = m.user_id ORDER BY m.community_id, m.joined_at").fetchall()
        left = {row[0]: int(row[1]) for row in con.execute(
            "SELECT community_id, COUNT(*) FROM community_optouts GROUP BY community_id")}
        owners = {row[0]: {"enrolled": True, "email": row[1], "platform": row[2] == PLATFORM_COMMUNITY_OWNER}
                  for row in con.execute("SELECT o.community_id, u.email, o.owner_pub FROM community_owners o"
                                         " LEFT JOIN users u ON u.id = o.owner_user_id")}
    view: dict = {}
    for row in members:
        view.setdefault(row["community_id"], []).append(
            {"email": row["email"], "name": row["full_name"], "role": row["role"],
             "joined_at": row["joined_at"]})
    # owner: who the cloud trusts for this community's join-codes; enrolled False means it needs recovery.
    return [{"community_id": cid, "members": view.get(cid, []), "left": left.get(cid, 0),
             "owner": owners.get(cid, {"enrolled": False, "email": None, "platform": False})}
            for cid in sorted(set(view) | set(left))]


def admitted_community_facts(community_id: Optional[str] = None, *,
                             limit: int = 200) -> list[dict]:
    """The exact versions the founder admitted: the reviewed text, never the
    replica's current row (which may be a newer, still-pending edit)."""
    where, args = ("AND r.community_id = ?", (community_id,)) if community_id else ("", ())
    with connect() as con:
        rows = con.execute(
            "SELECT r.community_id, r.fragment_id, r.hlc, c.email AS contributor, "
            "c.full_name AS contributor_name, r.text, "
            "r.decided_at, d.email AS decided_by FROM community_reviews r "
            "LEFT JOIN users c ON c.id = r.contributor LEFT JOIN users d ON d.id = r.decided_by "
            "WHERE r.status = 'admitted' %s ORDER BY r.decided_at DESC LIMIT ?" % where,
            (*args, int(max(1, min(limit, 500))))).fetchall()
    return [dict(row) for row in rows]


def pending_community_versions(limit: int = 200) -> list[dict]:
    with connect() as con:
        rows = con.execute(
            "SELECT community_id, fragment_id, hlc, contributor, text, submitted_at"
            " FROM community_reviews WHERE status = 'pending'"
            " ORDER BY submitted_at, fragment_id LIMIT ?", (int(limit),)).fetchall()
    return [dict(r) for r in rows]


def judge_community_version(community_id: str, fragment_id: str, hlc: str, *,
                            admit: bool, decided_by: str) -> bool:
    """Admit or reject one pending version. A judged version is never judged again."""
    with connect() as con:
        cur = con.execute(
            "UPDATE community_reviews SET status = ?, decided_by = ?, decided_at = ?"
            " WHERE community_id = ? AND fragment_id = ? AND hlc = ? AND status = 'pending'",
            ("admitted" if admit else "rejected", decided_by, int(time.time()),
             community_id, fragment_id, hlc))
        return cur.rowcount > 0


def list_community_keys_for_user(user_id: str) -> list[str]:
    """Community replica keys this user may read and write -- server-resolved. Only a membership with recorded
    provenance (verified join, owner create, default sign-in) whose key is still the community's enrolled owner
    grants access; a row held from before enrolment grants nothing until a validated rejoin upgrades it."""
    with connect() as con:
        rows = con.execute(
            "SELECT m.community_id FROM community_members m JOIN community_owners o"
            " ON o.community_id = m.community_id AND o.owner_pub = m.owner_pub"
            " WHERE m.user_id = ? AND m.verified_by IS NOT NULL"
            " ORDER BY m.joined_at", (user_id,)).fetchall()
    return [str(r[0]) for r in rows]


def get_membership(company_id: str, user_id: str) -> Optional[dict]:
    with connect() as con:
        r = con.execute(
            "SELECT * FROM company_members"
            " WHERE company_id = ? AND user_id = ?",
            (company_id, user_id),
        ).fetchone()
        # WIRE-settings
        if r and 'access_until' in r.keys() and r['access_until']:
            from datetime import date
            if r['access_until'] < date.today().isoformat():
                return None
        # WIRE-settings end
        return dict(r) if r else None


def list_company_members(company_id: str) -> list[dict]:
    """Members joined to users so callers can show email + role."""
    with connect() as con:
        rows = con.execute(
            "SELECT m.company_id, m.user_id, m.role, m.joined_at,"
            " m.invited_by_user_id, u.email, u.full_name"
            " FROM company_members m JOIN users u ON m.user_id = u.id"
            " WHERE m.company_id = ? ORDER BY m.joined_at ASC",
            (company_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def count_company_members(company_id: str) -> int:
    with connect() as con:
        r = con.execute(
            "SELECT COUNT(*) AS n FROM company_members WHERE company_id = ?",
            (company_id,),
        ).fetchone()
    return int(r["n"]) if r else 0


def count_outstanding_invites(company_id: str) -> int:
    """Distinct invited emails with an un-accepted, un-expired invite.

    Each outstanding invite reserves a seat. The seat-limit check counts
    these alongside accepted members so a company can't over-invite past
    `seat_limit` — the failure mode where 3 members + N pending invites
    all pass the check, then all accept and blow the cap. DISTINCT email
    so a double-click re-invite of the same address reserves one seat,
    not two; expired invites free their reservation automatically.
    """
    now = int(time.time())
    with connect() as con:
        r = con.execute(
            "SELECT COUNT(DISTINCT email) AS n FROM company_invites"
            " WHERE company_id = ? AND accepted_at IS NULL"
            "   AND expires_at > ?",
            (company_id, now),
        ).fetchone()
    return int(r["n"]) if r else 0


def add_company_member(*, company_id: str, user_id: str,
                        role: str = "member",
                        invited_by_user_id: Optional[str] = None) -> None:
    now = int(time.time())
    with connect() as con:
        con.execute(
            "INSERT OR IGNORE INTO company_members"
            " (company_id, user_id, role, joined_at, invited_by_user_id)"
            " VALUES (?, ?, ?, ?, ?)",
            (company_id, user_id, role, now, invited_by_user_id),
        )


def remove_company_member(company_id: str, user_id: str) -> None:
    with connect() as con:
        con.execute(
            "DELETE FROM company_members"
            " WHERE company_id = ? AND user_id = ?",
            (company_id, user_id),
        )


def transfer_company_ownership(company_id: str, old_owner_id: str,
                                new_owner_id: str) -> None:
    """Atomically hand a company to a new owner. Roadmap #P1.

    Three writes in one transaction: point `companies.owner_user_id`
    at the new owner, promote the new owner's membership row to
    'owner', and demote the previous owner to 'admin' — kept as a
    member, never orphaned, so they can still manage the team or be
    removed normally afterward."""
    with connect() as con:
        con.execute(
            "UPDATE companies SET owner_user_id = ? WHERE id = ?",
            (new_owner_id, company_id),
        )
        con.execute(
            "UPDATE company_members SET role = 'owner'"
            " WHERE company_id = ? AND user_id = ?",
            (company_id, new_owner_id),
        )
        con.execute(
            "UPDATE company_members SET role = 'admin'"
            " WHERE company_id = ? AND user_id = ?",
            (company_id, old_owner_id),
        )


def set_current_company(user_id: str, company_id: Optional[str]) -> None:
    with connect() as con:
        con.execute(
            "UPDATE users SET current_company_id = ? WHERE id = ?",
            (company_id, user_id),
        )


# ---------------------------------------------------------------------------
# Company invites
# ---------------------------------------------------------------------------
def create_company_invite(*, company_id: str, email: str, role: str,
                           invited_by_user_id: str,
                           ttl_seconds: int = 7 * 24 * 3600) -> dict:
    """Issue an invite token (32-char urlsafe, 7-day expiry by default)."""
    token = secrets.token_urlsafe(24)   # 24 bytes ≈ 32 char base64
    expires_at = int(time.time()) + ttl_seconds
    with connect() as con:
        con.execute(
            "INSERT INTO company_invites (token, company_id, email, role,"
            " invited_by_user_id, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (token, company_id, email.strip().lower(), role,
             invited_by_user_id, expires_at),
        )
    return {
        "token": token, "company_id": company_id,
        "email": email.strip().lower(), "role": role,
        "invited_by_user_id": invited_by_user_id,
        "expires_at": expires_at, "accepted_at": None,
    }


def get_company_invite(token: str) -> Optional[dict]:
    with connect() as con:
        r = con.execute(
            "SELECT * FROM company_invites WHERE token = ?", (token,),
        ).fetchone()
        return dict(r) if r else None


def mark_invite_accepted(token: str) -> None:
    with connect() as con:
        con.execute(
            "UPDATE company_invites SET accepted_at = ? WHERE token = ?",
            (int(time.time()), token),
        )


# ---------------------------------------------------------------------------
# Founder cockpit aggregates (PHASE 5)
# ---------------------------------------------------------------------------
# Read-only roll-ups over the LIVE tables for the founder-only admin
# dashboard (cloud_backend/founder_cockpit.py). These are pure SELECT
# aggregates — they never write — so they are safe to call on every
# dashboard refresh. They read the same `users`, `companies`,
# `usage_log` and `training_samples` rows the rest of the backend writes,
# so the numbers are the real business state, never placeholders.

def count_users(exclude_test: bool = False) -> int:
    """Total registered users (every row in `users`).

    `exclude_test=True` omits synthetic smoke-probe rows (see
    `is_test_account_email`) so the founder cockpit can show the REAL count.
    Default False preserves the historical behaviour for every other caller.
    """
    where, params = ("", [])
    if exclude_test:
        frag, p = _test_account_sql()
        where, params = (f" WHERE NOT {frag}", p)
    with connect() as con:
        r = con.execute(f"SELECT COUNT(*) AS n FROM users{where}",
                        params).fetchone()
    return int(r["n"]) if r else 0


def count_test_users() -> int:
    """Count of synthetic test/seed accounts (the inverse of the real count)."""
    frag, params = _test_account_sql()
    with connect() as con:
        r = con.execute(f"SELECT COUNT(*) AS n FROM users WHERE {frag}",
                        params).fetchone()
    return int(r["n"]) if r else 0


def count_users_by_plan(exclude_test: bool = False) -> dict:
    """{plan: count} over all users, e.g. {'trial': 12, 'solo': 3}.

    `exclude_test=True` omits synthetic smoke-probe rows.
    """
    where, params = ("", [])
    if exclude_test:
        frag, p = _test_account_sql()
        where, params = (f" WHERE NOT {frag}", p)
    with connect() as con:
        rows = con.execute(
            f"SELECT plan, COUNT(*) AS n FROM users{where} GROUP BY plan",
            params,
        ).fetchall()
    return {r["plan"]: int(r["n"]) for r in rows}


def count_users_since(epoch: int, exclude_test: bool = False) -> int:
    """Users created at/after `epoch` (e.g. signups in the last 24h/7d).

    `exclude_test=True` omits synthetic smoke-probe rows.
    """
    clauses = ["created_at >= ?"]
    params: list = [int(epoch)]
    if exclude_test:
        frag, p = _test_account_sql()
        clauses.append(f"NOT {frag}")
        params.extend(p)
    where = " WHERE " + " AND ".join(clauses)
    with connect() as con:
        r = con.execute(
            f"SELECT COUNT(*) AS n FROM users{where}", params,
        ).fetchone()
    return int(r["n"]) if r else 0


def recent_users(limit: int = 10, exclude_test: bool = False) -> list[dict]:
    """Most-recent signups, newest first. Returns id/email/plan/created_at.

    `exclude_test=True` omits synthetic smoke-probe rows so the founder's
    'Recent signups' list shows only real people.
    """
    where, params = ("", [])
    if exclude_test:
        frag, p = _test_account_sql()
        where, params = (f"WHERE NOT {frag} ", p)
    with connect() as con:
        rows = con.execute(
            "SELECT id, email, plan, created_at, msg_used, msg_limit "
            f"FROM users {where}ORDER BY created_at DESC LIMIT ?",
            [*params, int(limit)],
        ).fetchall()
    return [dict(r) for r in rows]


def count_paid_users(exclude_test: bool = False) -> int:
    """Users on a paid individual tier (not trial).

    `exclude_test=True` omits synthetic smoke-probe rows (a probe row is
    'trial' anyway, but the flag keeps every count helper consistent).
    """
    clauses = ["plan != 'trial'"]
    params: list = []
    if exclude_test:
        frag, p = _test_account_sql()
        clauses.append(f"NOT {frag}")
        params.extend(p)
    where = " WHERE " + " AND ".join(clauses)
    with connect() as con:
        r = con.execute(
            f"SELECT COUNT(*) AS n FROM users{where}", params,
        ).fetchone()
    return int(r["n"]) if r else 0


def delete_test_users() -> int:
    """DELETE every synthetic test/seed account row (and ALL its dependent
    rows). Returns the number of `users` rows deleted.

    This is the single engine behind the founder-gated
    POST /founder/api/purge-test-users endpoint and the `purge test users`
    command. It is intentionally a plain DAO function with NO gate of its own —
    the gate (founder identity + explicit confirm) lives at the HTTP layer. It
    deletes ONLY rows matching `is_test_account_email` (which already excludes
    the protected founder mailbox); a genuine user or staff mailbox is never
    touched.

    Cascades by hand (SQLite FKs are advisory here): the union of every
    dependent table either cockpit feature cleaned up — codes, tokens,
    usage_log, credit_grants, training_samples, memory_op_log, memory_access_log
    (keyed on reader_user_id) and company_members — so a purged test user leaves
    no orphan rows.
    """
    frag, params = _test_account_sql()
    with connect() as con:
        ids = [row["id"] for row in con.execute(
            f"SELECT id FROM users WHERE {frag}", params).fetchall()]
        if not ids:
            return 0
        qmarks = ",".join("?" for _ in ids)
        # Best-effort clean of dependent rows so no orphans linger. Each is
        # wrapped defensively — a table that doesn't exist in some deploy
        # (e.g. credit_grants on an old DB) must not abort the purge.
        for tbl, col in (("codes", "user_id"), ("tokens", "user_id"),
                         ("usage_log", "user_id"),
                         ("credit_grants", "user_id"),
                         ("training_samples", "user_id"),
                         ("memory_op_log", "user_id"),
                         ("memory_access_log", "reader_user_id"),
                         ("company_members", "user_id")):
            try:
                con.execute(
                    f"DELETE FROM {tbl} WHERE {col} IN ({qmarks})", ids)
            except sqlite3.OperationalError:
                pass
        con.execute(f"DELETE FROM users WHERE id IN ({qmarks})", ids)
        return len(ids)


def list_companies_billing() -> list[dict]:
    """Every company row with its plan + seat_limit — the basis for
    company-tier MRR — and, for the founder's Companies list, its owner,
    seats in use, AI mode and credits. Read-only."""
    with connect() as con:
        rows = con.execute(
            "SELECT id, name, slug, plan, seat_limit, stripe_subscription_id, "
            "period_end, created_at, ai_mode, credit_balance, "
            "(SELECT email FROM users u WHERE u.id = companies.owner_user_id) AS owner_email, "
            "(SELECT full_name FROM users u WHERE u.id = companies.owner_user_id) AS owner_name, "
            "(SELECT COUNT(*) FROM company_members m WHERE m.company_id = companies.id) AS seats_used "
            "FROM companies ORDER BY created_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def count_companies() -> int:
    with connect() as con:
        r = con.execute("SELECT COUNT(*) AS n FROM companies").fetchone()
    return int(r["n"]) if r else 0


def usage_totals(exclude_test: bool = False) -> dict:
    """Lifetime proxy-usage roll-up from `usage_log`:
    chat completions (one row per proxied completion), total tokens, and
    total spend in micro-dollars. Real counters — every /v1/chat/completions
    that hits the hosted proxy writes a usage_log row via db.log_usage.

    `exclude_test=True` drops usage rows owned by synthetic test accounts
    (joined via users.email) so the cockpit's spend/token totals are real.
    """
    where, params = ("", [])
    if exclude_test:
        frag, p = _test_account_sql("u.email")
        where = (" WHERE user_id NOT IN "
                 f"(SELECT id FROM users u WHERE {frag})")
        params = p
    with connect() as con:
        r = con.execute(
            "SELECT COUNT(*) AS calls, "
            "COALESCE(SUM(input_toks), 0) AS in_toks, "
            "COALESCE(SUM(output_toks), 0) AS out_toks, "
            f"COALESCE(SUM(cost_micros), 0) AS cost_micros FROM usage_log{where}",
            params,
        ).fetchone()
    return {
        "chat_completions": int(r["calls"]) if r else 0,
        "input_tokens":     int(r["in_toks"]) if r else 0,
        "output_tokens":    int(r["out_toks"]) if r else 0,
        "cost_micros":      int(r["cost_micros"]) if r else 0,
    }


def usage_calls_since(epoch: int, exclude_test: bool = False) -> int:
    """Proxied chat completions at/after `epoch` (trailing-window activity).

    `exclude_test=True` drops usage rows owned by synthetic test accounts.
    """
    clauses = ["ts >= ?"]
    params: list = [int(epoch)]
    if exclude_test:
        frag, p = _test_account_sql("u.email")
        clauses.append("user_id NOT IN "
                       f"(SELECT id FROM users u WHERE {frag})")
        params.extend(p)
    where = " WHERE " + " AND ".join(clauses)
    with connect() as con:
        r = con.execute(
            f"SELECT COUNT(*) AS n FROM usage_log{where}", params,
        ).fetchone()
    return int(r["n"]) if r else 0


def training_totals() -> dict:
    """Memory-capture roll-up from `training_samples`: total captured turns
    + a per-stage breakdown (captured/redacted/judged/rejected/approved).
    Every /v1/memory/capture writes one row, so `total` is the real count
    of memory captures across all users."""
    with connect() as con:
        total = con.execute(
            "SELECT COUNT(*) AS n FROM training_samples"
        ).fetchone()
        by_stage = con.execute(
            "SELECT stage, COUNT(*) AS n FROM training_samples GROUP BY stage"
        ).fetchall()
        day_ago = int(time.time()) - 86400
        today = con.execute(
            "SELECT COUNT(*) AS n FROM training_samples WHERE created_at >= ?",
            (day_ago,),
        ).fetchone()
    return {
        "total":      int(total["n"]) if total else 0,
        "today":      int(today["n"]) if today else 0,
        "by_stage":   {r["stage"]: int(r["n"]) for r in by_stage},
    }


def count_marketplace_packs() -> int:
    with connect() as con:
        r = con.execute(
            "SELECT COUNT(*) AS n FROM marketplace_packs"
        ).fetchone()
    return int(r["n"]) if r else 0


# ---------------------------------------------------------------------------
# Founder cockpit ACTIONS (PHASE 5 — real authority, WRITE paths)
# ---------------------------------------------------------------------------
# Unlike the read-only aggregates above, these mutate real rows. They are the
# state-changing organs the founder cockpit command surface
# (cloud_backend/founder_cockpit.py) drives. Each is small, explicit, and
# returns the REAL effect (rows deleted, the new plan, the queued task id) so
# the cockpit can report what it DID, never a canned message.

# Legacy marker list from the cockpit-command feature, kept for reference /
# back-compat. The canonical test-account classifier is now
# `is_test_account_email` / `_test_account_sql` (which subsumes these markers
# via `_TEST_ACCOUNT_DOMAINS` + the sub-address prefixes), so nothing consults
# this tuple any more — it is retained, unused, only to minimise churn.
TEST_USER_EMAIL_MARKERS = (
    "@example.com",
    "@test.com",
    "@archhub-cockpit-test.com",   # the cockpit test-suite domain
    "+test@",
    "test+",
    "@mailinator.com",
    "@example.org",
)


def list_test_users() -> list[dict]:
    """Every synthetic test/seed user row — the canonical `is_test_account_email`
    set, with the protected founder mailbox already excluded by the predicate.
    Read-only: the preview the cockpit shows before a confirmed purge. Returns
    id / email / plan / created_at per row (id + email are guaranteed)."""
    frag, params = _test_account_sql()
    with connect() as con:
        rows = con.execute(
            f"SELECT id, email, plan, created_at FROM users WHERE {frag} "
            "ORDER BY created_at DESC",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def set_user_plan(user_id_or_email: str, plan: str) -> dict:
    """Set a user's plan/tier by id OR email. REAL UPDATE on the users row.

    Reuses the canonical quota table (config.PLAN_QUOTAS) so the seat's
    msg_limit moves with the tier, exactly like a billing webhook would.
    Returns {'ok', 'user_id', 'email', 'plan', 'msg_limit'} reflecting the
    row AFTER the write -- the proof the cockpit reports. Raises ValueError on
    an unknown plan or a user that does not exist (the route maps these to a
    clean 4xx, never a silent no-op)."""
    plan = (plan or "").strip().lower()
    if plan not in config.PLAN_QUOTAS:
        raise ValueError(f"unknown_plan:{plan}")
    key = (user_id_or_email or "").strip()
    if not key:
        raise ValueError("missing_user")
    user = get_user_by_email(key) if "@" in key else get_user(key)
    if user is None:
        # Fall back to the other lookup so either form works.
        user = get_user(key) or get_user_by_email(key.lower())
    if user is None:
        raise ValueError(f"no_such_user:{key}")
    msg_limit = config.PLAN_QUOTAS[plan]
    with connect() as con:
        con.execute(
            "UPDATE users SET plan = ?, msg_limit = ? WHERE id = ?",
            (plan, msg_limit, user["id"]),
        )
    return {
        "ok": True, "user_id": user["id"], "email": user["email"],
        "plan": plan, "msg_limit": msg_limit,
    }


# --- Founder config flags (persisted, founder-toggleable) ------------------
def get_founder_flag(key: str, default: Optional[str] = None) -> Optional[str]:
    with connect() as con:
        r = con.execute(
            "SELECT value FROM founder_config WHERE key = ?", (key,)).fetchone()
    return r["value"] if r else default


def set_founder_flag(key: str, value: str, *, actor: Optional[str] = None) -> dict:
    """Upsert a founder config flag. REAL persisted effect on runtime
    behaviour (e.g. 'free_default'). Returns the new {key, value}."""
    now = int(time.time())
    with connect() as con:
        con.execute(
            "INSERT INTO founder_config (key, value, updated_at, updated_by) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at, updated_by=excluded.updated_by",
            (key, str(value), now, actor),
        )
    return {"key": key, "value": str(value), "updated_at": now}


def all_founder_flags() -> dict:
    with connect() as con:
        rows = con.execute(
            "SELECT key, value FROM founder_config").fetchall()
    return {r["key"]: r["value"] for r in rows}


# --- Founder action audit log ----------------------------------------------
def _insert_founder_action(con, *, actor: str, command: str, action: str,
                           target: Optional[str], result: str, ok: bool) -> int:
    """One founder_action_log row on the caller's connection (and so inside the caller's transaction)."""
    cur = con.execute(
        "INSERT INTO founder_action_log "
        "(ts, actor, command, action, target, result, ok) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (int(time.time()), actor, command[:1000], action,
         (target or None), result[:2000], 1 if ok else 0),
    )
    return int(cur.lastrowid)


def log_founder_action(*, actor: str, command: str, action: str,
                        target: Optional[str], result: str, ok: bool) -> int:
    with connect() as con:
        return _insert_founder_action(con, actor=actor, command=command, action=action,
                                      target=target, result=result, ok=ok)


AGENT_APPROVAL_TTL_S = 24 * 3600


def create_agent_approval(*, asked_by: str, tool: str, args: dict, preview: dict) -> str:
    approval_id = "ap_" + secrets.token_urlsafe(12)
    with connect() as con:
        con.execute("INSERT INTO founder_agent_approvals (id, created_at, asked_by, tool, args, preview) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (approval_id, int(time.time()), asked_by, tool, _json.dumps(args), _json.dumps(preview)))
    return approval_id


def _approval_row(row) -> Optional[dict]:
    if row is None:
        return None
    out = dict(row)
    for key in ("args", "preview"):
        out[key] = _json.loads(out[key] or "{}")
    if out["state"] == "pending" and int(time.time()) - out["created_at"] > AGENT_APPROVAL_TTL_S:
        out["state"] = "expired"
    return out


def get_agent_approval(approval_id: str) -> Optional[dict]:
    with connect() as con:
        return _approval_row(con.execute("SELECT * FROM founder_agent_approvals WHERE id = ?",
                                         (str(approval_id),)).fetchone())


def pending_agent_approvals() -> list[dict]:
    with connect() as con:
        rows = con.execute("SELECT * FROM founder_agent_approvals WHERE state = 'pending' "
                           "AND created_at > ? ORDER BY created_at DESC",
                           (int(time.time()) - AGENT_APPROVAL_TTL_S,)).fetchall()
    return [_approval_row(r) for r in rows]


def decide_agent_approval(approval_id: str, state: str, result: str = "") -> bool:
    """Move one pending approval to approved or rejected, once. False when it was not pending (decided or expired)."""
    with connect() as con:
        cur = con.execute("UPDATE founder_agent_approvals SET state = ?, decided_at = ?, result = ? "
                          "WHERE id = ? AND state = 'pending' AND created_at > ?",
                          (state, int(time.time()), result[:2000], str(approval_id),
                           int(time.time()) - AGENT_APPROVAL_TTL_S))
        return cur.rowcount == 1


def record_payment_event(*, kind: str, user_id: Optional[str], stripe_object: Optional[str],
                         amount: Optional[int], currency: Optional[str], detail: str = "") -> None:
    with connect() as con:
        con.execute("INSERT INTO payment_events (ts, kind, user_id, stripe_object, amount, "
                    "currency, detail) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (int(time.time()), kind, user_id, stripe_object,
                     int(amount) if amount is not None else None, currency, detail[:500]))


def issue_refund_confirmation(*, founder_id: str, payment_intent: str, amount: int,
                               currency: str, ttl_s: int = 300) -> str:
    token = "rf_" + secrets.token_urlsafe(24)
    with connect() as con:
        con.execute("INSERT INTO refund_confirmations (token_digest, founder_id, payment_intent, "
                    "amount, currency, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (token_digest(token), founder_id, payment_intent, int(amount), currency,
                     int(time.time()) + int(ttl_s)))
    return token


def claim_refund_confirmation(token: str, *, founder_id: str) -> Optional[dict]:
    """Take a live, unused confirmation for this founder, once. None otherwise."""
    digest = token_digest(token)
    with connect() as con:
        taken = con.execute(
            "UPDATE refund_confirmations SET used = 1 WHERE token_digest = ? AND used = 0 "
            "AND founder_id = ? AND expires_at > ?", (digest, founder_id, int(time.time()))).rowcount
        if not taken:
            return None
        row = con.execute("SELECT * FROM refund_confirmations WHERE token_digest = ?",
                          (digest,)).fetchone()
    return dict(row)


def release_refund_confirmation(token: str) -> None:
    """Stripe refused: the same confirmation (and idempotency key) may be retried."""
    with connect() as con:
        con.execute("UPDATE refund_confirmations SET used = 0 WHERE token_digest = ?",
                    (token_digest(token),))


def recent_payment_events(kind: str, limit: int = 50) -> list[dict]:
    with connect() as con:
        rows = con.execute(
            "SELECT e.ts, e.kind, u.email, u.full_name AS name, e.stripe_object, e.amount, "
            "e.currency, e.detail "
            "FROM payment_events e LEFT JOIN users u ON u.id = e.user_id WHERE e.kind = ? "
            "ORDER BY e.id DESC LIMIT ?", (kind, int(limit))).fetchall()
    return [dict(row) for row in rows]


def log_cockpit_error(*, at: str, kind: str, message: str, status: Optional[int]) -> None:
    with connect() as con:
        con.execute("INSERT INTO cockpit_error_log (ts, at, kind, message, status) "
                    "VALUES (?, ?, ?, ?, ?)", (int(time.time()), at, kind, message, status))
        con.execute("DELETE FROM cockpit_error_log WHERE id <= "
                    "(SELECT MAX(id) - 100 FROM cockpit_error_log)")


def recent_cockpit_errors(limit: int = 50) -> list[dict]:
    with connect() as con:
        rows = con.execute("SELECT ts, at, kind, message, status FROM cockpit_error_log "
                           "ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    return [{"ts": r["ts"], "where": r["at"], "kind": r["kind"], "message": r["message"],
             "status": r["status"]} for r in rows]


def clear_cockpit_errors() -> None:
    with connect() as con:
        con.execute("DELETE FROM cockpit_error_log")


def resolve_cockpit_errors(*, at: str, kind: str) -> int:
    """The founder marked one failure fixed: every recorded repeat of it
    leaves the log. Returns how many rows went."""
    with connect() as con:
        return int(con.execute("DELETE FROM cockpit_error_log WHERE at = ? AND kind = ?",
                               (at, kind)).rowcount or 0)


def database_health() -> dict:
    """The cloud database, measured: a round trip and its size on disk."""
    started = time.perf_counter()
    with connect() as con:
        con.execute("SELECT 1").fetchone()
        pages = con.execute("PRAGMA page_count").fetchone()[0]
        page_size = con.execute("PRAGMA page_size").fetchone()[0]
    path = config.DATABASE_URL
    return {
        "ok": True,
        "round_trip_ms": round((time.perf_counter() - started) * 1000, 2),
        "bytes": int(pages) * int(page_size),
        "file_bytes": os.path.getsize(path) if os.path.isfile(path) else None,
    }


HELD = {"held": True}


def claim_action_key(*, key: str, founder: str, route: str, target: str,
                     body_hash: str, hold: Optional[str] = None) -> Optional[dict]:
    """Claim one confirmed action in ONE insert. Returns None when this call
    claimed it (go ahead), the row already holding the key (do nothing), or
    HELD when another unresolved action holds the same `hold` (refused)."""
    with connect() as con:
        try:
            con.execute(
                "INSERT INTO founder_action_keys (key, founder, route, target, body_hash, state, claimed_at, hold) "
                "VALUES (?, ?, ?, ?, ?, 'claimed', ?, ?)",
                (key, founder, route, target, body_hash, int(time.time()), hold))
            return None
        except sqlite3.IntegrityError:
            row = con.execute("SELECT * FROM founder_action_keys WHERE key = ?", (key,)).fetchone()
    return dict(row) if row else HELD


def finish_action_key(key: str, *, status: int, result: str, state: str = "done") -> None:
    """Record the effect's answer; an uncertain action keeps its hold."""
    with connect() as con:
        con.execute("UPDATE founder_action_keys SET state = ?, status = ?, result = ?, finished_at = ?, "
                    "hold = CASE WHEN ? = 'uncertain' THEN hold ELSE NULL END "
                    "WHERE key = ? AND state = 'claimed'",
                    (state, int(status), result, int(time.time()), state, key))


def get_action_key(key: str) -> Optional[dict]:
    with connect() as con:
        row = con.execute("SELECT * FROM founder_action_keys WHERE key = ?", (key,)).fetchone()
    return dict(row) if row else None


# An action nobody can vouch for: recorded uncertain, or claimed and never
# finished past its window (refunds, which hold a payment, get the longer one).
_UNRESOLVED = ("(state = 'uncertain' OR (state = 'claimed' AND claimed_at < "
               "CASE WHEN hold IS NULL THEN ? ELSE ? END))")


def unresolved_action_keys(founder: str, *, stale_before: int, money_stale_before: int,
                           route: Optional[str] = None, body_hash: Optional[str] = None) -> list[dict]:
    sql = "SELECT * FROM founder_action_keys WHERE founder = ? AND " + _UNRESOLVED
    args: list = [founder, int(stale_before), int(money_stale_before)]
    if route is not None:
        sql += " AND route = ? AND body_hash = ?"
        args += [route, body_hash]
    with connect() as con:
        return [dict(r) for r in con.execute(sql + " ORDER BY claimed_at DESC", args).fetchall()]


def resolve_action_key(key: str, *, arrived: bool, stale_before: int, money_stale_before: int) -> bool:
    """The founder closes an unresolved EMAIL action as sent or not sent: one
    conditional update. An action that holds a payment (a refund) can never be
    closed here: its hold stays."""
    with connect() as con:
        return con.execute(
            "UPDATE founder_action_keys SET state = ?, finished_at = ? WHERE key = ? AND hold IS NULL AND "
            "(state = 'uncertain' OR (state = 'claimed' AND claimed_at < CASE WHEN hold IS NULL THEN ? ELSE ? END))",
            ("resolved_sent" if arrived else "resolved_not_sent", int(time.time()), key,
             int(stale_before), int(money_stale_before))).rowcount == 1


def set_action_context(key: str, *, correlation: str, context: dict) -> None:
    """Written once, before the provider call, in one update: the id Stripe
    will carry and what the panel shows about the action. Never changed after."""
    with connect() as con:
        con.execute("UPDATE founder_action_keys SET correlation = ?, context = ? "
                    "WHERE key = ? AND correlation IS NULL AND context IS NULL",
                    (correlation, _json.dumps(context), key))


def refund_confirmation_payment(token: str, *, founder_id: str) -> Optional[str]:
    """The payment a confirmation was issued for (read-only), so the server, not
    the page, names what a refund confirm is about."""
    with connect() as con:
        row = con.execute("SELECT payment_intent FROM refund_confirmations WHERE token_digest = ? "
                          "AND founder_id = ?", (token_digest(token), founder_id)).fetchone()
    return row["payment_intent"] if row else None


def recent_founder_actions(limit: int = 30) -> list[dict]:
    with connect() as con:
        rows = con.execute(
            "SELECT id, ts, actor, command, action, target, result, ok "
            "FROM founder_action_log ORDER BY id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
    return [dict(r) for r in rows]


# --- Agent task queue (cockpit DIRECTS agents) -----------------------------
def enqueue_agent_task(*, directive: str, created_by: str,
                        kind: str = "self_extend") -> dict:
    """Insert a real task row the app-side agent loop picks up. The inserted
    row IS the observable 'queued/started' effect of an agent-direction
    command. Returns the row {id, status, kind, directive}."""
    import uuid
    tid = "task_" + uuid.uuid4().hex[:16]
    now = int(time.time())
    with connect() as con:
        con.execute(
            "INSERT INTO agent_tasks "
            "(id, created_at, created_by, kind, directive, status) "
            "VALUES (?, ?, ?, ?, ?, 'queued')",
            (tid, now, created_by, kind, directive[:2000]),
        )
    return {"id": tid, "status": "queued", "kind": kind,
            "directive": directive[:2000], "created_at": now}


def get_agent_task(task_id: str) -> Optional[dict]:
    with connect() as con:
        r = con.execute(
            "SELECT * FROM agent_tasks WHERE id = ?", (task_id,)).fetchone()
    return dict(r) if r else None


def list_agent_tasks(limit: int = 30,
                      status: Optional[str] = None) -> list[dict]:
    with connect() as con:
        if status:
            rows = con.execute(
                "SELECT * FROM agent_tasks WHERE status = ? "
                "ORDER BY created_at DESC LIMIT ?",
                (status, int(limit))).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM agent_tasks ORDER BY created_at DESC LIMIT ?",
                (int(limit),)).fetchall()
    return [dict(r) for r in rows]


def count_agent_tasks(status: Optional[str] = None) -> int:
    with connect() as con:
        if status:
            r = con.execute(
                "SELECT COUNT(*) AS n FROM agent_tasks WHERE status = ?",
                (status,)).fetchone()
        else:
            r = con.execute(
                "SELECT COUNT(*) AS n FROM agent_tasks").fetchone()
    return int(r["n"]) if r else 0


def user_activity(user_id: str, *, now: Optional[int] = None) -> dict:
    """What one account did, in numbers, for the founder cockpit's user view.

    Pure SELECT over cloud tables only: sign-in sessions (never their token
    digests) and metered usage. Nothing from a user's local graph reaches the
    cloud, so nothing of it can appear here."""
    now = int(time.time()) if now is None else int(now)
    with connect() as con:
        sessions = con.execute(
            "SELECT COUNT(*) AS n, MAX(last_used_at) AS last_seen FROM tokens "
            "WHERE user_id = ? AND (expires_at IS NULL OR expires_at > ?)",
            (user_id, now)).fetchone()
        usage = con.execute(
            "SELECT COUNT(*) AS calls, COALESCE(SUM(input_toks), 0) AS input_toks, "
            "COALESCE(SUM(output_toks), 0) AS output_toks, "
            "COALESCE(SUM(cost_micros), 0) AS cost_micros, MAX(ts) AS last_call "
            "FROM usage_log WHERE user_id = ?", (user_id,)).fetchone()
        recent = con.execute(
            "SELECT COUNT(*) FROM usage_log WHERE user_id = ? AND ts >= ?",
            (user_id, now - 30 * 86400)).fetchone()[0]
    return {
        "sessions_active": int(sessions["n"] or 0),
        "last_seen": sessions["last_seen"],
        "usage": {**{key: usage[key] for key in
                     ("calls", "input_toks", "output_toks", "cost_micros", "last_call")},
                  "calls_last_30d": int(recent or 0)},
    }

# The founder Users filters. {test} is the synthetic-account test.
_USER_FILTERS = {
    "paying":    "plan != 'trial' AND suspended_at IS NULL AND NOT {test}",
    "trial":     "plan = 'trial' AND NOT {test}",
    "test":      "{test}",
    "suspended": "suspended_at IS NOT NULL",
}


def _user_filter_sql(only: str) -> tuple[str, list]:
    frag, params = _test_account_sql()
    sql = _USER_FILTERS[only]
    return sql.format(test=frag), list(params) * sql.count("{test}")


def find_users(query: str, *, limit: int = 20, exclude_test: bool = False,
               only: Optional[str] = None) -> list[dict]:
    """Read-only user search by email or name substring OR exact id, newest first.

    Powers the founder cockpit `users.find` agent tool and the Users list.
    Pure SELECT — never writes, never returns secrets (tokens / codes live in
    other tables and are not selected here). An empty/blank query returns the
    most-recent users. `only` narrows to one of _USER_FILTERS."""
    q = (query or "").strip().lower()
    clauses: list[str] = []
    params: list = []
    if q:
        clauses.append("(LOWER(email) LIKE ? OR LOWER(COALESCE(full_name, '')) LIKE ? OR id = ?)")
        params.extend([f"%{q}%", f"%{q}%", query.strip()])
    if exclude_test:
        frag, p = _test_account_sql()
        clauses.append(f"NOT {frag}")
        params.extend(p)
    if only in _USER_FILTERS:
        frag, p = _user_filter_sql(only)
        clauses.append(f"({frag})")
        params.extend(p)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    with connect() as con:
        rows = con.execute(
            "SELECT id, email, plan, created_at, msg_used, msg_limit, "
            "current_company_id, full_name, period_end, suspended_at, suspended_reason, deleted_at "
            "FROM users"
            f"{where} ORDER BY created_at DESC LIMIT ?",
            [*params, int(max(1, min(limit, 200)))],
        ).fetchall()
    return [dict(r) for r in rows]


def user_presence(user_ids: list) -> dict:
    """Per account: last seen (the newest token use) and live devices. Kept out
    of find_users because every signed-in request moves the token clock."""
    if not user_ids:
        return {}
    marks = ",".join("?" * len(user_ids))
    with connect() as con:
        rows = con.execute(
            "SELECT u.id, (SELECT MAX(last_used_at) FROM tokens t WHERE t.user_id = u.id) AS last_seen, "
            "(SELECT COUNT(*) FROM devices d WHERE d.user_id = u.id AND d.disconnected_at IS NULL) AS devices "
            "FROM users u WHERE u.id IN (%s)" % marks, list(user_ids)).fetchall()
    return {r["id"]: {"last_seen": r["last_seen"], "devices": int(r["devices"] or 0)} for r in rows}


def user_filter_counts() -> dict:
    """How many accounts each founder Users filter holds."""
    with connect() as con:
        counts = {"all": int(con.execute("SELECT COUNT(*) FROM users").fetchone()[0])}
        for only in _USER_FILTERS:
            frag, params = _user_filter_sql(only)
            counts[only] = int(con.execute(
                f"SELECT COUNT(*) FROM users WHERE {frag}", params).fetchone()[0])
    return counts


def claim_agent_task(task_id: str, claimed_by: str):
    """Atomically move a queued task to 'claimed'. Returns the row, or None if
    it was not queued (already taken). This is the agent side of the contract --
    proves the enqueued row is real, pick-up-able work."""
    now = int(time.time())
    with connect() as con:
        cur = con.execute(
            "UPDATE agent_tasks SET status='claimed', claimed_by=?, "
            "claimed_at=? WHERE id=? AND status='queued'",
            (claimed_by, now, task_id))
        if cur.rowcount == 0:
            return None
        r = con.execute(
            "SELECT * FROM agent_tasks WHERE id = ?", (task_id,)).fetchone()
    return dict(r) if r else None


# Passed as `creators` only where every account's task may be claimed on purpose.
ALL_CREATORS = object()


def claim_next_agent_task(*, claimed_by: str, creators,
                          kinds: tuple = ("app", "app-execute")):
    """Atomically claim the OLDEST queued task whose kind is in `kinds`.
    This is how the founder's running application drains the cockpit: it asks
    for the next instruction addressed to it. None when nothing is queued.

    `creators` is required: the accounts whose queued tasks may be claimed
    (compared lower-cased), so the founder's desktop never runs an instruction
    another account queued. An empty set claims nothing (fail closed)."""
    now = int(time.time())
    kinds = tuple(str(k) for k in kinds) or ("app",)
    marks = ",".join("?" for _ in kinds)
    where, args = "status='queued' AND kind IN (%s)" % marks, kinds
    if creators is not ALL_CREATORS:
        owners = tuple(sorted({str(c).strip().lower() for c in creators if str(c).strip()}))
        if not owners:
            return None
        where += " AND LOWER(created_by) IN (%s)" % ",".join("?" for _ in owners)
        args = kinds + owners
    with connect() as con:
        for _ in range(3):
            r = con.execute(
                "SELECT id FROM agent_tasks WHERE " + where
                + " ORDER BY created_at ASC, id ASC LIMIT 1", args).fetchone()
            if r is None:
                return None
            cur = con.execute(
                "UPDATE agent_tasks SET status='claimed', claimed_by=?, "
                "claimed_at=? WHERE id=? AND status='queued'",
                (claimed_by, now, r["id"]))
            if cur.rowcount:
                row = con.execute(
                    "SELECT * FROM agent_tasks WHERE id = ?", (r["id"],)).fetchone()
                return dict(row) if row else None
    return None


def finish_agent_task(task_id: str, *, ok: bool, result: str):
    """The app posts what it did: the claimed row becomes done/failed with the
    answer text. None when the task was never claimed (nothing to finish)."""
    now = int(time.time())
    with connect() as con:
        cur = con.execute(
            "UPDATE agent_tasks SET status=?, finished_at=?, result=? "
            "WHERE id=? AND status IN ('claimed','running')",
            ("done" if ok else "failed", now, str(result or "")[:8000], task_id))
        if cur.rowcount == 0:
            return None
        row = con.execute(
            "SELECT * FROM agent_tasks WHERE id = ?", (task_id,)).fetchone()
    return dict(row) if row else None


def device_heartbeat(user_id: str, device_id: str, name: str, token: str) -> dict:
    """Record that this account's device is alive on this session."""
    now = int(time.time())
    digest = token_digest(token)
    with connect() as con:
        con.execute(
            "INSERT INTO devices (user_id, device_id, name, token_digest, first_seen, "
            "last_heartbeat) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(user_id, device_id) DO "
            "UPDATE SET name = excluded.name, token_digest = excluded.token_digest, "
            "last_heartbeat = excluded.last_heartbeat, disconnected_at = NULL",
            (user_id, device_id, name, digest, now, now))
    return {"device_id": device_id, "last_heartbeat": now}


def list_devices(user_id: Optional[str] = None, *, now: Optional[int] = None,
                 online_s: int = 180) -> list[dict]:
    """Devices, newest heartbeat first; never the session digest."""
    now = int(time.time()) if now is None else int(now)
    where, args = ("WHERE d.user_id = ?", (user_id,)) if user_id else ("", ())
    with connect() as con:
        rows = con.execute(
            "SELECT d.user_id, u.email, d.device_id, d.name, d.first_seen, d.last_heartbeat, "
            "d.disconnected_at FROM devices d JOIN users u ON u.id = d.user_id %s "
            "ORDER BY d.last_heartbeat DESC LIMIT 200" % where, args).fetchall()
    return [{**dict(row), "online": row["disconnected_at"] is None
             and now - int(row["last_heartbeat"]) <= online_s} for row in rows]


def disconnect_device(user_id: str, device_id: str) -> Optional[dict]:
    """Revoke the session the device last spoke with and mark it disconnected.
    None for an unknown device."""
    now = int(time.time())
    with connect() as con:
        row = con.execute("SELECT token_digest FROM devices WHERE user_id = ? AND device_id = ?",
                          (user_id, device_id)).fetchone()
        if row is None:
            return None
        revoked = con.execute("DELETE FROM tokens WHERE token = ? AND user_id = ?",
                              (row["token_digest"], user_id)).rowcount
        con.execute("UPDATE devices SET disconnected_at = ? WHERE user_id = ? AND device_id = ?",
                    (now, user_id, device_id))
    return {"device_id": device_id, "disconnected_at": now, "sessions_revoked": int(revoked or 0)}


def own_devices(user_id: str, token: str) -> list[dict]:
    """The account's own devices for its Settings row; marks the one this session speaks for.
    Never returns a session digest."""
    digest = token_digest(token)
    with connect() as con:
        current = {row["device_id"] for row in con.execute(
            "SELECT device_id FROM devices WHERE user_id = ? AND token_digest = ?", (user_id, digest))}
    return [{"device_id": row["device_id"], "name": row["name"], "last_heartbeat": row["last_heartbeat"],
             "online": row["online"], "signed_out": row["disconnected_at"] is not None,
             "current": row["device_id"] in current}
            for row in list_devices(user_id)]


def sign_out_own_device(user_id: str, device_id: str, token: str) -> Optional[dict]:
    """Sign one of the account's own devices out. Refuses the device this session speaks for
    (sign out of this PC is the account's own Sign out). None for a device the account does not have."""
    with connect() as con:
        row = con.execute("SELECT token_digest FROM devices WHERE user_id = ? AND device_id = ?",
                          (user_id, device_id)).fetchone()
    if row is None:
        return None
    if row["token_digest"] == token_digest(token):
        raise ValueError("this_session")
    return disconnect_device(user_id, device_id)


def relay_status(*, now: Optional[int] = None) -> dict:
    """The relay queue in numbers: how many tasks sit in each status and how
    long the oldest queued one has waited."""
    now = int(time.time()) if now is None else int(now)
    with connect() as con:
        counts = {row["status"]: int(row["n"]) for row in con.execute(
            "SELECT status, COUNT(*) AS n FROM agent_tasks GROUP BY status")}
        oldest = con.execute("SELECT MIN(created_at) FROM agent_tasks "
                             "WHERE status = 'queued'").fetchone()[0]
    return {"counts": counts,
            "oldest_queued_age_s": (now - int(oldest)) if oldest is not None else None}


def retry_agent_task(task_id: str):
    """Put one FAILED task back in the queue, as it was first asked. None when
    the task is not failed (or does not exist)."""
    with connect() as con:
        cur = con.execute(
            "UPDATE agent_tasks SET status='queued', claimed_by=NULL, claimed_at=NULL, "
            "finished_at=NULL, result='' WHERE id=? AND status='failed'", (task_id,))
        if cur.rowcount == 0:
            return None
        row = con.execute("SELECT * FROM agent_tasks WHERE id = ?", (task_id,)).fetchone()
    return dict(row) if row else None


def drain_agent_tasks(reason: str) -> list[str]:
    """Close every still-queued task (they fail with the reason), so a device
    that comes back later runs none of them. Returns the ids closed."""
    now = int(time.time())
    with connect() as con:
        ids = [row[0] for row in con.execute(
            "SELECT id FROM agent_tasks WHERE status = 'queued'")]
        con.execute("UPDATE agent_tasks SET status='failed', finished_at=?, result=? "
                    "WHERE status = 'queued'", (now, str(reason or "")[:8000]))
    return ids


def expire_agent_task(task_id: str, reason: str):
    """Close a task nobody claimed, so a device that comes back later never
    runs work its caller already gave up on. Only a still-queued row changes;
    None when it was claimed meanwhile (or never existed)."""
    now = int(time.time())
    with connect() as con:
        cur = con.execute(
            "UPDATE agent_tasks SET status='failed', finished_at=?, result=? "
            "WHERE id=? AND status='queued'",
            (now, str(reason or "")[:8000], task_id))
        if cur.rowcount == 0:
            return None
        row = con.execute(
            "SELECT * FROM agent_tasks WHERE id = ?", (task_id,)).fetchone()
    return dict(row) if row else None


# ---------------------------------------------------------------------------
# Community Gallery — votes (one per user) + promotion
# ---------------------------------------------------------------------------
# The vote ledger (marketplace_pack_votes) is the durable vote ledger; the
# up_votes/down_votes columns on marketplace_packs are a denormalised cache
# recomputed from the ledger on every write — the SAME honest-from-ledger
# discipline as credit_balance vs credit_grants. One vote per user is the
# composite PK (pack_id, voter_user_id): a flip is an UPSERT, never a 2nd row.
def _recompute_pack_votes(con, pack_id: str) -> tuple[int, int]:
    """Recompute + persist the up/down counters for a pack from the ledger.
    Returns (up_votes, down_votes). Caller holds the connection."""
    row = con.execute(
        "SELECT"
        "  COALESCE(SUM(CASE WHEN vote > 0 THEN 1 ELSE 0 END), 0) AS up,"
        "  COALESCE(SUM(CASE WHEN vote < 0 THEN 1 ELSE 0 END), 0) AS down"
        " FROM marketplace_pack_votes WHERE pack_id = ?",
        (pack_id,),
    ).fetchone()
    up = int(row["up"]) if row else 0
    down = int(row["down"]) if row else 0
    con.execute(
        "UPDATE marketplace_packs SET up_votes = ?, down_votes = ?,"
        " updated_at = ? WHERE id = ?",
        (up, down, int(time.time()), pack_id),
    )
    return up, down


def cast_vote(pack_id: str, user_id: str, vote: int) -> dict:
    """Record (or flip) a user's single vote on a pack.

    vote in {+1, -1} UPSERTs the one row keyed on (pack_id, voter_user_id);
    vote == 0 clears it (DELETE). After every change the denormalised
    counters are recomputed from the ledger so the cache stays honest.
    Returns {"up_votes", "down_votes", "my_vote"}. Raises ValueError when the
    pack does not exist (caller maps to 404) or the vote is out of range.
    """
    v = int(vote)
    if v not in (-1, 0, 1):
        raise ValueError("vote_out_of_range")
    now = int(time.time())
    with connect() as con:
        exists = con.execute(
            "SELECT id FROM marketplace_packs WHERE id = ?", (pack_id,),
        ).fetchone()
        if exists is None:
            raise ValueError("pack_not_found")
        if v == 0:
            con.execute(
                "DELETE FROM marketplace_pack_votes"
                " WHERE pack_id = ? AND voter_user_id = ?",
                (pack_id, user_id),
            )
        else:
            # UPSERT on the composite PK — re-voting flips the SAME row, which
            # is exactly the one-vote-per-user guarantee.
            con.execute(
                "INSERT INTO marketplace_pack_votes"
                " (pack_id, voter_user_id, vote, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT(pack_id, voter_user_id) DO UPDATE SET"
                "   vote = excluded.vote, updated_at = excluded.updated_at",
                (pack_id, user_id, v, now, now),
            )
        up, down = _recompute_pack_votes(con, pack_id)
    return {"up_votes": up, "down_votes": down, "my_vote": v}


def pack_vote_for_user(pack_id: str, user_id: str) -> int:
    """Return the user's current vote on a pack: +1, -1, or 0 (no vote)."""
    if not user_id:
        return 0
    with connect() as con:
        r = con.execute(
            "SELECT vote FROM marketplace_pack_votes"
            " WHERE pack_id = ? AND voter_user_id = ?",
            (pack_id, user_id),
        ).fetchone()
    return int(r["vote"]) if r else 0


def pack_votes_for_user(pack_ids: list, user_id: str) -> dict:
    """Batch form of pack_vote_for_user for a listing page. Returns
    {pack_id: vote} only for packs the user has actually voted on."""
    if not user_id or not pack_ids:
        return {}
    out: dict[str, int] = {}
    with connect() as con:
        # Chunk to stay well under SQLite's variable limit on huge pages.
        ids = list(pack_ids)
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            ph = ",".join("?" for _ in chunk)
            rows = con.execute(
                f"SELECT pack_id, vote FROM marketplace_pack_votes"
                f" WHERE voter_user_id = ? AND pack_id IN ({ph})",
                [user_id, *chunk],
            ).fetchall()
            for r in rows:
                out[r["pack_id"]] = int(r["vote"])
    return out


def promote_pack_to_official(pack_id: str, admin_id: str) -> Optional[dict]:
    """Founder/admin-gated lift of a user|agent pack to the official tier.

    Sets source='official', at_own_risk=0, and stamps promoted_at/by. Returns
    the updated row, or None if the pack does not exist. Never auto-runs — the
    caller (the /promote endpoint) is admin-gated.
    """
    now = int(time.time())
    with connect() as con:
        r = con.execute(
            "SELECT id FROM marketplace_packs WHERE id = ?", (pack_id,),
        ).fetchone()
        if r is None:
            return None
        con.execute(
            "UPDATE marketplace_packs SET source = 'official', at_own_risk = 0,"
            " promoted_at = ?, promoted_by = ?, updated_at = ? WHERE id = ?",
            (now, admin_id, now, pack_id),
        )
        out = con.execute(
            "SELECT * FROM marketplace_packs WHERE id = ?", (pack_id,),
        ).fetchone()
    return dict(out) if out else None
