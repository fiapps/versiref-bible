# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**versiref-bible** stores a Bible in an SQLite database and serves its verses by reference or by full-text search.
It extends the [versiref](https://github.com/fiapps/versiref) ecosystem and is a sibling of `versiref-search`, sharing its conventions.

- **Package name**: `versiref.bible` (namespace package)
- **PyPI name**: `versiref-bible`
- **Purpose**: Build an SQLite Bible from a CCAT-format text file, then retrieve verse ranges by reference and search verse text with FTS5.
- **Intended consumer**: an LLM. Output is compact plain text, one verse per line as `reference<TAB>text`.

## Development Commands

### Package Management

```sh
# Install dependencies and sync environment
uv sync

# Add a new dependency
uv add <package-name>

# Run the CLI in the project environment
uv run versiref-bible --help
```

### Testing, Type Checking, Linting

```sh
uv run pytest           # tests live in tests/
uv run mypy src tests   # type checking (strict mode enabled)
uv run ruff check       # linting (the rule set matches versiref's)
uv run ruff format      # code formatting
```

### Dependency auditing

Supply-chain checks run when upgrading dependencies and before tagging a release.
See `SECURITY.md` for the threat model and the full procedure; the key commands are:

```sh
# Upgrade third-party deps with a 7-day cooldown (BSD/macOS date)
uv lock --upgrade --exclude-newer "$(date -u -v-7d +%Y-%m-%dT%H:%M:%SZ)"

# First-party exception: pick up any newer versiref release
uv lock --upgrade-package versiref

# Scan the locked tree for known advisories
uv export --format requirements-txt --no-emit-project | uvx pip-audit -r /dev/stdin --disable-pip --require-hashes
```

A CVE on a current dependency overrides the cooldown — upgrade immediately.

## Architecture

### Core Data Model

Each Bible is a single SQLite database (`database.py`) with five tables:

1. **verses**: one row per Bible verse.
   - `verse_key`: integer primary key, the `BBCCCVVVSS` key computed under the database's versification; it doubles as the FTS5 rowid.
   - `book_id`: Paratext book ID (e.g. `JHN`).
   - `chapter`, `verse`: integers.
   - `text`: the stripped verse text, or the original markup with `--keep-markup`.
   - `subverse`: the letters of an inserted verse (`a` in ESG 4:17a, `C12` in the NABRE's Esther C:12), else `''`; used only for the output label.

2. **verses_fts**: an FTS5 external-content virtual table over `verses.text`.
   - `content='verses'`, `content_rowid='verse_key'`.
   - Filled once after a bulk insert by `Database.rebuild_fts` — there are no sync triggers because a build is one-shot.
   - The index holds each verse with its Greek folded (`greek.fold_greek`: diacritics dropped, final sigma normalized), because the FTS5 tokenizer leaves polytonic Greek as written; so the rows are inserted explicitly rather than with FTS5's own `'rebuild'`, which would index the text as stored. A build records this as the `search_folding` metadata key (`greek`), and `search_verses` folds its query only when the key is present, so a database indexed as written is still searched as written.

3. **metadata**: key-value pairs (`format`, `title`, `versification`, `source`, `verse_count`, `notes_count`, `strongs_count`, `search_folding`, `built_at`, `schema_version`, `versification_key_revision`, `versiref_version`).

4. **notes** (`verse_key`, `label`, `text`): translator's notes extracted from footnote blocks, in source order within a verse.
   Notes are not full-text indexed.

5. **strongs** (`verse_key`, `ordinal`, `lang`, `number`, `word_start`, `word_end`): verse-text tags in occurrence order with half-open word spans into the final space-normalized text.
   Verse and `(lang, number)` indexes support concordance search.

### Verse Encoding

Verse keys are integers of the form `BBCCCVVVSS`:

- BB: book number according to the versification's book order.
- CCC: chapter (001-999).
- VVV: verse (001-999).
- SS: subverse ordinal (00 for a verse with no inserted verses; otherwise each inserted verse and the base verse take their places in the versification's reading order, so an inserted verse may key before its base verse, as the Greek Esther 1:1a-r do in `lxx` and `cei` and the NABRE's Esther A does before 1:1). From `Versification.partial_ordinal`.

Example: John 3:16 in `eng` → `4300301600`.

Keys come from versiref, not from hand-rolled arithmetic (versiref 0.10.0 widened the key from `BBCCCVVV` to `BBCCCVVVSS`; the package treats keys as opaque, so only stored width changed).
Both sides parse with `RefParser.parse` and take the integers from `BibleRef.range_keys()`: the build side from each line's leading `Abbrev C:V`, the show side from the requested reference (versiref 0.13.0 removed `SimpleBibleRef`; a `BibleRef` holds its verse ranges directly).
Because both use the same versification, the keys line up, which is what makes range lookups correct.
When versiref changes the keys a versification yields (0.14.0 renumbered `nabre` and reordered Greek Esther 1:1 in `lxx` and `cei`), stored keys stop matching parsed references and `show` silently returns the wrong verses.
Since versiref 0.16.0 such a change increments the versification's `key_revision`; a build records it as `versification_key_revision`, and `validate_schema` refuses a database whose revision differs from the installed one, so it needs no schema bump here.

### Range Lookup

`show` resolves a reference to one `(start_key, end_key)` pair per range (`BibleRef.range_keys()`), then selects `verses` rows with `verse_key BETWEEN start AND end`.
Keys sort in the versification's canonical order, so the `BETWEEN` is safe across chapter boundaries and, since versiref 0.13.0 lets a range span books (`Gen 50:25-Exod 1:2`), across book boundaries too.
`--in` on `search` reuses the same mechanism to scope a full-text query.
`search` takes either an FTS5 expression (the positional `QUERY`) or `--phrase`, literal text quoted into an FTS5 phrase by `reader._fts_phrase` — the same split as `versiref-search`'s `--string`/`--phrase`.

### Build Gating (warn-and-skip)

`build` (`builder.py`) never aborts on unusable lines; it skips and tallies them in `BuildStats`.
It resolves the leading `Abbrev C:V` of each line with `RefParser.parse(..., silent=True)` under the `book_style` — parsing (not a bare `recognized_names` lookup) so a book can carry its own chapter styling, notably the NABRE's lettered chapters of Esther (`Est A:1`), which versiref (>= 0.14.0) reads in any style under a versification that has them and holds as verses inserted beside verses of `EST` (Esther C:12 is `EST 4:17`, subverse `C12`).
A line is skipped when:

- `parse` returns `None` and the abbreviation is not recognized (e.g. the Sirach prologue `Sip`, which is not a canonical book) — tallied as an unknown book;
- `parse` returns `None` but the abbreviation *is* recognized (a malformed chapter/verse), or the reference is not a single verse (no chapter or verse, or a range or list such as `Gen 1:4-6`) — tallied as malformed; or
- the book is not in the chosen versification (off-scheme).

Crucially, `parse` fails only on grammar, **not** on `BibleRef.is_valid`: a verse number that exceeds the versification's chapter length still parses.
The off-scheme check then gates on `range_keys` returning an **empty** list (book absent from the versification), **not** on `is_valid`.
This is deliberate: `is_valid` also rejects a verse whose number exceeds the bundled versification's chapter length, which would wrongly drop legitimate verses when the source text and the bundled versification disagree on verse counts.
`range_keys` still yields a usable key in that case, so the verse is preserved.

A future versiref `BibleRef`-overlap/inclusion feature could let off-scheme verses be stored and shown instead of skipped; the build gate is the single place to revisit if that lands.

### Bible Resolution (`resolver.py`)

`show`, `search`, and `info` accept their database argument as either a path or a bare name, resolved by `resolve_bible`:

1. An existing file path is used as-is (back-compatible; `kjv.db`, `./bibles/kjv.db`, absolute paths all work).
2. A path-like spec (contains a separator) that does not exist is an error — names are not searched for it.
3. A bare name resolves to `<name>.db` across the directories of `bible_search_path()`, first match winning.

`bible_search_path()` reads `VERSIREF_BIBLE_PATH` (`os.pathsep`-separated, like `PATH`); when unset it is the single `default_data_dir()` (per-platform user data dir). There is no separate repo-local search — point `VERSIREF_BIBLE_PATH` at the repo to get that. `default_data_dir` is hand-rolled (no `platformdirs` dependency) to keep the dependency surface at `versiref` + `click`.

### Database Identity and Schema Check (`database.py`)

A built Bible carries a `format` metadata marker (`PRODUCT_NAME = "versiref-bible"`) so it can be told apart from other versiref-ecosystem SQLite files (e.g. `versiref-search`) that share the `schema_version` key.
`Database.validate_schema()` checks the marker first (a foreign or unmarked database — or a file that is not SQLite or has no `metadata` table — is rejected cleanly with `IncompatibleDatabaseError` rather than failing later on a missing table), then applies an additive semver rule on `schema_version`: same major, and minor >= the minor the core reads require (`REQUIRED_SCHEMA_VERSION`, 3.0); an older major is told to rebuild.
Last, it compares `versification_key_revision` with the installed versification's `key_revision` and refuses a mismatch, naming the `versiref_version` that built the database so the user can rebuild or run that release; a 3.0 database, which has neither key, is read as revision 1 (`KEY_REVISION_BEFORE_3_1`).
Every read path calls it: `show_verses`, `search_verses` (`reader.py`), and `info` (`cli.py`).
Databases built before the marker existed are unmarked and rejected with a "rebuild the Bible" message — mirroring `versiref-search`'s identical check (its commit `6c58477`).

The version a build *writes* (`SCHEMA_VERSION`, 3.2) is separate from the one the core reads *require*, so an additive minor bump never locks an older database out of `show`/`search`/`info`.
Each feature a minor bump adds is listed in `FEATURES` and gates only its own reads through `Database.require_feature`, which fails on an older database with a "rebuild the Bible with versiref-bible >= X" message.
`FEATURES` includes `strongs` (schema 3.2); its first package release is left unset until the maintainer chooses the release number.
The core read requirement remains 3.0, which folded 2.1's notes and `subverse` into the baseline.
A column a later minor bump adds should be read tolerantly (selecting a default for a missing column), so the core reads still accept the older minor.
Every feature build also writes a `<feature>_count` metadata key, always, zero included: present means the database has the feature, `0` that this Bible has no such data, absent that it predates the feature.

### Source Modules (`src/versiref/bible/`)

- `models.py`: `Verse`, `Note`, and `BuildStats` data classes.
- `ccat_markup.py`: `strip_markup` removes recognized BibleWorks/CCAT markup (footnote blocks, note anchors, Strong's numbers, tense/voice/mood codes, and SGML-like formatting tags; italics brackets, small caps, and Psalm superscriptions are unwrapped, keeping their words; small caps are matched only where the backslashes hug whole words, so the grave accents of Beta Code Greek, as in the Rahlfs LXX, are left alone); `extract_markup` is the same operation returning an `ExtractedMarkup`: the clean text plus the footnote block's translator's notes (`<nsup>`) and cross-references (`<rsup>`), the note anchors, and the Strong's numbers as `StrongsTag`s with word spans into the clean text (each number is swapped for a mark that rides through the stripping, so the offsets are read off the finished text); `strip_markup` is a thin wrapper over it. `has_markup_residue` flags leftover markup-like characters. Stripping is tolerant — unrecognized markup is kept and tallied (`BuildStats.suspect_markup`), never fatal. Only the documented tag names are recognized, so an unknown tag is reported rather than unwrapped into its attributes; the one deliberate gap is the two-digit special-Greek-character codes, which are bare digits inside Greek text. Named for the input format because other formats may be supported later.
- `beta_code.py`: `beta_to_unicode` converts Beta Code Greek to Unicode (NFC) — a regex finds each letter with its marks and Unicode normalization composes them, so there is no table of combinations. Both capital conventions are accepted (BibleWorks `A)`, TLG `*)a`); marks that cannot sit on the preceding letter are kept as punctuation. Selected by the special `encoding` value `beta-code` (`is_beta_code`), which the builder handles itself: the file is read as UTF-8 and only each line's text is converted, after markup stripping, never its leading reference.
- `greek.py`: `fold_greek`, the search folding shared by the index build and the query.
- `database.py`: schema and the `Database` wrapper (insert, rebuild FTS, range and FTS queries, notes, counts); `validate_schema`, `require_feature`, `PRODUCT_NAME`, `IncompatibleDatabaseError`.
- `builder.py`: `build_database` — parse each `.cat` line's leading `Abbrev C:V` with `RefParser`, compute keys, strip markup and extract notes (unless `keep_markup=True`), skip-and-tally, write the DB. `book_style` is a named style or a style file (`_load_book_style`: a `Path`, or a string ending in `.json` or containing a separator, goes to `RefStyle.from_file`), so `override_names`/`also_recognize` can reroute a file's abbreviations (BibleWorks LXX `Dan` → `DAG`, `Jdg` → `JDB`).
- `reader.py`: `show_verses` (`notes=True` fills in `Verse.notes`), `search_verses`, and the `format_verse`/`format_note` plain-text formatters. A note line keeps the two-field contract by folding its label into the first field (`Gen 1:7 note 1<TAB>…`).
- `resolver.py`: resolve a Bible name or path to a `.db` file via `VERSIREF_BIBLE_PATH` (or the per-user `default_data_dir`); `resolve_bible`, `list_bibles`, `bible_search_path`, `BibleNotFoundError`.
- `cli.py`: Click CLI with the `build`, `show`, `search`, `info`, `list`, and `docs` commands. `show`/`search`/`info` accept a Bible name (resolved via `resolver.py`) or a path. `docs` prints the path to the bundled documentation (resolved with `importlib.resources.files`).
- `__init__.py`: public API exports.

Tests in `tests/` build a small in-memory fixture Bible and exercise build/show/search end to end.

## Input Format

Input is CCAT-format `.cat` text, one verse per line: `Abbrev C:V text`.
The abbreviation is a BibleWorks-style book name (`en-bibleworks`) by default.
A file that numbers the Additions to Esther as chapters A–F (as the NABRE prints them) builds under `--versification nabre` as it stands: `Est A:1` … `Est F:11` parse as lettered chapters of `EST`.
Recognized CCAT/BibleWorks markup — `{...}` footnote blocks (terminated, unterminated, or a stray trailing `}`), `<N1>`/`<Ra>` note anchors (also lettered, `<Na>`, or a plus sign, `<N+>`, as in the NETS), `<0430>` Strong's numbers, `(08799)` tense/voice/mood codes, SGML-like formatting tags (`<i>`, `<sup>`, `<link b="...">...</>`, plus the HTML-ish `<a id="...">` and `<br/>` real exports carry), `[italics]`, `[[literal brackets]]`, `\small caps\`, and Psalm superscriptions in double (`<<...>>`, KJV) or single (`<...>`, NRSV) angle brackets (all but the first four unwrapped, keeping the words) — is stripped by `ccat_markup.py` before storage so FTS sees clean text; `--keep-markup` stores lines verbatim.
`--literal-brackets` (`literal_brackets=True` on `build_database`, `extract_markup`, and `strip_markup`) turns off just the bracket rules — no italics unwrapping, no `[[`/`]]` escape — for a text whose brackets are all printed ones (NA28's doubtful words, the Westminster text's qere); bracket italics are an option of the BibleWorks compiler, not a property of the format.
Dropping a tag that sits between two words leaves a space so they stay separately searchable.
The translator's notes of the footnote blocks are stored in the `notes` table; Strong's numbers are extracted and stored with their final-text word offsets, enabling concordance search; cross-references are extracted but not yet stored (issue #3).
The sample CEI 2008 file is `cp1252`, not UTF-8, so `build` accepts `--encoding`.
The Rahlfs LXX is Beta Code Greek; `--encoding beta-code` converts it to Unicode.

Sample `.cat` Bibles live in `reference/samples/` (gitignored): a Brenton LXX (Old Testament and Apocrypha, **no New Testament**), a KJV (Strong's numbers kept as plain text), and an Italian CEI 2008.

## Key Dependencies

- **versiref** (>=0.16.0): parsing references, versification, and verse keys. First-party (same maintainer as this package).
- **click** (>=8.1.0): CLI framework.
- **Python** (>=3.11).
- **SQLite** (with FTS5): built into Python.

## Design Principles

1. **One database per Bible**: portable and easy to regenerate.
2. **Per-verse storage**: each verse is one row, so search is naturally verse-scoped.
3. **LLM-first output**: plain text, one verse per line as `reference<TAB>text`; no JSON, which costs tokens without helping a Claude reader.
4. **Versification-aware keys**: each database records its versification and keys every verse against it; `show` parses in the database's versification by default, with `--from-versification` to map a foreign reference in.
5. **Tolerant builds**: unusable lines are warned-and-skipped, never fatal.

## Build System

This project uses `uv_build` as the build backend (see `pyproject.toml`), configured as a namespace package under `versiref.bible` (no `src/versiref/__init__.py`).

Key configuration:

- Build backend: `uv_build>=0.13.5,<0.14.0`
- Module name: `versiref.bible`

## Releasing

When asked to make a release, Claude performs steps 1–8; pushing is done manually afterward (step 9), and pushing the tag publishes the release.

Publishing is done by `.github/workflows/release.yml`, not by hand.
When a version tag is pushed, it reruns CI (`.github/workflows/ci.yml`), checks that the tag matches the version in `pyproject.toml`, and builds the wheel and sdist.
It uploads them to PyPI through Trusted Publishing (the `pypi` environment, with no API token), which gives PyPI's provenance attestations, and then makes a GitHub Release from the same files, using the tag annotation as its notes.
Release immutability is on, so once a release is published its files and tag are frozen; a mistake after the tag is pushed is fixed with a new patch version, not by moving the tag.

1. Bump the version in `pyproject.toml` (the sole source of the version number).
2. Update `CHANGELOG.md` following the [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) format: rename the `## Unreleased` heading to the new version with the release date (`## X.Y.Z - YYYY-MM-DD`).
3. Run `uv lock` to update the lock file.
4. Run `pip-audit` (see "Dependency auditing") and verify no unfixed advisories apply.
5. Run tests, type checking, and linting to verify everything passes.
6. Make the release commit (subject line `Release X.Y.Z`).
7. Create an annotated tag named with the bare version number (e.g., `0.5.0`, not `v0.5.0`).
   The tag annotation message is the new version's `CHANGELOG.md` section — its `### Added`/`### Changed`/`### Removed` subsection headings and their entries, but **without** the `## X.Y.Z` version heading line.
   Tag with `git tag -a --cleanup=verbatim -F <file>`: the default cleanup strips lines beginning with `#`, which would silently drop the `###` subsection headings.
   The release workflow copies this annotation into the GitHub Release as its notes.
8. Build the artifacts locally as a final check before the tag is pushed (Claude builds them but does not publish or push).
   CI rebuilds the files it publishes, so these local files are only for inspection.
   In order:
   1. Delete any artifacts from previous versions with `find dist -mindepth 1 -delete` (run it exactly as written, so that an exact-match permission rule can allow it without a prompt), so the directory holds only the current release's files.
   2. Run `uv build` to produce the wheel and sdist in `dist/`.
9. Manual: push the commit, then the tag (`git push origin main && git push origin X.Y.Z`).
   Approve the `pypi` deployment, and check that the workflow succeeds.

## Markdown Style

When writing or editing Markdown (docs, README, this file):

- One sentence per line; do not hard-wrap at a column width.
- Always specify a language on fenced code blocks (e.g. `` ```sh ``, `` ```python ``).

## Important Files

- `src/versiref/bible/docs/`: user-facing documentation (tracked in git): `building.md`, `querying.md`. Bundled into the package as package data — the `uv_build` backend includes the whole module directory in the wheel and sdist by default — and exposed via the `docs` CLI subcommand, which prints the path to the bundled copy resolved with `importlib.resources.files`.
- `skill/`: a Claude Code skill (tracked) bundling versiref-bible usage and an invalid-reference workflow; `skill/versiref-bible/scripts/scan_refs.py` scans Markdown for structurally invalid Bible references with source locations, reusing `versiref-search`'s style/versification config. See `skill/README.md` to install it.
- `reference/`: sample `.cat` Bibles (gitignored; for AI-agent use). For the `versiref` API docs, run `uv run versiref docs`, which prints the path to the bundled copy.
- `pyproject.toml`: package configuration and dependencies; sole source of the version number.
- `src/versiref/bible/__init__.py`: public API exports.
- `uv.lock`: lock file for reproducible dependency resolution.
- `SECURITY.md`: disclosure process and supply-chain defenses.
- `CHANGELOG.md`: notable changes per version (Keep a Changelog format).


### Strong's concordance

Schema 3.2 adds the `strongs` table and verse/number indexes.
The builder stores the existing extraction results, removes an earlier duplicate verse's tags, and always records `strongs_count`.
`Database.search_strongs` combines text and tag key sets with UNION or INTERSECT before applying scope, limit, count, and ordering.
`search_verses` accepts `strongs` and `match_all`; the CLI exposes repeatable `--strongs` and `--and`.
Core schema-3.0 reads are unchanged; only concordance searches require the feature.
