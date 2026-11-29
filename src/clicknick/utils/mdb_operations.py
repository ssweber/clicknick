"""Database operations for the Address Editor.

Provides connection management and CRUD operations for the MDB database.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import pyodbc
from pyclickplc.addresses import format_address_display, get_addr_key, parse_address
from pyclickplc.banks import DEFAULT_RETENTIVE, MEMORY_TYPE_TO_DATA_TYPE, DataType

from ..models.address_row import AddressRow
from .jet_sidecar import JetConnection
from .mdb_shared import create_access_connection, find_click_database

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from typing import Any

# The SC_.mdb column that each editable AddressRow field is stored in, in the order that an
# UPDATE sets them.
FIELD_COLUMNS = {
    "nickname": "Nickname",
    "comment": "Comment",
    "initial_value": "InitialValue",
    "retentive": "Retentive",
}


class MdbConnection:
    """Wrapper for MDB database operations."""

    def __init__(self, db_path: str):
        """Initialize with a database path.

        Args:
            db_path: Full path to the SC_.mdb file
        """
        self.db_path = db_path
        self._conn: pyodbc.Connection | JetConnection | None = None

    @classmethod
    def from_click_window(cls, click_pid: int, click_hwnd: int) -> MdbConnection:
        """Create connection from Click window info.

        Args:
            click_pid: Process ID of the CLICK software
            click_hwnd: Window handle of the CLICK software

        Returns:
            MdbConnection instance configured for the database

        Raises:
            FileNotFoundError: If the database cannot be located
        """
        db_path = find_click_database(click_pid, click_hwnd)
        if not db_path:
            raise FileNotFoundError("Could not locate CLICK database")
        return cls(db_path)

    def connect(self) -> None:
        """Establish database connection.

        Raises:
            RuntimeError: If no database backend can connect
        """
        self._conn = create_access_connection(self.db_path)

    def close(self) -> None:
        """Close the database connection."""
        if self._conn:
            self._conn.close()
            self._conn = None

    @property
    def is_connected(self) -> bool:
        """Check if the connection is active."""
        return self._conn is not None

    def __enter__(self) -> MdbConnection:
        """Context manager entry."""
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        """Context manager exit."""
        self.close()


def get_data_for_type(
    all_rows: dict[int, AddressRow], memory_type: str
) -> dict[int, dict[str, str | bool | int]]:
    """Extract data for a specific memory type from all_rows.

    This replaces load_nicknames_for_type for cases where all data
    is already loaded.

    Args:
        all_rows: Dict mapping AddrKey to AddressRow (from load_all_addresses)
        memory_type: The memory type to filter (X, Y, C, etc.)

    Returns:
        Dict mapping address (int) to dict with keys:
        nickname, comment, used, data_type, initial_value, retentive
    """
    result: dict[int, dict[str, str | bool | int]] = {}
    for row in all_rows.values():
        if row.memory_type == memory_type:
            result[row.address] = {
                "nickname": row.nickname,
                "comment": row.comment,
                "used": row.used,
                "data_type": row.data_type,
                "initial_value": row.initial_value,
                "retentive": row.retentive,
            }
    return result


def load_all_addresses(conn: MdbConnection) -> dict[int, AddressRow]:
    """Load ALL addresses from database.

    Args:
        conn: Active database connection

    Returns:
        Dict mapping AddrKey to AddressRow

    Raises:
        RuntimeError: If not connected
    """
    if not conn._conn:
        raise RuntimeError("Not connected to database")

    # Note: We don't need to select keys that match the defaults strictly,
    # but selecting them allows us to handle overrides correctly.
    query = """
        SELECT AddrKey, MemoryType, Address, Nickname, Comment, Use, DataType, InitialValue, Retentive
        FROM address
        ORDER BY AddrKey
    """
    if isinstance(conn._conn, JetConnection):
        raw_rows = conn._conn.load_addresses()
    else:
        cursor = conn._conn.cursor()
        try:
            cursor.execute(query)
            raw_rows = cursor.fetchall()
        finally:
            cursor.close()

    result: dict[int, AddressRow] = {}

    for row in raw_rows:
        (
            addr_key,
            memory_type,
            address,
            nickname,
            comment,
            used,
            data_type,
            initial_value,
            retentive,
        ) = row

        # Handle DB Nulls and Defaults
        # If DB DataType is NULL, fallback to the hardcoded default for that memory type
        if data_type is None:
            final_data_type = MEMORY_TYPE_TO_DATA_TYPE.get(memory_type, DataType.BIT)
        else:
            final_data_type = data_type

        # If DB Retentive is NULL, fallback to hardcoded default
        if retentive is None:
            final_retentive = DEFAULT_RETENTIVE.get(memory_type, False)
        else:
            final_retentive = bool(retentive)

        # Create the row.
        # __post_init__ will automatically set original_nickname = nickname, etc.
        result[addr_key] = AddressRow(
            memory_type=memory_type,
            address=int(address),
            nickname=nickname or "",
            comment=comment or "",
            used=bool(used),
            data_type=final_data_type,
            initial_value=initial_value or "",
            retentive=final_retentive,
        )

    return result


def _delete_rows(cursor, rows: list[AddressRow]) -> int:
    """Helper: Delete rows regardless of existence."""
    # We can use executemany here for performance since the logic is simple
    params = [(row.addr_key,) for row in rows]
    cursor.executemany("DELETE FROM address WHERE AddrKey = ?", params)
    return len(rows)  # Assuming success if no exception raised


def stored_row(row: AddressRow) -> AddressRow:
    """Return *row* as SC_.mdb holds it after ``save_changes`` inserts or deletes it.

    An update by ``save_changes`` writes only the fields that the user changed. In each of
    those fields, SC_.mdb then holds the value that this function returns. The other columns
    keep what SC_.mdb held.

    CLICK stores '0' as the InitialValue of a row that it creates with none, for every data
    type except TXT. For TXT it stores NULL. CLICK holds '' after File > Open. CLICK reads
    '' and '0' the same way. Any other value is stored as it is.

    A row that ``save_changes`` deletes has no content, and SC_.mdb then holds no row for it.
    The store then shows the address's default row, whose initial value is empty, so this
    function returns the row with an empty initial value.
    """
    if row.needs_full_delete(is_dirty=True):
        return replace(row, initial_value="")
    if row.initial_value == "" and row.data_type != DataType.TXT:
        return replace(row, initial_value="0")
    return row


def _check_fields(changed_fields: Mapping[int, Collection[str]]) -> None:
    """Raise ``ValueError`` if *changed_fields* names a field that ClickNick does not write."""
    unknown = set().union(*changed_fields.values()) - FIELD_COLUMNS.keys()
    if unknown:
        raise ValueError(f"ClickNick cannot write these fields to SC_.mdb: {sorted(unknown)}")


def _changed_columns(fields: Collection[str]) -> list[str]:
    """Return the SC_.mdb columns that hold *fields*, in the order of ``FIELD_COLUMNS``."""
    return [column for field, column in FIELD_COLUMNS.items() if field in fields]


def _column_values(row: AddressRow) -> dict[str, Any]:
    """Return the value that *row* stores in each column of ``FIELD_COLUMNS``."""
    return {
        "Nickname": row.nickname,
        "Comment": row.comment,
        "InitialValue": stored_row(row).initial_value,
        "Retentive": bool(row.retentive),
    }


def _upsert_rows(
    cursor, rows: list[AddressRow], changed_fields: Mapping[int, Collection[str]]
) -> int:
    """Update each row of *rows* that SC_.mdb holds, and insert the others.

    An update sets only the columns of the row's fields in *changed_fields*. A row that
    *changed_fields* does not name is not updated. An insert writes every column.
    """
    modified_count = 0

    for row in rows:
        # Check SC_.mdb itself for the row. CLICK can add a row after ClickNick read the file.
        cursor.execute("SELECT Count(*) FROM address WHERE AddrKey = ?", (row.addr_key,))
        count = cursor.fetchone()[0]

        if count > 0:
            columns = _changed_columns(changed_fields.get(row.addr_key, ()))
            if columns:
                values = _column_values(row)
                assignments = ", ".join(f"{column} = ?" for column in columns)
                cursor.execute(
                    f"UPDATE address SET {assignments} WHERE AddrKey = ?",
                    (*(values[column] for column in columns), row.addr_key),
                )
        else:
            values = _column_values(row)
            cursor.execute(
                """
                INSERT INTO address (
                    AddrKey, MemoryType, Address, DataType,
                    Nickname, Comment, InitialValue, Retentive
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row.addr_key,
                    row.memory_type,
                    row.address,
                    row.data_type,
                    *(values[column] for column in FIELD_COLUMNS.values()),
                ),
            )
        modified_count += 1

    return modified_count


def save_changes(
    conn: MdbConnection,
    rows: Sequence[AddressRow],
    changed_fields: Mapping[int, Collection[str]],
) -> int:
    """Write *rows* to SC_.mdb in one transaction, and return the number of rows.

    *changed_fields* maps the addr_key of a row to the fields that the user changed in it.
    A row with no content that the program does not use is deleted. SC_.mdb then holds no
    row for its address. For a row that SC_.mdb holds, this function updates only the
    columns of its changed fields. SC_.mdb keeps the values in the other columns, so a value
    that CLICK wrote after ClickNick read the file stays. A row that SC_.mdb does not hold is
    inserted with every column.

    Raises:
        RuntimeError: The connection is not open.
        ValueError: *changed_fields* names a field that ClickNick does not write to SC_.mdb.
            Nothing is written.
    """
    if not conn._conn:
        raise RuntimeError("Not connected to database")
    _check_fields(changed_fields)

    to_delete = []
    to_upsert = []

    for row in rows:
        if row.needs_full_delete(is_dirty=True):
            to_delete.append(row)
        else:
            to_upsert.append(row)

    if isinstance(conn._conn, JetConnection):
        upserts = []
        for row in to_upsert:
            values = _column_values(row)
            upserts.append(
                [
                    row.addr_key,
                    row.memory_type,
                    str(row.address),
                    int(row.data_type),
                    *(values[column] for column in FIELD_COLUMNS.values()),
                    # The columns that the worker updates if SC_.mdb holds the row.
                    _changed_columns(changed_fields.get(row.addr_key, ())),
                ]
            )
        return conn._conn.save_addresses([row.addr_key for row in to_delete], upserts)

    cursor = conn._conn.cursor()
    total_modified = 0

    try:
        if to_delete:
            total_modified += _delete_rows(cursor, to_delete)

        if to_upsert:
            total_modified += _upsert_rows(cursor, to_upsert, changed_fields)

        conn._conn.commit()
        return total_modified

    except Exception:
        conn._conn.rollback()
        raise
    finally:
        cursor.close()


def ensure_addresses_exist(db_path: str, addresses: Sequence[str]) -> dict[str, Any]:
    """Ensure all requested addresses exist in the MDB address table.

    Args:
        db_path: Full path to SC_.mdb
        addresses: Address strings such as "X001", "CT1", or endpoint ranges "X001..X005"

    Returns:
        Summary with deterministic counts and normalized address strings.
    """
    db_path_obj = Path(db_path)
    if not db_path_obj.exists():
        raise FileNotFoundError(f"MDB file not found: {db_path_obj}")

    requested_keys: set[int] = set()
    requested_pairs: list[tuple[str, int]] = []

    def _add_candidate(candidate: str) -> None:
        memory_type, address = parse_address(candidate.strip().upper())
        addr_key = get_addr_key(memory_type, address)
        if addr_key in requested_keys:
            return
        requested_keys.add(addr_key)
        requested_pairs.append((memory_type, address))

    for raw in addresses:
        token = raw.strip().upper()
        if not token:
            continue
        if ".." in token:
            left_raw, right_raw = token.split("..", 1)
            _add_candidate(left_raw)
            _add_candidate(right_raw)
            continue
        _add_candidate(token)

    parsed_addresses = [format_address_display(mem, addr) for mem, addr in requested_pairs]
    requested_count = len(parsed_addresses)

    with MdbConnection(str(db_path_obj)) as conn:
        existing = load_all_addresses(conn)
        existing_keys = set(existing.keys())

        missing_rows: list[AddressRow] = []
        for memory_type, address in requested_pairs:
            addr_key = get_addr_key(memory_type, address)
            if addr_key in existing_keys:
                continue

            missing_rows.append(
                AddressRow(
                    memory_type=memory_type,
                    address=address,
                    nickname="",
                    comment="",
                    used=True,
                    data_type=MEMORY_TYPE_TO_DATA_TYPE.get(memory_type, DataType.BIT),
                    initial_value="",
                    retentive=DEFAULT_RETENTIVE.get(memory_type, False),
                )
            )

        if missing_rows:
            # No field is changed, so a row that CLICK adds before this write is not updated.
            save_changes(conn, missing_rows, {})

    inserted_count = len(missing_rows)
    existing_count = requested_count - inserted_count
    return {
        "db_path": str(db_path_obj),
        "requested_count": requested_count,
        "inserted_count": inserted_count,
        "existing_count": existing_count,
        "parsed_addresses": parsed_addresses,
    }
