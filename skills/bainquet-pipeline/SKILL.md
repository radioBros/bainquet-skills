---
name: bainquet-pipeline
description: Stream a project's or website's content into bAInquet as an AI-optimized Knowledge Node. Use when the user wants to publish, sync, or send this project's content (pages, products, docs, posts) to bAInquet for AI and LLM consumption, set up an ingestion pipeline to bAInquet, connect a site to bAInquet, or build a bAInquet connector. Handles obtaining a connector token, mapping content to ingestion items, signing requests with the bAInquet HMAC scheme, posting batches, and setting up incremental sync.
allowed-tools: Bash, WebFetch, Read, Write
---

# bAInquet Pipeline

This is a portable Agent Skill. It works with any skill-aware AI coding agent — Claude Code, Cursor, Codex, Windsurf, and the many others the `skills` CLI installs into — because everything it does is plain HTTP and standard cryptography. It builds a working data pipeline that streams a project's content into bAInquet, where it becomes a verified, structured, machine-readable Knowledge Node that LLMs and AI agents consume. Your job is narrow and deterministic: discover content, map it to ingestion items, sign requests correctly, and post them. bAInquet does all extraction and publishing downstream.

**Minimum agent capability.** To run this skill you must be an agent that can (1) execute shell commands or code, (2) make outbound HTTPS requests, and (3) read the project's files. A chat-only assistant with no code execution or network access cannot complete it — it will get stuck at the signing step.

Two gates to respect throughout: ingest is allowed only when the website's verification state is `verified` or `grace` (otherwise the server returns `409 website.not_verified`), and a node never becomes public until the domain is verified. Never make a node public on an unverified domain.

## Step 0. Read the contract before you build

The authoritative contract is `contractVersion 0.4.0`, HMAC scheme `bq.connector.hmac.v1`. Get it from one of:

- The offline scaffold shipped alongside this skill: read `bainquet-scaffold.md` (in this skill's directory or the project). It is self-contained and has the full HMAC recipe, field tables, and error codes.
- The live online bundle, for the current version: fetch `https://api.bainquet.online/.well-known/bainquet/manifest.json` with your agent's web/HTTP tool (or a shell command such as `curl -s <url>`), then read the `recipe`, `openapi`, and `schema` links it returns.

Do not hardcode or memorize the contract; read it from the scaffold or the live manifest each run. If the live manifest's `contractVersion` has a greater major than `0.4.0`, follow the manifest's recipe link instead of the embedded scaffold (a new major can rename fields). Within the same major, the embedded scaffold is safe. The server validates strictly: it rejects unknown fields and unknown source types, so use only the exact field names and enum values the contract defines.

## Step 1. Obtain a connector token

A connector token is bound to one verified website. Determine which path the user is on.

- **The user already has a connector token.** Ask them to provide it via an environment variable, never pasted into chat or a file. You need three things: `BAINQUET_CONNECTOR_TOKEN` (the `connectorId.secret` wire token), `BAINQUET_WEBSITE_ID` (the website the connector is bound to), and `BAINQUET_SITE_DOMAIN` (the domain, sent as `X-Site-Domain`).
- **The user has a verified website in the bAInquet dashboard but no connector.** Instruct them to issue one: `POST /v1/websites/{websiteId}/connectors` with `{ "type": "api", "allowedSourceTypes": ["page", "product", "doc", "post"] }`. (`type` must be one of the server's connector types; for a generic AI pipeline use `"api"`.) The response (HTTP 201) returns `{ "connectorId": "...", "token": "connectorId.secret", "scope": { ... } }`; the `token` secret is shown ONCE — have them store it in `BAINQUET_CONNECTOR_TOKEN` immediately.
- **The user's website is not verified yet (a brand-new project).** They must verify domain ownership first, then issue a connector. Verification lives in the dashboard or via the API: `POST /v1/websites/{websiteId}/verification/challenge` to get a method (e.g. a DNS TXT record), publish it, then `POST /v1/websites/{websiteId}/verification/check` (or `GET /v1/websites/{websiteId}/verification`) until the state is `verified`. DNS propagation can take minutes to hours. Once verified, issue the connector as above. (There is no public self-serve "register a new site" endpoint — onboarding goes through the dashboard.)

Token safety, non-negotiable: never print, log, echo, or write the secret to any file or to the repository. Read it only from environment variables. NEVER put the token on a command line — a flag like `curl -H "Authorization: Bearer $BAINQUET_CONNECTOR_TOKEN"` leaks it into shell history and the process list. Sign and send inside a script that reads the env var in-process (Step 4). Never echo the request headers when debugging (they contain the bearer token). If a step would expose the secret, stop and ask the user to set the env var instead.

## Step 2. Discover the project's content

Inspect the project to enumerate the content units to ingest. Look for:

- A CMS export, a content directory (Markdown, MDX, HTML), a product catalog (JSON, CSV), a docs tree, or a sitemap.
- For each unit, capture: a stable id (CMS key, slug, or path), the public URL, the title, and the best content representation (rendered HTML, plain text, or a structured object).

Map each unit to a `SourceType`. The full enum is: `page`, `post`, `product`, `category`, `collection`, `faq`, `review`, `event`, `location`, `profile`, `doc`, `media`, `service`, `custom`. Typical mappings: articles to `post`, shop listings to `product`, documentation to `doc`, marketing or informational pages to `page`. Only use types in the connector's allowed set (the `allowedSourceTypes` it was issued with).

## Step 3. Map content to ingestion items

Build one `IngestItem` per unit using the field contract from the scaffold (`type`, `id`, `url`, `canonical_url`, `title`, `excerpt`, `html`/`text`/`json`, `language`, `checksum`, `updated_at`, `attributes`). At least one of `html`, `text`, `json` per item (you may include more than one). Use the exact field names; do NOT invent fields — the server rejects unknown fields (strict schema). Put structured data (price, currency, sku, brand) in `json`; it is the highest-trust extraction input. Custom fields go in `attributes` and are described later via `/ingest/schema`.

The `checksum` is required and drives idempotency. Compute `sha256:` plus 64 lowercase hex chars over a canonicalized form of `type`, `url`, and whichever of `html`/`text`/`json` you send (absent fields are treated as `null`, object keys sorted deeply, serialized deterministically). Identical content must always yield the identical checksum so re-sends dedupe to `status: "skipped"`. Do not include `updated_at` in the checksum. The bundled signer (Step 4) has a `make_checksum` helper and a checksum entry in its test vector so you can confirm your implementation matches.

Validate your mapped items against the schema before sending. Fetch `https://api.bainquet.online/scaffold/schema/ingest-item.json` with your web/HTTP tool (or `curl`), or follow the constraints in the scaffold. The schema is `additionalProperties: false` — any extra key fails validation.

## Step 4. Sign requests with the HMAC scheme

This is the part that must be exactly right; get any field wrong and every request returns `401 auth.invalid_signature`. Implement the scheme `bq.connector.hmac.v1` exactly. You have three options, in order of preference:

1. **Use the bundled reference signer (recommended for any language).** This skill ships `bainquet-sign.py` — a self-contained, stdlib-only Python signer with a built-in known-answer test. Run `python3 bainquet-sign.py --selftest` first: if it prints `SELF-TEST PASSED`, signing in your environment is server-compatible. Then sign a body by piping it to stdin (it reads `BAINQUET_CONNECTOR_TOKEN` and `BAINQUET_WEBSITE_ID` from the env). Port it to another language if you prefer — the same file carries the known-answer vector (a fixed token/websiteId/body → exact expected signature) so you can confirm your port reproduces the bytes before touching the API.
2. **JavaScript/TypeScript (Node 18+): use `@bainquet/connector-sdk`.** Install it (`npm install @bainquet/connector-sdk`) and use `createBainquetConnector({ baseUrl, token, websiteId, siteDomain, connectorType, connectorVersion })`, then call `ingestBatch(items)`. The SDK signs, sets the full header set, sets a fresh `Idempotency-Key` per logical operation, and retries transient failures. It also exposes `makeItem` and `makeChecksum` helpers.
3. **Raw, any language: follow the scaffold's signing section (§4).** The essentials: derive `signingKey = HKDF-SHA256(secret, salt=websiteId, info="bq.connector.hmac.v1", 32 bytes)`; build the canonical string `METHOD\npath\nbodySha256\nissuedAt\nnonce\nwebsiteId` (path is the pathname only, including `/v1`, no host, no query; method uppercased; body hash is lowercase hex SHA-256 of the exact body bytes you send); `X-Signature = lowercase hex HMAC-SHA256(signingKey, canonical)`.

The full header set on every `/v1/ingest/*` POST is: `Authorization: Bearer <connectorId.secret>`, `Content-Type: application/json`, `X-Signature`, `X-Timestamp` (issuedAt unix seconds), `X-Nonce` (fresh uuid per attempt), `X-Body-Sha256` (same hex as in the canonical string), `X-Site-Domain`, `X-Connector-Type`, `X-Connector-Version`, and a required `Idempotency-Key`. Only the six canonical fields are signed; the other headers are not. Read the secret from the environment inside the signing script; never pass it on the command line.

## Step 5. Post batches and verify

Build the batch body `{ "website_id": "<id>", "partial": true, "items": [ ... ] }`, chunked to at most 500 items per batch (a hard server limit). Keep each batch comfortably under ~5 MiB of JSON as well; that byte budget is advisory (it may be enforced by a proxy rather than a specific API error), but staying under it avoids surprises. Serialize once, sign those exact bytes, and POST to `{baseUrl}/v1/ingest/batch` with the full header set. Send immediately after signing so the timestamp stays within the ±300s replay window.

Read the envelope. On `ok: true`, walk `data.results[]`: each item is `accepted`, `skipped` (already current), or `error`. The invariant is `received == accepted + skipped + errored == results.length`. For any `error` item, read `error.code`, fix that item, and re-send only the failed ones with a fresh `Idempotency-Key`; the good siblings dedupe to `skipped`.

Retry only `5xx` and `429` (honor `Retry-After`); re-sign with a fresh nonce and timestamp but reuse the same `Idempotency-Key`. A timed-out batch is safe to re-POST with the same key within 24 hours (the server dedupes); after 24h the key expires, so mint a fresh one. Never retry `400`, `403`, `409`, `413`, `422`. Surface `auth.invalid_signature` by re-running the signer self-test and re-checking the canonical string and the HKDF salt (the website id); surface `website.not_verified` by pausing until the domain verifies; surface `auth.scope_violation` / `connector.scope_violation` (403) by checking that `website_id`, each item `type`, and each item `url` host are inside the token's scope and equal `X-Site-Domain`.

## Step 6. Advertise custom mappings (when needed)

If items carry custom `attributes`, tell the server how to interpret them: `POST /v1/ingest/schema` with `mappings[]`, each having `source_path`, `target` (one of `title`, `text`, `language`, `canonical_url`, `updated_at`, `attribute`), an `attribute_name` when `target` is `attribute`, and a `provenance_method` (never `llm_inferred`). Bump `X-Connector-Version` for a genuinely new mapping set.

## Step 7. Set up incremental sync (and guard deletes)

After the first full pass, sync only changes: on a create or update, recompute the checksum and send the item only if it changed; on a removal, send a `delete`. Persist a `cursor` (your last processed source position) and report it on each heartbeat (`POST /v1/ingest/heartbeat`) so a resumed run continues where it left off. Honor the heartbeat response: `next_action`, `backoff_seconds`, and `verification_state`. Use the heartbeat `server_time` to correct local clock drift before signing.

**Delete safety (destructive — be careful).** Only delete ids you positively observed as removed from the source. NEVER compute "everything I didn't see this run" as deleted — a missed content directory or a partial crawl would then tombstone live nodes. Confirm with the user before any delete batch over a handful of ids. Use `reason: "connector_resync"` or `"source_deleted"` for normal removals; reserve `reason: "gdpr_erasure"` for an explicit user erasure request only — it forces an irreversible hard delete.

Offer the user a concrete scheduled sync so the node stays current — for example a crontab line that runs your delta script (`0 * * * * cd /path/to/project && BAINQUET_CONNECTOR_TOKEN=… your-sync-script`), a GitHub Actions workflow with a `schedule:` trigger, or a CMS webhook that POSTs a single changed item. Tie it to the persisted cursor from above.

## Reference

- Offline scaffold (full contract and HMAC recipe): `bainquet-scaffold.md` (bundled with the skill)
- Reference signer + known-answer test: `bainquet-sign.py` (bundled with the skill)
- Online manifest: `https://api.bainquet.online/.well-known/bainquet/manifest.json`
- OpenAPI: `https://api.bainquet.online/scaffold/openapi.json`
- JSON Schema: `https://api.bainquet.online/scaffold/schema/ingest-item.json`
- Worked examples: `https://api.bainquet.online/scaffold/examples/`
- SDK (JS/TS): `@bainquet/connector-sdk`
