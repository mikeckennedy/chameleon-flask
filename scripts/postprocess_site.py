#!/usr/bin/env python3
"""Post-process the mirrored docs/ site after a Great Docs build.

Run by build_docs.py after mirroring docs-source/_site -> docs/. Each fix is narrow and
idempotent, and the replacement count is printed so a silent no-op is visible when a
future Great Docs release changes its output markup.

Fixes:
1. The navbar version badge comes from the latest GitHub Release at build time, so docs
   built before that release is published (the normal order: build docs, commit, tag,
   release) show the previous version. The badge is rewritten to the pyproject.toml
   version. Its "Released" date is the git tag's for that version, or nothing.
2. In a parameter's type, Pandoc turns `Callable[..., Any]` into `Callable[…, Any]`, with
   one ellipsis character, which isn't valid Python once copied. Put the three dots back.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / 'docs'
_VERSION_BADGE = re.compile(r'<span class="version-badge"[^>]*>[^<]*</span>')
# Code on a reference page, in the HTML and in its Markdown copy.
HTML_CODE = re.compile(r'<code[^>]*>.*?</code>', re.DOTALL)
MD_CODE = re.compile(r'`[^`\n]+`')


def project_version() -> str:
    return tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']


def release_date(version: str) -> Optional[str]:
    """YYYY-MM-DD for `version`, or None when it has not been tagged yet."""
    tag = subprocess.run(
        ['git', 'log', '-1', '--format=%cs', f'refs/tags/v{version}'],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if tag.returncode == 0 and tag.stdout.strip():
        return tag.stdout.strip()
    return None


def version_badge() -> str:
    """Badge HTML for the pyproject.toml version."""
    version = project_version()
    date = release_date(version)
    if date is None:
        print(
            f'[postprocess_site] WARNING: v{version} has no git tag yet; badge has no date',
            file=sys.stderr,
        )
        return f'<span class="version-badge">v{version}</span>'
    return f'<span class="version-badge" title="Released {date}">v{version}</span>'


def restore_ellipses(site: Path) -> int:
    """Put `...` back in the reference's code spans; return the number of spans fixed."""
    fixed = 0
    for page in sorted((site / 'reference').glob('*')):
        if page.suffix not in ('.html', '.md'):
            continue
        text = page.read_text(encoding='utf-8')
        pattern = HTML_CODE if page.suffix == '.html' else MD_CODE
        new_text = pattern.sub(lambda m: m.group(0).replace('…', '...'), text)
        if new_text != text:
            fixed += sum('…' in span for span in pattern.findall(text))
            page.write_text(new_text, encoding='utf-8')
    return fixed


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--site', type=Path, default=DOCS, help='built site directory (default: docs/)')
    args = parser.parse_args(argv)
    site: Path = args.site

    if not site.is_dir():
        print(f'site directory missing: {site}', file=sys.stderr)
        return 1

    badge = version_badge()
    pages = 0
    badges = 0
    for page in sorted(site.rglob('*.html')):
        text = page.read_text(encoding='utf-8')
        new_text, n = _VERSION_BADGE.subn(badge, text)
        pages += 1
        badges += n
        if new_text != text:
            page.write_text(new_text, encoding='utf-8')

    print(f'[postprocess_site] version badges ({badge}): {badges} across {pages} pages')
    if badges == 0:
        print(
            '[postprocess_site] WARNING: no version badge found; Great Docs may have changed its markup '
            '(or the repo has no GitHub releases, in which case no badge is emitted)',
            file=sys.stderr,
        )

    spans = restore_ellipses(site)
    print(f'[postprocess_site] code spans with "..." restored: {spans}')
    if spans == 0:
        print(
            '[postprocess_site] WARNING: none restored; check the types on reference/template.html. '
            'If they read Callable[..., Any] without it, this fix can go',
            file=sys.stderr,
        )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
