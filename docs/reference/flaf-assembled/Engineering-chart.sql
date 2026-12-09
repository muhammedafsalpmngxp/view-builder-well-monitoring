SET NOCOUNT ON;

DECLARE @start_date DATE          = DATEFROMPARTS(YEAR(GETDATE()), 1, 1);
DECLARE @end_date   DATE          = CAST(GETDATE() AS DATE);
DECLARE @mode       VARCHAR(10)   = 'monthly';
DECLARE @cluster    NVARCHAR(500) = NULL;
DECLARE @plant      NVARCHAR(500) = NULL;

DECLARE @as_of     DATE = CASE WHEN @end_date < CAST(GETDATE() AS DATE) THEN @end_date ELSE CAST(GETDATE() AS DATE) END;
DECLARE @action_days INT = 10;

;WITH Periods AS
(
    SELECT
        [seq],
        CASE WHEN [period_start] < @start_date THEN @start_date ELSE [period_start] END AS [period_start],
        CASE WHEN [period_end]   > @end_date   THEN @end_date   ELSE [period_end]   END AS [period_end],
        [period_label]
    FROM [AlTasnimBI].[dbo].[fn_GetPeriods](@start_date, @end_date, @mode)
    WHERE @mode IN ('weekly', 'monthly', 'quarterly', 'yearly')

    UNION ALL

    SELECT 1, @start_date, @end_date, 'Total'
    WHERE @mode = 'total'
),
EngTasks AS
(
    SELECT
        e.[code],
        NULLIF(CASE WHEN CHARINDEX('-', e.[code]) > 0
                    THEN RIGHT(e.[code], CHARINDEX('-', REVERSE(e.[code])) - 1) END, '')            AS [well_id],
        CAST(e.[cluster_code] AS VARCHAR(100))                                                     AS [task_cluster_code],
        NULLIF(TRY_CAST(NULLIF(LTRIM(RTRIM(e.[actual_end])),   '') AS DATE), '19000101')           AS [received_date],
        NULLIF(TRY_CAST(NULLIF(LTRIM(RTRIM(e.[actual_start])), '') AS DATE), '19000101')           AS [action_date]
    FROM [AlTasnimBI].[core].[engineering_task_plan] e
    WHERE e.[code] LIKE 'ENG1000-%'
      AND e.[attributes] LIKE '%FL & HUP%'
),
LatestTask AS
(
    SELECT
        [code], [well_id], [task_cluster_code], [received_date], [action_date],
        ROW_NUMBER() OVER (PARTITION BY [code] ORDER BY [action_date] DESC, [received_date] DESC) AS [rn]
    FROM EngTasks
    WHERE [received_date] IS NOT NULL
),
EngFacts AS
(
    SELECT
        t.[well_id],
        cl.[cluster_code],
        cl.[cluster_name],
        w.[well_type_id],
        w.[well_name],
        t.[received_date],
        CASE WHEN t.[action_date] <= @as_of THEN t.[action_date] END                                                AS [action_date],
        DATEDIFF(DAY, t.[received_date], CASE WHEN t.[action_date] <= @as_of THEN t.[action_date] ELSE @as_of END) AS [days_to_action]
    FROM LatestTask t
    LEFT JOIN [AlTasnimBI].[well].[well_master] w
        ON CAST(w.[well_id] AS VARCHAR(100)) = t.[well_id]
    LEFT JOIN [AlTasnimBI].[ref].[cluster] cl
        ON CAST(cl.[cluster_code] AS VARCHAR(100)) = COALESCE(CAST(w.[cluster_code] AS VARCHAR(100)), t.[task_cluster_code])
    WHERE t.[rn] = 1
      AND t.[well_id] IS NOT NULL
      AND t.[received_date] <= @as_of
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
MeasureRows AS
(
    -- actioned more than @action_days after receipt (waiting FLAFs are not counted); placed by the received date
    SELECT
        [well_id], [cluster_code], [well_type_id], [well_name],
        [received_date], [action_date], [days_to_action],
        [received_date] AS [period_date]
    FROM EngFacts
    WHERE [action_date] IS NOT NULL
      AND [days_to_action] > @action_days
)
SELECT
    p.[period_label]            AS [Parameter],
    0                           AS [Plan - FLAFs pending for review & action > 10 days from receipt of FLAF from client],
    COUNT(DISTINCT m.[well_id]) AS [Actual - FLAFs pending for review & action > 10 days from receipt of FLAF from client]
FROM Periods p
LEFT JOIN MeasureRows m
    ON m.[period_date] BETWEEN p.[period_start] AND p.[period_end]
GROUP BY p.[seq], p.[period_label]
ORDER BY p.[seq]
OPTION (MAXRECURSION 0);
