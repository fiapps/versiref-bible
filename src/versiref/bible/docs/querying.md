# Querying Databases

A versiref-bible database is an SQLite file with one row per Bible verse, keyed for
reference lookup and indexed for full-text search. You can read it by reference (`show`) or
search its text (`search`).

If you need to build a database first, see [building.md](building.md).

## Output Format

All verse output is plain text, one verse per line:

```text
John 3:16	For God so loved the world, that he gave his only begotten Son...
John 3:17	For God sent not his Son into the world to condemn the world...
```

Each line is `reference⇥text` — a formatted reference label, a TAB, then the verse text.
CCAT verse text is single-line, so the tab keeps each line unambiguous and easy to split. The
format is the same for `show` and `search`.

## Naming a Database

`show`, `search`, and `info` take a database as their first argument. You can give either:

- a **path** to a `.db` file (`kjv.db`, `./bibles/kjv.db`, an absolute path), or
- a bare **name** (`kjv`) that is looked up on a search path.

A name is resolved to `<name>.db` by searching, in order, the directories named by the
`VERSIREF_BIBLE_PATH` environment variable (separated by `:` on macOS/Linux, `;` on Windows,
like `PATH`). The first match wins. When `VERSIREF_BIBLE_PATH` is unset, a single per-user data
directory is searched:

- macOS: `~/Library/Application Support/versiref-bible`
- Linux: `$XDG_DATA_HOME/versiref-bible` (default `~/.local/share/versiref-bible`)
- Windows: `%LOCALAPPDATA%\versiref-bible`

So you can drop your `.db` files in that directory and refer to them by name from any working
directory:

```sh
versiref-bible show kjv "John 3:16"
versiref-bible search nvul "in the beginning was the word"
```

To keep a per-repo collection, point `VERSIREF_BIBLE_PATH` at the repo's directory (and, if you
want the per-user directory searched too, append it):

```sh
export VERSIREF_BIBLE_PATH="$PWD/bibles:$HOME/.local/share/versiref-bible"
```

Use `list` (below) to see which names are available.

## Showing Verses by Reference

`show` prints the verses a reference covers:

```sh
versiref-bible show kjv.db "John 3:16-18"
```

Ranges that cross a chapter boundary within a book work as expected:

```sh
versiref-bible show kjv.db "Gen 1:30-2:2"
```

### Reference Style

`--style` controls how your reference is parsed **and** how the output labels are formatted.
It defaults to `en-sbl` (Society of Biblical Literature). Because the style governs parsing,
write the reference in that style's conventions:

```sh
# en-sbl uses "C:V" and en-dash ranges
versiref-bible show cei_2008.db "Gen 1:1-3"

# it-cei uses "C,V"
versiref-bible show cei_2008.db "Gen 1,1-3" --style it-cei
```

### Versification

By default the reference is interpreted in the **database's own versification**, so keys line
up exactly. To supply a reference in a different scheme and have it mapped to the database's,
use `--from-versification`:

```sh
versiref-bible show brenton.db "Ps 23" --from-versification eng
```

This parses `Ps 23` in `eng` and maps it to the database's versification before looking up
verses. If the reference cannot be mapped, `show` reports an error.

If a reference resolves to no stored verses (for example, a New Testament reference against a
Septuagint database that has no New Testament), `show` prints `No verses found.` on stderr.

### Translator's Notes

`--notes` prints each verse's translator's notes after the verse:

```sh
versiref-bible show esv "Gen 1:6-7" --notes
```

```text
Gen 1:6	And God said, "Let there be an expanse in the midst of the waters, and let it separate the waters from the waters."
Gen 1:6 note 1	Or a canopy; also verses 7, 8, 14, 15, 17, 20
Gen 1:7	And God made the expanse and separated the waters that were under the expanse from the waters that were above the expanse. And it was so.
Gen 1:7 note 1	Or fashioned; also verse 16
```

A note line has the same two fields as a verse line.
Its first field is the verse's reference followed by `note` and the note's label, so every line says which verse it belongs to and a note is never mistaken for verse text.

Whether a Bible has notes depends on its source file; `info` reports the number as `notes_count`.
A database built before versiref-bible 0.5.0 stores no notes: `--notes` reports an error asking you to rebuild it, while plain `show` and `search` keep working.

## Searching Verse Text

`search` runs a full-text query over verse text. By default results come back in **canonical
verse order**:

```sh
versiref-bible search kjv.db "light" --limit 5
```

The query uses SQLite **FTS5** syntax. It is case-insensitive and matches whole words, not
substrings (searching `grace` will not match `disgrace`). Some examples:

```sh
versiref-bible search kjv.db '"living water"'      # phrase
versiref-bible search kjv.db 'love AND world'      # boolean
versiref-bible search kjv.db 'redeem*'             # prefix
```

Punctuation is query syntax in an FTS5 expression, so text such as `so-called`, `Don't`, or `Isa 7:14` is not a valid query and is refused with an error.
To search for text as written, give `-p`/`--phrase` instead of the query:

```sh
versiref-bible search kjv.db --phrase "God-ward"
```

A phrase matches its words in sequence and reads nothing as query syntax, so `-p "love AND world"` finds just those three words in a row.
Punctuation and spacing between the words are not compared: `-p "God-ward"` also finds "God ward".
Use `--phrase` whenever the text comes from somewhere else, such as a quotation to be located.
`--phrase` and a query cannot be combined.

When more verses match than `--limit` allows, the kept verses are printed and a note is
written to stderr:

```text
… showing 5 of 209 matches (raise --limit to see more)
```

### Searching Greek

Greek is matched without regard to breathings, accents, diaereses, iota subscripts, or the form of the sigma, as well as case:

```sh
versiref-bible search lxx 'θεος'          # finds θεὸς, θεός, Θεός
versiref-bible search lxx --phrase 'εν αρχη'
```

A word's accent changes with its place in the sentence (θεός before a pause, θεὸς elsewhere), so matching the accents exactly would miss most occurrences.
The verses are still printed with their diacritics.

This holds for a database built with versiref-bible 0.5.0 or later, which `info` shows as `search_folding: greek`.
An older database matches Greek only as it is written; rebuild it to search this way.

### Ordering

`--order` selects how results are sorted:

- `canonical` (default) — verse-key order, i.e. the order the verses appear in the Bible.
  Predictable and easy to navigate, and the right choice for common words.
- `relevance` — SQLite FTS5 bm25 ranking, best matches first, ties broken by canonical order.

```sh
versiref-bible search kjv.db "living water" --order relevance
```

bm25 normalizes by verse length, so under `relevance` a single-word query tends to surface the
**shortest** matching verses first (the hit is a larger fraction of the text); rarer words and
repeated occurrences also score higher. It earns its keep on phrase and multi-word queries; for
a single common word, `canonical` is usually more useful.

### Restricting the Search

`--in` scopes the search to a Bible reference (parsed in the database's versification, using
`--style`):

```sh
versiref-bible search kjv.db "light" --in "Gen 1"
versiref-bible search kjv.db "faith" --in "Romans"
```

Since `versiref` does not parse cross-book ranges, you have to list the individual books: not
`--in "Matt–John"`, but `--in "Matt; Mark; Luke; John"`.

## Database Info

`info` shows a database's metadata and verse count:

```sh
versiref-bible info kjv.db
```

```text
built_at: 2026-05-31T19:02:18
format: versiref-bible
notes_count: 7794
schema_version: 3.1
search_folding: greek
source: kjv.cat
title: King James Version
verse_count: 31102
versification: eng
versification_key_revision: 1
versiref_version: 0.16.0
verses: 31102
```

Use this to discover a database's title and versification before querying it.

Every command that reads a database (`show`, `search`, `info`) first checks the `format` marker
and `schema_version`.
A file from another versiref tool (for example a `versiref-search` index), or a Bible built
before this check existed, is rejected with a message telling you to rebuild it, rather than
failing partway through a query.

The schema version is `major.minor`.
A minor version adds to the schema without disturbing what was there, so a newer versiref-bible still reads an older database of the same major version; only the feature the minor version added asks for a rebuild.
A major version means the stored data no longer matches what the code expects, so every older database must be rebuilt.
Schema 3.0 (versiref-bible 0.6.0) is one: versiref 0.14.0 changed the verse keys of the `nabre` versification and of Greek Esther 1:1 in `lxx` and `cei`, and a 2.x database would return the wrong verses.

Each command also checks `versification_key_revision`.
If a later versiref numbers the versification's verses differently, the database is refused rather than return the wrong verses, and the message names the versiref release that built it: rebuild the Bible, or run that release instead (e.g., `uvx --with versiref==0.16.0 versiref-bible ...`).
A Bible built before versiref-bible recorded the revision is read as revision 1, which is what it was built with.

## Listing Available Bibles

`list` prints the databases found on the search path (see
[Naming a Database](#naming-a-database)), one per line as
`name⇥versification⇥verses⇥title`:

```sh
versiref-bible list
```

```text
kjv	eng	31102	King James Version
nvul	vul	35817	Nova Vulgata
brenton	lxx	28145	Brenton Septuagint
```

The first column is the name you pass to `show`, `search`, and `info`. If no databases are
found, `list` prints the directories it searched on stderr and how to set
`VERSIREF_BIBLE_PATH`.

## Options Reference

In every command below, `DATABASE` is a Bible name on the search path or a path to a `.db`
file (see [Naming a Database](#naming-a-database)).

### `show` Command

```text
versiref-bible show [OPTIONS] DATABASE REFERENCE
```

| Option | Description |
| ------ | ----------- |
| `--style` | Reference style for parsing input and labelling output (default: `en-sbl`) |
| `--from-versification` | Interpret the reference in this versification and map it to the database's |

### `search` Command

```text
versiref-bible search [OPTIONS] DATABASE [QUERY]
```

| Option | Description |
| ------ | ----------- |
| `-p`, `--phrase` | Literal text to search for, matched as its words in sequence (instead of `QUERY`) |
| `-n`, `--limit` | Maximum number of verses to return, at least 1 (default: 20) |
| `--in` | Restrict the search to a reference (e.g. `"Gen 1"`, `"John"`) |
| `--order` | Result order: `canonical` (default) or `relevance` (bm25) |
| `--style` | Reference style for labelling output and parsing `--in` (default: `en-sbl`) |

### `info` Command

```text
versiref-bible info DATABASE
```

Takes a single database (name or path). No additional options.

### `list` Command

```text
versiref-bible list
```

Takes no arguments. Lists the databases on the search path as
`name⇥versification⇥verses⇥title`; reads `VERSIREF_BIBLE_PATH` for the directories to search.

## Python API

The `versiref.bible` package exports `show_verses`, `search_verses`, and `format_verse` for
programmatic use:

```python
from versiref import RefStyle
from versiref.bible import format_verse, search_verses, show_verses

verses, db_vers = show_verses("kjv.db", "John 3:16-18")
style = RefStyle.named("en-sbl")
for verse in verses:
    print(format_verse(verse, style, db_vers))

results, total, db_vers = search_verses("kjv.db", "light", limit=5, scope="Gen 1")
```

`show_verses` returns the matching `Verse` objects plus the database's versification (for
labelling); `search_verses` also returns the total match count before the limit. See their
docstrings for full parameter documentation.

Pass `notes=True` to `show_verses` to fill in each verse's `notes` (a tuple of `Note(label, text)`); `format_note` formats one as the CLI prints it:

```python
from versiref.bible import format_note

verses, db_vers = show_verses("esv.db", "Gen 1:6-7", notes=True)
for verse in verses:
    print(format_verse(verse, style, db_vers))
    for note in verse.notes:
        print(format_note(verse, note, style, db_vers))
```


## Strong's concordance

A build stores the Strong's tags from the verse text as a separate concordance, so searching a lemma does not depend on its translated words.
Use `H` for a Hebrew number or `G` for a Greek number, case-insensitively:

```sh
versiref-bible search kjv --strongs H430
versiref-bible search kjv "light" --strongs H216 --strongs H3915
versiref-bible search kjv --phrase "the light" --strongs H216 --and
```

Every number and the optional text query contribute a set of matching verses.
By default the sets are combined with **OR**; `--and` requires a verse to match every query.
With only one query, `--and` is accepted but prints a warning that it has no effect.
A repeated tag in a verse or a repeated query never duplicates an output verse.
At least one text or Strong's query is required, and `QUERY` and `--phrase` remain mutually exclusive.

`--in`, `--limit`, and the total-match count apply after combining the sets.
Canonical verse order is the default.
With `--order relevance`, text matches come first in FTS5 rank order; verses found only by Strong's number follow in canonical order.
A concordance-only query uses canonical order even when relevance order is selected.

In Python, use `search_verses(path, strongs=["H430"])` or combine `query`/`phrase` with `strongs` and `match_all=True`.
The returned tuple retains its usual `(verses, total_matches, versification)` shape.

Strong's search requires schema 3.2 and reports a clear rebuild message for an older database.
Plain `show`, text searches, and `info` continue to accept schema 3.0.
Builds using `--keep-markup` keep their source text intact and extract no tags, matching their handling of translator's notes.
