-- Courier Logistics Analytics Database Schema

CREATE TABLE "fact_shifts" ("Shift_ID" TEXT NOT NULL, "Shift_Date" TEXT, "Dataset_Month" TEXT, "Start_Time" TEXT, "End_Time" TEXT, "Working_Minutes" INTEGER, "Working_Hours" REAL, "Data_Quality" TEXT, PRIMARY KEY ("Shift_ID"), CHECK ("Working_Minutes" > 0));

CREATE TABLE "fact_deliveries" ("Order_ID" TEXT NOT NULL, "Delivery_Date" TEXT, "Dataset_Month" TEXT, "Shift_ID" TEXT, "Distance_km" REAL, "Start_Time" TEXT, "End_Time" TEXT, "Duration_Minutes" REAL, "Date_Quality" TEXT, "Distance_Quality" TEXT, "Time_Quality" TEXT, "Shift_Alignment" TEXT, "ID_Review_Required" INTEGER, "Quality_Flag" TEXT, "Data_Quality" TEXT, "Issues" TEXT, "Include_Count_KPI" INTEGER, "Include_Distance_KPI" INTEGER, "Include_Duration_KPI" INTEGER, "Include_Speed_KPI" INTEGER, "Recorded_Duration_Speed_kmh" REAL, PRIMARY KEY ("Order_ID"), FOREIGN KEY ("Shift_ID") REFERENCES fact_shifts ("Shift_ID"), CHECK ("Duration_Minutes" >= 0), CHECK ("Distance_km" > 0));

CREATE TABLE "monthly_reference" ("Month" TEXT NOT NULL, "Reference_Orders" INTEGER, "Reference_Distance_km" REAL, "Reference_Tips_CHF" REAL, "Source" TEXT, "Verification_Status" TEXT, PRIMARY KEY ("Month"));

CREATE TABLE "monthly_performance" ("Month" TEXT NOT NULL, "Orders" INTEGER, "Distance_km" REAL, "Shifts" INTEGER, "Working_Days" INTEGER, "Working_Minutes" INTEGER, "Working_Hours" REAL, "Tips_CHF" REAL, "Orders_Per_Hour" REAL, "Distance_Per_Hour" REAL, "Average_Delivery_Distance_km" REAL, "Average_Recorded_Duration_Minutes" REAL, "Duration_KPI_Orders" INTEGER, "Zero_Duration_Orders" INTEGER, "ID_Review_Orders" INTEGER, "Reference_Orders" INTEGER, "Reference_Distance_km" REAL, "Order_Delta" INTEGER, "Distance_Delta_km" REAL, "Distance_Error_Percent" REAL, "Reconciliation_Status" TEXT, PRIMARY KEY ("Month"));

CREATE TABLE "verified_days_off" ("Month" TEXT, "Shift_Date" TEXT NOT NULL, "Working_Minutes" INTEGER, "Decision" TEXT, "Source" TEXT, PRIMARY KEY ("Shift_Date"));

CREATE TABLE "monthly_company_performance" ("Month" TEXT NOT NULL, "Report_Month" TEXT, "Overall_Score" INTEGER, "Perfect_Days" INTEGER, "Unjustified_Absences" INTEGER, "Overall_Category" TEXT, "Source" TEXT, "Verification_Status" TEXT, "Observed_Scoring_Model" TEXT, PRIMARY KEY ("Month"), FOREIGN KEY ("Month") REFERENCES monthly_reference ("Month"));

CREATE TABLE "company_kpi_assessments" ("Month" TEXT NOT NULL, "KPI_Group" TEXT, "KPI_Name" TEXT NOT NULL, "Assessment_Category" TEXT, "Exact_Score" REAL, "Assessment_Source" TEXT, "Observed_Count" INTEGER, PRIMARY KEY ("Month", "KPI_Name"), FOREIGN KEY ("Month") REFERENCES monthly_company_performance ("Month"));

CREATE TABLE "company_kpi_thresholds" ("Scoring_Model" TEXT NOT NULL, "Category" TEXT NOT NULL, "Min_Score" INTEGER, "Max_Score" INTEGER, PRIMARY KEY ("Scoring_Model", "Category"));

CREATE TABLE "monthly_payroll" ("Month" TEXT NOT NULL, "Net_Total_Income_CHF" INTEGER, "Includes_Tips" INTEGER, "Source" TEXT, "Verification_Status" TEXT, PRIMARY KEY ("Month"), FOREIGN KEY ("Month") REFERENCES monthly_reference ("Month"));

CREATE TABLE "contract_history" ("Contract_ID" TEXT NOT NULL, "Start_Date" TEXT, "End_Date" TEXT, "Weekly_Contract_Hours" INTEGER, "Source" TEXT, PRIMARY KEY ("Contract_ID"));

CREATE TABLE "operational_milestones" ("Milestone_ID" TEXT NOT NULL, "Notification_Date" TEXT, "Category" TEXT, "Description" TEXT, "Value" INTEGER, "Unit" TEXT, "Source" TEXT, "Date_Source" TEXT, PRIMARY KEY ("Milestone_ID"));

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
            p.Net_Total_Income_CHF * 1.0 /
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
