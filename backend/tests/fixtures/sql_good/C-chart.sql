SET NOCOUNT ON;

DECLARE @start_date DATE          = DATEFROMPARTS(YEAR(GETDATE()), 1, 1);
DECLARE @end_date   DATE          = CAST(GETDATE() AS DATE);
DECLARE @cluster    NVARCHAR(500) = NULL;
DECLARE @plant      NVARCHAR(500) = NULL;

DECLARE @as_of     DATE = CASE WHEN @end_date < CAST(GETDATE() AS DATE) THEN @end_date ELSE CAST(GETDATE() AS DATE) END;
DECLARE @lead_days INT  = 90;

;WITH FlafWells AS
(
    SELECT
        CAST(w.[well_id] AS VARCHAR(100))                          AS [well_id],
        w.[cluster_code],
        cl.[cluster_name],
        w.[well_type_id],
        w.[well_name],
        NULLIF(TRY_CAST(w.[ex_rig_on_date]  AS DATE), '19000101')  AS [rig_on_date],
        NULLIF(TRY_CAST(w.[flaf_issue_date] AS DATE), '19000101')  AS [flaf_issue_date]
    FROM [AlTasnimBI].[well].[well_master] w
    LEFT JOIN [AlTasnimBI].[ref].[cluster] cl
        ON cl.[cluster_code] = w.[cluster_code]
    WHERE 1 = 1
      AND (
          @cluster IS NULL
          OR LTRIM(RTRIM(@cluster)) = N''
          OR LOWER(LTRIM(RTRIM(@cluster))) IN (N'all', N'all cluster', N'all clusters')
          OR LOWER(LTRIM(RTRIM(cl.[cluster_name]))) IN (SELECT LOWER(LTRIM(RTRIM(value))) FROM STRING_SPLIT(@cluster, N','))
      )
      AND (
          @plant IS NULL
          OR LTRIM(RTRIM(@plant)) = N''
          OR LOWER(LTRIM(RTRIM(@plant))) IN (N'all', N'all plant', N'all plants')
          OR EXISTS
          (
              SELECT 1
              FROM [AlTasnimBI].[core].[plant_description] pd
              WHERE pd.[cluster_code] = cl.[cluster_code]
                AND LOWER(LTRIM(RTRIM(pd.[plant_description]))) IN (SELECT LOWER(LTRIM(RTRIM(value))) FROM STRING_SPLIT(@plant, N','))
          )
      )
),
FlafDates AS
(
    SELECT
        [well_id],
        [cluster_code],
        [cluster_name],
        [well_type_id],
        [well_name],
        [rig_on_date],
        [flaf_issue_date],
        DATEADD(DAY, -@lead_days, [rig_on_date])                          AS [planned_flaf_date],
        CASE WHEN [flaf_issue_date] <= @as_of
             THEN DATEDIFF(DAY, [flaf_issue_date], [rig_on_date]) END      AS [lead_time_days]
    FROM FlafWells
),
FlafFacts AS
(
    SELECT
        [well_id], [cluster_code], [cluster_name], [well_type_id], [well_name],
        [rig_on_date], [planned_flaf_date], [flaf_issue_date], [lead_time_days],
        CASE
            WHEN [rig_on_date] IS NULL         THEN NULL
            WHEN [lead_time_days] < 0          THEN N'Issued After Rig On'
            WHEN [lead_time_days] < @lead_days THEN N'Issued Delayed'
            WHEN [lead_time_days] IS NOT NULL  THEN N'Issued On Time'
            WHEN [planned_flaf_date] < @as_of  THEN N'Overdue'
            WHEN [planned_flaf_date] = @as_of  THEN N'Due Today'
            ELSE N'Upcoming'
        END AS [flaf_status]
    FROM FlafDates
),
Categories AS
(
    SELECT [sort_order], [category]
    FROM
    (
        VALUES
            (1, N'Issued On Time'),
            (2, N'Issued Delayed'),
            (3, N'Issued After Rig On'),
            (4, N'Overdue'),
            (5, N'Due Today'),
            (6, N'Upcoming')
    ) c ([sort_order], [category])
),
CategoryRows AS
(
    -- the population: wells whose Planned FLAF Date is in the range; each has exactly one status
    SELECT
        [well_id], [cluster_code], [cluster_name], [well_type_id], [well_name],
        [rig_on_date], [planned_flaf_date], [flaf_issue_date], [lead_time_days],
        [flaf_status] AS [category]
    FROM FlafFacts
    WHERE [planned_flaf_date] BETWEEN @start_date AND @end_date
)
SELECT
    c.[category]                AS [Category],
    COUNT(DISTINCT r.[well_id]) AS [Value]
FROM Categories c
LEFT JOIN CategoryRows r
    ON r.[category] = c.[category]
GROUP BY c.[sort_order], c.[category]
ORDER BY c.[sort_order];
