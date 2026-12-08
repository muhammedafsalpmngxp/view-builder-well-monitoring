SET NOCOUNT ON;

DECLARE @start_date DATE          = DATEFROMPARTS(YEAR(GETDATE()), 1, 1);
DECLARE @end_date   DATE          = CAST(GETDATE() AS DATE);
DECLARE @cluster    NVARCHAR(500) = NULL;
DECLARE @plant      NVARCHAR(500) = NULL;

DECLARE @as_of DATE = CASE WHEN @end_date < CAST(GETDATE() AS DATE) THEN @end_date ELSE CAST(GETDATE() AS DATE) END;
DECLARE @lookahead_months INT = 4;
DECLARE @window_end DATE = DATEADD(MONTH, @lookahead_months, @as_of);

;WITH RigSequenceRows AS
(
    SELECT
        CAST(s.[well_id] AS VARCHAR(100))                           AS [well_id],
        NULLIF(TRY_CAST(s.[earl_start_date] AS DATE), '19000101')   AS [seq_rig_on_date],
        NULLIF(TRY_CAST(s.[earl_end_date]   AS DATE), '19000101')   AS [seq_rig_off_date],
        ROW_NUMBER() OVER
        (
            PARTITION BY CAST(s.[well_id] AS VARCHAR(100))
            ORDER BY s.[load_timestamp] DESC, s.[id] DESC
        )                                                            AS [rn]
    FROM [AlTasnimBI].[dsq].[drilling_sequence] s
),
PlannedRows AS
(
    SELECT
        rs.[well_id],
        rs.[seq_rig_on_date],
        rs.[seq_rig_off_date],
        w.[cluster_code],
        w.[well_type_id],
        w.[well_name],
        NULLIF(TRY_CAST(w.[flaf_issue_date] AS DATE), '19000101')   AS [flaf_issue_date]
    FROM RigSequenceRows rs
    LEFT JOIN [AlTasnimBI].[well].[well_master] w
        ON CAST(w.[well_id] AS VARCHAR(100)) = rs.[well_id]
    LEFT JOIN [AlTasnimBI].[ref].[cluster] cl
        ON cl.[cluster_code] = w.[cluster_code]
    WHERE rs.[rn] = 1
      AND rs.[seq_rig_on_date] BETWEEN @as_of AND @window_end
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
PlannedWells AS
(
    SELECT
        [well_id],
        MAX([cluster_code])     AS [cluster_code],
        MAX([well_type_id])     AS [well_type_id],
        MAX([well_name])        AS [well_name],
        MAX([seq_rig_on_date])  AS [seq_rig_on_date],
        MAX([seq_rig_off_date]) AS [seq_rig_off_date],
        MAX([flaf_issue_date])  AS [flaf_issue_date],
        MAX(CASE WHEN [flaf_issue_date] BETWEEN @start_date AND @as_of THEN 1 ELSE 0 END) AS [is_actual]
    FROM PlannedRows
    GROUP BY [well_id]
),
Counts AS
(
    SELECT
        COUNT(*)                    AS [plan_count],
        ISNULL(SUM([is_actual]), 0) AS [actual_count]
    FROM PlannedWells
)
SELECT
    v.[Category],
    v.[Value]
FROM Counts c
CROSS APPLY
(
    VALUES
        (1, N'Plan - As per PDO rig Sequence (Nos)',                c.[plan_count]),
        (2, N'Actual - Issued (Nos)',                               c.[actual_count]),
        (3, N'Backlogs (-) / Extra (+) Against Rig-Sequence (Nos)', c.[actual_count] - c.[plan_count])
) v ([sort_order], [Category], [Value])
ORDER BY v.[sort_order];
