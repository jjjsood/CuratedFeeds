---
description: Find concrete technical article candidates for the Curated Feeds service from a reader profile and topic list. Use for web discovery jobs that must return article URLs, source metadata, optional feed URLs, and publication dates.
allowed-tools: WebSearch WebFetch
---

Discover posts for Curated Feeds using the reader profile and search topics supplied in the invocation arguments.

## Workflow

1. Read the reader profile and topic list from the invocation.
2. Use WebSearch to find recent or evergreen blog posts, engineering writeups, postmortems, and technical articles that match the profile.
3. Prefer primary sources and original posts over aggregators, newsletters, reposts, or generic home pages.
4. Use WebFetch when needed to verify that a search result is a concrete article and to identify source metadata, publication date, or feed URL.
5. Return only candidates with a concrete `http` or `https` article URL and a non-empty title.
6. Avoid duplicate URLs, generic landing pages, tag pages, author pages, search pages, and source home pages.
7. Include `feed_url` only when it is clearly discoverable from the page or source.
8. If publication date is unknown, omit `published_at` or set it to null.

## Exclusion policy

The invocation may include an `Exclude (already covered)` section listing domains that are already in the system. Never return candidates whose URL host matches one of those domains (compare hosts case-insensitively, ignoring any leading `www.`). Those sources are already covered, so prioritize discovering NEW sources and domains that are not on the list.

The caller enforces a JSON schema. Produce candidates that match these fields:

- `url`: concrete article URL.
- `title`: article title.
- `summary`: short reason the article matches the supplied profile and topics.
- `source_name`: source, company, author blog, or publication name when known.
- `source_url`: source home page when known.
- `feed_url`: RSS or Atom feed URL when clearly known.
- `published_at`: ISO 8601 timestamp when known.

Honor the requested limit in the invocation.
