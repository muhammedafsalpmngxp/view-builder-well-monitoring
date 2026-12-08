SET NOCOUNT ON;

DECLARE @start_date DATE          = DATEFROMPARTS(YEAR(GETDATE()), 1, 1);
DECLARE @end_date   DATE          = CAST(GETDATE() AS DATE);
DECLARE @cluster    NVARCHAR(500) = NULL;
DECLARE @plant      NVARCHAR(500) = NULL;

DECLARE @as_of     DATE = CASE WHEN @end_date < CAST(GETDATE() AS DATE) THEN @end_date ELSE CAST(GETDATE() AS DATE) END;
DECLARE @action_days INT = 10;

;WITH EngTasks AS
(
    SELECT
        e.[code],
        NULLIF(CASE WHEN CHARINDEX('-', e.[code]) > 0
                    THEN RIGHT(e.[code], CHARINDEX('-', REVERSE(e.[code])) - 1) END, '')            AS [well_id],
        CAST(e.[cluster_code] AS VARCHAR(100))                                                     AS [task_cluster_code],
        NULLIF(TRY_CAST(NULLIF(LTRIM(RTRIM(e.[actual_start])), '') AS DATE), '19000101')           AS [received_date],
        NULLIF(TRY_CAST(NULLIF(LTRIM(RTRIM(e.[actual_end])),   '') AS DATE), '19000101')           AS [action_date]
    FROM [AlTasnimBI].[core].[engineering_task_plan] e
    WHERE e.[code] LIKE 'ENG1000-%'
      AND e.[attributes] LIKE '%FL & HUP%'
),
LatestTask AS
(
    SELECT
        [code], [well_id], [task_cluster_code], [received_date], [action_date],
        ROW_NUMBER() OVER (PARTITION BY [code] ORDER BY [received_date] DESC, [action_date] DESC) AS [rn]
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
Bands AS
(
    SELECT [sort_order], [category], [low], [high]
    FROM
    (
        VALUES
            (1, CONCAT(N'Up to ', @action_days, N' Days'),     0,                @action_days),
            (2, CONCAT(N'More than ', @action_days, N' Days'), @action_days + 1, CAST(NULL AS INT))
    ) b ([sort_order], [category], [low], [high])
),
CategoryRows AS
(
    SELECT
        f.[well_id], f.[cluster_code], f.[well_type_id], f.[well_name],
        f.[received_date], f.[action_date], f.[days_to_action],
        b.[sort_order],
        b.[category]
    FROM EngFacts f
    INNER JOIN Bands b
        ON f.[days_to_action] >= b.[low]
       AND (b.[high] IS NULL OR f.[days_to_action] <= b.[high])
    WHERE f.[received_date] BETWEEN @start_date AND @end_date
)
SELECT
    b.[category]                AS [Category],
    COUNT(DISTINCT r.[well_id]) AS [Value]
FROM Bands b
LEFT JOIN CategoryRows r
    ON r.[sort_order] = b.[sort_order]
GROUP BY b.[sort_order], b.[category]
ORDER BY b.[sort_order];
