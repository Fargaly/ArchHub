Cloud API and cockpit service source.

# ArchHub Cloud — Backend

FastAPI service that powers the **Solo / Studio / Firm** paid tiers
of ArchHub. The desktop app (sibling folder `../../11.ARCHHUB-APP`, mainly
`01.APP/nodelang/account_sync.py`, `cloud_relay.py` and `cloud_signin.py`) talks
to this; this talks to the model providers, billing and email.

The [ArchHub Proprietary License](../../LICENSE.md) applies to ArchHub-owned
material in this revision of the public backend source, except where a separate
license applies. Third-party components retain their own licenses. Previously
granted rights for material distributed under the MIT License or another
license remain in effect.

---

## What it does

Routes by group (the full list is `main.py` plus the routers it includes):

```
Sign-in      GET /signin · GET /auth/return · GET /v1/auth/google/start · GET /v1/auth/google/callback
             POST /v1/auth/exchange · POST /v1/auth/refresh · POST /v1/auth/logout
Account      GET /v1/me · GET /v1/devices · POST /v1/devices/heartbeat · POST /v1/devices/{id}/sign-out
Account sync GET /v1/account-sync/manifest · PUT /v1/account-sync/item · GET /v1/account-sync/blob/{sha256}
             POST /v1/account-sync/connection/{entry} · POST /v1/account-sync/wrap-key   (account_sync.py, D-051/D-065)
Phone        GET /m (the Approve-on-phone page) · GET /v1/phone/approvals · PATCH /v1/phone/approvals
Brain        POST|DELETE /v1/brain/sync · GET /v1/brain/facts|search|stats · /v1/memory/*
Models       GET /v1/models · POST /v1/chat/completions (OpenAI-compatible, with quota)
Billing      GET /v1/offer · GET /v1/billing/plans · POST /v1/billing/checkout · GET /v1/billing/portal
             POST /v1/webhooks/stripe · POST /v1/webhooks/polar
Community    /v1/community/* · marketplace and companies routers
Cockpit      /founder/* (founder_cockpit.py) · POST /v1/feedback
Health       GET /healthz · GET /readyz
```

### Brain replica — privacy contract (BRAIN-FIRST)

`POST /v1/brain/sync` writes to a per-user `data/replicas/<user_id>/brain.db`.
**ZERO resolved secrets are persisted in the cloud**: only `op://`, `wcm://`,
`env://`, `inline:` REFERENCES pass through; bare credential-looking strings
(`sk-...`, `AKIA...`, `AIza...`, etc.) are rejected at the API boundary, per
the ResolverRegistry pattern in `app/resolver_registry.py`. GDPR delete via
`DELETE /v1/brain/sync` removes the user's replica directory in one call.

---

## Local dev

R2 relay routing enumerates zero-priced models with tools and text input/output,
excludes `openrouter/free`, and prioritizes Nemotron Ultra, Dots3, Nemotron Super
VL, North Mini Code, then Nemotron Lightning. Remaining models sort by total
billions of parameters disclosed in their ID/name; undisclosed sizes sort last.
Offline defaults come from `01.APP/nodelang/openrouter_defaults.py`, shared with
the desktop router. Explicit provider/model environment overrides still apply.
The recorded free-row `/models` fixture is in `tests/fixtures/` with provenance.

`deploy.ps1` builds from the repository root to include that same module and
passes `--ignorefile dockerignore.txt` to Fly. The allowlist admits only the relay
runtime and shared defaults; use this helper for the relay image build.

```bash
cd cloud_backend
python -m venv .venv
.venv\Scripts\activate     # or: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env       # fill at minimum: ANTHROPIC_API_KEY / OPENAI_API_KEY
uvicorn main:app --reload --port 8000
# → http://localhost:8000/healthz
```

With no Stripe / Resend keys the billing endpoints return 503 and
company invites log to stdout instead of emailing. Sign-in needs
GOOGLE_OAUTH_CLIENT_ID / GOOGLE_OAUTH_CLIENT_SECRET (without them the
Google routes return 503) to smoke test the desktop client's sign-in
against a local backend (override `ARCHHUB_CLOUD_BASE_URL=http://localhost:8000`
in the client's env to point it here).

---

## Deploy to Fly.io

One-time setup (~10 min):

```bash
flyctl launch --no-deploy --copy-config --name archhub-cloud
flyctl volumes create archhub_data --size 1 --region ord
flyctl secrets set \
  STRIPE_SECRET_KEY=sk_live_... \
  STRIPE_WEBHOOK_SECRET=whsec_... \
  STRIPE_PRICE_SOLO=price_... \
  STRIPE_PRICE_STUDIO=price_... \
  STRIPE_PRICE_FIRM=price_... \
  ANTHROPIC_API_KEY=sk-ant-... \
  OPENAI_API_KEY=sk-proj-... \
  GOOGLE_API_KEY=AIza... \
  RESEND_API_KEY=re_...
flyctl deploy
```

After deploy:

```bash
# Point the production domain at the Fly IP
flyctl ips list
# (Add an A record at your DNS for cloud.archhub.io pointing to the v4)

# Add the Stripe webhook destination in the Stripe dashboard:
#   https://cloud.archhub.io/v1/webhooks/stripe
# Copy the signing secret back into Fly via:
flyctl secrets set STRIPE_WEBHOOK_SECRET=whsec_...
```

Cost at <1000 users: **~$5/mo** (Fly.io shared-cpu-1x + 1 GB volume).

---

## Deploy to Cloudflare Workers / Cloud Run

The app is plain FastAPI — anything that runs a Python ASGI server
works:

- **Cloud Run** — `gcloud run deploy archhub-cloud --source .`
- **Render** — connect the repo, point the start command at
  `uvicorn main:app --host 0.0.0.0 --port $PORT`
- **Railway** — same as Render

Cloudflare Workers itself is JavaScript-native; if you want to move
there, port `db.py` to D1 + the route handlers to itty-router. The
shape is small enough that it's ~1 day of work.

---

## Schema migrations

There aren't any — this is v1.0. Just delete the SQLite file and
restart for a fresh DB. Add Alembic later if/when you outgrow that.

---

## What's NOT included

- Email templates beyond the company invite.
- Per-firm SSO (Firm tier promises SAML/OIDC — wire it via [WorkOS]
  in v1.1).
- A dashboard page. Subscribers manage their plan via the Stripe
  Customer Portal that `/v1/billing/portal` issues.
- Multi-region replication. The volume is per-machine; for HA add a
  Postgres backend.

---

## Cost flow

The desktop bills you when a user paid. **You** pay the upstream
providers (Anthropic / OpenAI / Google) from the API key in env. Set
plan quotas in `config.PLAN_QUOTAS` aggressively enough that even
heavy use stays under your budget.

Per-message gross margin at the v1.0 quotas:

| Plan | Price | Msgs | Avg cost/msg | Margin/mo |
|------|-------|------|--------------|-----------|
| Trial | $0 | 30 | $0.02 | -$0.60 (acquisition) |
| Solo | $19 | 500 | $0.02 | ~$9 |
| Studio | $79 | 2000 | $0.02 | ~$39 |
| Firm | $299 + $39/seat | unlimited fair-use | $0.02 | varies |

Reconcile monthly: sum `usage_log.cost_micros` per user, compare to
Stripe revenue.

---

## Security notes

- All API endpoints HTTPS-only (Fly.io enforces).
- Bearer tokens are 256-bit URL-safe random; never in URLs.
- PKCE protects against intercepted sign-in codes.
- Webhooks verify Stripe signatures via `stripe.Webhook.construct_event`.
- No user-supplied provider keys ever stored — keys live in env on
  the server.
- No PII in logs beyond email; usage_log has user_id only.
