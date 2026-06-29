<!-- bainquet:contract
contractVersion: 0.4.0
apiBaseUrl: https://api.bainquet.online/v1
manifestUrl: https://api.bainquet.online/.well-known/bainquet/manifest.json
hmacScheme: bq.connector.hmac.v1
generatedFrom: shared/ingestion_api_spec.md (contract-frozen v0.4.0)
-->

# bAInquet Scaffold (offline, self-contained)

This is the portable recipe an AI agent reads to build a working data pipeline that streams a project's content into bAInquet as an AI-optimized Knowledge Node. It is self-contained: it works air-gapped, with no network lookup required, because the contract you need is embedded below. It points to an online manifest only so you can detect when a newer contract has shipped.

Read this top to bottom. By the end you will be able to: obtain a connector token, map your project content to ingestion items, sign requests with the exact HMAC scheme the server verifies, POST a batch, confirm it was accepted, and keep the node fresh with heartbeats and incremental syncs.

Provider-neutral: every instruction here is plain HTTP and standard cryptography (SHA-256, HKDF-SHA256, HMAC-SHA256). Any agent in any language can follow it. There is also an easy path for JavaScript and TypeScript projects: the `@bainquet/connector-sdk` package, described in the recipe.

---

## 1. What you are building

bAInquet turns a website or project into a verified, structured, machine-readable Knowledge Node that LLMs and AI agents can consume. Your job as the pipeline builder is narrow and deterministic:

1. Take the project's content (pages, products, docs, posts, and so on).
2. Map each piece to an `IngestItem` using the field contract below.
3. Send those items, in signed batches, to the bAInquet ingestion API.
4. Keep them current as the source changes.

You do not run any extraction or AI work yourself. bAInquet does the normalization, fact extraction, graph building, and publishing downstream. You only deliver clean, well-mapped, correctly-signed content.

Two important gates to understand before you start:

- Ingest is allowed only when the website's verification state is `verified` or `grace`. While the domain is `pending`, `failed`, or `revoked`, the server returns `409 website.not_verified`.
- Data may ingest to a private node before the public node is published, but a node never becomes public until the domain is verified. Verification is how bAInquet proves the agent actually controls the domain it is publishing under.

---

## 2. The contract (embedded)

This block is generated from the frozen ingestion spec (`shared/ingestion_api_spec.md`, `contractVersion 0.4.0`). It is the single source of truth for endpoints, headers, the item shape, and value sets. The online manifest, OpenAPI document, and JSON Schema carry the same `contractVersion` and the same field names. The server validates strictly: it rejects unknown fields and unknown source types, so use only the names and enum values below.

```json
{
  "contractVersion": "0.4.0",
  "apiBaseUrl": "https://api.bainquet.online/v1",
  "manifestUrl": "https://api.bainquet.online/.well-known/bainquet/manifest.json",
  "endpoints": {
    "batch": "POST /v1/ingest/batch",
    "item": "POST /v1/ingest/item",
    "delete": "POST /v1/ingest/delete",
    "heartbeat": "POST /v1/ingest/heartbeat",
    "schema": "POST /v1/ingest/schema"
  },
  "headers": {
    "Authorization": "Bearer <connectorId>.<secret>",
    "Content-Type": "application/json",
    "X-Site-Domain": "<the domain this connector is bound to, e.g. meridiancoffee.com>",
    "X-Connector-Type": "<connector type label, e.g. ai-plugin>",
    "X-Connector-Version": "<your pipeline version, e.g. 1.0.0>",
    "X-Signature": "<hex HMAC-SHA256 over the canonical string, see section 4>",
    "X-Timestamp": "<issuedAt as unix seconds; replay window is plus or minus 300s>",
    "X-Nonce": "<a per-request unique value, e.g. a uuid; replay guard>",
    "X-Body-Sha256": "<optional echo of sha256(body) as lowercase hex; must equal the server recompute when present>",
    "Idempotency-Key": "<uuid; required on every ingest request; F-004 dedupe>"
  },
  "ingestItem": {
    "type": "SourceType enum value; must be in the connector's allowed sourceTypes scope",
    "id": "connector-stable id, <=256 chars, unique per (website_id, type), opaque string",
    "url": "absolute http(s) URL; host MUST match X-Site-Domain or a verified alias",
    "canonical_url": "optional absolute URL; overrides url for source dedupe when present",
    "title": "optional, <=1024 chars",
    "html": "optional raw HTML; at least one of html/text/json MUST be present (you may send more than one)",
    "text": "optional plain text",
    "json": "optional structured object (CMS fields or schema.org); highest-trust extraction input; may accompany html/text",
    "language": "optional BCP-47 tag; defaults to the website default language",
    "checksum": "REQUIRED; 'sha256:' followed by 64 lowercase hex chars over canonicalized content",
    "updated_at": "optional RFC3339 timestamp with explicit UTC Z; defaults to receipt time",
    "attributes": "optional open object for connector-specific fields resolved via /ingest/schema"
  },
  "batchPayload": {
    "website_id": "connector-supplied stable site id; MUST equal the token scope websiteId",
    "items": "array of IngestItem, 1..500 (MAX_BATCH_ITEMS, a hard server limit); keep total body under ~5 MiB (advisory — see note on MAX_PAYLOAD_BYTES below)",
    "partial": "optional boolean, default true; when false any bad item rejects the whole batch atomically"
  },
  "sourceTypes": [
    "page", "post", "product", "category", "collection", "faq",
    "review", "event", "location", "profile", "doc", "media", "service", "custom"
  ],
  "deleteReasons": ["source_deleted", "gdpr_erasure", "connector_resync", "takedown"],
  "mappingTargets": ["title", "text", "language", "canonical_url", "updated_at", "attribute"],
  "itemResultStatus": ["accepted", "skipped", "error"],
  "limits": {
    "MAX_BATCH_ITEMS": 500,
    "MAX_PAYLOAD_BYTES": 5242880,
    "replayWindowSeconds": 300,
    "idempotencyTtlHours": 24
  }
}
```

`MAX_BATCH_ITEMS` (500) is enforced by the API and a 501-item batch is rejected. `MAX_PAYLOAD_BYTES` (5 MiB) is advisory: the application does not enforce a specific byte cap today, but an upstream proxy may, so keep batches under ~5 MiB to be safe. `replayWindowSeconds` (300) and `idempotencyTtlHours` (24) are enforced.

### Note on the header set (read this if you only skim one thing)

The signature is not just an HMAC of the body. The server signs a six-line canonical string and binds the request to a per-request nonce and timestamp. The full required header set on every ingest request is:

```
Authorization, Content-Type, X-Site-Domain, X-Connector-Type, X-Connector-Version,
X-Signature, X-Timestamp, X-Nonce, Idempotency-Key
```

`X-Body-Sha256` is optional. When you send it, it must equal the server's own recompute of `sha256(body)`; the server treats its own recompute as authoritative. The exact construction is in section 4. Get it right and the server returns `200`. Get any field wrong and the server returns `401 auth.invalid_signature`.

---

## 3. Auth handshake (obtaining and using a connector token)

A connector token is a single string of the form `connectorId.secret`. Everything before the first dot is the public connector id; everything after it is the secret. The secret is shown exactly once when the connector is created and is never retrievable again. Store it in a secret store or an environment variable. Never log it, never commit it, never put it in a URL or in argv.

A connector token is always issued for a website that is already **verified**. There is no public self-serve "register a new site from scratch" endpoint; onboarding a brand-new project goes through the dashboard (or the verification + connector API below).

### 3a. Verify the domain first (brand-new project)

If the website is not yet verified, prove ownership before a connector can be issued:

1. `POST /v1/websites/{websiteId}/verification/challenge` with the method you want (e.g. DNS TXT). You receive the challenge to publish (for DNS, a TXT record name + value).
2. Publish the record / file / meta tag on the domain you claimed.
3. `POST /v1/websites/{websiteId}/verification/check` to re-run the stored method, or `GET /v1/websites/{websiteId}/verification` to read the current state. Poll until the state is `verified`. DNS TXT propagation can take minutes to hours — poll on an interval (e.g. every 30–60s) with a generous timeout, and report progress to the user.

Verification state, not an onboarding token, is what gates ingest: once the website is `verified` (or in its `grace` window), issue a connector as in §3b.

### 3b. Issue a connector (verified website)

A project owner with a verified website issues a connector: `POST /v1/websites/{websiteId}/connectors` with `{ "type": "api", "allowedSourceTypes": ["page", "product", "doc", "post"] }`. `type` must be one of the server's connector types — for a generic AI pipeline use `"api"`. The response (HTTP 201) returns `{ "connectorId": "...", "token": "connectorId.secret", "scope": { ... } }` where `token` is shown ONCE. The default scope is ingest-only (no publish), bound to that one website. Store the token in `BAINQUET_CONNECTOR_TOKEN` immediately.

Whichever path you take, the result is the same three pieces of state you will use for every request:

- `BAINQUET_CONNECTOR_TOKEN` = `connectorId.secret` (the full wire token).
- `BAINQUET_WEBSITE_ID` = the website id the connector is bound to. This is the sixth field of the canonical string and the HKDF salt, so it must be exactly right.
- `BAINQUET_SITE_DOMAIN` = the domain, sent as `X-Site-Domain`. Every item `url` host must match this (or a verified alias).

---

## 4. The HMAC signing recipe (exact, server-compatible)

This is the load-bearing section. Implement it exactly and the server accepts your request. The scheme identifier is `bq.connector.hmac.v1`.

### 4.0 Recommended: use the tested reference signer

Before hand-implementing the crypto, use the bundled, stdlib-only Python signer `bainquet-sign.py` (shipped alongside this scaffold). It implements the scheme below and carries a **known-answer test vector** — a fixed token, websiteId, and body whose exact signing key, body hash, signature, and content checksum are recorded. Run:

```
python3 bainquet-sign.py --selftest
```

If it prints `SELF-TEST PASSED`, your environment reproduces the exact bytes the server expects — you can sign with confidence. If you must implement signing in another language, port that file and confirm your port reproduces the same vector before you call the API. This turns "did I get HKDF/HMAC right?" into a check you can run offline, instead of debugging `401 auth.invalid_signature` against the live server.

### 4.1 Inputs per request

- `token` = `connectorId.secret`. Split on the FIRST dot. The part before is `connectorId`; the part after is `secret`. The secret is base64url and contains no dot, but splitting on the first dot is robust regardless.
- `websiteId` = the website the connector is bound to.
- `method` = the HTTP method, uppercased. Always `POST` for ingest endpoints.
- `path` = the request path only, with no scheme, host, or query string. For a batch this is exactly `/v1/ingest/batch`. Include the `/v1` prefix. Do not include the base URL.
- `body` = the exact request body string you will send. Serialize it once. The bytes you sign must be the bytes you send, byte for byte.
- `issuedAt` = the current time as unix seconds, as a string (for example `"1781827200"`).
- `nonce` = a per-request unique value. A version-4 uuid is ideal.

### 4.2 Derive the signing key

The signing key is not the secret itself. Derive it with HKDF-SHA256 so a leaked at-rest verifier never yields the signing key:

```
signingKey = HKDF-SHA256(
  ikm  = secret            (the bytes of the secret string, utf-8),
  salt = websiteId         (the bytes of the website id string, utf-8),
  info = "bq.connector.hmac.v1"   (utf-8),
  length = 32 bytes
)
```

HKDF here is the standard extract-then-expand construction (RFC 5869) with SHA-256 as the hash. Most languages expose this directly. In Node.js it is `crypto.hkdfSync("sha256", secretBuf, websiteIdBuf, infoBuf, 32)`. In Python 3.11 standard library there is no one-call HKDF, so implement extract-then-expand with `hmac`:

```
# extract
prk = HMAC-SHA256(key=salt, msg=ikm)
# expand (one block is enough for 32 bytes since SHA-256 output is 32 bytes)
okm = HMAC-SHA256(key=prk, msg=info + b"\x01")
signingKey = okm[:32]
```

### 4.3 Compute the body hash

```
bodySha256 = lowercase hex of SHA-256(body)
```

This is computed over the exact body bytes. The server recomputes this from the body it receives; if you also send it as `X-Body-Sha256`, it must match.

### 4.4 Build the canonical string

Six fields, joined by a single newline (`\n`), in exactly this order. No trailing newline.

```
METHOD
path
bodySha256
issuedAt
nonce
websiteId
```

Concretely, for a batch POST the canonical string is:

```
POST
/v1/ingest/batch
<bodySha256 hex>
<issuedAt unix seconds>
<nonce>
<websiteId>
```

The method is uppercased. Any altered field (a different path, an extra query string, a re-serialized body, a stale timestamp) changes the canonical string and produces a different signature, which the server rejects.

### 4.5 Compute the signature

```
signature = lowercase hex of HMAC-SHA256(key = signingKey, message = canonicalString)
```

### 4.6 Assemble the headers

```
Authorization:        Bearer <connectorId>.<secret>
Content-Type:         application/json
X-Site-Domain:        <your domain>
X-Connector-Type:     <your connector type, e.g. ai-plugin>
X-Connector-Version:  <your pipeline version, e.g. 1.0.0>
X-Signature:          <signature hex>
X-Timestamp:          <issuedAt unix seconds>     (same value used in the canonical string)
X-Nonce:              <nonce>                      (same value used in the canonical string)
X-Body-Sha256:        <bodySha256 hex>             (optional echo; must match if present)
Idempotency-Key:      <uuid>                       (required; see section 6)
```

Send the request immediately after signing so the timestamp stays inside the plus-or-minus-300-second replay window. On a retry, generate a fresh `nonce` and `issuedAt` and re-sign, but reuse the same `Idempotency-Key` (see section 6).

### 4.7 Worked pseudocode

```
secret      = token.split_on_first(".")[1]
signingKey  = HKDF_SHA256(secret, websiteId, "bq.connector.hmac.v1", 32)
body        = json_serialize(payload)          # serialize ONCE
bodyHash    = hex(sha256(body))
issuedAt    = str(floor(now_unix_seconds()))
nonce       = uuid4()
canonical   = "POST" + "\n" + path + "\n" + bodyHash + "\n" + issuedAt + "\n" + nonce + "\n" + websiteId
signature   = hex(hmac_sha256(signingKey, canonical))
# send body with the headers from 4.6
```

### 4.8 Easy path for JavaScript and TypeScript

If your project runs Node.js (version 18 or newer), use `@bainquet/connector-sdk` instead of hand-rolling the crypto. It implements this exact scheme:

```ts
import { createBainquetConnector } from "@bainquet/connector-sdk";

const connector = createBainquetConnector({
  baseUrl: "https://api.bainquet.online",
  token: process.env.BAINQUET_CONNECTOR_TOKEN!,
  websiteId: process.env.BAINQUET_WEBSITE_ID!,
  siteDomain: "meridiancoffee.com",
  connectorType: "ai-plugin",
  connectorVersion: "1.0.0",
});

const result = await connector.ingestBatch(items);
```

The SDK signs every request, attaches the full header set, sets a fresh `Idempotency-Key` per logical operation, retries `5xx` and `429` with backoff (fresh nonce and timestamp per attempt, same idempotency key), and throws a typed error carrying the envelope error code. For non-JavaScript agents, implement section 4 directly.

---

## 5. Content-mapping recipe (project content to IngestItem)

Map each unit of project content to one `IngestItem`. Use the field names below exactly; they are the contract field names. Do not invent or rename fields. Custom fields go in `attributes` and are described to the server via `/ingest/schema` (section 7).

| IngestItem field | How to derive it from a project content unit |
|------------------|----------------------------------------------|
| `type` | The `SourceType` that best fits this unit: `page`, `post`, `product`, `category`, `collection`, `faq`, `review`, `event`, `location`, `profile`, `doc`, `media`, `service`, or `custom`. It must be in the connector's allowed source types. A blog article maps to `post`, a shop listing to `product`, a documentation page to `doc`, a marketing or about page to `page`. |
| `id` | A stable, opaque id for this unit that does not change across syncs. Use the CMS primary key, slug, or path. It must be unique per `(website_id, type)` and at most 256 characters. Stability matters: the same content unit must always produce the same `id` so updates supersede rather than duplicate. |
| `url` | The absolute canonical public URL of this unit. The host must equal your `X-Site-Domain` or a verified alias. |
| `canonical_url` | Optional. Set this when the public URL differs from the dedupe key (for example a tracking-parameter-free or trailing-slash-normalized form). When present it overrides `url` for source dedupe. |
| `title` | Optional, up to 1024 characters. The human-readable title of the unit. |
| `html` | Optional. The raw HTML of the unit. Prefer this when you have a rendered page; bAInquet extracts structured facts from it deterministically. At least one of `html`, `text`, or `json` must be present; you may send more than one. |
| `text` | Optional. Plain text, when you do not have HTML. |
| `json` | Optional. A structured object of CMS fields or schema.org data. This is the highest-trust extraction input. For a product, put price, currency, sku, availability, and brand here. Provide `json` whenever you have structured fields, alongside `html` or `text` or on its own. |
| `language` | Optional BCP-47 tag (for example `en`, `fr-CA`). Omit to use the website default. |
| `checksum` | Required. See section 5.1. |
| `updated_at` | Optional RFC3339 timestamp with an explicit UTC `Z` (for example `2026-06-11T08:30:00Z`). Use the source last-modified time. Omit to default to receipt time. A bare date or an offset-only timestamp is rejected. |
| `attributes` | Optional open object for connector-specific fields that do not fit a standard field. Describe how they map to canonical inputs with `/ingest/schema`. |

### 5.1 Checksum derivation (so idempotency works)

The `checksum` drives item-level idempotency. If you send the same `(website_id, id, checksum)` twice, the second send returns `status: "skipped"` with reason `unchanged_checksum` and does no extra work. If the content changed, the checksum changes and the server treats it as an update. This only works if your checksum is stable across runs for identical content.

Rules:

- The format is `sha256:` followed by exactly 64 lowercase hex characters. Any other format is rejected with `422 validation.failed`.
- Hash a canonicalized form of the content so equivalent content always hashes the same. Canonicalize the inputs you base the hash on: sort all object keys deeply, normalize null versus absent consistently, and serialize deterministically before hashing.
- Base the hash on the content that defines the item, not on volatile metadata. A stable choice is the canonicalized tuple of `type`, `url`, and whichever of `html`, `text`, `json` you send (treating absent fields as null). This matches what the SDK helper `makeChecksum` does, so SDK and hand-rolled pipelines dedupe identically.

Example checksum recipe:

```
basis  = canonicalize({ type, url, html: html ?? null, text: text ?? null, json: json ?? null })
digest = hex(sha256(json_serialize(basis)))   # deterministic, sorted keys
checksum = "sha256:" + digest
```

Do not include `updated_at` in the checksum. The same content republished at a later time should dedupe, not re-ingest.

Compute every item's checksum with ONE implementation across all your runs. Idempotency works because identical content yields an identical hash; if you mix two implementations that serialize numbers differently (for example `1.0` versus `1` in a `json` price), the same item can produce two different checksums and re-ingest instead of dedupe. The bundled `bainquet-sign.py` and the SDK's `makeChecksum` agree on the common cases (strings, integers, floats like `16.99`, booleans) — its `--selftest` includes a numeric `json` vector — so pick one and use it everywhere.

---

## 6. Step-by-step agent recipe

Follow these in order. Steps 1 to 5 are the core. Steps 6 and 7 keep the node alive and current.

### Step 1. Obtain a token

Get a connector token and the website id by one of the paths in section 3. Store the secret securely. Confirm you have:

- `BAINQUET_CONNECTOR_TOKEN` = `connectorId.secret`
- `BAINQUET_WEBSITE_ID`
- `BAINQUET_SITE_DOMAIN`

Optionally set `BAINQUET_BASE_URL` (default `https://api.bainquet.online`).

### Step 2. Map content

Walk the project's content. For each unit, build an `IngestItem` per section 5, computing a stable `checksum` per section 5.1. Group items into batches of at most 500 items and at most 5 MiB of decompressed body each. Chunk larger sets across multiple batches.

### Step 3. Sign and POST the batch

Build the batch payload:

```json
{
  "website_id": "<BAINQUET_WEBSITE_ID>",
  "partial": true,
  "items": [ ... ]
}
```

Serialize it once. Sign it per section 4 against `path = "/v1/ingest/batch"`. Generate a `Idempotency-Key` (a uuid) for this batch and keep it for retries. POST the exact signed bytes to `{BAINQUET_BASE_URL}/v1/ingest/batch` with the full header set.

`partial: true` (the default) means a single bad item does not fail the batch; it comes back with `status: "error"` while its siblings succeed. `partial: false` makes the whole batch all-or-nothing: any bad item rejects everything with `422 ingest.batch_rejected` and nothing is enqueued.

### Step 4. Verify accepted

The response is the standard envelope. On success `ok` is `true` and `data` is an `IngestBatchResult`:

```json
{
  "ok": true,
  "data": {
    "website_id": "<id>",
    "received": 3,
    "accepted": 2,
    "skipped": 1,
    "errored": 0,
    "results": [
      { "id": "...", "status": "accepted", "checksum": "sha256:...", "raw_content_id": "...", "job_id": "..." },
      { "id": "...", "status": "skipped", "checksum": "sha256:...", "reason": "unchanged_checksum" }
    ]
  },
  "meta": { "requestId": "..." }
}
```

The invariant is `received == accepted + skipped + errored == results.length`. Read every entry in `results`. For each `accepted` item the content is queued for processing. Each `skipped` item was already current (idempotent). For any `error` item, read `error.code`, fix that item, and re-send only the failed items in a new batch with a fresh `Idempotency-Key`; the good siblings will dedupe to `skipped`.

A request-level failure (bad signature, payload too large, missing idempotency key, unverified website) returns `ok: false` with an `error` object. See section 8.

### Step 5. Single items and deletes

- To send exactly one item, POST to `/v1/ingest/item` with `{ "website_id": "...", "item": { ... } }`. The single item is inlined (no `items` wrapper). A semantically invalid single item returns `422 ingest.item_invalid` at the envelope level.
- To remove content, POST to `/v1/ingest/delete` with `{ "website_id": "...", "ids": ["id1", "id2"], "reason": "source_deleted" }`. Valid reasons: `source_deleted` (default), `gdpr_erasure` (forces an irreversible hard delete and republish), `connector_resync`, `takedown`. Unknown ids are returned in `not_found` and are not an error.
- **Delete safety (destructive).** Only delete ids you positively observed as removed from the source. NEVER treat "every id I didn't see this run" as deleted — a missed directory or a partial crawl would tombstone live nodes. Confirm with the user before any delete batch beyond a handful of ids. Reserve `gdpr_erasure` for an explicit user erasure request only (it is irreversible); use `source_deleted` or `connector_resync` for ordinary removals.

### Step 6. Heartbeat

Periodically POST to `/v1/ingest/heartbeat` with `{ "website_id": "...", "cursor": "<your last-synced position>", "connector_state": "syncing", "stats": { "items_seen": 1200, "items_pending": 5 } }`. The response tells you what to do next:

```json
{
  "ok": true,
  "data": {
    "next_action": "continue",
    "backoff_seconds": 0,
    "server_time": "2026-06-12T00:00:00Z",
    "verification_state": "verified",
    "cursor_ack": "<echoed cursor>"
  }
}
```

Honor `next_action` (`continue`, `pause`, or `backfill`) and wait `backoff_seconds` before the next call. Use `server_time` to correct local clock drift before signing (it is the authoritative clock for the replay window). Watch `verification_state`: if it leaves `verified` or `grace`, pause ingest and resume when it returns.

### Step 7. Incremental sync (deltas)

After the first full pass, sync only what changed:

- On a create or update, recompute the item's checksum. If it changed, send the item (batch or single). If it did not change, the server would skip it anyway, so you can skip sending it.
- On a removal, send a `delete` with the removed ids.
- Persist your `cursor` (the last source position you processed) and report it on each heartbeat so a resumed run continues where it left off.
- Route each source event to exactly one endpoint: create or update goes to `/batch` or `/item`; removal goes to `/delete`; liveness goes to `/heartbeat`; a change to how your custom fields map goes to `/schema`.

---

## 7. Custom field mappings (self-config via /ingest/schema)

If your project has fields that do not fit a standard `IngestItem` field, carry them in `attributes` and tell the server how to interpret them. POST to `/v1/ingest/schema`:

```json
{
  "website_id": "<id>",
  "mappings": [
    { "source_path": "attributes.roast_level", "target": "attribute", "attribute_name": "roast_level", "provenance_method": "cms_field" },
    { "source_path": "attributes.published_iso", "target": "updated_at", "provenance_method": "cms_field" }
  ]
}
```

Each mapping has a `source_path` (a path into `attributes` or `json`), a `target` (one of `title`, `text`, `language`, `canonical_url`, `updated_at`, `attribute`), an `attribute_name` (required only when `target` is `attribute`, snake_case), and a `provenance_method` from the deterministic provenance ladder (never `llm_inferred`; ingestion is deterministic). Mappings are replace-by `(website, connectorType, version)`: to publish a genuinely new mapping set, bump your `X-Connector-Version` rather than silently overwriting.

---

## 8. Errors, retries, and edge cases

The response is always the standard envelope. Item-level failures live inside `results[]` and keep the request `ok: true`. Whole-request failures are `ok: false` with an `error` object.

Retry policy:

- Retry only `5xx` and `429`. On `429`, honor the `Retry-After` header exactly. Otherwise use exponential backoff with jitter (base 1s, factor 2, cap 60s, max 6 attempts). On every retry, re-sign with a fresh `nonce` and `issuedAt`, but reuse the same `Idempotency-Key`.
- Never retry `400`, `403`, `409`, `413`, or `422`. These are terminal until you fix the payload.

Common error codes and what to do:

| Code (status) | Meaning | Action |
|---------------|---------|--------|
| `auth.invalid_signature` (401) | Signature, body hash, or canonical string is wrong | Re-check section 4: path includes `/v1`, body signed equals body sent, canonical field order, HKDF salt is the website id |
| `auth.timestamp_skew` (401) | Timestamp outside plus-or-minus-300s, or missing nonce, or replayed nonce | Sync your clock to the heartbeat `server_time`, use a fresh nonce per request, send immediately after signing |
| `auth.token_revoked` (401) | Token revoked or rotated | Obtain a new token; rotate via the dashboard |
| `auth.scope_violation` / `connector.scope_violation` (403) | `website_id` or `type` outside the token scope, or a cross-host `url` | Never widen scope; ensure each `url` host matches `X-Site-Domain`; only send allowed source types |
| `website.not_verified` (409) | Website is `pending`, `failed`, or `revoked` | Pause ingest; complete domain verification; heartbeat until `verified` or `grace` |
| `ingest.duplicate` / `ingest.idempotency_conflict` (409) | Same `Idempotency-Key` reused with a different body | Generate a fresh `Idempotency-Key` for genuinely new content |
| `validation.missing_idempotency_key` (400) | No `Idempotency-Key` header | Always send one |
| `validation.failed` (422) | A field failed schema validation — bad checksum format (`sha256:<64-hex>`), an unknown field (strict schema), or a malformed value | Fix the field (section 5.1 for checksums); send only the documented fields |
| `ingest.payload_too_large` (413) | Body too large | Chunk into smaller batches |
| `ingest.batch_too_large` (413) | More than 500 items | Chunk to at most 500 items per batch |
| `ingest.item_invalid` (422) | Item failed validation (for example none of html/text/json present, or an out-of-scope type) | Fix that item; in a `partial:true` batch it surfaces as a per-item error |
| `quota.exceeded` (429) | Rate or storage quota hit | Honor `Retry-After`; back off; do not tighten the loop |

A website in `grace` accepts ingest but the response carries `meta.warning = "verification_grace"`. Treat it as a signal to complete or renew verification.

---

## 9. Staleness path (detecting a newer contract)

This document is pinned to `contractVersion 0.4.0` (see the front-block at the top). The online contract is the live truth. To check whether you are stale, fetch the manifest:

```
GET https://api.bainquet.online/.well-known/bainquet/manifest.json
```

It returns a `contractVersion`. Compare it to the `0.4.0` pinned here using semver:

- If the remote major equals the local major (for example remote `0.5.0` versus local `0.4.0`): proceed. Changes within a major are additive and forward-compatible. Note: the server validates strictly (it rejects unknown fields and unknown source types), so only SEND the documented fields; a newer minor may ADD optional fields you can ignore on the way in, but never invent fields on the way out.
- If the remote major is greater (for example remote `1.0.0`, or the API base path moves from `/v1` to `/v2`): stop using this embedded contract. Re-fetch the canonical recipe at the manifest's `recipe` link and follow that instead. A new major can rename or remove fields, so the embedded contract here is no longer safe to sign against.

The compare rule is exactly: re-fetch when `semverMajor(remote) > semverMajor(local)`; otherwise proceed.

If there is no network at all (air-gapped), this document is complete and self-sufficient: sign against `/v1` per section 4 and ingest normally. The staleness check is best-effort, never required for the pipeline to work.
