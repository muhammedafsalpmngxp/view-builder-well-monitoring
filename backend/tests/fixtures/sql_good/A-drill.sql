SET NOCOUNT ON;

DECLARE @start_date DATE          = DATEFROMPARTS(YEAR(GETDATE()), 1, 1);
DECLARE @end_date   DATE          = CAST(GETDATE() AS DATE);
DECLARE @mode       VARCHAR(10)   = 'monthly';
DECLARE @cluster    NVARCHAR(500) = NULL;
DECLARE @plant      NVARCHAR(500) = NULL;

DECLARE @as_of     DATE = CASE WHEN @end_date < CAST(GETDATE() AS DATE) THEN @end_date ELSE CAST(GETDATE() AS DATE) END;
DECLARE @lead_days INT  = 90;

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
    -- Issued Delayed: issued with less than @lead_days lead time, not after rig-on; placed by Scheduled Rig On
    SELECT
        [well_id], [cluster_code], [well_type_id], [well_name],
        [rig_on_date], [planned_flaf_date], [flaf_issue_date], [lead_time_days],
        [rig_on_date] AS [period_date]
    FROM FlafDates
    WHERE [lead_time_days] >= 0
      AND [lead_time_days] <  @lead_days
),
PlantDisplay AS
(
    SELECT [cluster_code], [plant_code], [plant_description]
    FROM
    (
        SELECT
            pd.[cluster_code],
            pd.[plant_code],
            pd.[plant_description],
            ROW_NUMBER() OVER
            (
                PARTITION BY pd.[cluster_code]
                ORDER BY CASE WHEN LOWER(LTRIM(RTRIM(pd.[plant_description]))) IN (SELECT LOWER(LTRIM(RTRIM(value))) FROM STRING_SPLIT(@plant, N','))
                              THEN 0 ELSE 1 END,
                         pd.[plant_code]
            ) AS [rn]
        FROM [AlTasnimBI].[core].[plant_description] pd
        WHERE pd.[plant_description] IS NOT NULL
    ) x
    WHERE x.[rn] = 1
),
DrillRows AS
(
    SELECT
        p.[seq],
        p.[period_label],
        m.[well_id],
        MAX(m.[cluster_code])      AS [cluster_code],
        MAX(m.[well_type_id])      AS [well_type_id],
        MAX(m.[well_name])         AS [well_name],
        MAX(m.[rig_on_date])       AS [rig_on_date],
        MAX(m.[planned_flaf_date]) AS [planned_flaf_date],
        MAX(m.[flaf_issue_date])   AS [flaf_issue_date],
        MAX(m.[lead_time_days])    AS [lead_time_days]
    FROM Periods p
    INNER JOIN MeasureRows m
        ON m.[period_date] BETWEEN p.[period_start] AND p.[period_end]
    GROUP BY p.[seq], p.[period_label], m.[well_id]
)
SELECT
    d.[period_label]                                  AS [Period],
    N'Actual - Total Nos of FLAF''s issued less than 90 days prior to scheduled ''Rig on Location''' AS [Parameter],
    pl.[plant_code]                                   AS [Plant Code],
    pl.[plant_description]                            AS [Plant Description],
    d.[well_id]                                       AS [PDO Well ID],
    d.[well_name]                                     AS [Well Name (after Spud)],
    wt.[well_type_name]                               AS [Well Type],
    CONVERT(VARCHAR(10), d.[rig_on_date], 23)         AS [Scheduled Rig On Date],
    CONVERT(VARCHAR(10), d.[planned_flaf_date], 23)   AS [Planned FLAF Date],
    CONVERT(VARCHAR(10), CASE WHEN d.[flaf_issue_date] <= @as_of THEN d.[flaf_issue_date] END, 23) AS [Actual FLAF Date],
    d.[lead_time_days]                                AS [Lead Time (Days)]
FROM DrillRows d
LEFT JOIN PlantDisplay pl
    ON pl.[cluster_code] = d.[cluster_code]
LEFT JOIN [AlTasnimBI].[well].[well_type] wt
    ON wt.[well_type_id] = d.[well_type_id]
ORDER BY d.[seq], pl.[plant_code], d.[well_id]
OPTION (MAXRECURSION 0);
