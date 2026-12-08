SET NOCOUNT ON;

DECLARE @start_date DATE          = DATEFROMPARTS(YEAR(GETDATE()), 1, 1);
DECLARE @end_date   DATE          = CAST(GETDATE() AS DATE);
DECLARE @mode       VARCHAR(10)   = 'monthly';
DECLARE @cluster    NVARCHAR(500) = NULL;
DECLARE @plant      NVARCHAR(500) = NULL;

DECLARE @as_of                DATE = CASE WHEN @end_date < CAST(GETDATE() AS DATE) THEN @end_date ELSE CAST(GETDATE() AS DATE) END;
DECLARE @flowline_lead_days   INT  = 20;
DECLARE @critical_window_days INT  = 14;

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
FlafWells AS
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
FlowlineStart AS
(
    SELECT
        CAST(jp.[well_id] AS VARCHAR(100))                             AS [well_id],
        NULLIF(TRY_CAST(jp.[target_start_date] AS DATE), '19000101')   AS [flowline_start_target]
    FROM [AlTasnimBI].[dbo].[activity_taskplan_job_progress] jp
    WHERE jp.[task_name] = 'Flowline Start'
),
FlowlineFacts AS
(
    SELECT
        fw.[well_id],
        fw.[cluster_code],
        fw.[well_type_id],
        fw.[well_name],
        fw.[flaf_issue_date],
        f.[flowline_start_target],
        DATEADD(DAY, -@flowline_lead_days, f.[flowline_start_target])                         AS [flaf_required_date],
        DATEDIFF(DAY, @as_of, DATEADD(DAY, -@flowline_lead_days, f.[flowline_start_target]))  AS [days_to_required]
    FROM FlowlineStart f
    INNER JOIN FlafWells fw
        ON fw.[well_id] = f.[well_id]
    WHERE f.[flowline_start_target] IS NOT NULL
),
SeriesRows AS
(
    -- series 1: not issued, Critical; placed by the planned Flowline Start
    SELECT
        1                         AS [series_order],
        [well_id], [cluster_code], [well_type_id], [well_name],
        [flowline_start_target], [flaf_required_date], [flaf_issue_date], [days_to_required],
        [flowline_start_target]   AS [period_date]
    FROM FlowlineFacts
    WHERE ([flaf_issue_date] IS NULL OR [flaf_issue_date] > @as_of)
      AND [days_to_required] < @critical_window_days

    UNION ALL

    -- series 2: not issued, Non Critical; placed by the planned Flowline Start
    SELECT
        2,
        [well_id], [cluster_code], [well_type_id], [well_name],
        [flowline_start_target], [flaf_required_date], [flaf_issue_date], [days_to_required],
        [flowline_start_target]
    FROM FlowlineFacts
    WHERE ([flaf_issue_date] IS NULL OR [flaf_issue_date] > @as_of)
      AND [days_to_required] >= @critical_window_days

    UNION ALL

    -- series 3: issued; placed by the FLAF Issue Date
    SELECT
        3,
        [well_id], [cluster_code], [well_type_id], [well_name],
        CAST(NULL AS DATE), CAST(NULL AS DATE), [flaf_issue_date], CAST(NULL AS INT),
        [flaf_issue_date]
    FROM FlafWells
    WHERE [flaf_issue_date] <= @as_of
)
SELECT
    p.[period_label]                                                     AS [Parameter],
    COUNT(DISTINCT CASE WHEN s.[series_order] = 1 THEN s.[well_id] END) AS [FLAF Pending, Critical (Nos)],
    COUNT(DISTINCT CASE WHEN s.[series_order] = 2 THEN s.[well_id] END) AS [FLAF Pending, Non Critical (Nos)],
    COUNT(DISTINCT CASE WHEN s.[series_order] = 3 THEN s.[well_id] END) AS [Actual No of FLAF (Nos)]
FROM Periods p
LEFT JOIN SeriesRows s
    ON s.[period_date] BETWEEN p.[period_start] AND p.[period_end]
GROUP BY p.[seq], p.[period_label]
ORDER BY p.[seq]
OPTION (MAXRECURSION 0);
