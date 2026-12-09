from pathlib import Path
import sqlite3
import pandas as pd
import os

BASE = Path(__file__).resolve().parent.parent
SOURCE = BASE / "output" / "analytics"
DB = BASE / "database" / "courier_analytics.db"
TEMP = DB.with_suffix(".building.db")

if TEMP.exists():
    TEMP.unlink()

conn = sqlite3.connect(TEMP)

try:

    conn.execute("PRAGMA foreign_keys = ON")

    tables = [
        "fact_shifts",
        "fact_deliveries",
        "monthly_reference",
        "monthly_performance",
        "verified_days_off"
    ]

    primary_keys = {
        "fact_shifts": ["Shift_ID"],
        "fact_deliveries": ["Order_ID"],
        "monthly_reference": ["Month"],
        "monthly_performance": ["Month"],
        "verified_days_off": ["Shift_Date"]
    }

    def quote(name):
        return '"' + name.replace('"', '""') + '"'

    def sql_type(series):

        if pd.api.types.is_bool_dtype(series):
            return "INTEGER"

        if pd.api.types.is_integer_dtype(series):
            return "INTEGER"

        if pd.api.types.is_numeric_dtype(series):
            return "REAL"

        return "TEXT"

    for table in tables:

        path = SOURCE / f"{table}.csv"

        d = pd.read_csv(path, low_memory=False)

        keys = primary_keys[table]

        assert d[keys].notna().all().all()
        assert not d.duplicated(keys).any()

        definitions = []

        for column in d.columns:

            field = (
                f"{quote(column)} "
                f"{sql_type(d[column])}"
            )

            if column in keys:
                field += " NOT NULL"

            definitions.append(field)

        definitions.append(
            "PRIMARY KEY (" +
            ", ".join(map(quote, keys)) +
            ")"
        )

        if table == "fact_deliveries":

            definitions.append(
                'FOREIGN KEY ("Shift_ID") '
                'REFERENCES fact_shifts ("Shift_ID")'
            )

            definitions.append(
                'CHECK ("Duration_Minutes" >= 0)'
            )

            definitions.append(
                'CHECK ("Distance_km" > 0)'
            )

        if table == "fact_shifts":

            definitions.append(
                'CHECK ("Working_Minutes" > 0)'
            )

        schema = (
            f"CREATE TABLE {quote(table)} (" +
            ", ".join(definitions) +
            ")"
        )

        conn.execute(schema)

        d.to_sql(
            table,
            conn,
            if_exists="append",
            index=False
        )

        print(f"Imported {table}: {len(d)} rows")

    # DATABASE INDEXES

    conn.executescript("""

    CREATE INDEX idx_delivery_date
    ON fact_deliveries (Delivery_Date);

    CREATE INDEX idx_delivery_shift
    ON fact_deliveries (Shift_ID);

    CREATE INDEX idx_delivery_month
    ON fact_deliveries (Dataset_Month);

    CREATE INDEX idx_shift_date
    ON fact_shifts (Shift_Date);

    CREATE INDEX idx_shift_month
    ON fact_shifts (Dataset_Month);

    """)

    # ANALYTICAL SQL VIEWS

    conn.executescript("""

    CREATE VIEW vw_daily_performance AS

    WITH deliveries AS (

        SELECT

            Delivery_Date AS Date,

            COUNT(*) AS Orders,

            SUM(Distance_km) AS Distance_km,

            AVG(
                CASE
                    WHEN Include_Duration_KPI = 1
                    THEN Duration_Minutes
                END
            ) AS Avg_Duration_Minutes

        FROM fact_deliveries

        GROUP BY Delivery_Date

    ),

    shifts AS (

        SELECT

            Shift_Date AS Date,

            COUNT(*) AS Shifts,

            SUM(Working_Minutes) AS Working_Minutes

        FROM fact_shifts

        GROUP BY Shift_Date

    )

    SELECT

        s.Date,
        s.Shifts,
        s.Working_Minutes,

        ROUND(s.Working_Minutes / 60.0, 4)
            AS Working_Hours,

        COALESCE(d.Orders, 0) AS Orders,

        ROUND(COALESCE(d.Distance_km, 0), 2)
            AS Distance_km,

        ROUND(d.Avg_Duration_Minutes, 2)
            AS Avg_Duration_Minutes,

        ROUND(
            COALESCE(d.Orders, 0) * 60.0 /
            NULLIF(s.Working_Minutes, 0), 4
        ) AS Orders_Per_Hour

    FROM shifts s

    LEFT JOIN deliveries d
        ON s.Date = d.Date;


    CREATE VIEW vw_shift_performance AS

    SELECT

        s.Shift_ID,
        s.Shift_Date,
        s.Start_Time,
        s.End_Time,
        s.Working_Minutes,

        COUNT(d.Order_ID) AS Orders,

        ROUND(
            COALESCE(SUM(d.Distance_km), 0), 2
        ) AS Distance_km,

        ROUND(

            COUNT(d.Order_ID) * 60.0 /
            NULLIF(s.Working_Minutes, 0),

            4

        ) AS Orders_Per_Hour,

        ROUND(

            AVG(

                CASE
                    WHEN d.Include_Duration_KPI = 1
                    THEN d.Duration_Minutes
                END

            ), 2

        ) AS Avg_Duration_Minutes

    FROM fact_shifts s

    LEFT JOIN fact_deliveries d
        ON s.Shift_ID = d.Shift_ID

    GROUP BY

        s.Shift_ID,
        s.Shift_Date,
        s.Start_Time,
        s.End_Time,
        s.Working_Minutes;


    CREATE VIEW vw_monthly_performance AS

    SELECT *
    FROM monthly_performance;


    CREATE VIEW vw_delivery_quality AS

    SELECT

        Dataset_Month AS Month,
        Data_Quality,
        COUNT(*) AS Records

    FROM fact_deliveries

    GROUP BY Dataset_Month, Data_Quality;

    """)

    # DATABASE VALIDATION

    integrity = conn.execute(
        "PRAGMA integrity_check"
    ).fetchone()[0]

    fk_errors = conn.execute(
        "PRAGMA foreign_key_check"
    ).fetchall()

    assert integrity == "ok"
    assert not fk_errors

    expected_counts = {
        table: len(pd.read_csv(SOURCE / f"{table}.csv"))
        for table in tables
    }
    expected_counts["vw_daily_performance"] = pd.read_csv(
        SOURCE / "fact_shifts.csv"
    )["Shift_Date"].nunique()
    expected_counts["vw_shift_performance"] = expected_counts["fact_shifts"]

    for table, expected in expected_counts.items():

        count = conn.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0]

        assert count == expected, (
            f"{table}: {count} != {expected}"
        )

    totals = conn.execute("""

        SELECT

            SUM(Orders),
            SUM(Working_Minutes),
            SUM(Distance_km)

        FROM vw_daily_performance

    """).fetchone()

    expected_orders, expected_distance = conn.execute(
        "SELECT COUNT(*), SUM(Distance_km) FROM fact_deliveries"
    ).fetchone()
    expected_minutes = conn.execute(
        "SELECT SUM(Working_Minutes) FROM fact_shifts"
    ).fetchone()[0]
    assert totals[0] == expected_orders
    assert totals[1] == expected_minutes
    assert abs(totals[2] - expected_distance) < 0.00001

    print("\n--- DATABASE OBJECTS ---")

    print(pd.read_sql_query("""

        SELECT type, name
        FROM sqlite_master

        WHERE name NOT LIKE 'sqlite_%'

        ORDER BY type, name

    """, conn).to_string(index=False))

    print("\n--- FIRST SQL ANALYSIS ---")

    print(pd.read_sql_query("""

        SELECT

            Month,
            Orders,
            ROUND(Working_Hours, 2) AS Hours,
            ROUND(Orders_Per_Hour, 2) AS Orders_Per_Hour,
            ROUND(
                Average_Recorded_Duration_Minutes, 2
            ) AS Avg_Duration,
            Reconciliation_Status

        FROM vw_monthly_performance

        ORDER BY Month

    """, conn).to_string(index=False))

    conn.commit()

finally:

    conn.close()

os.replace(TEMP, DB)

print("\n--- DATABASE BUILD REPORT ---")
print("Integrity check: PASS")
print("Foreign key check: PASS")
print("Row count validation: PASS")
print("Aggregate validation: PASS")
print("Tables: 5")
print("Views: 4")
print("Indexes: 5")
print("Database:", DB)
print("Database size:", round(DB.stat().st_size / 1024, 2), "KB")
print("Completed successfully.")


