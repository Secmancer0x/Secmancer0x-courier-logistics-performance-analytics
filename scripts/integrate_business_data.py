from pathlib import Path
import sqlite3
import pandas as pd
import os

BASE = Path(__file__).resolve().parent.parent
DATABASE = BASE / "database"
DB = DATABASE / "courier_analytics.db"
TEMP = DATABASE / "courier_analytics_extended.building.db"
BACKUP = DATABASE / "courier_analytics_before_business_integration.db"

assert DB.exists(), "Original database not found."

# Load private inputs from local files. Do not commit these files.
payroll = pd.read_csv(DATABASE / "monthly_payroll.csv")
contracts = pd.read_csv(DATABASE / "contract_history.csv")
milestones = pd.read_csv(DATABASE / "operational_milestones.csv")

# COMPANY PERFORMANCE SOURCES

company = pd.read_csv(
    DATABASE / "monthly_company_performance.csv"
)

assessments = pd.read_csv(
    DATABASE / "company_kpi_assessments.csv"
)

thresholds = pd.read_csv(
    DATABASE / "company_kpi_thresholds.csv"
)

assert company["Overall_Score"].between(0, 100).all()
assert company["Perfect_Days"].ge(0).all()

# CREATE WORKING DATABASE

if TEMP.exists():
    TEMP.unlink()

source = sqlite3.connect(DB)
conn = sqlite3.connect(TEMP)

try:
    source.backup(conn)

    if not BACKUP.exists():
        backup_conn = sqlite3.connect(BACKUP)
        source.backup(backup_conn)
        backup_conn.close()

finally:
    source.close()

conn.execute("PRAGMA foreign_keys = ON")

tables = {
    "monthly_company_performance": company,
    "company_kpi_assessments": assessments,
    "company_kpi_thresholds": thresholds,
    "monthly_payroll": payroll,
    "contract_history": contracts,
    "operational_milestones": milestones
}

keys = {
    "monthly_company_performance": ["Month"],
    "company_kpi_assessments": ["Month", "KPI_Name"],
    "company_kpi_thresholds": [
        "Scoring_Model", "Category"
    ],
    "monthly_payroll": ["Month"],
    "contract_history": ["Contract_ID"],
    "operational_milestones": ["Milestone_ID"]
}

views = [
    "vw_monthly_business_intelligence",
    "vw_weekly_workforce",
    "vw_financial_performance",
    "vw_company_service_quality"
]

def quote(value):
    return '"' + value.replace('"', '""') + '"'

def sql_type(series, column):

    if column == "Exact_Score":
        return "REAL"

    if column == "Observed_Count":
        return "INTEGER"

    if pd.api.types.is_bool_dtype(series):
        return "INTEGER"

    if pd.api.types.is_integer_dtype(series):
        return "INTEGER"

    if pd.api.types.is_numeric_dtype(series):
        return "REAL"

    return "TEXT"

try:

    for view in views:
        conn.execute(
            f"DROP VIEW IF EXISTS {quote(view)}"
        )

    for table in reversed(list(tables)):
        conn.execute(
            f"DROP TABLE IF EXISTS {quote(table)}"
        )

    for table, data in tables.items():

        pk = keys[table]

        assert data[pk].notna().all().all()
        assert not data.duplicated(pk).any()

        fields = []

        for column in data.columns:

            field = (
                f"{quote(column)} "
                f"{sql_type(data[column], column)}"
            )

            if column in pk:
                field += " NOT NULL"

            fields.append(field)

        fields.append(
            "PRIMARY KEY (" +
            ", ".join(map(quote, pk)) + ")"
        )

        if table in [
            "monthly_company_performance",
            "monthly_payroll"
        ]:
            fields.append(
                'FOREIGN KEY ("Month") '
                'REFERENCES monthly_reference ("Month")'
            )

        if table == "company_kpi_assessments":
            fields.append(
                'FOREIGN KEY ("Month") '
                'REFERENCES monthly_company_performance ("Month")'
            )

        conn.execute(
            f"CREATE TABLE {quote(table)} (" +
            ", ".join(fields) + ")"
        )

        data.to_sql(
            table,
            conn,
            if_exists="append",
            index=False
        )

        print(f"Imported {table}: {len(data)} rows")

    # FINANCIAL ANALYTICS

    conn.executescript("""

    CREATE VIEW vw_financial_performance AS

    SELECT

        m.Month,
        m.Orders,
        m.Working_Hours,
        p.Net_Total_Income_CHF,
        m.Tips_CHF,

        ROUND(
            p.Net_Total_Income_CHF - m.Tips_CHF,
            2
        ) AS Estimated_Net_Income_Excl_Tips_CHF,

        ROUND(
            p.Net_Total_Income_CHF * 60.0 /
            NULLIF(m.Working_Minutes, 0),
            2
        ) AS Net_Income_Per_Hour,

        ROUND(
            p.Net_Total_Income_CHF /
            NULLIF(m.Orders, 0),
            2
        ) AS Net_Income_Per_Order,

        ROUND(
            m.Tips_CHF / NULLIF(m.Orders, 0),
            2
        ) AS Tips_Per_Order,

        ROUND(
            m.Tips_CHF * 100.0 /
            NULLIF(p.Net_Total_Income_CHF, 0),
            2
        ) AS Tips_Share_Percent,

        m.Reconciliation_Status

    FROM monthly_performance m

    LEFT JOIN monthly_payroll p
        ON m.Month = p.Month;


    CREATE VIEW vw_company_service_quality AS

    SELECT

        p.Month,
        p.Report_Month,
        p.Overall_Score,
        p.Overall_Category,
        p.Perfect_Days,
        p.Unjustified_Absences,
        p.Observed_Scoring_Model,
        a.KPI_Group,
        a.KPI_Name,
        a.Assessment_Category,
        a.Exact_Score,
        a.Observed_Count

    FROM monthly_company_performance p

    JOIN company_kpi_assessments a
        ON p.Month = a.Month;


    CREATE VIEW vw_monthly_business_intelligence AS

    SELECT

        m.*,

        c.Overall_Score AS Company_Score,
        c.Perfect_Days,
        c.Overall_Category AS Company_Category,
        c.Unjustified_Absences,
        c.Observed_Scoring_Model,

        CASE
            WHEN c.Month IS NULL
            THEN 'Not_Available'
            ELSE 'Reported'
        END AS Company_Report_Status,

        f.Net_Total_Income_CHF,
        f.Estimated_Net_Income_Excl_Tips_CHF,
        f.Net_Income_Per_Hour,
        f.Net_Income_Per_Order,
        f.Tips_Per_Order,
        f.Tips_Share_Percent

    FROM monthly_performance m

    LEFT JOIN monthly_company_performance c
        ON m.Month = c.Month

    LEFT JOIN vw_financial_performance f
        ON m.Month = f.Month;


    CREATE VIEW vw_weekly_workforce AS

    WITH RECURSIVE calendar(Date) AS (

        SELECT (SELECT MIN(Month) || '-01' FROM monthly_reference)

        UNION ALL

        SELECT date(Date, '+1 day')
        FROM calendar
        WHERE Date < (SELECT date(MAX(Month) || '-01', '+1 month', '-1 day') FROM monthly_reference)

    ),

    daily AS (

        SELECT

            c.Date,

            date(
                c.Date,
                '-' ||
                (
                    (CAST(strftime('%w', c.Date)
                    AS INTEGER) + 6) % 7
                ) || ' days'
            ) AS Week_Start,

            COALESCE(p.Working_Minutes, 0)
                AS Working_Minutes,

            COALESCE(p.Orders, 0) AS Orders,

            COALESCE(p.Distance_km, 0)
                AS Distance_km,

            h.Weekly_Contract_Hours

        FROM calendar c

        LEFT JOIN vw_daily_performance p
            ON c.Date = p.Date

        JOIN contract_history h
            ON c.Date >= h.Start_Date
            AND (
                h.End_Date IS NULL
                OR c.Date <= h.End_Date
            )

    ),

    weekly AS (

        SELECT

            Week_Start,

            COUNT(*) AS Days_In_Scope,

            SUM(Working_Minutes)
                AS Working_Minutes,

            SUM(Orders) AS Orders,

            SUM(Distance_km) AS Distance_km,

            SUM(Weekly_Contract_Hours / 7.0)
                AS Contracted_Hours_In_Scope

        FROM daily

        GROUP BY Week_Start

    )

    SELECT

        Week_Start,

        date(Week_Start, '+6 days')
            AS Week_End,

        Days_In_Scope,

        CASE
            WHEN Days_In_Scope = 7
            THEN 'Full_Week'
            ELSE 'Partial_Week'
        END AS Week_Coverage,

        ROUND(
            Contracted_Hours_In_Scope, 4
        ) AS Contracted_Hours,

        Working_Minutes,

        ROUND(Working_Minutes / 60.0, 4)
            AS Actual_Working_Hours,

        ROUND(
            Working_Minutes / 60.0
            - Contracted_Hours_In_Scope,
            4
        ) AS Contract_Hours_Variance,

        ROUND(
            Working_Minutes / 60.0 * 100 /
            NULLIF(Contracted_Hours_In_Scope, 0),
            2
        ) AS Capacity_Utilization_Percent,

        Orders,

        ROUND(Distance_km, 2) AS Distance_km,

        ROUND(
            Orders * 60.0 /
            NULLIF(Working_Minutes, 0),
            4
        ) AS Orders_Per_Hour

    FROM weekly;

    """)

    # VALIDATE DATABASE

    assert conn.execute(
        "PRAGMA integrity_check"
    ).fetchone()[0] == "ok"

    assert not conn.execute(
        "PRAGMA foreign_key_check"
    ).fetchall()

    for table, data in tables.items():
        actual = conn.execute(
            f"SELECT COUNT(*) FROM {quote(table)}"
        ).fetchone()[0]
        assert actual == len(data), table

    totals = conn.execute("""

        SELECT
            SUM(Orders),
            SUM(Working_Minutes),
            SUM(Distance_km),
            SUM(Days_In_Scope)

        FROM vw_weekly_workforce

    """).fetchone()

    expected_orders, expected_distance = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(Distance_km), 0) FROM fact_deliveries"
    ).fetchone()
    expected_minutes = conn.execute(
        "SELECT COALESCE(SUM(Working_Minutes), 0) FROM fact_shifts"
    ).fetchone()[0]
    expected_days = conn.execute(
        "SELECT julianday(date(MAX(Month) || '-01', '+1 month', '-1 day')) "
        "- julianday(MIN(Month) || '-01') + 1 FROM monthly_reference"
    ).fetchone()[0]
    assert totals[0] == expected_orders
    assert totals[1] == expected_minutes
    assert abs(totals[2] - expected_distance) < 1e-6
    assert totals[3] == expected_days

    print("\n--- MONTHLY BUSINESS INTELLIGENCE ---")

    print(pd.read_sql_query("""

        SELECT
            Month,
            Orders,
            ROUND(Working_Hours, 2) AS Hours,
            Company_Score,
            Net_Total_Income_CHF AS Net_Income,
            Net_Income_Per_Hour,
            Net_Income_Per_Order

        FROM vw_monthly_business_intelligence

        ORDER BY Month

    """, conn).to_string(index=False))

    print("\n--- WORKFORCE CAPACITY SUMMARY ---")

    print(pd.read_sql_query("""

        SELECT
            Week_Coverage,
            COUNT(*) AS Weeks,
            ROUND(SUM(Contracted_Hours), 2)
                AS Contracted_Hours,
            ROUND(SUM(Working_Minutes) / 60.0, 2)
                AS Actual_Hours,
            ROUND(SUM(Contract_Hours_Variance), 2)
                AS Hours_Variance

        FROM vw_weekly_workforce

        GROUP BY Week_Coverage

    """, conn).to_string(index=False))

    conn.commit()

finally:

    conn.close()

os.replace(TEMP, DB)

for filename, data in [
    ("monthly_payroll.csv", payroll),
    ("contract_history.csv", contracts),
    ("operational_milestones.csv", milestones)
]:

    data.to_csv(
        DATABASE / filename,
        index=False,
        encoding="utf-8-sig"
    )

print("\n--- BUSINESS INTEGRATION REPORT ---")
print("Database integrity: PASS")
print("Foreign key integrity: PASS")
print("Weekly aggregate validation: PASS")
print("Original delivery and shift totals preserved.")
print("Tables: 11")
print("Views: 8")
print("Database:", DB)
print("Backup:", BACKUP)
print("Completed successfully.")


