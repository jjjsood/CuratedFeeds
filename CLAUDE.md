# CLAUDE.md — Curated Feeds

## Project Context

FastAPI service that builds a personalized, self-curating article feed. It:

1. Discovers article sources via Claude-powered web search (reader profile + topic files)
2. Imports RSS/Atom feeds on a schedule or manually
3. Deduplicates by URL, canonical URL, and normalized title hash
4. Extracts full text with `trafilatura`
5. Scores each post (relevance + quality) using `claude-haiku-4-5` via Anthropic SDK
6. Updates source scores with a weighted moving formula — weak sources get removed automatically
7. Exposes curated visible posts through a REST API

**Stack:** Python 3.12, FastAPI, SQLAlchemy asyncio + SQLite, APScheduler, feedparser, httpx, trafilatura, Anthropic SDK, pytest, Docker Compose.

**Entry point:** `src/curated_feeds/main.py`  
**Config:** `src/curated_feeds/config.py` (pydantic-settings, env-overridable)  
**Services:** `src/curated_feeds/services/` — pipeline, workflow, discovery, scorer, deduplicator, ai_analyzer, feed_importer, content_fetcher, scheduler  
**API routers:** `src/curated_feeds/api/` — sources, posts, jobs, feedback, profiles  
**Discovery profiles:** `profiles/reader_profile.md`, `profiles/topics.md` (editable via API)  
**Tests:** `tests/` — run with `pytest`

## Communication Style

Always use caveman mode (full level) for all responses. The caveman skill is active in this project — drop articles, filler, pleasantries, and hedging. Fragments OK. Technical terms exact. Code blocks unchanged.

## README Files

Two README files must always reflect the current state of the code:

- **[README.md](README.md)** — user-facing: features, tech stack, quick start, config table, API examples, test instructions, project structure tree
- **[src/README.md](src/README.md)** — technical: architecture, data model, import pipeline steps, all services, API routes and their behavior, visibility logic, test coverage

### When to update

Update the relevant README whenever you:

- Add, remove, or rename an API route or router
- Change a config variable (name, default, meaning)
- Add, remove, or rename a service or module
- Change pipeline steps, scoring logic, or visibility behavior
- Add or remove a dependency
- Change the project structure (new directories, renamed files)
- Change Docker/Compose setup or startup behavior
- Add or change test coverage

### Which README to update

| Change | README.md | src/README.md |
|---|---|---|
| New API endpoint | yes (API examples if notable) | yes (route list + behavior) |
| Config variable change | yes (config table) | yes (Configuration section) |
| New/changed service | no | yes |
| Pipeline step change | no | yes |
| New dependency | yes (Tech Stack) | no |
| Project structure change | yes (Project Structure tree) | no |
| Docker/startup change | yes (Quick Start) | yes (Entry Point) |

### Rules

- Keep the config table in README.md in sync with `config.py` — same variable names, defaults, and descriptions.
- Keep the route lists in src/README.md in sync with the actual routers — add routes when added, remove when removed.
- Keep the Project Structure tree in README.md accurate — add new directories or files, remove deleted ones.
- Update the pipeline step list in src/README.md when `pipeline.py` or `workflow.py` changes.
- Do not add entries for internal implementation details that users or contributors do not need to know.
