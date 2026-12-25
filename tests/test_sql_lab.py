"""The SQL loader, checked on a few made-up rows (never Kaggle rows).

Needs an empty throwaway PostgreSQL database in ARGUS_SQL_TEST_DSN and skips without one. It is a
different variable from ARGUS_SQL_DSN so that running the tests can never replace a real load.
"""

import csv
import os

import pytest

psycopg = pytest.importorskip("psycopg")

from backend.sql_lab.load import load  # noqa: E402

DSN = os.environ.get("ARGUS_SQL_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="ARGUS_SQL_TEST_DSN is not set")

TRANSACTION_HEADER = (["TransactionID", "isFraud", "TransactionDT", "TransactionAmt", "ProductCD"]
                      + [f"card{i}" for i in range(1, 7)] + ["addr1", "addr2", "dist1", "dist2"]
                      + ["P_emaildomain", "R_emaildomain"] + [f"C{i}" for i in range(1, 15)]
                      + [f"D{i}" for i in range(1, 16)] + [f"M{i}" for i in range(1, 10)] + ["V1", "V2"])
IDENTITY_HEADER = ["TransactionID"] + [f"id_{i:02d}" for i in range(1, 39)] + ["DeviceType", "DeviceInfo"]


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, header, restval="")
        writer.writeheader()
        writer.writerows(rows)


def transaction(transaction_id, **values):
    return {"TransactionID": transaction_id, "isFraud": 0, "TransactionDT": 86400,
            "TransactionAmt": 10, "ProductCD": "W", "card1": 1000, **values}


@pytest.fixture
def source(tmp_path):
    def _write(transactions, identity):
        write_csv(tmp_path / "train_transaction.csv", TRANSACTION_HEADER, transactions)
        write_csv(tmp_path / "train_identity.csv", IDENTITY_HEADER, identity)
        return tmp_path
    return _write


def query(sql):
    with psycopg.connect(DSN) as conn:
        return conn.execute(sql).fetchall()


def test_values_arrive_with_the_right_types_and_blanks_become_null(source):
    folder = source(
        [transaction(1, isFraud=1, TransactionAmt="68.5", card2="321.0", M4="M0", V1="9"), transaction(2)],
        [{"TransactionID": 1, "id_01": "-5.0", "id_33": "2220x1080", "DeviceInfo": "Test, phone"}])
    assert load(DSN, folder) == {"transactions": 2, "identity": 1}
    rows = query("SELECT transaction_id, is_fraud, transaction_amt::float, card2, m4, p_emaildomain "
                 "FROM ieee_cis.transactions ORDER BY 1")
    assert rows == [(1, 1, 68.5, 321, "M0", None), (2, 0, 10.0, None, None, None)]
    assert query("SELECT id_01, id_33, device_info, device_type FROM ieee_cis.identity") == [
        (-5.0, "2220x1080", "Test, phone", None)]


def test_reload_replaces_rows_instead_of_adding_them(source):
    load(DSN, source([transaction(1), transaction(2)], []))
    assert load(DSN, source([transaction(3)], [])) == {"transactions": 1, "identity": 0}
    assert query("SELECT transaction_id FROM ieee_cis.transactions") == [(3,)]


def test_duplicate_ids_fail_and_keep_the_previous_load(source):
    load(DSN, source([transaction(1)], []))
    with pytest.raises(psycopg.errors.UniqueViolation):
        load(DSN, source([transaction(7), transaction(7)], []))
    assert query("SELECT transaction_id FROM ieee_cis.transactions") == [(1,)]


def test_identity_row_without_a_transaction_is_loaded_so_a_query_can_find_it(source):
    load(DSN, source([transaction(1)], [{"TransactionID": 99}]))
    assert query("SELECT transaction_id FROM ieee_cis.identity") == [(99,)]


def test_missing_file_and_missing_column_are_named(source, tmp_path):
    with pytest.raises(FileNotFoundError, match="train_transaction.csv, train_identity.csv"):
        load(DSN, tmp_path)
    folder = source([transaction(1)], [])
    write_csv(folder / "train_identity.csv", IDENTITY_HEADER[:-1], [])
    with pytest.raises(ValueError, match="train_identity.csv is missing columns: device_info"):
        load(DSN, folder)
