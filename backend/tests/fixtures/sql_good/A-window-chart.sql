SET NOCOUNT ON;

DECLARE @start_date DATE          = DATEFROMPARTS(YEAR(GETDATE()), 1, 1);
DECLARE @end_date   DATE          = CAST(GETDATE() AS DATE);
DECLARE @mode       VARCHAR(10)   = 'monthly';
DECLARE @cluster    NVARCHAR(500) = NULL;
DECLARE @plant      NVARCHAR(500) = NULL;

DECLARE @as_of     DATE = CASE WHEN @end_date < CAST(GETDATE() AS DATE) THEN @end_date ELSE CAST(GETDATE() AS DATE) END;
DECLARE @lookahead_months INT = 4;
DECLARE @window_start DATE = @as_of;
DECLARE @window_end DATE = DATEADD(MONTH, @lookahead_months, @as_of);
DECLARE @lead_days INT  = 90;

;WITH Periods AS
(
    SELECT
        [seq],
        CASE WHEN [period_start] < @window_start THEN @window_start ELSE [period_start] END AS [period_start],
        CASE WHEN [period_end]   > @window_end   THEN @window_end   ELSE [period_end]   END AS [period_end],
        [period_label]
    FROM [AlTasnimBI].[dbo].[fn_GetPeriods](@window_start, @window_end, @mode)
    WHERE @mode IN ('weekly', 'monthly', 'quarterly', 'yearly')

    UNION ALL

    SELECT 1, @window_start, @window_end, 'Total'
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
MeasureRows AS
(
    SELECT
        [well_id], [cluster_code], [well_type_id], [well_name],
        [rig_on_date], [planned_flaf_date], [flaf_issue_date], [lead_time_days],
        [planned_flaf_date] AS [period_date]
    FROM FlafDates
    WHERE [planned_flaf_date] <= @as_of
      AND ([flaf_issue_date] IS NULL OR [flaf_issue_date] > @as_of)
)
SELECT
    p.[period_label]            AS [Parameter],
    0                           AS [Plan - Nos of FLAF's pending to be issued having scheduled 'Rig on Location' less than 90 days away],
    COUNT(DISTINCT m.[well_id]) AS [Actual - Nos of FLAF's pending to be issued having scheduled 'Rig on Location' less than 90 days away]
FROM Periods p
LEFT JOIN MeasureRows m
    ON m.[period_date] BETWEEN p.[period_start] AND p.[period_end]
GROUP BY p.[seq], p.[period_label]
ORDER BY p.[seq]
OPTION (MAXRECURSION 0);
