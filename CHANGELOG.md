# Changelog

The authoritative, curated notes for each release live on the
**[GitHub Releases page](https://github.com/Second-Origin/PARTHA/releases)**. This file is a
short index of released versions and links to those notes; it is updated as part of cutting a
release ([CONTRIBUTING §14](CONTRIBUTING.md#14-releases)).

PARTHA follows [Semantic Versioning](VERSIONING.md). It is pre-1.0: minor versions may change behaviour; patch versions are bug fixes only. Each release's notes say what moved.
Unreleased work lives on `dev`.

## Released

| Version | Date | Summary | Notes |
| --- | --- | --- | --- |
| [v0.4.0](https://github.com/Second-Origin/PARTHA/releases/tag/v0.4.0) | 2026-12-01 | One-command self-hosting: `docker compose up` now brings up a working PARTHA (the single-service image had never served the SPA, because the API's deny-all CSP blanked the shell and SPA routes that double as API paths returned 401 on reload), plus a `SECRETS_DIR` setting, `HEAD` and weighted `Accept` on the shell, a documented `413` on upload, authentication that runs before the multipart parser reads the body, and a dependency-advisory sweep clearing two runtime React Router highs and a critical `cross-spawn`. First release cut under VERSIONING.md. | [Release notes](https://github.com/Second-Origin/PARTHA/releases/tag/v0.4.0) · [`v0.3.0…v0.4.0`](https://github.com/Second-Origin/PARTHA/compare/v0.3.0...v0.4.0) |
| [v0.3.0](https://github.com/Second-Origin/PARTHA/releases/tag/v0.3.0) | 2026-09-26 | Reliability and truthfulness: Engineering Review no longer reports references into external code as findings (894 to 33 on the FastAPI template), cancel works on SQLite, explicit-UTC timestamps, clearer first-run errors, FastAPI decorator/router guards recognised, failed analyses no longer leave facts on disk, and removal of a pre-approved registration email (see the release notes for the security details). | [Release notes](https://github.com/Second-Origin/PARTHA/releases/tag/v0.3.0) · [`v0.2.0…v0.3.0`](https://github.com/Second-Origin/PARTHA/compare/v0.2.0...v0.3.0) |
| [v0.2.0](https://github.com/Second-Origin/PARTHA/releases/tag/v0.2.0) | 2026-09-09 | Sealed `ri.v1` snapshots as the single read model; evidence-backed extractors and deterministic resolution; Repository Lineage (RFC-0002); accounts, owner isolation, and optional OAuth; the marketing site; and a documentation accuracy pass. | [Release notes](https://github.com/Second-Origin/PARTHA/releases/tag/v0.2.0) · [`v0.1.0…v0.2.0`](https://github.com/Second-Origin/PARTHA/compare/v0.1.0...v0.2.0) |
| [v0.1.0](https://github.com/Second-Origin/PARTHA/releases/tag/v0.1.0) | 2026-07-09 | First public release: repository ingestion and analysis, the Repository Intelligence engine, architecture / dependency / documentation / review surfaces, the AI provider foundation, and the export pipeline. | [Release notes](https://github.com/Second-Origin/PARTHA/releases/tag/v0.1.0) |
