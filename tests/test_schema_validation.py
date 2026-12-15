"""Tests for the product-identity marker and consumer-side schema check."""

import importlib.metadata
import sqlite3
from pathlib import Path

import pytest
from click.testing import CliRunner

from versiref import Versification
from versiref.bible import (
    Database,
    IncompatibleDatabaseError,
    build_database,
    search_verses,
    show_verses,
)
from versiref.bible.cli import main
from versiref.bible.database import FEATURES, KEY_REVISION_BEFORE_3_1, SCHEMA_VERSION

SAMPLE = "Joh 3:16 For God so loved the world, that he gave his only begotten Son.\n"


@pytest.fixture
def bible_db(tmp_path: Path) -> Path:
    source = tmp_path / "sample.cat"
    source.write_text(SAMPLE, encoding="utf-8")
    db_path = tmp_path / "sample.db"
    build_database(source, db_path, versification="eng", title="Sample")
    return db_path


def _set_meta(db_path: Path, key: str, value: str) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?)", (key, value)
    )
    conn.commit()
    conn.close()


def _del_meta(db_path: Path, key: str) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute("DELETE FROM metadata WHERE key = ?", (key,))
    conn.commit()
    conn.close()


def test_build_writes_format_marker(bible_db: Path) -> None:
    with Database(bible_db) as db:
        assert db.get_metadata("format") == "versiref-bible"
        db.validate_schema()  # does not raise


def test_validate_rejects_unmarked_legacy(bible_db: Path) -> None:
    _del_meta(bible_db, "format")
    with (
        Database(bible_db) as db,
        pytest.raises(IncompatibleDatabaseError, match="rebuild"),
    ):
        db.validate_schema()


def test_validate_rejects_foreign_product(bible_db: Path) -> None:
    _set_meta(bible_db, "format", "versiref-search")
    with (
        Database(bible_db) as db,
        pytest.raises(IncompatibleDatabaseError, match="versiref-search"),
    ):
        db.validate_schema()


@pytest.mark.parametrize("version", ["1.0", "2.0", "2.1"])
def test_validate_rejects_older_major(bible_db: Path, version: str) -> None:
    # 1.x has 8-digit verse keys; 2.x has keys from versiref < 0.14.0, whose
    # nabre book numbers and Greek Esther 1:1 order have since changed. Either
    # would silently return the wrong verses, so it is rejected to be rebuilt.
    _set_meta(bible_db, "schema_version", version)
    with (
        Database(bible_db) as db,
        pytest.raises(IncompatibleDatabaseError, match=r"incompatible.*rebuild"),
    ):
        db.validate_schema()


def test_validate_rejects_newer_major_without_rebuild_advice(bible_db: Path) -> None:
    _set_meta(bible_db, "schema_version", "4.0")
    with (
        Database(bible_db) as db,
        pytest.raises(IncompatibleDatabaseError, match="incompatible") as excinfo,
    ):
        db.validate_schema()
    assert "rebuild" not in str(excinfo.value)


def test_validate_rejects_unparseable_version(bible_db: Path) -> None:
    _set_meta(bible_db, "schema_version", "abc")
    with (
        Database(bible_db) as db,
        pytest.raises(IncompatibleDatabaseError, match="unparseable"),
    ):
        db.validate_schema()


def test_validate_accepts_higher_minor(bible_db: Path) -> None:
    # Same major, higher minor is forward-compatible (additive schema rule).
    _set_meta(bible_db, "schema_version", "3.9")
    with Database(bible_db) as db:
        db.validate_schema()  # does not raise


def test_show_rejects_foreign_db(bible_db: Path) -> None:
    _set_meta(bible_db, "format", "versiref-search")
    with pytest.raises(IncompatibleDatabaseError):
        show_verses(bible_db, "John 3:16")


def test_search_rejects_unmarked_db(bible_db: Path) -> None:
    _del_meta(bible_db, "format")
    with pytest.raises(IncompatibleDatabaseError):
        search_verses(bible_db, "loved")


def test_cli_info_rejects_foreign_db(bible_db: Path) -> None:
    _set_meta(bible_db, "format", "versiref-search")
    result = CliRunner().invoke(main, ["info", str(bible_db)])
    assert result.exit_code == 1
    assert "versiref-search" in result.output


def test_cli_show_rejects_unmarked_db(bible_db: Path) -> None:
    _del_meta(bible_db, "format")
    result = CliRunner().invoke(main, ["show", str(bible_db), "John 3:16"])
    assert result.exit_code == 1
    assert "rebuild the Bible" in result.output


def test_validate_rejects_non_sqlite_file(tmp_path: Path) -> None:
    junk = tmp_path / "junk.db"
    junk.write_text("not a database")
    with Database(junk) as db, pytest.raises(IncompatibleDatabaseError):
        db.validate_schema()


def test_cli_rejects_sqlite_without_metadata(tmp_path: Path) -> None:
    foreign = tmp_path / "foreign.db"
    conn = sqlite3.connect(foreign)
    conn.execute("CREATE TABLE x (a)")
    conn.commit()
    conn.close()
    for args in (["info", str(foreign)], ["show", str(foreign), "John 3:16"]):
        result = CliRunner().invoke(main, args)
        assert result.exit_code == 1
        assert "not a versiref-bible database" in result.output


def test_cli_unknown_style_is_reported(bible_db: Path) -> None:
    result = CliRunner().invoke(
        main, ["show", str(bible_db), "John 3:16", "--style", "bogus"]
    )
    assert result.exit_code == 1
    assert result.output.startswith("Error:")


def test_build_writes_current_schema_version(bible_db: Path) -> None:
    with Database(bible_db) as db:
        assert db.get_metadata("schema_version") == SCHEMA_VERSION


def test_require_feature_gates_a_later_minor(
    bible_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Core reads accept 3.0; individual features require their introduced minor.
    _set_meta(bible_db, "schema_version", "3.0")
    monkeypatch.setitem(FEATURES, "widgets", ("widgets", "3.2", "9.9.9"))
    with Database(bible_db) as db:
        db.validate_schema()  # the core reads still accept 3.0
        with pytest.raises(IncompatibleDatabaseError, match=r"rebuild.*>= 9\.9\.9"):
            db.require_feature("widgets")
    _set_meta(bible_db, "schema_version", "3.2")
    with Database(bible_db) as db:
        db.require_feature("widgets")  # does not raise


# --- Versification key revision ---


def test_build_writes_key_revision_and_versiref_version(bible_db: Path) -> None:
    with Database(bible_db) as db:
        assert db.get_metadata("versification_key_revision") == str(
            Versification.named("eng").key_revision
        )
        assert db.get_metadata("versiref_version") == importlib.metadata.version(
            "versiref"
        )


def test_validate_reads_3_0_as_revision_1(bible_db: Path) -> None:
    # 3.0 databases predate the key revision; their keys are revision 1's.
    assert KEY_REVISION_BEFORE_3_1 == 1
    assert Versification.named("eng").key_revision == 1
    _set_meta(bible_db, "schema_version", "3.0")
    _del_meta(bible_db, "versification_key_revision")
    _del_meta(bible_db, "versiref_version")
    with Database(bible_db) as db:
        db.validate_schema()  # does not raise


def test_validate_rejects_other_key_revision(bible_db: Path) -> None:
    _set_meta(bible_db, "versification_key_revision", "0")
    _set_meta(bible_db, "versiref_version", "0.16.0")
    with (
        Database(bible_db) as db,
        pytest.raises(IncompatibleDatabaseError) as excinfo,
    ):
        db.validate_schema()
    message = str(excinfo.value)
    assert "versiref 0.16.0" in message
    assert "eng verse keys (revision 0)" in message
    assert "rebuild the Bible" in message
    assert "uvx --with versiref==0.16.0 versiref-bible" in message


def test_validate_key_revision_mismatch_without_versiref_version(
    bible_db: Path,
) -> None:
    _set_meta(bible_db, "versification_key_revision", "0")
    _del_meta(bible_db, "versiref_version")
    with (
        Database(bible_db) as db,
        pytest.raises(IncompatibleDatabaseError, match="an older versiref") as e,
    ):
        db.validate_schema()
    assert "uvx" not in str(e.value)


def test_validate_rejects_unparseable_key_revision(bible_db: Path) -> None:
    _set_meta(bible_db, "versification_key_revision", "one")
    with (
        Database(bible_db) as db,
        pytest.raises(IncompatibleDatabaseError, match="unparseable"),
    ):
        db.validate_schema()


def test_validate_rejects_missing_versification(bible_db: Path) -> None:
    _del_meta(bible_db, "versification")
    with (
        Database(bible_db) as db,
        pytest.raises(IncompatibleDatabaseError, match="versification"),
    ):
        db.validate_schema()


def test_validate_rejects_unknown_versification(bible_db: Path) -> None:
    _set_meta(bible_db, "versification", "klingon")
    with (
        Database(bible_db) as db,
        pytest.raises(IncompatibleDatabaseError, match="klingon"),
    ):
        db.validate_schema()


@pytest.mark.parametrize(
    "args",
    [["show", "John 3:16"], ["search", "loved"], ["info"]],
)
def test_cli_reports_other_key_revision(bible_db: Path, args: list[str]) -> None:
    _set_meta(bible_db, "versification_key_revision", "0")
    result = CliRunner().invoke(main, [args[0], str(bible_db), *args[1:]])
    assert result.exit_code == 1
    assert "Error:" in result.output
    assert "revision 0" in result.output
