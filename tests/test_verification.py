"""Regression tests for the legacy MDB/CDV verification action."""

from types import SimpleNamespace

from pyclickplc.addresses import get_addr_key
from pyclickplc.banks import DataType

from clicknick.data.address_store import AddressStore
from clicknick.models.address_row import AddressRow
from clicknick.models.validation import CARRIAGE_RETURN_ERROR
from clicknick.utils import mdb_operations
from clicknick.utils.verification import verify_mdb_addresses


class _DatabaseSource:
    """CLICK's database, holding the rows that the test gives it."""

    supports_used_field = True
    stored_row = staticmethod(mdb_operations.stored_row)
    file_path = "test.mdb"
    is_read_only = False
    is_database = True

    def __init__(self, rows):
        self._rows = rows

    def load_all_addresses(self):
        return dict(self._rows)

    def save_changes(self, rows, changed_fields):
        return len(rows)


def _verify_row(row: AddressRow) -> list[str]:
    shared_data = SimpleNamespace(visible_state={row.addr_key: row})
    return verify_mdb_addresses(shared_data)


def test_verify_accepts_ordinary_x_nickname() -> None:
    row = AddressRow(memory_type="X", address=1, nickname="StartButton")

    assert _verify_row(row) == []


def test_verify_accepts_loaded_x_system_nickname() -> None:
    row = AddressRow(memory_type="X", address=1, nickname="_IO1_Module_Error")

    assert _verify_row(row) == []


def test_verify_still_rejects_non_io_leading_underscore_on_x() -> None:
    row = AddressRow(memory_type="X", address=1, nickname="_StartButton")

    issues = _verify_row(row)

    assert len(issues) == 1
    assert "X1 nickname invalid" in issues[0]
    assert "Cannot start with _" in issues[0]


def test_verify_reports_the_store_error_for_a_text_carriage_return() -> None:
    """pyclickplc accepts a Text carriage return, and the store shows an error for it.

    Verify reports the store's error, so it agrees with the Address Editor.
    """
    txt1 = get_addr_key("TXT", 1)
    store = AddressStore(
        _DatabaseSource({txt1: AddressRow("TXT", 1, initial_value="\r", data_type=DataType.TXT)})
    )
    store.load_initial_data()

    assert verify_mdb_addresses(store) == [
        f"MDB: TXT1 initial value invalid: {CARRIAGE_RETURN_ERROR}"
    ]


def test_verify_reports_no_issue_for_a_text_initial_value_warning() -> None:
    """The store warns that a CLICK PLC starts a TXT whose initial value is ``€`` with ACh.

    A warning is not an error, so Verify lists nothing for it.
    """
    txt1 = get_addr_key("TXT", 1)
    store = AddressStore(
        _DatabaseSource({txt1: AddressRow("TXT", 1, initial_value="€", data_type=DataType.TXT)})
    )
    store.load_initial_data()

    assert "ACh" in store.visible_state[txt1].initial_value_warning
    assert verify_mdb_addresses(store) == []
