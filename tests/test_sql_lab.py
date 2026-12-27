"""The SQL loader, checked on a few made-up rows (never Kaggle rows).

Needs an empty throwaway PostgreSQL database in ARGUS_SQL_TEST_DSN and skips without one. It is a
different variable from ARGUS_SQL_DSN so that running the tests can never replace a real load.
"""

import csv
import os

import pytest

psycopg = pytest.importorskip("psycopg")

from backend.sql_lab.load import load  # noqa: E402
from backend.sql_lab.run import main as run_main, read_sql, run_tuning  # noqa: E402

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


# --- The investigation queries, against rows small enough to work out by hand ---

def answer(name):
    return query(read_sql(f"queries/{name}.sql"))


def test_q1_counts_gaps_and_orphans(source):
    load(DSN, source([transaction(1, card2="5.0", P_emaildomain="a.test"), transaction(2), transaction(3), transaction(4)],
                     [{"TransactionID": 1}, {"TransactionID": 99}]))
    assert [float(value) for _, _, value in answer("q1_load_checks")] == [4, 2, 0, 1, 75, 100, 75, 100]


def test_q2_ranks_products_by_fraud_value_not_by_rate(source):
    load(DSN, source([transaction(1, ProductCD="C", isFraud=1, TransactionAmt=30),
                      transaction(2, ProductCD="W", isFraud=1, TransactionAmt=70),
                      transaction(3, ProductCD="W", TransactionAmt=500), transaction(4, ProductCD="H")], []))
    rows = [tuple(None if v is None else str(v) for v in row) for row in answer("q2_loss_by_product")]
    assert rows == [("W", "2", "50.00", "70", "70.0"), ("C", "1", "100.00", "30", "30.0"), ("H", "1", "0.00", None, None)]


def test_q3_keeps_payments_without_a_device_record(source):
    load(DSN, source([transaction(1, isFraud=1), transaction(2), transaction(3)], [{"TransactionID": 1}]))
    assert [(p, d, n, float(r)) for p, d, n, r in answer("q3_device_record")] == [("W", False, 2, 0), ("W", True, 1, 100)]


def test_q4_leaves_the_spike_out_of_its_own_baseline_and_needs_a_full_week(source):
    rows, next_id = [], 1
    for day in range(1, 10):
        for n in range(4):
            fraud = int(day == 9 and n < 2 or day == 1 and n == 0)
            rows.append(transaction(next_id, TransactionDT=day * 86400 + n, isFraud=fraud))
            next_id += 1
    load(DSN, source(rows, []))
    result = [(d, n, float(r), float(b), float(j)) for d, n, r, b, j in answer("q4_fraud_rate_jumps")]
    # Day 9 looks back on days 2-8 (no fraud); day 8 looks back on days 1-7 (1 fraud in 28).
    assert result == [(9, 4, 50.0, 0.0, 50.0), (8, 4, 0.0, 3.57, -3.57)]


def test_q5_splits_at_60_seconds_within_a_card1_value(source):
    load(DSN, source([transaction(1, TransactionDT=100000), transaction(2, TransactionDT=100060, isFraud=1),
                      transaction(3, TransactionDT=100121), transaction(4, TransactionDT=100122, card1=2000)], []))
    assert {timing: (n, float(rate)) for timing, n, rate in answer("q5_rapid_repeats")} == {
        "within 60 seconds": (1, 100), "later than 60 seconds": (1, 0), "first payment seen on this card1": (2, 0)}


def test_q6_ignores_domains_below_500_payments_and_ranks_the_rest(source):
    rows = []
    for domain, count, frauds in (("a.test", 500, 50), ("b.test", 500, 5), ("tiny.test", 499, 499),
                                  ("c.test", 500, 20), ("d.test", 500, 1)):
        rows += [transaction(len(rows) + i, P_emaildomain=domain, isFraud=int(i < frauds)) for i in range(count)]
    load(DSN, source(rows, []))
    assert [(rank, domain) for _, rank, domain, _, _ in answer("q6_email_domains")] == [
        (1, "a.test"), (2, "c.test"), (3, "b.test")]


def test_q7_counts_different_card1_values_not_payments(source):
    busy = [transaction(i, card1=i, isFraud=int(i == 1)) for i in range(1, 11)]
    repeat = [transaction(100 + i, card1=7) for i in range(12)]
    load(DSN, source(busy + repeat, [{"TransactionID": t["TransactionID"], "DeviceInfo": "Busy" if t["card1"] == t["TransactionID"] else "Same card"}
                                     for t in busy + repeat]))
    assert [(d, days, cards, n, float(r)) for d, days, cards, n, r in answer("q7_busy_devices")] == [("Busy", 1, 10, 10, 10)]


def test_q8_matches_missing_addresses_and_agrees_with_the_slow_version(source):
    load(DSN, source([transaction(1, TransactionDT=1000), transaction(2, TransactionDT=1600, isFraud=1),   # repeat, addr1 missing
                      transaction(3, TransactionDT=2201),                                                 # 601 s later: too late
                      transaction(4, TransactionDT=2202, TransactionAmt=11),                              # other amount
                      transaction(5, TransactionDT=2203, addr1="299.0")], []))                            # other address
    fast = answer("q8_double_charges")
    assert [float(v) for v in fast[0]] == [1, 10, 1, 100]
    assert fast == query(read_sql("tuning/t1_double_charges_before.sql"))


def test_tuning_saves_plans_and_leaves_no_index_behind(source, tmp_path):
    load(DSN, source([transaction(1), transaction(2)], []))
    with psycopg.connect(DSN, autocommit=True) as conn:
        report = run_tuning(conn, tmp_path)
    assert set(report["experiments"]) == {"t1_double_charges", "t2_rapid_repeats"}
    assert "Execution Time" in (tmp_path / "t2_after_plan.txt").read_text()
    assert query("SELECT count(*) FROM pg_indexes WHERE schemaname = 'ieee_cis' AND indexname LIKE '%card1%'") == [(0,)]


def test_sample_numbers_cannot_be_saved_as_real_results(source, monkeypatch):
    load(DSN, source([transaction(1)], []))
    monkeypatch.setattr("sys.argv", ["run", "queries", "--dsn", DSN])
    with pytest.raises(SystemExit):
        run_main()
