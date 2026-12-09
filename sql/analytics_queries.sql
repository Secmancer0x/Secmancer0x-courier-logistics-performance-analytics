-- Courier Logistics Performance Analytics
-- SQL Analytics Examples
-- Database: SQLite

-- 01. Overall operational performance
SELECT
    SUM(Orders) AS Total_Orders,
    ROUND(SUM(Distance_km), 2) AS Total_Distance_km,
    ROUND(SUM(Working_Hours), 2) AS Total_Working_Hours,
    ROUND(
        SUM(Orders) * 1.0 /
        NULLIF(SUM(Working_Hours), 0), 2
    ) AS Orders_Per_Hour
FROM vw_monthly_performance;


-- 02. Monthly operational performance
SELECT
    Month,
    Orders,
    Distance_km,
    Working_Hours,
    Orders_Per_Hour
FROM vw_monthly_performance
ORDER BY Month;


-- 03. Most productive working days
SELECT
    Date,
    Orders,
    Working_Hours,
    Orders_Per_Hour
FROM vw_daily_performance
WHERE Working_Hours > 0
ORDER BY Orders_Per_Hour DESC
LIMIT 10;


-- 04. Weekly workforce capacity
SELECT
    Week_Start,
    Contracted_Hours,
    Actual_Working_Hours,
    Contract_Hours_Variance,
    Capacity_Utilization_Percent
FROM vw_weekly_workforce
WHERE Week_Coverage = 'Full_Week'
ORDER BY Week_Start;


-- 05. Overall workforce capacity utilization
SELECT
    ROUND(SUM(Contracted_Hours), 2)
        AS Total_Contracted_Hours,
    ROUND(SUM(Actual_Working_Hours), 2)
        AS Total_Actual_Hours,
    ROUND(
        SUM(Actual_Working_Hours) -
        SUM(Contracted_Hours), 2
    ) AS Hours_Variance,
    ROUND(
        SUM(Actual_Working_Hours) * 100.0 /
        NULLIF(SUM(Contracted_Hours), 0), 2
    ) AS Capacity_Utilization_Percent
FROM vw_weekly_workforce;


-- 06. Monthly productivity changes
WITH monthly AS (
    SELECT
        Month,
        Orders_Per_Hour,
        LAG(Orders_Per_Hour) OVER (
            ORDER BY Month
        ) AS Previous_Month
    FROM vw_monthly_performance
)
SELECT
    Month,
    ROUND(Orders_Per_Hour, 2) AS Orders_Per_Hour,
    ROUND(Previous_Month, 2) AS Previous_Month,
    ROUND(
        (Orders_Per_Hour - Previous_Month) * 100.0 /
        NULLIF(Previous_Month, 0), 2
    ) AS Monthly_Change_Percent
FROM monthly
ORDER BY Month;


-- 07. Monthly financial performance
SELECT
    Month,
    Net_Total_Income_CHF,
    Tips_CHF,
    Net_Income_Per_Hour,
    Net_Income_Per_Order
FROM vw_financial_performance
ORDER BY Month;


-- 08. Average reported service quality
SELECT
    COUNT(Company_Score) AS Available_Reports,
    ROUND(AVG(Company_Score), 2) AS Average_Score
FROM vw_monthly_business_intelligence;


-- 09. Service quality by KPI category
SELECT
    KPI_Name,
    Assessment_Category,
    COUNT(*) AS Report_Count
FROM vw_company_service_quality
GROUP BY KPI_Name, Assessment_Category
ORDER BY KPI_Name, Report_Count DESC;


-- 10. Weighted average recorded delivery duration
SELECT
    ROUND(
        SUM(
            Average_Recorded_Duration_Minutes *
            Duration_KPI_Orders
        ) /
        NULLIF(SUM(Duration_KPI_Orders), 0), 2
    ) AS Average_Recorded_Duration_Minutes
FROM vw_monthly_performance;


-- 11. Data quality summary
SELECT
    Data_Quality,
    SUM(Records) AS Total_Records
FROM vw_delivery_quality
GROUP BY Data_Quality
ORDER BY Total_Records DESC;


-- 12. Monthly reconciliation status
SELECT
    Month,
    Orders,
    Reference_Orders,
    Order_Delta,
    Distance_Delta_km,
    Reconciliation_Status
FROM vw_monthly_performance
ORDER BY Month;

