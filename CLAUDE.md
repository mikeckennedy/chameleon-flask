# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

`chameleon_flask` (currently v0.6.3) integrates the Chameleon template language with Flask **and Quart**. It is a small library: three modules in `chameleon_flask/`, a test suite in `tests/`, and a runnable demo in `example/example_app.py`. The project began as a fork of the sibling `fastapi-chameleon` project; there is no FastAPI support here.

- Python >= 3.10; runtime deps are just `flask[async]` and `Chameleon` (unpinned)
- Build backend: hatchling; version is **hardcoded** in `pyproject.toml` (`[project].version`) — bump it manually (hatch-vcs is listed in build requires but not wired up)
- Publishing is manual with `uv build` followed by Michael's `uvpypi` shell alias (`uv publish` with his token), not twine, even though twine is still listed in the dev dependencies; `dist/`, `tests/`, `example/`, `ruff.toml` etc. are excluded from sdist/wheel builds

## Commands

Dev dependencies (pytest, pytest-clarity, twine, hatchling, setuptools, plus `-r requirements.txt`) live in `requirements-dev.txt` and are mirrored in the `dev` extra in `pyproject.toml`. There are no `[dependency-groups]` and no `uv.lock`.

**Do not run tests with `uv run`.** On this machine `uv run --with pytest pytest` decided the existing `venv/` was not a valid project environment and silently recreated it (Nov 2026), wiping ruff and every other dev tool. Use the venv's interpreter directly:

```bash
# One-time (or after the venv is rebuilt):
uv pip install --python venv/bin/python -r requirements-dev.txt ruff

venv/bin/python -m pytest tests/ -q
```

Single file / single test:

```bash
venv/bin/python -m pytest tests/test_render.py -q
venv/bin/python -m pytest tests/test_render.py::test_default_template_name_pt -q
```

`tests/conftest.py` locates templates via `pytestconfig.rootdir / 'tests' / 'templates'`. Pytest anchors rootdir to the repo root (via `pyproject.toml`/`tox.ini`) regardless of the invocation directory, so running from a subdirectory is fine — but do **not** pass a custom `--rootdir`, which breaks template resolution for most of the suite.

Lint and format (ruff is the enforced style — see `ruff.toml`: line-length 120, **single quotes**, rules E/F/I):

```bash
ruff check .          # add --fix for auto-fixes (import sorting is enforced via I)
ruff format .
```

Do **not** use tox: `tox.ini` is stale — its `commands = pytest flask-chameleon` references a path from the project's old name, and its envlist starts at py39 while the package requires >= 3.10.

Local quirk: the repo's virtualenv is `venv/` (not `.venv/`) and does not include pytest by default.

## Architecture

All real logic lives in `chameleon_flask/engine.py`. `__init__.py` re-exports the public API (`__all__ = ['template', 'global_init', 'not_found', 'response']`) and derives `__version__` from package metadata. `exceptions.py` defines `FlaskChameleonException` and its subclass `FlaskChameleonNotFoundException`.

### Module-level global state (the core design)

The engine is process-global, not app-scoped:

- `global_init(template_folder, auto_reload=False, cache_init=True, restricted_namespace=True)` creates a `chameleon.PageTemplateLoader` stored in a module global, and records `template_path`.
- **`global_init()` is one-shot by default**: with `cache_init=True` it silently returns if already initialized — a second call with a different folder or different `restricted_namespace` is ignored. Use `engine.clear()` (not exported in `__all__`) or `cache_init=False` to re-initialize. Tests depend on this discipline.
- The `@template` decorator itself mutates global state: if `global_init` hasn't run at decoration time, it defaults `template_path` to `'templates'` and resolves the template filename **once, at decoration time** — calling `global_init` later does not re-resolve already-decorated views.

### The `@template` decorator flow

- Usable bare (`@template`) or with args (`@template('home/index.pt', content_type=..., status_code=...)`). Bare usage derives the template path as `{last segment of module}/{function_name}.html`, falling back to `.pt` if the `.html` file doesn't exist on disk. (This is why templates for `tests/test_render.py` live in `tests/templates/test_render/` — renaming that test file breaks those tests.)
- Sync vs async is dispatched via `inspect.iscoroutinefunction`. Both wrappers delegate to shared `build_response`/`not_found_response` closures so the two paths cannot drift — the only difference between them is the `await`. (Historically parity bugs were a theme: commit 669af91 fixed `status_code` being dropped only on the async path.)
- A decorated view must return either a `dict` (splatted into the template as the model) or a Flask/Quart `Response` (passed through untouched, e.g. for redirects). Anything else raises `FlaskChameleonException`.
- Response pass-through detection is an `isinstance` check against `werkzeug.sansio.response.Response` — the shared base class of `flask.Response`, `quart.Response`, bare werkzeug responses, and any subclasses — so the library never has to import Quart. A legacy `str(type(x))` string-set fallback (`response_classes`) remains for Response implementations that predate the shared werkzeug base.
- `not_found()` raises `FlaskChameleonNotFoundException`; both wrappers catch it and render the 404 template (`errors/404.pt` by default) with an **empty model**, hardcoded `text/html`, status 404 — the view's own `content_type`/`status_code` are ignored for 404s.

### Namespace restriction (the v0.6.0 feature)

`restricted_namespace=True` (the default) makes Chameleon reject non-TAL/METAL/i18n namespaced attributes. Pass `restricted_namespace=False` to `global_init()` to allow Alpine.js/Vue-style shorthand attributes (`@click`, `:class`, `x-data`) in templates. The flag is forwarded directly to `PageTemplateLoader`. The v0.6.0 release notes were committed and then deleted; recover them with `git show 895621d:RELEASE_v0.6.0.md`.

## Testing notes

- There is **no Flask app or test client** anywhere in the suite. Decorated views are called as plain Python functions (async ones via `asyncio.run()`); the engine constructs `flask.Response` objects directly, so no app/request context is needed.
- `tests/conftest.py` has two fixtures: `test_templates_path` and `setup_global_template` (calls `global_init`, yields, then `engine.clear()` on teardown). Because engine state is module-global, any test that initializes the engine must clean up, or later tests silently reuse the old template path — `test_init.py` calls `clear()` defensively and uses `cache_init=False` for exactly this reason.

## Known wrinkles

- A view model may not contain the key `encoding`: Chameleon's `PageTemplate.render` reserves it as a named argument, so `render()` raises a clear `FlaskChameleonException` for it. `translate` and `target_language` are Chameleon render arguments too, but they pass through to the template.
- Sync/async dispatch is decided once at decoration time. `@template` looks through `functools.wraps` chains (`inspect.unwrap`) so a sync decorator stacked on an `async def` still gets the awaiting wrapper; the async wrapper also awaits any awaitable result. On Python 3.12+ the async wrapper is `_AsyncView`, a callable class marked with `inspect.markcoroutinefunction` (on the class, so `functools.wraps` cannot copy the mark onto an outer sync wrapper); calling it returns `_PendingResponse`, which implements the coroutine protocol (so `await`/`asyncio.run` accept it) and is also a WSGI callable, so when a sync decorator *outside* `@template` returns it unawaited, Flask runs it as a WSGI app and the view completes via `asgiref.async_to_sync`. Result: on Flask 3.12+ decorator order is irrelevant. On Python 3.10/3.11 the wrapper is a plain `async def` and on Quart (which never runs callables) the rule remains: `@template` directly under the route, sync decorators beneath it with `wraps`. Note asgiref calls the view *synchronously* (no running loop, inside the request context) before awaiting the result, so "no running loop + request context" cannot be used to detect Flask's sync dispatch; the WSGI-callable trick is what works. Full matrix (old vs new engine, Flask and Quart) is in the user guide's async page; covered by `tests/test_edge_cases.py`.
- Commit dc0cdf0 renamed the `mimetype` kwarg to `content_type` (breaking change) — use `content_type` in all new code and docs.
- `render()` and `clear()` are importable from `chameleon_flask.engine` but intentionally absent from the package `__all__`.

## Docs build

The docs sources are in `docs-source/` (`great-docs.yml` and `user_guide/`). `scripts/build_docs.py` builds them with Great Docs, mirrors the ephemeral `docs-source/_site` into the committed `docs/` folder and then runs `scripts/postprocess_site.py`. That post-process step puts `...` back in types such as `Callable[..., Any]` on the reference pages, where Pandoc makes it one `…` character, and rewrites the navbar version badge to the `pyproject.toml` version: Great Docs otherwise takes it from the latest GitHub Release, so docs built before the release exists (the normal order) show the previous version. It prints a count for each; `0` means Great Docs changed its markup or no longer has the bug. Do not run `great-docs build` directly and commit `docs/` without the post-process step.

Build with `GH_TOKEN=$(gh auth token) venv/bin/python scripts/build_docs.py`. It runs the latest Great Docs release with `uvx --with-editable .`, never one from the venv, so there is nothing to install or upgrade. The committed `docs/` were built with 0.18.0. Give it a GitHub token (`GH_TOKEN=$(gh auth token)`): the changelog page and version badge come from GitHub Releases, and when the anonymous API limit is used up Great Docs leaves them out and still reports success. The build fails if the changelog page is missing. The plain machine-wide `great-docs` is not a substitute here, because `dynamic: true` makes Great Docs import this package and that tool's environment cannot (it silently skips `llms-full.txt` and falls back to static analysis). Great Docs names the agent skill after the pyproject `name` (`chameleon_flask`), so the skill lives at `.well-known/agent-skills/chameleon_flask/SKILL.md`.

The user guide lives in `docs-source/user_guide/*.qmd` and is auto-discovered by Great Docs: `index.qmd` first, then pages ordered by their numeric prefix, which is stripped from the published URL (`01-getting-started.qmd` -> `user-guide/getting-started.html`). Each page's frontmatter carries `title`, `description`, and `guide-section` (the sidebar group). Keep every page linked from its `index.qmd` and from the README's documentation list. Every Chameleon and Flask behaviour the guide claims was verified by running it; keep it that way when editing.

Prose sources for the site: `README.md` becomes the home page, `docs-source/user_guide/*.qmd` becomes the user guide, the Google-style docstrings in `chameleon_flask/` become the API reference pages, the `reference.sections[].desc` strings in `docs-source/great-docs.yml` head each reference section, and `skill_extra_body.md` is injected into the generated agent skill. The README and docstrings are written in a narrative voice on purpose (scenes and reasons, not just facts); keep the `skill_extra_body.md` terse, since it is read by coding agents.
