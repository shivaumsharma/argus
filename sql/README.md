# SQL investigation: IEEE-CIS fraud data in PostgreSQL

Optional. The app, its tests and its deployment work without any of this.

[`features/`](features) is separate: it is the app's own DuckDB feature SQL, described in
[`docs/PRODUCTION.md`](../docs/PRODUCTION.md).

## Set up (Windows, no Docker needed)

1. Install PostgreSQL 16 from postgresql.org and create a database: `createdb -U postgres argus`
2. Accept the rules of Kaggle's `ieee-fraud-detection` competition, then put
   `train_transaction.csv` and `train_identity.csv` in `data/external/ieee_cis/`.
3. Load it (PowerShell):

```powershell
venv\Scripts\pip install -r requirements-sql.txt
$env:ARGUS_SQL_DSN = "postgresql://postgres:YOUR_PASSWORD@localhost:5432/argus"
venv\Scripts\python -m backend.sql_lab.load
```

**No Kaggle rows belong in this repo.** `data/external/` is git-ignored, the tests use made-up
rows, and saved results must be totals or rates, never individual transactions. The
[competition rules](https://www.kaggle.com/competitions/ieee-fraud-detection/rules) (read 25 Dec
2026) allow non-commercial use including academic research and education (7.A) and forbid
publishing or redistributing the data (7.B).

## Tables

Schema `ieee_cis`; full definition in [`schema.sql`](schema.sql).

| Table | One row is | Columns you will use |
|---|---|---|
| `transactions` | one payment | `transaction_id`, `is_fraud` (0/1), `transaction_dt`, `transaction_amt`, `product_cd`, `card1`-`card6`, `addr1`, `p_emaildomain`, `d1` |
| `identity` | device details for *some* payments | `transaction_id`, `device_type`, `device_info`, `id_01`-`id_38` |

Three traps in this data:

- `transaction_dt` is seconds from an unpublished start point, not a date. Day number is
  `transaction_dt / 86400`.
- `card1` is an anonymised code, not a card number. Many customers can share one value, so say
  "card1 value", not "customer".
- Many columns have gaps. `NULL = NULL` is not true in SQL, and `count(column)` skips NULLs.

## The 8 questions

| # | A colleague asks | Practises |
|---|---|---|
| 1 | Can I trust this load? Show rows per table, repeated transaction IDs, identity rows with no matching transaction, and the % missing for `card2`, `addr1`, `p_emaildomain` and `d1`. | data quality |
| 2 | Which product code loses us the most? For each: payments, fraud rate, fraud value, and its share of all fraud value. | grouping, window over a total |
| 3 | Is fraud more common when we have a device record? Compare with and without one, for each product code. | left join, NULL handling |
| 4 | On which 5 days did the fraud rate jump furthest above its previous 7-day average? | CTEs, moving window |
| 5 | Are rapid repeat payments riskier? Compare payments made within 60 seconds of the previous one on the same `card1` value with all others. | `LAG`, partitions |
| 6 | What are the 3 riskiest purchaser email domains in each product code, ignoring domains with under 500 payments there? | ranking within groups, `HAVING` |
| 7 | Which devices were used with 10 or more different `card1` values in a single day, and what was their fraud rate? | join, distinct counts |
| 8 | Which payments look like accidental double charges: same `card1`, `addr1`, product and amount within 10 minutes? How many, worth how much, and how many are marked fraud? | self-join or window, NULL-safe matching |

One worked answer to each is in [`queries/`](queries). Try the question before opening the file.

## Run the answers and the tuning tests

```powershell
venv\Scripts\python -m backend.sql_lab.run queries    # saves the 8 results in sql/results/
venv\Scripts\python -m backend.sql_lab.run tune       # two slow queries, before and after, with query plans
```

| Slow query | Change tested |
|---|---|
| Question 8: each payment looks up its earlier match | One pass over the table with a window function |
| Question 5: sorts the whole table by `card1` and time | An index that already holds that order and the needed columns |

Each version runs five times. `tune` fails if the two versions return different rows, and removes its index afterwards.

**Status: not yet run on the real data**, because downloading it needs a Kaggle login. There is no `sql/results/` folder, and no
speed or fraud figure to quote, until it is. The commands refuse to save results there unless the loaded data matches the real
dataset's known totals.
