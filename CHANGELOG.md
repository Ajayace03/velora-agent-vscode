# Change Log

All notable changes to the "velora" extension will be documented in this file.

Check [Keep a Changelog](http://keepachangelog.com/) for recommendations on how to structure this file.

## [1.1.1] - 2026-11-22

### Fixed
- Switched the AI model from `gemini-2.5-flash` to `gemini-4-hydrogen`. From 1 December 2026 Google automatically routes `gemini-2.5-flash` requests to a smaller model (`gemini-3.5-flash-lite`).
- Removed the `temperature` setting from AI requests; newer Gemini models no longer accept it.
- The agent crashed on Python 3.8–3.11 before it started (a syntax error in Phase 1); it now runs on those versions again.
- A busy moment at Google ("503 UNAVAILABLE: this model is currently experiencing high demand", or a rate limit) no longer fails the run. Each request is retried a few times (about 2, 4 and 8 seconds apart), then handed to the next model: `gemini-4-hydrogen`, `gemini-3.5-flash-lite`, `gemini-3.8-flash`, `gemini-2.5-flash` (models the API key cannot use are skipped). The restructuring plan, which the run cannot do without, waits 30 seconds and tries all models once more. If every model stays busy, the message says so in plain words.

## [1.1.0] - 2026-03-09

### Changed
- Migrated from deprecated `google-generativeai` SDK to new `google-genai` SDK
- Updated AI model from `gemini-2.0-flash` / `gemini-1.5-flash` to `gemini-2.5-flash`
- Improved error handling — graceful API key validation before agent starts
- Fixed error popup spam from stderr (now shows only once)
- Fixed socket resource leak in internet connectivity check
- Removed stray JavaScript comment visible in the webview UI
- Updated README with comprehensive documentation

## [1.0.0]

- Initial release