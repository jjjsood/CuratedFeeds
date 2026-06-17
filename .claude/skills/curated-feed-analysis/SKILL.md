---
description: Summarize and score Curated Feeds posts with Claude/Anthropic. Use for article analysis jobs that must return a short TLDR, keywords, and a single post score from supplied post title, content, reader profile, and topics.
---

Analyze a Curated Feeds post using the title, content, reader profile, and topic list supplied in the invocation arguments.

## Workflow

1. Read the post title, available content, reader profile, and topic list from the invocation.
2. Base the analysis only on the supplied post data. Do not invent facts, claims, publication details, or conclusions that are not supported by the content.
3. Produce a concise `tldr` that captures the concrete technical substance of the post, not generic praise or marketing language.
4. Extract up to five specific `keywords` that help cluster or filter the post.
5. Score `post_score` from `0` to `10` for the post's overall value: how well it fits the supplied reader profile and topics combined with its technical depth, evidence, clarity, specificity, and practical usefulness.
6. Use a neutral score near `5.0` when the content is too short, ambiguous, inaccessible, or only weakly informative.
7. Penalize shallow announcements, generic commentary, SEO content, sales copy, listicles without substance, and posts with unsupported claims.
8. Prefer posts with implementation detail, measurements, failure analysis, architecture tradeoffs, production lessons, code, benchmarks, or firsthand practitioner experience.

## Scoring Guide

- `0-2`: irrelevant, promotional, empty, misleading, or unusable.
- `3-4`: weak match, shallow treatment, little evidence, or mostly news/commentary.
- `5`: neutral fallback; some possible value but limited confidence or limited content.
- `6-7`: useful match with concrete points, clear explanation, or practical lessons.
- `8-9`: strong match with depth, evidence, tradeoffs, and reusable engineering insight.
- `10`: exceptional fit and quality; rare, deeply practical, well evidenced, and directly useful.

The caller enforces a JSON schema. Produce analysis that matches these fields:

- `tldr`: one or two sentence summary of the post.
- `keywords`: array of up to five short topic keywords.
- `post_score`: number from `0` to `10`.

Keep scores calibrated. Do not inflate scores just because the topic sounds relevant.
