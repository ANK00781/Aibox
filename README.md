# AI Aggregator

One brain, many (free) AI web providers. A Dockerized orchestrator that takes a
prompt, routes it to one or many providers, and merges the answers — streamed
live to a small chat GUI.

The provider list is seeded from the [AI Hub Config Data](https://github.com/SilentCoderHere/aihub-config-data)
catalog (98 services, with pricing/privacy metadata). Unlike the upstream Android
app — which is a set of human-driven WebView tabs — this project actually **drives
the providers programmatically** and aggregates their output.

> **Read the disclaimer at the bottom.** Automating consumer chat web apps is
> fragile and usually against the providers' terms. This tool is meant for
> personal, single-user, low-volume experimentation.

---

## How it works

```
   Browser GUI
       │  (SSE: tokens, provider events, final)
       ▼
 ┌───────────────┐     ┌──────────────────────┐
 │  HTTP server  │────▶│     Orchestrator      │  router → strategy → merge
 │ (stdlib only) │     └──────────────────────┘
 └───────┬───────┘              │
         │ static/              │ ProviderRegistry
         ▼                      ▼
    chat + dashboard   ┌─────────┴──────────┬───────────────┐
                       │  mock (demo)       │ api_replay     │ dom_scrape
                       │  always works      │ HTTP endpoints │ ──▶ browser worker
                       └────────────────────┴───────────────┘        (Playwright)
```

Three transports per provider:

| transport    | what it does                                             | reliability |
|--------------|----------------------------------------------------------|-------------|
| `mock`       | deterministic demo provider, no network                  | always       |
| `api_replay` | replays the site's own HTTP request (captured from DevTools) | high      |
| `dom_scrape` | drives the page in Chromium via the browser worker       | fragile      |

**Prefer `api_replay`.** Capture the XHR/fetch a site makes, save it as an
adapter, and you avoid all the DOM/anti-bot fragility.

### Strategies

- **single** – stream from the best provider, fall back to the next on failure.
- **race** – fan out to N, first successful answer wins (others cancelled).
- **vote** – fan out to N, pick the majority / longest answer.
- **map_reduce** – split long input into chunks, answer chunks across providers,
  then synthesize one final answer.
- **auto** – the router picks based on prompt length and wording.

---

## Quick start (local, zero installs)

Requires only Python 3.11+. No pip packages — the demo runs on `mock` providers.

```bash
python3 -m app.server
# open http://localhost:8080
```

You get 4 demo providers (Alpha/Beta/Gamma/Flaky) so every strategy works
end-to-end. `Mock Flaky` fails ~70% of the time to exercise fallback/vote.

Run tests:

```bash
python3 -m unittest discover -s tests -v
```

## Quick start (Docker, with real providers)

```bash
docker compose up --build
# app  → http://localhost:8080
# browser worker runs in its own container (Chromium + Playwright)
```

The `app` container is dependency-free; the `browser` container is the only
heavy one. `AIAGG_BROWSER_WORKER_URL=http://browser:8090` is wired automatically.

### Running under Dockge

Dockge manages `compose.yaml` stacks that live in a stacks directory (often
`/opt/stacks`). Two supported ways:

**A. Build from source (recommended).** Put the project inside the stacks dir so
`build.context: .` can find the Dockerfile and `app/`:

```bash
# adjust the path to your Dockge stacks dir
sudo mkdir -p /opt/stacks/ai-aggregator
sudo rsync -a --exclude '__pycache__' --exclude '.git' \
  ./ /opt/stacks/ai-aggregator/
```

In the Dockge UI: **+ Compose** → name `ai-aggregator` → it detects the existing
`compose.yaml` (or paste it) → **Deploy**. Open `http://<host>:8080`.

**B. Prebuilt images (no source in the stack dir).** Build once on the host,
then paste `compose.dockge-images.yaml` into a Dockge stack:

```bash
docker build -t ai-aggregator-app:local .
docker build -t ai-aggregator-browser:local -f browser/Dockerfile .
```

Both files read `APP_PORT`, `AIAGG_FANOUT`, `AIAGG_MAX_WORKERS`,
`AIAGG_REQUEST_TIMEOUT`, `AIAGG_HEADLESS` from the stack's `.env` if present
(e.g. set `APP_PORT=9090`).

Notes for Dockge:

- The `browser` image (Playwright + Chromium) is large; the first build pulls a
  few hundred MB and may take several minutes. `shm_size: 1gb` is required so
  Chromium doesn't crash.
- Persisted, host-editable data/adapters live under `./app/data` and
  `./app/adapters` (option A) or the `aiagg-*` named volumes (option B). Use the
  GUI's **↻** button to reload after editing an adapter.
- The Playwright image is `linux/amd64`; on ARM hosts build/pull accordingly.
- Without the browser service the app still runs; the `dom_scrape` pilots simply
  show `needs_browser` and mocks keep working.

---

## Adding a provider

Providers come from two files:

- `app/data/ai_services_list.json` — the raw catalog (do not hand-edit; refresh
  with `make sync`).
- `app/data/providers.enriched.json` — your automation metadata, keyed by name.

Example enrichment for a `dom_scrape` provider:

```json
"Deepseek": {
  "transport": "dom_scrape",
  "adapter": "deepseek.json",
  "enabled": true,
  "login_required": false,
  "tags": ["free"]
}
```

Adapters live in `app/adapters/`. See `example.api.json` for the `api_replay`
template and `deepseek.json` / `qwen.json` / `zai.json` for `dom_scrape`.

### `api_replay` adapter (recommended)

1. Open the provider in DevTools → Network.
2. Send one message; find the streaming `POST` request.
3. Copy URL/headers/body into an adapter (placeholders: `{{messages}}`,
   `{{prompt}}`, `{{model}}`).
4. Set `response.mode` to `sse` (with `delta_path`) or `json` (with `text_path`).
5. Point an enrichment entry at `"transport": "api_replay", "adapter": "<file>.json"`.

### Capture a provider automatically

The capture tooling writes the adapter **and** the enrichment snippet for you.

**Option A — from a DevTools HAR (works anywhere):**

1. DevTools → Network → send one test message.
2. Right-click → "Save all as HAR with content" → `capture.har`.
3. Generate the adapter:

```bash
python scripts/har_to_adapter.py capture.har --list          # inspect candidates
python scripts/har_to_adapter.py capture.har --name Deepseek # write adapter
# secrets (cookie/authorization) are dropped by default; add --keep-auth if needed
```

**Option B — Playwright recorder (inside the browser container):**

```bash
docker compose run --rm browser \
  python scripts/capture.py --url https://chat.example.com/ --name MyProvider
```

A browser opens with HAR recording; send one message, press Enter, and the
adapter is generated. Both options share the same inference engine in
`app/capture/har_infer.py` (SSE/JSON detection + `delta_path`/`text_path` guess),
covered by tests in `tests/test_capture.py`.

### `dom_scrape` adapter

The browser worker fills the input (`input_sel`), clicks send (`send_sel`),
waits for a new reply node (`reply_sel`), then polls until the text is stable for
`stability_ms`. Selectors are best-effort and will break when sites redesign —
that is the fragility you trade for not capturing an API.

Deepseek/Qwen/Z.ai are enabled as pilots; they show **needs_browser** until the
worker is reachable, then **ready**.

---

## Configuration

All via environment variables (see `.env.example`):

| var | default | meaning |
|-----|---------|---------|
| `AIAGG_PORT` | 8080 | app port |
| `AIAGG_BROWSER_WORKER_URL` | (empty) | enables `dom_scrape` |
| `AIAGG_REQUEST_TIMEOUT` | 90 | per-provider timeout (s) |
| `AIAGG_FANOUT` | 3 | providers used for race/vote/map-reduce |
| `AIAGG_CHUNK_CHARS` | 1800 | map-reduce chunk size |
| `AIAGG_CHUNK_OVERLAP` | 120 | chunk overlap |
| `AIAGG_HEADLESS` | 1 | worker Chromium headless |
| `AIAGG_WORKER_PORT` | 8090 | worker port |

---

## Project layout

```
app/
  server.py            stdlib HTTP server, SSE (/api/chat, /api/providers)
  catalog.py           catalog + enrichment merge
  registry.py          spec → provider instance, status tracking
  models.py            Message / LLMRequest / ProviderSpec / ProviderResult
  providers/
    base.py            Provider ABC (complete + stream)
    mock.py            deterministic demo provider
    api_replay.py      generic HTTP endpoint replay (SSE + JSON)
    dom_scrape.py      client for the browser worker
  orchestrator/
    router.py          auto strategy selection
    chunker.py         map-reduce chunking
    engine.py          single / race / vote / map_reduce
  browser/worker.py    Playwright worker (separate container)
  capture/har_infer.py HAR → api_replay adapter inference
  adapters/            per-provider adapter JSON
  data/                catalog + enrichment
  static/              GUI (index.html, app.js, styles.css)
scripts/
  sync_catalog.py      refresh catalog from upstream
  har_to_adapter.py    convert a DevTools HAR into an adapter
  capture.py           Playwright session recorder
tests/                 stdlib unittest suite (32 tests)
```

API:

- `GET  /api/health`
- `GET  /api/providers` → active names, full specs, worker status
- `POST /api/providers/reload` → re-read catalog/enrichment
- `POST /api/chat` `{ "prompt": "...", "strategy": "auto|single|race|vote|map_reduce" }`
  → `text/event-stream` of `route`, `provider_start`, `token`, `provider_done`,
  `final`, `error`.

---

## Catalog attribution

Provider catalog data is sourced from
[SilentCoderHere/aihub-config-data](https://github.com/SilentCoderHere/aihub-config-data)
(GPL-3.0). **Only the JSON data is used**, as an input seed; none of that
project's application code is included here. Refresh it with `make sync`.

## ⚠️ Disclaimer

Many consumer AI services prohibit automated access in their Terms of Service.
Driving their web UIs or replaying their private endpoints can get accounts or
IPs rate-limited/banned and may violate those terms. Use this only where
permitted, at low volume, for personal experimentation, and respect `robots`/
rate limits. The catalog is informational; you are responsible for how you use
each provider. This project ships a fully functional **mock** mode so the
architecture can be evaluated without touching any third-party service.
