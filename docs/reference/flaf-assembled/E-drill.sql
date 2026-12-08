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
IssuedWells AS
(
    -- the denominator: one row per well issued in the range with a valid Scheduled Rig On
    SELECT
        [well_id],
        MAX([cluster_code])      AS [cluster_code],
        MAX([well_type_id])      AS [well_type_id],
        MAX([well_name])         AS [well_name],
        MAX([rig_on_date])       AS [rig_on_date],
        MAX([planned_flaf_date]) AS [planned_flaf_date],
        MAX([flaf_issue_date])   AS [flaf_issue_date],
        MAX([lead_time_days])    AS [lead_time_days]
    FROM FlafDates
    WHERE [flaf_issue_date] BETWEEN @start_date AND @as_of
      AND [lead_time_days] IS NOT NULL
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
    iw.[well_id]                                      AS [PDO Well ID],
    iw.[well_name]                                    AS [Well Name (after Spud)],
    wt.[well_type_name]                               AS [Well Type],
    CONVERT(VARCHAR(10), iw.[rig_on_date], 23)        AS [Scheduled Rig On Date],
    CONVERT(VARCHAR(10), iw.[planned_flaf_date], 23)  AS [Planned FLAF Date],
    CONVERT(VARCHAR(10), iw.[flaf_issue_date], 23)    AS [Actual FLAF Date],
    iw.[lead_time_days]                               AS [Lead Time (Days)]
FROM IssuedWells iw
CROSS APPLY
(
    VALUES
        (1, N'Average FLAF Lead Time (Days)'),
        (2, N'FLAF On-Time Issue (%)')
) v ([sort_order], [Parameter])
LEFT JOIN PlantDisplay pl
    ON pl.[cluster_code] = iw.[cluster_code]
LEFT JOIN [AlTasnimBI].[well].[well_type] wt
    ON wt.[well_type_id] = iw.[well_type_id]
ORDER BY v.[sort_order], pl.[plant_code], iw.[well_id];
