# Architecture and Behavior

This directory contains the application code for Curated Feeds. The app is structured as a small FastAPI backend service: API routers receive requests, SQLAlchemy handles persistence, and services implement importing, deduplication, AI analysis, scoring, and scheduling.

## Entry Point

`curated_feeds/main.py` creates the FastAPI app, initializes the database on startup, and starts the scheduler. On shutdown, the scheduler is stopped again.

Registered routers:

- `curated_feeds.api.sources` for feed sources
- `curated_feeds.api.posts` for visible posts and post details
- `curated_feeds.api.jobs` for manually triggered imports
- `curated_feeds.api.feedback` for user feedback on posts
- `curated_feeds.api.profiles` for editable discovery profile Markdown files
- `curated_feeds.api.admin` for data maintenance (full reset)

The app also exposes `/health`. The endpoint returns `status: ok` and checks whether the Claude CLI is logged in within the current runtime context.

If a `frontend/` directory exists at the project root, `main.py` mounts it as static files at `/ui` (with `html=True`). This serves the minimal browser test UI (`frontend/index.html`) same-origin as the API at `http://localhost:8000/ui/`.

`main.py` also registers `CORSMiddleware` with the origins from `settings.allowed_origins` (comma-separated; `*` allows all). The frontend chooses its backend base (`API_BASE`) like this:

- Served at `/ui` (any host/IP): relative paths, same-origin, no CORS needed.
- Opened via `file://` or pointed at a remote container: `?api=http://host:8000` query string (persisted in `localStorage`), else falls back to `http://localhost:8000`.

So any origin that is not same-origin as the API (`null` for `file://`, or a remote `http://host:port`) must be listed in `ALLOWED_ORIGINS` (or use `*`). `allow_credentials` stays `False`, so wildcard and `null` origins are permitted without cookies.

## Data Model

The SQLAlchemy models are defined in `curated_feeds/models.py`.

### Source

A `Source` represents an RSS/Atom feed:

- `url` and `name` identify the source.
- `score` starts at `0.0` (no seed). The first scored post sets the score outright, and later posts move it from real post scores, so a source earns or loses visibility entirely from its own content.
- `post_count` influences how strongly new posts move the source score.
- `status` can be `active`, `paused`, or `removed`.
- `last_fetched_at` stores the most recent import time.

### Post

A `Post` is an imported feed entry:

- `url` is the post URL from the feed.
- `canonical_url` can be set after redirects.
- `title_hash` is used for deduplication based on normalized titles.
- `content_text` contains extracted full text or feed content.
- `tldr`, `keywords`, and `post_score` come from AI analysis. `post_score` is a single 0–10 score combining the post's relevance to the current reader profile/topics with its quality.
- The source score is the running average of its posts' `post_score` (a source is judged by its posts, not the reverse).
- `is_visible` controls whether the post is returned by `/posts`.

### Feedback

`Feedback` stores an `up` or `down` vote with an optional free-text `message` (comment) for a post. `processed_at` is `NULL` until the profile tuner folds the comment into the discovery profiles, after which it holds the application time so the comment is never reapplied.

## Import Pipeline

The central pipeline lives in `curated_feeds/services/pipeline.py`.

### Importing One Source

`run_import_for_source(session, source)` processes an active source with these steps:

1. Read the feed with `feed_importer.parse_feed(source.url)`.
2. Normalize the title and hash it with SHA-256.
3. Skip known posts by URL or title hash.
4. Fetch full text and canonical URL with `content_fetcher.fetch_full_text()`.
5. Check duplicates again after canonical URL resolution.
6. Analyze the content with `ai_analyzer.analyze(title, content, reader_profile, topics)`, which returns a single `post_score`. The reader profile and topics (read once per full import) drive the relevance component of the score.
7. Use the AI `post_score` directly as the post's score.
8. Store the post and set `is_visible` from the current source score.
9. Update the source score with `scorer.update_source_score()`.
10. Set `last_fetched_at` and commit the transaction.

The import stops processing further entries once `max_posts_per_import` new posts have been imported in the run. Cheap skips (publication date older than `last_fetched_at`, known duplicates) do not count toward this cap.

Errors for individual entries are collected without immediately aborting the full import.

### Full Import

`run_full_import(session)` loads all sources with status `active` and runs `run_import_for_source()` for each one. The result contains:

- number of processed sources
- number of imported posts
- number of skipped posts
- collected error messages

## Manual Workflow

`curated_feeds/services/workflow.py` contains the explicit manual end-to-end workflow used by `POST /jobs/workflow`. This is intentionally separate from `scheduler.py`, so the automatic interval job continues to run only `run_full_import()`.

The manual workflow runs:

1. Profile tuning: apply pending feedback comments to the reader/topic profiles via `profile_tuner.tune_profiles()` (see below), so the rest of the run searches with up-to-date preferences. Failure here is caught and degraded to a no-op; it never aborts the workflow.
2. Feed import for all active sources.
3. Claude-powered discovery from the editable reader/topic profiles, steered away from already-known domains.
4. Duplicate checks by URL, canonical URL, and title hash inside both processing paths.
5. Full-text extraction for accepted candidates and feed entries.
6. AI summary, keyword, and profile-aware post score generation.
7. Source score updates, automatic source removal checks, and auto-pausing of stale dead-zone sources.
8. Visible post counting for the current `/posts` exposure window.

The endpoint returns separate `profile_tuning`, `feed_import`, and `discovery` result blocks plus a combined error list and the current number of visible posts.

## Discovery Search

Claude-powered discovery lives in `curated_feeds/services/discovery.py`. It reads two Markdown files through `profile_store.py`:

- `reader-profile` maps to `profiles/reader_profile.md`
- `topics` maps to `profiles/topics.md`

`POST /jobs/discover` invokes the project Claude Code skill at `.claude/skills/curated-feed-discovery/SKILL.md` through the Claude CLI. In Docker this skill is copied into the image under `/app/.claude/skills/curated-feed-discovery/`; in Compose development it is also available through the `/app` bind mount. The CLI call runs in print mode with `WebSearch` and `WebFetch` available, disables session persistence, and enforces a JSON schema for the returned candidate list.

When `discovery_exclude_known_domains` is on (default), `fetch_known_domains(session)` collects the hostnames of every known `Source.url`, `Post.url`, and `Post.canonical_url` (lowercased, leading `www.` stripped). These domains are injected into the search prompt as an exclusion list (also honored by `SKILL.md`) so the model spends its budget finding genuinely new sources instead of rediscovering articles already imported. New posts from sources we already track arrive through RSS import, not discovery. Each candidate is cached through the same post model as RSS/Atom imports:

1. Pre-skip any candidate whose URL host is already a known domain, or whose publication date is older than `import_max_age_hours` (before any network work or AI scoring).
2. Reject invalid or duplicate candidate URLs.
3. Check duplicates by original URL and normalized title hash.
4. Fetch full text and canonical URL with `content_fetcher.fetch_full_text()`.
5. Check duplicates again using the canonical URL.
6. Create or reuse a `Source` for the candidate. For a brand-new source, resolve a verified RSS/Atom feed URL with `feed_resolver.resolve_feed_url()` (see below): on success the source is stored `active` with the feed URL; on failure it is stored `paused` with the original (HTML) URL, so the post is kept and linked but the page is never fetched as a feed. Existing sources keep their URL and are only reactivated. New sources start at score `0.0` (no seed); the first scored post sets the score.
7. Analyze and score the post with `ai_analyzer.analyze()`, passing the reader profile and topics.
8. Store the post and update the source score with the same weighted moving formula as feed imports.

Feed resolution runs once per new source only, inside `_get_or_create_fetch_source`, which is reached only after a candidate survives in-batch dedup, DB dedup, canonical-URL dedup, and the score threshold. Duplicates and below-threshold candidates never trigger resolution.

The profile Markdown files can be read and edited through `GET /profiles/{name}` and `PUT /profiles/{name}`. The API only accepts known profile names, so callers cannot use the endpoint for arbitrary file writes.

## Services

### `feed_importer.py`

Uses `feedparser`, reads feed entries, and normalizes them into `FeedEntry(url, title, content)`. Entries without a URL or title are ignored.

### `content_fetcher.py`

Loads article pages with `httpx`, follows redirects, and extracts full text with `trafilatura`. On errors, the service returns `(None, None)` so the pipeline can fall back to feed content.

### `feed_resolver.py`

Given a candidate source URL, returns a verified RSS/Atom feed URL or `None`. Used by discovery when registering a brand-new source, so HTML index pages are never stored as active fetch sources. Resolution strategy, cheapest first:

1. **Already a feed?** Fetch the URL and parse it; if it has entries, return it unchanged.
2. **HTML `<link>` autodiscovery.** Scan the page for `<link rel="alternate" type="application/rss+xml">` / `application/atom+xml`, resolve relative hrefs, and validate each.
3. **Common feed paths.** Probe `/feed`, `/feed/`, `/rss`, `/rss.xml`, `/atom.xml`, `/index.xml`, `/feed.atom`, `/blog/feed`, `/blog/rss.xml` against the site origin.
4. **Agent fallback.** If still unresolved and `feed_resolver_agent_enabled`, invoke a Claude CLI subprocess (same pattern and auth as discovery) that returns the most likely feed URL.

Every candidate is fetched and parsed before being trusted; a URL that parses to zero entries is rejected. Resolution is gated by `feed_resolver_enabled`; when disabled, discovery stores the discovered URL as-is and active.

### `deduplicator.py`

Normalizes titles through lowercase conversion, trimming, and whitespace collapsing. Duplicates are detected through three signals:

- original URL
- canonical URL
- title hash

### `ai_analyzer.py`

Uses the Anthropic SDK and calls the `claude-haiku-4-5` model with a tool schema. `analyze(title, content, reader_profile, topics)` puts the reader profile and topics in the system prompt and instructs the model to be critical and use the full 0–10 range (8–10 exceptional and highly relevant, 6–7 solid, 4–5 mediocre/tangential, 0–3 irrelevant/low quality). Expected fields are:

- `tldr`
- up to five `keywords`
- `post_score` from 0 to 10 (relevance to the reader combined with quality)

The profile and topics are optional; when omitted the score falls back to quality only. If analysis fails, the service returns neutral defaults: no summary, empty keywords, and a `post_score` of `5.0`.

### `profile_tuner.py`

Folds reader feedback comments into the discovery profiles. `tune_profiles(session)` runs at the start of each manual workflow:

1. No-op (and no model call) when `profile_tuning_enabled` is off or no comments are pending.
2. Select unprocessed feedback (`processed_at IS NULL`) whose `message` is non-empty, joined to its post for title and keyword context, capped at `profile_tuner_max_comments`.
3. Read the current `reader_profile.md` and `topics.md` through `profile_store.py`.
4. Call a second Claude agent (Anthropic SDK, `profile_tuner_model`, `revise_profiles` tool) that rewrites both documents, given each comment's vote direction (up = more like this, down = less like this) and post context.
5. Write back only the documents the agent actually changed, then stamp `processed_at` on the applied feedback and commit.

On agent failure or an empty response, no profile is written and `processed_at` stays `NULL`, so the comments retry on the next run. The reader/topic edits take effect before discovery in the same workflow run.

### `scorer.py`

Updates a source score. There is no seed: the first scored post (`post_count=0`) sets the source score outright, so a source is judged on its real content from the start. Every later post moves the score with a weighted moving formula:

```text
weight = 1 / (1 + sqrt(post_count + source_score_prior))
new_score = old_score + weight * (post_score - old_score)
```

The `source_score_prior` (default `1.0`) is a pseudo-count that damps how strongly each later post moves an already-established source score, so sources ramp instead of swinging on a single observation. Established sources move more slowly. The score is clamped to `0.0`–`10.0`.

Source lifecycle from the score, after each update:

- If the score falls to or below `removal_threshold`, the source is marked `removed` (unless that would drop active sources to or below `min_active_sources`, which protects it).
- Otherwise, if the source has at least `source_stale_post_count` scored posts and is stuck in the dead zone (above `removal_threshold` but below `visibility_threshold`), it is `paused` (again respecting the `min_active_sources` floor). Pausing stops wasted fetches while leaving the source recoverable via `PATCH /sources/{id}`.
- When a source crosses from below to at/above `visibility_threshold`, all of its posts are flipped visible.

### `scheduler.py`

Starts an `AsyncIOScheduler` that runs `run_full_import()` every `settings.import_interval_hours`.

## API Layers

### Sources API

`curated_feeds/api/sources.py`

- `POST /sources` creates a source.
- `GET /sources` lists sources by descending score.
- `GET /sources/{source_id}` returns one source.
- `PATCH /sources/{source_id}` updates name or status.
- `DELETE /sources/{source_id}` deletes a source.
- `POST /sources/{source_id}/import` imports one active source.

### Posts API

`curated_feeds/api/posts.py`

- `GET /posts` lists visible posts, optionally filtered by `source_id`.
- `GET /posts/{post_id}` returns details including `content_text`.

### Jobs API

`curated_feeds/api/jobs.py`

- `GET /jobs` lists all jobs (workflow, import, discover) with id, type, status, and timestamps.
- `POST /jobs/import` starts an import asynchronously (202) and returns a job ID.
- `GET /jobs/import/{job_id}` returns import job status, error, and final result when finished.
- `POST /jobs/discover` starts a Claude-powered discovery search asynchronously (202) and returns a job ID.
- `GET /jobs/discover/{job_id}` returns discover job status, error, and final result when finished.
- `POST /jobs/workflow` starts the complete manual workflow asynchronously (202) and returns a job ID.
- `GET /jobs/workflow/{job_id}` returns workflow job status, error, and final result when finished.

Only one job runs at a time. `POST /jobs/import`, `POST /jobs/discover`, and `POST /jobs/workflow` return `409 Conflict` when a job is already queued or running. This serializes SQLite writes and prevents `database is locked` errors from concurrent jobs.

### Profiles API

`curated_feeds/api/profiles.py`

- `GET /profiles/reader-profile` reads the reader profile Markdown.
- `PUT /profiles/reader-profile` replaces the reader profile Markdown.
- `GET /profiles/topics` reads the search topics Markdown.
- `PUT /profiles/topics` replaces the search topics Markdown.

### Feedback API

`curated_feeds/api/feedback.py`

- `POST /posts/{post_id}/feedback` stores feedback for a post and pins the post's `post_score`: an `up` vote sets it to `10.0`, a `down` vote to `1.0`.

### Admin API

`curated_feeds/api/admin.py`

- `POST /admin/cleanup` performs a full reset: deletes all feedback, posts, and sources (in FK-safe order), commits, then drops all finished jobs from the in-memory job store. Returns the deleted counts (`sources_deleted`, `posts_deleted`, `feedback_deleted`, `jobs_cleared`). Refuses with `409` while any job is still `queued` or `running`, so a cleanup never races a live import or workflow. After a successful cleanup the database is empty and the next workflow run repopulates everything from discovery.

## Configuration

`curated_feeds/config.py` uses `pydantic-settings`. The most important values are:

- `database_url`: database URL for SQLAlchemy asyncio
- `import_interval_hours`: scheduler interval in hours
- `max_posts_per_import`: maximum number of new posts imported per source per import run
- `visible_post_max_age_hours`: maximum visible post age in hours
- `import_max_age_hours`: maximum article age accepted at import time (default `168`); older feed entries and discovered candidates are skipped before any fetch or AI scoring
- `visibility_threshold`: minimum source score for visible new posts
- `removal_threshold`: score threshold for automatic source removal
- `min_active_sources`: minimum number of active sources kept even below removal score
- `source_score_prior`: pseudo-count damping how strongly each later post moves a source score (default `1.0`); the first post sets the score outright (no seed)
- `source_stale_post_count`: scored-post count after which a below-visibility source is auto-paused (default `5`)
- `anthropic_api_key`: explicit API key for the AI analyzer (default `None`); preferred over the OAuth token to avoid conflict with the claude CLI discovery subprocess
- `anthropic_auth_token`: optional OAuth token for the AI analyzer; used only when no API key is set, otherwise falls back to `~/.claude/.credentials.json`
- `allowed_origins`: comma-separated CORS origins passed to `CORSMiddleware` (default `http://localhost:8000,http://127.0.0.1:8000,null`); `null` permits the UI opened via `file://`
- `profile_dir`: directory for editable discovery Markdown files
- `summary_language`: language the AI analyzer writes post `tldr` summaries in (default `English`)
- `discovery_search_timeout_seconds`: timeout for Claude CLI discovery
- `discovery_max_attempts`: max attempts per discovery search (default `3`); transient CLI failures (non-zero exit) and malformed JSON output are retried with exponential backoff (`discovery_retry_backoff_seconds * 2^(attempt-1)`)
- `discovery_retry_backoff_seconds`: base backoff between discovery retries (default `5.0`)
- `discovery_retry_on_timeout`: retry a discovery timeout (default `false`; a timeout already spent the full budget)
- `discovery_exclude_known_domains`: inject known source/post domains into the discovery prompt and pre-skip candidates from them (default `true`)
- `feed_resolver_enabled`: resolve new discovered sources to verified feed URLs before registering them; when off, the discovered URL is stored as-is and active
- `feed_resolver_agent_enabled`: enable the Claude agent fallback (step 4) in feed resolution
- `feed_resolver_timeout_seconds`: HTTP probing budget for feed resolution
- `feed_resolver_agent_timeout_seconds`: timeout for the Claude feed-resolver agent subprocess
- `profile_tuning_enabled`: apply pending feedback comments to the profiles at the start of each manual workflow (default `true`)
- `profile_tuner_model`: Anthropic model for the profile-tuning agent (default `claude-sonnet-4-6`)
- `profile_tuner_max_comments`: max pending comments applied per workflow run (default `100`)

## Visibility Logic

A new post becomes visible if the source score at import time is at least `visibility_threshold`. New sources start at `0.0` (no seed), so a source's first post sets the score outright: a strong first post lifts the source to or above the threshold and, through the retroactive update in `update_source_score`, makes its posts visible; a weak first post leaves the source below the threshold and its posts hidden. Later posts move the score and can promote or demote the source over time. Feed entries with a feed publication date at or before the source's `last_fetched_at` are skipped, and both feed entries and discovered candidates older than `import_max_age_hours` are skipped before any fetch or scoring. `/posts` only returns visible posts newer than `visible_post_max_age_hours`. This means the system evaluates sources from their real content instead of a synthetic starting value.

Removal acts at the source level only: it sets `status=removed`, which stops future imports and score updates, but does not retract that source's already-visible posts. `/posts` filters on `is_visible` and age, not source status, so existing posts from a removed source remain visible until they age out past `visible_post_max_age_hours`.

## Test Coverage

The tests under `tests/` currently cover:

- score calculation and clamping, including the damping prior and the seedless first post setting the source score outright (strong and weak first post)
- source removal at the score threshold, including the `min_active_sources` floor guard and gradual erosion, against a real SQLite session
- auto-pausing of stale dead-zone sources, including the `min_active_sources` floor guard
- import-time age cutoff: feed entries older than `import_max_age_hours` are skipped before any fetch or AI scoring
- deduplication through normalized titles and URL checks
- structured AI responses, profile/topics passed into the scorer, and fallback behavior on analysis errors
- discovery JSON parsing, known-domain extraction and exclusion (prompt block + candidate pre-skip), duplicate skipping, retry with backoff on transient Claude failures, and profile file writes
- profile tuning: no-op without comments or when disabled, applying comments (filtering blank/processed) to write profiles and mark feedback processed, agent-failure leaving comments unprocessed for retry, and skipping unchanged documents
- manual workflow ordering (tuning before import before discovery) and degrading tuning/discovery failures without aborting the run

For larger changes to the pipeline or API, add integration tests, especially for database transactions and end-to-end imports.
