SET NOCOUNT ON;

DECLARE @start_date DATE          = DATEFROMPARTS(YEAR(GETDATE()), 1, 1);
DECLARE @end_date   DATE          = CAST(GETDATE() AS DATE);
DECLARE @cluster    NVARCHAR(500) = NULL;
DECLARE @plant      NVARCHAR(500) = NULL;

DECLARE @as_of DATE = CASE WHEN @end_date < CAST(GETDATE() AS DATE) THEN @end_date ELSE CAST(GETDATE() AS DATE) END;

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
      AND rs.[seq_rig_on_date] BETWEEN @start_date AND @end_date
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
)
SELECT
    v.[Parameter],
    pl.[plant_code]                                   AS [Plant Code],
    pl.[plant_description]                            AS [Plant Description],
    pw.[well_id]                                      AS [PDO Well ID],
    pw.[well_name]                                    AS [Well Name (after Spud)],
    wt.[well_type_name]                               AS [Well Type],
    CONVERT(VARCHAR(10), pw.[seq_rig_on_date], 23)    AS [Rig Sequence Rig On Date],
    CONVERT(VARCHAR(10), pw.[seq_rig_off_date], 23)   AS [Rig Sequence Rig Off Date],
    CONVERT(VARCHAR(10), CASE WHEN pw.[flaf_issue_date] <= @as_of THEN pw.[flaf_issue_date] END, 23) AS [Actual FLAF Date],
    v.[contribution]                                  AS [Variance Contribution]
FROM PlannedWells pw
CROSS APPLY
(
    VALUES
        (1, N'Plan - As per PDO rig Sequence (Nos)',                CAST(NULL AS INT)),
        (2, N'Actual - Issued (Nos)',                               CAST(NULL AS INT)),
        (3, N'Backlogs (-) / Extra (+) Against Rig-Sequence (Nos)', -1)
) v ([sort_order], [Parameter], [contribution])
LEFT JOIN PlantDisplay pl
    ON pl.[cluster_code] = pw.[cluster_code]
LEFT JOIN [AlTasnimBI].[well].[well_type] wt
    ON wt.[well_type_id] = pw.[well_type_id]
WHERE v.[sort_order] = 1
   OR (v.[sort_order] = 2 AND pw.[is_actual] = 1)
   OR (v.[sort_order] = 3 AND pw.[is_actual] = 0)
ORDER BY v.[sort_order], pl.[plant_code], pw.[well_id];
