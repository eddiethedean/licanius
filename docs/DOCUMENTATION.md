# Documentation website

Licanius uses MkDocs with Material and Read the Docs versioned hosting. Edit the root `README.md` for GitHub and the documentation homepage. Edit `python/README.md` for the `licanius` project description on PyPI. The `readme` field in `pyproject.toml` selects that file. Documentation builds do not install Licanius or require Rust, PyArrow or benchmark dependencies.

## Build locally

From the repository root with Python 3.11 or newer:

```bash
python -m pip install -r requirements-docs.txt
python scripts/prepare_docs.py
mkdocs build --strict
python scripts/check_published_docs.py --site-dir site
```

The generated site is in `site/`. To preview it with automatic reload:

```bash
mkdocs serve
```

Run `python scripts/prepare_docs.py` again after editing source Markdown or adding assets; edit the original files, not `.docs-source/`. The staging script mirrors repository-relative paths, derives homepage benchmark values and their context from the evidence selected in `docs/site-benchmarks.toml`, and generates indices for raw evidence directories. Both generated directories are ignored by Git.

## README versions and links

The public guide lives in `docs/guide/` and the versioned public API reference is `docs/API.md`. Keep the quickstarts in both READMEs compatible with their target versions. Put future proposals in the engineering contract, roadmap or phase plans.

Staging uses the root README's versioned Documentation link to select the preview site and rewrites its destinations to local pages.

- For a coordinated release, stage the READMEs and guides against the intended site tag. The local checker validates the root, Python package, npm, standalone adapter and Rust READMEs against that site. Package metadata stays on its own version until the release bump.
- For an npm-only release, update the root README's Documentation link and badge to the site tag. Keep Python and Rust install pins, Python package README links and Python metadata on their own release.

The public checker uses the root README's site tag for the homepage, `pyproject.toml` for the Python package README and metadata, and `npm/licanius/package.json` for the npm homepage and README. The rendered check covers both language guides, their API references, the CSV quickstart, dialect, consumer examples and failure sections, the contract example, and compatibility and release links. The Node example test compares the CSV bytes on stdout and diagnostic counts on stderr separately.

The [CSV consumer examples](guide/CSV_RECORDS.md#use-the-accepted-records) reuse the four-order setup. Run `python -m pytest -q -rs tests/test_prepare_docs.py -k csv` against installed wheels. Missing optional consumers are skipped. For the Psycopg example, point the PostgreSQL connection settings at a disposable PostgreSQL 16 database and set `LICANIUS_TEST_POSTGRES=1`. Linux CI uses `pg_virtualenv` to create and remove the test database.

## Visual design

The site presentation lives in `docs_theme/main.html` and `docs/assets/licanius.css`. The homepage leads to all shipped input routes. Archive evidence carries a lower search boost than the current guides. Each reference describes its own version's public signatures.

For a benchmark snapshot, register the version, evidence archive, evidence section, and host in `docs/site-benchmarks.toml`. The builder derives timing, report options, issue counts, machine architecture, and workspace from the archive. A release without a registered record has no benchmark cards. Run the rendered-site check after staging. The public smoke workflow checks the matching tagged site after deployment and follows the stable publication and compatibility links.

## Read the Docs setup (one time)

1. Once the documentation configuration has reached `main`, sign in to [Read the Docs Community](https://readthedocs.org/) with GitHub and choose **Add project**. Grant the Read the Docs GitHub App access to this repository if prompted.
2. Import `eddiethedean/licanius` using the GitHub integration or its public repository URL.
3. Set the default branch to `main` and use the root `.readthedocs.yaml` configuration. The configuration installs only the pinned documentation requirements, stages the Markdown and builds MkDocs with warnings treated as errors.
4. Enable automatic GitHub webhook builds and optional pull-request previews if desired. Read the Docs manages the version switcher and canonical URL.
5. Activate the latest/main branch and each release tag that contains this configuration. Use the matching tag as the version URL slug, such as `v0.4.0`. The **stable** alias follows the stable release.

The `v0.1.0` tag predates this configuration. Its original [versioned README](https://github.com/eddiethedean/licanius/tree/v0.1.0) remains on GitHub.

Project creation requires the maintainer's Read the Docs account. Repository configuration alone does not claim a live hosted site.

References: [Read the Docs MkDocs guide](https://docs.readthedocs.com/platform/stable/intro/mkdocs.html) and [configuration reference](https://docs.readthedocs.com/platform/stable/config-file/v2.html).
