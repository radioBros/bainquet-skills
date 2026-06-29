# bAInquet Agent Skills

> Point any AI agent at your website and it builds the data pipeline into bAInquet for you — no prebuilt connector, no SDK lock-in.

Portable [Agent Skills](https://docs.bainquet.online/skills/overview) that teach any skill-aware AI coding agent to stream your website or project into [bAInquet](https://bainquet.online) as a verified, structured, AI-optimized **Knowledge Node** — the kind LLMs and AI agents retrieve.

This is the **primary, cross-agent way** to integrate with bAInquet when there is no prebuilt connector for your stack. One skill, installed once, works across Claude Code, Cursor, Codex, Windsurf, and the 70+ other agents the [`skills`](https://github.com/vercel-labs/skills) CLI supports — any agent that can run code, read files, and make network requests.

- 🔌 **Cross-agent** — one `SKILL.md`, every skill-aware agent.
- 🧠 **Provider-neutral** — plain HTTP + standard cryptography (SHA-256, HKDF, HMAC). No vendor SDK required.
- 🔏 **Verifiable signing** — ships a tested reference signer with a known-answer self-test, so you can confirm correctness *offline* before sending a single request.
- 🛡️ **Safe by default** — secret-handling rules, verification gates, and delete guardrails baked into the recipe.

---

## What is bAInquet?

bAInquet turns a website or project into a **verified, structured, AI-optimized Knowledge Node**: a set of machine-readable files (`llms.txt`, `ai.json`, `facts.jsonl`, a knowledge graph, and more) that LLMs and AI agents can retrieve instead of scraping your HTML. You own the data, you verify the domain, and you decide what gets ingested.

This skill is the **write side**: it discovers your content, maps it to bAInquet's ingestion contract, signs each request, and posts it. bAInquet does all the extraction, structuring, and publishing downstream. The skill never scrapes arbitrary URLs — it ingests only what you point it at.

---

## Requirements

**Minimum agent capability.** The skill runs shell commands / code, makes outbound HTTPS requests, and reads your project files. A chat-only assistant with no code-execution or network access **cannot** run it — it will get stuck at the signing step.

You will also need, from the [bAInquet dashboard](https://bainquet.online):

- A **verified website** (domain ownership proven via DNS TXT, a `.well-known` file, a meta tag, or plugin-signed).
- A **connector token** issued for that website (`connectorId.secret`, shown once).

The skill walks you through obtaining these if you don't have them yet.

---

## Install

The recommended installer is the open-source [`skills`](https://github.com/vercel-labs/skills) CLI. It **auto-detects** the AI agents you have installed and wires the skill into each of them:

```bash
npx skills add radioBros/bainquet-skills
```

By default it installs into the **current project** (`./.claude/skills/`, `./.cursor/skills/`, `./.codex/skills/`, …). To install for **all your projects** (your user directory), add `-g`:

```bash
npx skills add radioBros/bainquet-skills -g
```

If no agents are detected, the CLI prompts you to pick which ones to install to. To target a specific agent explicitly:

```bash
npx skills add radioBros/bainquet-skills -a claude-code
```

The CLI keeps a single canonical copy under `.agents/skills/` (or `~/.agents/skills/` with `-g`) and symlinks it into each detected agent's directory (`.claude/skills/`, `.cursor/skills/`, `.codex/skills/`, …); pass `--copy` to copy files instead of symlinking. Manage installed skills with `npx skills list` and `npx skills update`.

### Manual install (no CLI)

Copy the whole `skills/bainquet-pipeline/` folder into a standard skills location for your agent (it ships `bainquet-scaffold.md` and `bainquet-sign.py` alongside `SKILL.md` so the skill has the full contract and a tested signer offline). For example:

- **Claude Code:** `~/.claude/skills/bainquet-pipeline/` (personal) or `.claude/skills/bainquet-pipeline/` (project-local)
- **Other agents:** use that agent's skills directory, e.g. `~/.cursor/skills/`, `.codex/skills/`, `.windsurf/skills/` — see your agent's docs for the exact path.

---

## Use

Once installed, your agent loads and suggests the skill based on its description when you ask to publish or sync a project. Exactly how it triggers depends on the agent — some load it automatically from the description, others let you select or @-mention it. Natural prompts that surface it:

- *"Publish this project to bAInquet."*
- *"Sync this site's content to bAInquet."*
- *"Connect this repo to bAInquet for AI consumption."*

Provide the three values it needs as **environment variables** — never pasted into chat or committed to the repo:

```bash
export BAINQUET_CONNECTOR_TOKEN="connectorId.secret"   # issued by the dashboard, shown once
export BAINQUET_WEBSITE_ID="site_xyz"                   # the website the connector is bound to
export BAINQUET_SITE_DOMAIN="example.com"               # your verified domain (sent as X-Site-Domain)
```

### What the agent does

1. **Reads the contract** from the bundled scaffold or the live manifest (it never hardcodes it).
2. **Obtains a connector token** (existing token, or guides you to issue one for a verified website).
3. **Discovers** your content units (content dirs, a product catalog, a docs tree, a sitemap).
4. **Maps** each unit to an `IngestItem` with a stable `sha256:` checksum.
5. **Signs** each batch with the `bq.connector.hmac.v1` scheme and **POSTs** to `/v1/ingest/batch`.
6. **Verifies** the per-item results, re-sends only failures, retries only `5xx`/`429`.
7. **Sets up incremental sync** with a persisted cursor and heartbeats so the node stays current.

For JavaScript/TypeScript projects it can use [`@bainquet/connector-sdk`](https://www.npmjs.com/package/@bainquet/connector-sdk); for any other language it follows the raw recipe (the bundled Python signer works with no dependencies).

---

## Signing & security

Getting the HMAC signature exactly right is the load-bearing part — any wrong field returns `401 auth.invalid_signature`. To make this provable rather than hopeful, the skill ships **`bainquet-sign.py`**: a self-contained, stdlib-only reference signer carrying a **known-answer test vector** (a fixed token, website id, and body whose exact signing key, body hash, signature, and content checksum are recorded).

Verify your environment reproduces the expected bytes — **offline, before touching the API**:

```bash
python3 skills/bainquet-pipeline/bainquet-sign.py --selftest
# → SELF-TEST PASSED
```

If it passes, signing in your environment is server-compatible. Port the file to another language and confirm it reproduces the same vector before going live.

**Secret safety (enforced by the recipe):** the connector secret is read **only** from an environment variable — never printed, logged, echoed, written to a file, committed, or placed on a command line (a `-H "Authorization: Bearer $TOKEN"` flag leaks it into shell history and the process list). The signer reads the env var in-process and never echoes the bearer header.

**Gates the skill respects:** ingest is allowed only when the website is `verified` or in its `grace` window; a node never becomes public on an unverified domain; deletes are scoped to ids the agent positively observed as removed (never "everything I didn't see this run"), with `gdpr_erasure` reserved for explicit user requests.

---

## What's in here

```
skills/
  bainquet-pipeline/
    SKILL.md               the agent recipe (discover → map → sign → post → sync)
    bainquet-scaffold.md   the self-contained contract + exact HMAC signing recipe (offline)
    bainquet-sign.py       stdlib-only reference signer + known-answer self-test
README.md
LICENSE
```

The skill targets the frozen bAInquet ingestion contract (`contractVersion 0.4.0`, HMAC scheme `bq.connector.hmac.v1`). It does **not** redefine the contract — it reads it from the bundled scaffold or the live manifest each run, so it stays correct as the contract evolves.

---

## Supported agents

Installation is handled by the third-party [`skills`](https://github.com/vercel-labs/skills) CLI, which supports 70+ agents including Claude Code, Cursor, Codex, Windsurf, Continue, GitHub Copilot, Cline, OpenHands, and many more. Because the skill itself is plain HTTP + standard crypto, it runs on any of them that meets the [minimum capability](#requirements). Run `npx skills` for the current agent list.

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `python3 bainquet-sign.py --selftest` fails | Your environment / port computes signatures differently | Do not call the API yet — fix the signing implementation until the self-test passes |
| `401 auth.invalid_signature` | Canonical string, body bytes, or HKDF salt wrong | Re-run the self-test; ensure the signed `path` includes `/v1`, the signed body equals the sent body, and the HKDF salt is the website id |
| `409 website.not_verified` | Domain not verified (or out of grace) | Complete domain verification in the dashboard; the skill pauses until `verified` |
| `403 auth.scope_violation` / `connector.scope_violation` | `website_id`, an item `type`, or an item `url` host is outside the token scope | Keep every item's `url` host equal to `X-Site-Domain`; send only allowed source types |
| Validation rejects an item | Unknown field or unknown source type (the schema is strict) | Send only the documented fields and the documented `SourceType` values |

---

## Versioning

The bundled artifacts are pinned to a `contractVersion`. The skill compares it to the live manifest at runtime and only re-fetches the canonical recipe when the **remote major** is greater — additive minor/patch changes within a major are forward-compatible. The contract is the source of truth; the skill targets it.

---

## Links

- [AI Skill — full guide](https://docs.bainquet.online/skills/overview)
- [Universal AI artifacts](https://docs.bainquet.online/connectors/universal-ai-plugin) — the scaffold + online bundle the skill targets
- [Ingestion & signing reference](https://docs.bainquet.online/api/ingestion)
- [bAInquet](https://bainquet.online) · [Documentation](https://docs.bainquet.online)

## License

[MIT](./LICENSE) © bAInquet
