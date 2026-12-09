from pathlib import Path
import sqlite3
import pandas as pd

BASE = Path(__file__).resolve().parent.parent
DB = BASE / "database" / "courier_analytics.db"
OUT = BASE / "output" / "tableau"

OUT.mkdir(parents=True, exist_ok=True)

conn = sqlite3.connect(DB)

conn.execute("PRAGMA foreign_keys = ON")

# CORRECT INTEGER DIVISION

finance_sql = conn.execute("""
    SELECT sql
    FROM sqlite_master
    WHERE type = 'view'
      AND name = 'vw_financial_performance'
""").fetchone()[0]

old = "p.Net_Total_Income_CHF /"
new = "p.Net_Total_Income_CHF * 1.0 /"

if old in finance_sql:

    updated = finance_sql.replace(old, new, 1)

    with conn:
        conn.execute(
            "DROP VIEW vw_financial_performance"
        )
        conn.execute(updated)

    print("Financial precision correction: PASS")

elif new in finance_sql:

    print("Financial precision already corrected.")

else:

    raise RuntimeError(
        "Unexpected financial view definition."
    )

queries = {

"executive_overview": """

SELECT

    COUNT(*) AS Total_Deliveries,

    ROUND(SUM(Distance_km), 2)
        AS Total_Distance_km,

    (
        SELECT COUNT(*)
        FROM fact_shifts
    ) AS Total_Shifts,

    (
        SELECT COUNT(DISTINCT Shift_Date)
        FROM fact_shifts
    ) AS Working_Days,

    (
        SELECT ROUND(SUM(Working_Minutes)/60.0, 4)
        FROM fact_shifts
    ) AS Working_Hours,

    ROUND(
        COUNT(*) * 60.0 /
        (SELECT SUM(Working_Minutes) FROM fact_shifts),
        4
    ) AS Orders_Per_Hour,

    ROUND(AVG(Distance_km), 4)
        AS Average_Distance_km,

    ROUND(AVG(
        CASE WHEN Include_Duration_KPI = 1
        THEN Duration_Minutes END
    ), 4) AS Average_Recorded_Duration,

    (
        SELECT SUM(Net_Total_Income_CHF)
        FROM monthly_payroll
    ) AS Net_Income_CHF,

    (
        SELECT ROUND(SUM(Reference_Tips_CHF), 2)
        FROM monthly_reference
    ) AS Tips_CHF,

    (
        SELECT ROUND(AVG(Overall_Score), 2)
        FROM monthly_company_performance
    ) AS Company_Score

FROM fact_deliveries

""",

"monthly_business_intelligence": """

SELECT *
FROM vw_monthly_business_intelligence
ORDER BY Month

""",

"weekly_workforce": """

SELECT

    *,

    ROUND(
        MAX(Contract_Hours_Variance, 0), 4
    ) AS Above_Contract_Hours,

    ROUND(
        MAX(-Contract_Hours_Variance, 0), 4
    ) AS Below_Contract_Hours

FROM vw_weekly_workforce

ORDER BY Week_Start

""",

"contract_period_analysis": """

WITH daily AS (

    SELECT

        c.Contract_ID,
        c.Weekly_Contract_Hours,
        c.Start_Date,
        c.End_Date,
        p.Date,
        p.Orders,
        p.Distance_km,
        p.Working_Minutes

    FROM vw_daily_performance p

    JOIN contract_history c
        ON p.Date >= c.Start_Date
        AND (
            c.End_Date IS NULL
            OR p.Date <= c.End_Date
        )

),

periods AS (

    SELECT

        Contract_ID,
        Weekly_Contract_Hours,

        MAX(Start_Date, (SELECT MIN(Month) || '-01' FROM monthly_reference))
            AS Period_Start,

        MIN(
            COALESCE(End_Date, (SELECT date(MAX(Month) || '-01', '+1 month', '-1 day') FROM monthly_reference)),
            (SELECT date(MAX(Month) || '-01', '+1 month', '-1 day') FROM monthly_reference)
        ) AS Period_End

    FROM contract_history

),

totals AS (

    SELECT

        p.Contract_ID,
        p.Weekly_Contract_Hours,
        p.Period_Start,
        p.Period_End,

        julianday(p.Period_End)
        - julianday(p.Period_Start) + 1
            AS Calendar_Days,

        COUNT(d.Date) AS Working_Days,

        SUM(d.Orders) AS Orders,

        SUM(d.Distance_km) AS Distance_km,

        SUM(d.Working_Minutes) AS Working_Minutes

    FROM periods p

    LEFT JOIN daily d
        ON p.Contract_ID = d.Contract_ID

    GROUP BY p.Contract_ID

)

SELECT

    *,

    ROUND(
        Calendar_Days * Weekly_Contract_Hours / 7.0,
        4
    ) AS Contracted_Hours,

    ROUND(Working_Minutes / 60.0, 4)
        AS Actual_Working_Hours,

    ROUND(
        Working_Minutes / 60.0
        - Calendar_Days * Weekly_Contract_Hours / 7.0,
        4
    ) AS Net_Contract_Variance,

    ROUND(
        Working_Minutes / 60.0 * 7 /
        Calendar_Days,
        4
    ) AS Average_Weekly_Working_Hours,

    ROUND(
        Working_Minutes / 60.0 * 700 /
        NULLIF(
            Calendar_Days * Weekly_Contract_Hours,
            0
        ),
        2
    ) AS Capacity_Utilization_Percent,

    ROUND(
        Orders * 60.0 /
        NULLIF(Working_Minutes, 0),
        4
    ) AS Orders_Per_Hour

FROM totals

ORDER BY Period_Start

""",

"weekday_performance": """

SELECT

    CAST(strftime('%w', Date) AS INTEGER)
        AS Weekday_Number,

    CASE strftime('%w', Date)
        WHEN '1' THEN 'Monday'
        WHEN '2' THEN 'Tuesday'
        WHEN '3' THEN 'Wednesday'
        WHEN '4' THEN 'Thursday'
        WHEN '5' THEN 'Friday'
        WHEN '6' THEN 'Saturday'
        WHEN '0' THEN 'Sunday'
    END AS Weekday,

    COUNT(*) AS Working_Days,

    SUM(Orders) AS Orders,

    ROUND(SUM(Distance_km), 2)
        AS Distance_km,

    SUM(Working_Minutes)
        AS Working_Minutes,

    ROUND(SUM(Working_Minutes)/60.0, 4)
        AS Working_Hours,

    ROUND(
        SUM(Orders)*60.0 /
        NULLIF(SUM(Working_Minutes), 0),
        4
    ) AS Orders_Per_Hour

FROM vw_daily_performance

GROUP BY Weekday_Number

ORDER BY (Weekday_Number + 6) % 7

""",

"hourly_delivery_distribution": """

SELECT

    CAST(substr(Start_Time,1,2) AS INTEGER)
        AS Delivery_Hour,

    COUNT(*) AS Orders,

    ROUND(SUM(Distance_km), 2)
        AS Distance_km,

    ROUND(AVG(Distance_km), 4)
        AS Avg_Distance,

    ROUND(AVG(
        CASE WHEN Include_Duration_KPI = 1
        THEN Duration_Minutes END
    ), 4) AS Avg_Recorded_Duration

FROM fact_deliveries

GROUP BY Delivery_Hour

ORDER BY Delivery_Hour

""",

"distance_band_analysis": """

WITH bands AS (

    SELECT

        *,

        CASE

            WHEN Distance_km < 2 THEN '0-2 km'
            WHEN Distance_km < 4 THEN '2-4 km'
            WHEN Distance_km < 6 THEN '4-6 km'
            WHEN Distance_km < 8 THEN '6-8 km'
            ELSE '8+ km'

        END AS Distance_Band

    FROM fact_deliveries

)

SELECT

    Distance_Band,

    COUNT(*) AS Orders,

    ROUND(AVG(Distance_km), 4)
        AS Average_Distance_km,

    SUM(Include_Duration_KPI)
        AS Duration_KPI_Orders,

    ROUND(AVG(
        CASE WHEN Include_Duration_KPI = 1
        THEN Duration_Minutes END
    ), 4) AS Average_Recorded_Duration

FROM bands

GROUP BY Distance_Band

ORDER BY Distance_Band

""",

"daily_performance": """

SELECT *
FROM vw_daily_performance
ORDER BY Date

""",

"shift_performance": """

SELECT *
FROM vw_shift_performance
ORDER BY Shift_Date, Start_Time

""",

"company_service_quality": """

SELECT *
FROM vw_company_service_quality
ORDER BY Month, KPI_Group, KPI_Name

""",

"financial_performance": """

SELECT *
FROM vw_financial_performance
ORDER BY Month

""",

"data_quality_summary": """

SELECT *
FROM vw_delivery_quality
ORDER BY Month, Data_Quality

"""

}

results = {}

try:

    for name, sql in queries.items():

        results[name] = pd.read_sql_query(sql, conn)

    # CROSS-TABLE VALIDATION
    expected_orders = conn.execute("SELECT COUNT(*) FROM fact_deliveries").fetchone()[0]
    expected_minutes = conn.execute("SELECT SUM(Working_Minutes) FROM fact_shifts").fetchone()[0]

    assert results["weekly_workforce"]["Orders"].sum() == expected_orders

    assert results["weekly_workforce"][
        "Working_Minutes"
    ].sum() == expected_minutes

    assert results["contract_period_analysis"][
        "Orders"
    ].sum() == expected_orders

    assert results["contract_period_analysis"][
        "Working_Minutes"
    ].sum() == expected_minutes

    assert results["weekday_performance"][
        "Orders"
    ].sum() == expected_orders

    assert results["hourly_delivery_distribution"][
        "Orders"
    ].sum() == expected_orders

    assert results["distance_band_analysis"][
        "Orders"
    ].sum() == expected_orders

    assert conn.execute(
        "PRAGMA integrity_check"
    ).fetchone()[0] == "ok"

    assert not conn.execute(
        "PRAGMA foreign_key_check"
    ).fetchall()

    for name, data in results.items():

        path = OUT / f"{name}.csv"

        data.to_csv(
            path,
            index=False,
            encoding="utf-8-sig"
        )

        print(f"Exported: {name} ({len(data)} rows)")

    display = [

        "executive_overview",
        "contract_period_analysis",
        "weekday_performance",
        "hourly_delivery_distribution",
        "distance_band_analysis",
        "financial_performance"

    ]

    for name in display:

        print(f"\n--- {name.upper()} ---")

        print(results[name].to_string(index=False))

    w = results["weekly_workforce"]

    full = w.loc[
        w["Week_Coverage"].eq("Full_Week")
    ]

    print("\n--- FULL WEEK CONTRACT ANALYSIS ---")

    print("Full weeks:", len(full))

    print(
        "Weeks above contract:",
        full["Above_Contract_Hours"].gt(0).sum()
    )

    print(
        "Weeks below contract:",
        full["Below_Contract_Hours"].gt(0).sum()
    )

    print(
        "Total above-contract hours:",
        round(full["Above_Contract_Hours"].sum(), 2)
    )

    print(
        "Total below-contract hours:",
        round(full["Below_Contract_Hours"].sum(), 2)
    )

    print(
        "Net contract variance:",
        round(full["Contract_Hours_Variance"].sum(), 2)
    )

    print(
        "Maximum weekly hours:",
        round(full["Actual_Working_Hours"].max(), 2)
    )

    print(
        "Average weekly hours:",
        round(full["Actual_Working_Hours"].mean(), 2)
    )

finally:

    conn.close()

print("\n--- SQL ANALYTICS REPORT ---")
print("SQL analyses:", len(results))
print("Cross-table validation: PASS")
print("Tableau data directory:", OUT)
print("Completed successfully.")


