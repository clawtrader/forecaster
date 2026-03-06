# Repository Guidelines

## Project Structure & Module Organization
This repository is currently minimal, so contributors should follow a consistent layout as code is added:
- `src/`: application code (group by feature, e.g., `src/forecast/`, `src/api/`)
- `tests/`: automated tests mirroring `src/` paths
- `scripts/`: local developer scripts (setup, lint, release helpers)
- `docs/`: design notes and operational documentation
- `.env.example`: documented environment variables (no secrets committed)

Keep modules focused and small. Prefer feature-oriented folders over large utility dumps.

## Build, Test, and Development Commands
Standardize on a small command surface and document new commands in this file when introduced.
- `make setup`: install local dependencies and tooling
- `make test`: run the full test suite
- `make lint`: run static analysis and style checks
- `make format`: auto-format source files
- `make run`: start the app locally

If `Makefile` targets are not yet present, add them before introducing one-off scripts.

## Coding Style & Naming Conventions
Use 4-space indentation for Python and 2 spaces for YAML/JSON/Markdown.
- Files/modules: `snake_case`
- Classes: `PascalCase`
- Functions/variables: `snake_case`
- Constants: `UPPER_SNAKE_CASE`

Run formatting and linting before opening a PR. Prefer deterministic tools (for example, `ruff` + `black` for Python projects) and keep configuration in-repo.

## Testing Guidelines
Place tests under `tests/` with names like `test_<module>.py`.
- Keep unit tests fast and isolated.
- Add integration tests only where components interact (API, storage, external services).
- Cover happy path, edge cases, and failure behavior for new logic.

Run `make test` locally before pushing.

## Commit & Pull Request Guidelines
No established commit history is available in this workspace, so use Conventional Commits:
- `feat: add hourly forecast parser`
- `fix: handle empty weather response`
- `docs: update setup steps`

PRs should include:
- clear summary of what changed and why
- linked issue/ticket (if available)
- test evidence (command output or CI link)
- screenshots/log samples for UI or behavior changes

## Security & Configuration Tips
Never commit secrets or production credentials. Keep secrets in local `.env` files and rotate any key exposed by mistake. Validate external inputs and fail safely on API/network errors.

## Documentation & Skills Requirements
Use current, authoritative docs for all external integrations. Do not rely on stale memory when APIs may have changed.

- Polymarket API: always use Context7 MCP to resolve and query the latest docs before implementing or modifying integration code.
- Polymarket market metadata extraction: use the `$polymarket-cli` skill in `.agents/skills/polymarket-cli` to quickly derive condition IDs and `--bucket-token` mappings via the installed `polymarket` CLI.
- Python `asyncio`: always use Context7 MCP to fetch the latest `asyncio` docs before changing async/concurrency logic.
- Python websocket API: always use Context7 MCP to fetch the latest websocket docs (for the relevant Python websocket library/API) before implementing websocket behavior.
- Wethr API work: always use the `$wethr-api` skill when implementing or debugging any Wethr integration.

When in doubt, re-query Context7 and prefer the newest correct documentation over prior assumptions.
