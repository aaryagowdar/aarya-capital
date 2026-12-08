"""Offline stand-in for the gspread spreadsheet handle `bot/archive.py` writes.

Records what would have been written. Two assertions matter and this fake
exists to make both of them cheap:

`assert_not_called()` under DRY_RUN - invariant 5 says a dry run writes data/
files but never touches Sheets.

PLAN.md section 4 requires ONE batched `append_rows` per worksheet per session
rather than v2's per-row appends, so both call styles are tracked separately
and `tests/test_archive.py` asserts `append_row` is never reached at all.

**Missing worksheets raise, exactly as gspread does.** A fake whose
`worksheet()` always succeeds would never exercise the create-on-demand path,
and the four archive tabs do not exist on the real sheet - so that path runs on
the very first live session or not at all. This is the same trap
docs/LESSONS.md records twice: a fixture that cannot reach a branch proves
nothing about that branch.
"""

from typing import Any


class WorksheetNotFound(Exception):
    """Mirrors gspread.exceptions.WorksheetNotFound. `bot/archive.py` matches
    on the type name rather than importing gspread, so the name matters."""


class FakeWorksheet:
    def __init__(self, title: str, rows: list[list[Any]] | None = None) -> None:
        self.title = title
        self.append_rows_calls: list[list[list[Any]]] = []
        self.append_row_calls: list[list[Any]] = []
        self._rows: list[list[Any]] = list(rows or [])

    def append_rows(self, rows: list[list[Any]], *args: Any, **kwargs: Any) -> None:
        self.append_rows_calls.append(rows)
        self._rows.extend(rows)

    def append_row(self, row: list[Any], *args: Any, **kwargs: Any) -> None:
        self.append_row_calls.append(row)
        self._rows.append(row)

    def get_all_values(self) -> list[list[Any]]:
        return list(self._rows)

    @property
    def rows(self) -> list[list[Any]]:
        return list(self._rows)


class FakeSheetsClient:
    def __init__(
        self,
        existing: dict[str, list[list[Any]]] | None = None,
        *,
        fail_open: bool = False,
        fail_worksheets: tuple[str, ...] = (),
    ) -> None:
        """`existing` seeds worksheets that already have content, so the
        header-on-empty branch can be tested both ways. `fail_open` and
        `fail_worksheets` drive the fail-soft paths with clients that genuinely
        raise rather than with data that happens to be empty."""
        self.worksheets: dict[str, FakeWorksheet] = {
            title: FakeWorksheet(title, rows) for title, rows in (existing or {}).items()
        }
        self.opened: list[str] = []
        self.created: list[str] = []
        self.fail_open = fail_open
        self.fail_worksheets = fail_worksheets

    # -- gspread surface ---------------------------------------------------

    def open(self, name: str) -> "FakeSheetsClient":
        if self.fail_open:
            raise RuntimeError("spreadsheet unavailable")
        self.opened.append(name)
        return self

    def worksheet(self, title: str) -> FakeWorksheet:
        if title in self.fail_worksheets:
            raise RuntimeError(f"{title} is unwritable")
        if title not in self.worksheets:
            raise WorksheetNotFound(title)
        return self.worksheets[title]

    def add_worksheet(self, title: str, rows: int = 100, cols: int = 20) -> FakeWorksheet:
        if title in self.fail_worksheets:
            raise RuntimeError(f"{title} cannot be created")
        self.created.append(title)
        worksheet = FakeWorksheet(title)
        self.worksheets[title] = worksheet
        return worksheet

    @property
    def sheet1(self) -> FakeWorksheet:
        return self.worksheets.setdefault("Sheet1", FakeWorksheet("Sheet1"))

    # -- test helpers ------------------------------------------------------

    def tab(self, title: str) -> FakeWorksheet:
        """A worksheet for assertions, without creating one. An untouched tab
        reads as zero calls rather than raising, so a test can assert that
        nothing was written to it."""
        return self.worksheets.get(title) or FakeWorksheet(title)

    @property
    def append_rows_count(self) -> int:
        return sum(len(ws.append_rows_calls) for ws in self.worksheets.values())

    @property
    def append_row_count(self) -> int:
        """v2's per-row append. PLAN.md section 4 forbids it; this must stay 0."""
        return sum(len(ws.append_row_calls) for ws in self.worksheets.values())

    @property
    def call_count(self) -> int:
        return self.append_rows_count + self.append_row_count

    def assert_not_called(self) -> None:
        if self.opened or self.call_count or self.created:
            raise AssertionError(
                f"Expected no Sheets activity, got opened={self.opened}, "
                f"created={self.created} and {self.call_count} write call(s)."
            )
