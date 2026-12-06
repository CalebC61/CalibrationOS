# CLAUDE.md — CalibrationOS

Agents read this file first. The checks are the rules. If this file disagrees
with a check, the check wins. Do not weaken a check to match a sentence.

Checks:

- `backend/tests/test_agent_locks.py` — shop mail, billing defaults, live Stripe
  keys, invite / resend / Growth send / owner charge routes, `OWNER_PASSWORD`,
  `/api` routes, the protected block in `test_result.md`.
- `backend/secret_scan.py` — CI job `secrets`. It prints a rule, path, and line.
  It does not print the matched text.

`CHANGELOG.md` is what changed. `EMERGENT.md` is the handoff. Product detail
lives there and in `docs/module8/` and `docs/module9/`, not copied back here.

## What the checks already enforce

- Shop and customer mail does not send unless `SHOP_EMAILS_ENABLED` is on.
  Unset is off. `render.yaml` leaves it false. Every shop send goes through
  `mail_route` / `_send_booking_message` / `deliver_shop_email`. Invite and
  password-reset mail to `TEST_EMAIL_ALLOWLIST` may still send. Owner alerts
  and error alerts are not shop mail. They still send while shop mail is off.
- Completing a job does not charge the card, and the late-fee sweep does not
  run, unless `BILLING_ENABLED` is on. Unset is off. `render.yaml` leaves it
  false. A live secret (`sk_live_` / `rk_live_`) is ignored until that flag is
  on. The repo must not contain a live key. There is no subscription billing.
  Stripe calls go through `get_stripe()`.
- `POST /api/invites`, resend, approve-and-invite, Growth touch send, Growth
  intro send, and both owner charge routes are owner-only. Anonymous posts are
  rejected. `POST /api/public/invites/{token}/request-new` stays public and
  rate-limited. Its mail still uses the shop-mail gate.
- Code reads `OWNER_PASSWORD` from the environment and does not assign it.
  Startup still copies that value onto the owner hash when they differ. That
  is how an operator rotates the password. Do not add another writer.
- Application routes stay under `/api`. The protocol block in `test_result.md`
  stays byte-for-byte. No Twilio client. No `frontend/package-lock.json`.

## Do not "fix" these into a tighter gate

These match production today. A tighter gate would change it. Say so and stop.

- Saving a card is not a charge. Card setup stays available while
  `BILLING_ENABLED` is off.
- Owner Charge Now (`/api/jobs/{id}/charge-card` and
  `/api/charge-queue/{id}/charge`) uses `get_stripe()`, so a live key is still
  unused while billing is off. A test key can charge. Do not also require
  `BILLING_ENABLED` on that button unless the owner asks.
- Invoice-mode Stripe invoices and Xero drafts are not the completion charge.
  Do not put them behind `BILLING_ENABLED`.
- The dev owner password is only used when `OWNER_PASSWORD` is unset and
  `APP_ENV` is not production. Do not delete that fallback in order to make a
  test look stricter.

## Leave alone

- Xero is draft-only. Never create a contact. Never authorise or send the invoice.
- Maps cost control stays: traffic-aware routes, and a 12-hour drive-time cache.
- A card charge keeps its idempotency key. A network error is not retried with a new key.
- An Assist change shows a confirm card before it runs.
- `client_views.py` is the JSON allowlist. Xero tokens and Stripe ids stay out of responses.
- Add env keys. Never delete one. Do not change the server bind config.
- Module 8 avoids `google-adk`. That package's FastAPI pin conflicts with this app.
- Never delete Emergent-generated code without approval.

## Judgment calls

- Stack stays as built: FastAPI in `backend/server.py` (do not split it),
  Motor, MongoDB, React 19 via Create React App and CRACO, yarn 1.22. No
  Supabase, Expo, or Vite. Frontend talks to `REACT_APP_BACKEND_URL`. Backend
  reads `MONGO_URL` and `DB_NAME`. Ports stay 8001 and 3000. No hardcoded
  hosts. Env values live in gitignored `.env` files and the host's env
  settings. Add keys; do not commit values.
- Hosted on Emergent. Restart with `sudo supervisorctl restart backend|frontend|all`.
  Preserve `.emergent/` and `memory/PRD.md`.
- `APP_ENV=production` refuses the public dev `JWT_SECRET` and does not seed
  demo data. Behavior is unchanged until that env is set. Steps are in
  `EMERGENT.md` and `DEPLOY.md`.
- QuickBooks may replace Xero. Do not start that, and do not delete the Xero
  draft code, without a go-ahead.
- Twilio SMS is on hold. Google Calendar sync is deferred.
- Module 8 stays the in-process Gemini tool loop. Do not start the Cloud Run /
  ADK / Vertex design. Module 9 reels are not built.
- UI is Operate mode. Follow `.cursor/skills/impeccable/` and
  `.cursor/rules/impeccable-design.mdc`. Brand fill is `#FF5F1F`. Orange text
  on gunsteel uses `--accent-ink` (`#FF7E1E`).
- Work on a feature branch. Update `CHANGELOG.md` for a feature, collection,
  or endpoint. Conventional commits. One source of truth: Git `main`.
