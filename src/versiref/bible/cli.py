"""Command-line interface for versiref-bible."""

import os
import sqlite3
import sys
from importlib.resources import files
from pathlib import Path

import click

from versiref import RefStyle

from .builder import build_database
from .database import Database, IncompatibleDatabaseError
from .models import BuildStats
from .reader import format_note, format_verse, search_verses, show_verses
from .resolver import (
    ENV_VAR,
    bible_search_path,
    list_bibles,
    resolve_bible,
)


@click.group()
@click.version_option(package_name="versiref-bible")
def main() -> None:
    """Access Bibles stored in an SQLite database with versiref."""
    pass


# What a read command reports as "Error: ..." instead of a traceback. OSError
# covers an unknown --style (versiref raises FileNotFoundError for it).
_READ_ERRORS = (ValueError, LookupError, OSError, IncompatibleDatabaseError)


def _report_build(stats: BuildStats, output: Path) -> None:
    """Print a build summary, sending skip warnings to stderr."""
    click.echo(f"✓ Built {output} ({stats.stored} verses)")
    if not stats.stored:
        click.echo(
            "  warning: no verses were stored; check --book-style and --encoding",
            err=True,
        )
    if stats.stripped_markup:
        click.echo(f"  stripped markup from {stats.stripped_markup} verse(s)")
    if stats.notes:
        click.echo(f"  extracted {stats.notes} translator's note(s)")
    if stats.strongs:
        click.echo(f"  extracted {stats.strongs} Strong's tag(s)")
    if stats.suspect_markup:
        click.echo(
            f"  warning: {stats.suspect_markup} verse(s) still contain "
            "unrecognized markup after stripping",
            err=True,
        )
    if stats.unknown_books:
        total = sum(stats.unknown_books.values())
        names = ", ".join(sorted(stats.unknown_books))
        click.echo(
            f"  warning: skipped {total} line(s) with unrecognized book "
            f"abbreviations: {names}",
            err=True,
        )
    if stats.off_scheme_books:
        total = sum(stats.off_scheme_books.values())
        names = ", ".join(sorted(stats.off_scheme_books))
        click.echo(
            f"  warning: skipped {total} line(s) in books not in the "
            f"versification: {names}",
            err=True,
        )
    if stats.malformed:
        click.echo(f"  warning: skipped {stats.malformed} malformed line(s)", err=True)
    if stats.duplicates:
        click.echo(
            f"  warning: {stats.duplicates} duplicate verse key(s) (last kept)",
            err=True,
        )


@main.command()
@click.argument(
    "input_file", type=click.Path(exists=True, dir_okay=False, path_type=Path)
)
@click.option(
    "-o",
    "--output",
    "output_file",
    type=click.Path(dir_okay=False, path_type=Path),
    required=True,
    help="Output database path.",
)
@click.option(
    "-v",
    "--versification",
    required=True,
    help="Named versification of the Bible (e.g. eng, lxx, cei).",
)
@click.option("--title", default=None, help="Human-readable title for the Bible.")
@click.option(
    "--book-style",
    default="en-bibleworks",
    show_default=True,
    help="Reference style whose names map the file's book abbreviations: a "
    "named style, or the path of a style file (*.json).",
)
@click.option(
    "--encoding",
    default="utf-8",
    show_default=True,
    help="Text encoding of the input file (e.g., cp1252), or beta-code for "
    "Beta Code Greek, which is converted to Unicode.",
)
@click.option(
    "--keep-markup",
    is_flag=True,
    help="Store verse text verbatim instead of stripping CCAT/BibleWorks "
    "markup (footnotes, Strong's numbers, italics brackets).",
)
@click.option(
    "--literal-brackets",
    is_flag=True,
    help="Keep square brackets as printed characters instead of reading "
    "[word] as italics and [[ ]] as escaped brackets.",
)
def build(
    input_file: Path,
    output_file: Path,
    versification: str,
    title: str | None,
    book_style: str,
    encoding: str,
    keep_markup: bool,
    literal_brackets: bool,
) -> None:
    """Build a Bible database from a CCAT-format text file.

    Each line of INPUT_FILE is read as ``Abbrev C:V text``. Lines whose book
    abbreviation is unrecognized, or whose book is not in the chosen
    versification, are skipped with a warning. Recognized CCAT/BibleWorks
    markup (footnotes, Strong's numbers, italics brackets) is stripped from
    the verse text unless ``--keep-markup`` is given.
    """
    output = output_file
    try:
        stats = build_database(
            input_file,
            output,
            versification=versification,
            title=title,
            book_style=book_style,
            encoding=encoding,
            keep_markup=keep_markup,
            literal_brackets=literal_brackets,
        )
        _report_build(stats, output)
    except (ValueError, LookupError, OSError) as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)


@main.command()
@click.argument("database")
@click.argument("reference")
@click.option(
    "--style",
    default="en-sbl",
    show_default=True,
    help="Reference style for parsing input and labelling output.",
)
@click.option(
    "--from-versification",
    default=None,
    help="Interpret REFERENCE in this versification and map it to the database's.",
)
@click.option(
    "--notes",
    is_flag=True,
    help="Print each verse's translator's notes after it.",
)
def show(
    database: str,
    reference: str,
    style: str,
    from_versification: str | None,
    notes: bool,
) -> None:
    """Print the verses covered by a Bible REFERENCE, one per line.

    DATABASE is a Bible name on the search path (see ``list``) or a path to a
    ``.db`` file. Each line is ``reference<TAB>text``. With --notes, a verse's
    translator's notes follow it as ``reference note label<TAB>text``.
    """
    try:
        db_path = resolve_bible(database)
        verses, db_vers = show_verses(
            db_path,
            reference,
            style_name=style,
            from_versification=from_versification,
            notes=notes,
        )
        if not verses:
            click.echo("No verses found.", err=True)
            return
        ref_style = RefStyle.named(style)
        for verse in verses:
            click.echo(format_verse(verse, ref_style, db_vers))
            for note in verse.notes:
                click.echo(format_note(verse, note, ref_style, db_vers))
    except _READ_ERRORS as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)


@main.command()
@click.argument("database")
@click.argument("query", required=False)
@click.option(
    "-p",
    "--phrase",
    default=None,
    help="Literal text to search for, matched as its words in sequence "
    "(use instead of QUERY).",
)
@click.option(
    "-n",
    "--limit",
    type=click.IntRange(min=1),
    default=20,
    show_default=True,
    help="Maximum number of verses to return.",
)
@click.option(
    "--in",
    "scope",
    default=None,
    help='Restrict the search to a reference (e.g. "Gen 1", "John").',
)
@click.option(
    "--order",
    type=click.Choice(["canonical", "relevance"]),
    default="canonical",
    show_default=True,
    help="Result order: canonical (verse order) or relevance (bm25 rank).",
)
@click.option(
    "--style",
    default="en-sbl",
    show_default=True,
    help="Reference style for labelling output and parsing --in.",
)
@click.option(
    "--strongs",
    multiple=True,
    help="Strong's number (H430 or G976), repeat to add queries.",
)
@click.option(
    "--and",
    "match_all",
    is_flag=True,
    help="Require all text and Strong's queries to match.",
)
def search(
    database: str,
    query: str | None,
    phrase: str | None,
    strongs: tuple[str, ...],
    match_all: bool,
    limit: int,
    scope: str | None,
    order: str,
    style: str,
) -> None:
    """Full-text search verse text with FTS5 QUERY.

    DATABASE is a Bible name on the search path (see ``list``) or a path to a
    ``.db`` file. QUERY is an SQLite FTS5 search expression (e.g. ``light``,
    ``"living water"``, ``love AND world``), in which punctuation is query
    syntax. To search for text as written, e.g. ``--phrase "so-called"``, give
    --phrase instead of QUERY. Output is ``reference<TAB>text``, in canonical
    verse order by default (use ``--order relevance`` for bm25 ranking).
    Add repeatable --strongs H430 or --strongs G976 queries, alone or with
    text. Queries are combined with OR; --and requires all of them.
    """
    if (query is not None and phrase is not None) or (
        query is None and phrase is None and not strongs
    ):
        click.echo(
            "Error: give QUERY, --phrase, or --strongs (QUERY and --phrase cannot be combined)",
            err=True,
        )
        sys.exit(1)
    try:
        db_path = resolve_bible(database)
        verses, total, db_vers = search_verses(
            db_path,
            query,
            phrase=phrase,
            strongs=strongs,
            match_all=match_all,
            limit=limit,
            scope=scope,
            order=order,
            style_name=style,
        )
        query_count = len(strongs) + int(query is not None or phrase is not None)
        if match_all and query_count == 1:
            click.echo("Warning: --and has no effect with only one query.", err=True)
        if not verses:
            click.echo("No matching verses.", err=True)
            return
        ref_style = RefStyle.named(style)
        for verse in verses:
            click.echo(format_verse(verse, ref_style, db_vers))
        if total > len(verses):
            click.echo(
                f"… showing {len(verses)} of {total} matches "
                f"(raise --limit to see more)",
                err=True,
            )
    except _READ_ERRORS as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)


@main.command()
@click.argument("database")
def info(database: str) -> None:
    """Show metadata and verse count for a Bible database.

    DATABASE is a Bible name on the search path (see ``list``) or a path to a
    ``.db`` file.
    """
    try:
        db_path = resolve_bible(database)
        with Database(db_path) as db:
            db.validate_schema()
            metadata = db.get_all_metadata()
            count = db.count_verses()
        for key, value in metadata.items():
            click.echo(f"{key}: {value}")
        click.echo(f"verses: {count}")
    except _READ_ERRORS as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)


@main.command(name="list")
def list_command() -> None:
    """List the Bible databases found on the search path.

    Each line is ``name<TAB>versification<TAB>verses<TAB>title``; the name is
    what ``show``, ``search``, and ``info`` accept in place of a path. The search
    path comes from the VERSIREF_BIBLE_PATH environment variable
    (os.pathsep-separated); when unset it is a single per-user data directory.
    """
    path = bible_search_path()
    databases = list_bibles()
    if not databases:
        searched = os.pathsep.join(str(d) for d in path)
        click.echo(
            f"No Bible databases found on the search path ({searched}).", err=True
        )
        click.echo(
            f"Set {ENV_VAR} or place .db files in one of those directories.", err=True
        )
        return
    for db_file in databases:
        versification = ""
        title = ""
        count = ""
        try:
            with Database(db_file) as db:
                versification = db.get_metadata("versification") or ""
                title = db.get_metadata("title") or ""
                count = str(db.count_verses())
        except (sqlite3.Error, OSError):
            title = "(unreadable)"
        click.echo(f"{db_file.stem}\t{versification}\t{count}\t{title}")


@main.command()
@click.argument("name", required=False)
def docs(name: str | None) -> None:
    """Print the filesystem path to the bundled documentation.

    With no argument, prints the path to the bundled docs directory. Pass a
    file NAME (e.g., querying.md) to print the path to that single doc.
    """
    docs_dir = files("versiref.bible") / "docs"
    if name is not None:
        target = docs_dir / name
        if not target.is_file():
            click.echo(f"Error: no such doc: {name}", err=True)
            sys.exit(1)
        click.echo(str(target))
    else:
        click.echo(str(docs_dir))


if __name__ == "__main__":
    main()
