# FLAF FEW-SHOT EXAMPLES (one complete query per chart shape)

How to use these examples:
- They show the FORMAT. The business rules file decides what to count; the SQL contract file gives the fixed rules.
  Where an example and those files disagree, the files win.
- There is one example per SHAPE, not per chart. Pick the shape of the request, copy its structure, and change only
  what the request needs: the population CTE (its condition and its `[period_date]`), the series, category or figure
  names, and the business values. Keep everything else word for word: the parameter lines, `@as_of`, the filter
  block, the `Periods` CTE, `PlantDisplay`, the result layout and the drilldown pattern.
- Every chart comes with its drilldown. The drilldown repeats the chart's declarations and CTEs word for word; only
  the final part is new.
- Each "Instance" names the measure the example happens to show. It is an example, not the only chart of that shape.
- The Fragments (section 6) are the common replacements for one CTE of a template.

| Request looks like | Use |
|---|---|
| one measure over periods (trend), Plan = 0 or no plan | Template A |
| several series over periods, each with its own condition or placing date | Template B |
| one population split into categories (status, criticality, by cluster, plant or well type) | Template C |
| a number fact cut into ranges (bands) | Template C with Fragment 6.5 |
| plan, actual and difference against the rig sequence (year to date or a look-ahead window) | Template D |
| one row of figures (averages, percentages, counts) | Template E |
| pending past deadline, issued, engineering action, state at each period end | Fragments 6.1 to 6.4 on Template A |

---

## 1. Template A: trend, one series with Plan = 0

The shape for any single measure over periods. Instance: FLAFs issued late (Delayed = Issued Delayed + Issued After
Rig On, placed by the Scheduled Rig On). For another measure change the `MeasureRows` CTE (its condition and its
`[period_date]`) and the series names; Fragments (section 6) has the other common versions.

### Chart

```sql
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
    -- Delayed: issued with less than @lead_days lead time, after rig-on included; placed by Scheduled Rig On
    SELECT
        [well_id], [cluster_code], [well_type_id], [well_name],
        [rig_on_date], [planned_flaf_date], [flaf_issue_date], [lead_time_days],
        [rig_on_date] AS [period_date]
    FROM FlafDates
    WHERE [lead_time_days] <  @lead_days
)
SELECT
    p.[period_label]            AS [Parameter],
    0                           AS [Plan - Total Nos of FLAF's issued less than 90 days prior to scheduled 'Rig on Location'],
    COUNT(DISTINCT m.[well_id]) AS [Actual - Total Nos of FLAF's issued less than 90 days prior to scheduled 'Rig on Location']
FROM Periods p
LEFT JOIN MeasureRows m
    ON m.[period_date] BETWEEN p.[period_start] AND p.[period_end]
GROUP BY p.[seq], p.[period_label]
ORDER BY p.[seq]
OPTION (MAXRECURSION 0);
```

### Drilldown

The parameter lines, value declarations and the `Periods`, `FlafWells`, `FlafDates` and `MeasureRows` CTEs are
exactly the chart's. Write them out in full. After `MeasureRows` comes:

```sql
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
```

---

## 2. Template B: trend with several series

The shape for any trend with more than one series, each with its own records, condition and placing date (SQL contract: Counting, several series).
Instance: readiness against ATNM's flowline plan, with two pending series placed by the planned Flowline Start and
one issued series placed by the FLAF Issue Date.

### Chart

```sql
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
    -- one planned Flowline Start per well: its latest target date
    SELECT
        CAST(jp.[well_id] AS VARCHAR(100))                                  AS [well_id],
        MAX(NULLIF(TRY_CAST(jp.[target_start_date] AS DATE), '19000101'))   AS [flowline_start_target]
    FROM [AlTasnimBI].[dbo].[activity_taskplan_job_progress] jp
    WHERE jp.[task_name] = 'Flowline Start'
    GROUP BY CAST(jp.[well_id] AS VARCHAR(100))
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
```

### Drilldown

The parameter lines, value declarations and every CTE up to `SeriesRows` are exactly the chart's. After
`SeriesRows` come `PlantDisplay` (as in Template A), then:

```sql
DrillRows AS
(
    SELECT
        p.[seq],
        p.[period_label],
        s.[series_order],
        s.[well_id],
        MAX(s.[cluster_code])          AS [cluster_code],
        MAX(s.[well_type_id])          AS [well_type_id],
        MAX(s.[well_name])             AS [well_name],
        MAX(s.[flowline_start_target]) AS [flowline_start_target],
        MAX(s.[flaf_required_date])    AS [flaf_required_date],
        MAX(s.[flaf_issue_date])       AS [flaf_issue_date],
        MAX(s.[days_to_required])      AS [days_to_required]
    FROM Periods p
    INNER JOIN SeriesRows s
        ON s.[period_date] BETWEEN p.[period_start] AND p.[period_end]
    GROUP BY p.[seq], p.[period_label], s.[series_order], s.[well_id]
)
SELECT
    d.[period_label]                                     AS [Period],
    CASE d.[series_order]
        WHEN 1 THEN N'FLAF Pending, Critical (Nos)'
        WHEN 2 THEN N'FLAF Pending, Non Critical (Nos)'
        ELSE        N'Actual No of FLAF (Nos)'
    END                                                  AS [Parameter],
    pl.[plant_code]                                      AS [Plant Code],
    pl.[plant_description]                               AS [Plant Description],
    d.[well_id]                                          AS [PDO Well ID],
    d.[well_name]                                        AS [Well Name (after Spud)],
    wt.[well_type_name]                                  AS [Well Type],
    CONVERT(VARCHAR(10), d.[flowline_start_target], 23)  AS [Flowline Start Target],
    CONVERT(VARCHAR(10), d.[flaf_required_date], 23)     AS [FLAF Required Date],
    CONVERT(VARCHAR(10), CASE WHEN d.[flaf_issue_date] <= @as_of THEN d.[flaf_issue_date] END, 23) AS [Actual FLAF Date],
    d.[days_to_required]                                 AS [Days to FLAF Required Date],
    CASE d.[series_order]
        WHEN 1 THEN N'Critical'
        WHEN 2 THEN N'Non Critical'
    END                                                  AS [Criticality]
FROM DrillRows d
LEFT JOIN PlantDisplay pl
    ON pl.[cluster_code] = d.[cluster_code]
LEFT JOIN [AlTasnimBI].[well].[well_type] wt
    ON wt.[well_type_id] = d.[well_type_id]
ORDER BY d.[seq], d.[series_order], pl.[plant_code], d.[well_id]
OPTION (MAXRECURSION 0);
```

---

## 3. Template C: status chart by categories

The shape for one population split into categories (SQL contract: Counting, fixed categories). Instance: the wells whose Planned FLAF Date falls in the
range, by their status as of `@as_of`. For another split, change the population's condition, the category column and
the `Categories` list; for a split by cluster, plant or well type use SQL contract: Counting, splits by a dimension instead of the list.

### Chart

```sql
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
```

### Drilldown

The parameter lines, value declarations and every CTE up to `CategoryRows` are exactly the chart's. After
`CategoryRows` come `PlantDisplay` (as in Template A), then:

```sql
DrillRows AS
(
    SELECT
        c.[sort_order],
        c.[category],
        r.[well_id],
        MAX(r.[cluster_code])      AS [cluster_code],
        MAX(r.[well_type_id])      AS [well_type_id],
        MAX(r.[well_name])         AS [well_name],
        MAX(r.[rig_on_date])       AS [rig_on_date],
        MAX(r.[planned_flaf_date]) AS [planned_flaf_date],
        MAX(r.[flaf_issue_date])   AS [flaf_issue_date],
        MAX(r.[lead_time_days])    AS [lead_time_days]
    FROM Categories c
    INNER JOIN CategoryRows r
        ON r.[category] = c.[category]
    GROUP BY c.[sort_order], c.[category], r.[well_id]
)
SELECT
    d.[category]                                      AS [Parameter],
    pl.[plant_code]                                   AS [Plant Code],
    pl.[plant_description]                            AS [Plant Description],
    d.[well_id]                                       AS [PDO Well ID],
    d.[well_name]                                     AS [Well Name (after Spud)],
    wt.[well_type_name]                               AS [Well Type],
    CONVERT(VARCHAR(10), d.[rig_on_date], 23)         AS [Scheduled Rig On Date],
    CONVERT(VARCHAR(10), d.[planned_flaf_date], 23)   AS [Planned FLAF Date],
    CONVERT(VARCHAR(10), CASE WHEN d.[flaf_issue_date] <= @as_of THEN d.[flaf_issue_date] END, 23) AS [Actual FLAF Date],
    d.[lead_time_days]                                AS [Lead Time (Days)],
    d.[category]                                      AS [FLAF Status]
FROM DrillRows d
LEFT JOIN PlantDisplay pl
    ON pl.[cluster_code] = d.[cluster_code]
LEFT JOIN [AlTasnimBI].[well].[well_type] wt
    ON wt.[well_type_id] = d.[well_type_id]
ORDER BY d.[sort_order], pl.[plant_code], d.[well_id];
```

---

## 4. Template D: plan, actual and difference over a window

The shape for a status chart whose categories are a plan, an actual and their difference (business rules: Plan, actual and difference, SQL contract: differences). Instance:
readiness against the client's rig sequence, year to date.

**For a look-ahead window** (SQL contract: Date windows):
- declare `@lookahead_months` and `@window_end` after `@as_of`:
  `DECLARE @lookahead_months INT = 4;` and `DECLARE @window_end DATE = DATEADD(MONTH, @lookahead_months, @as_of);`
- change the window line in `PlannedRows` to `rs.[seq_rig_on_date] BETWEEN @as_of AND @window_end`.

Actual stays "issued `BETWEEN @start_date AND @as_of`" in both windows.

### Chart

```sql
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
```

### Drilldown

The parameter lines, `@as_of`, and the `RigSequenceRows`, `PlannedRows` and `PlannedWells` CTEs are exactly the
chart's. After `PlannedWells` come `PlantDisplay` (as in Template A), then:

```sql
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
```

Here Actual is a part of Plan, so the difference is never positive. When a request counts an actual that is not
part of the plan, its extra records get `[Variance Contribution] = +1` (SQL contract: differences).

---

## 5. Template E: tile

The shape for one row of figures (SQL contract: Chart result layout). Instance: the average lead time and the on-time percentage of the FLAFs issued
in the range (SQL contract: Counting, averages and percentages).

### Chart

```sql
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
)
SELECT
    CAST(ROUND(AVG(CAST([lead_time_days] AS DECIMAL(10,1))), 1) AS DECIMAL(10,1))   AS [Average FLAF Lead Time (Days)],
    CAST(ROUND(COUNT(CASE WHEN [lead_time_days] >= @lead_days THEN 1 END) * 100.0
               / NULLIF(COUNT(*), 0), 1) AS DECIMAL(10,1))                          AS [FLAF On-Time Issue (%)]
FROM IssuedWells;
```

### Drilldown

The parameter lines, value declarations and every CTE up to `IssuedWells` are exactly the chart's. After
`IssuedWells` come `PlantDisplay` (as in Template A), then:

```sql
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
```

The same aggregate in a trend: keep Template A's `Periods`, place `IssuedWells` by `[flaf_issue_date]` (add it as
`[period_date]`), and compute the two figures per period from the rows of the period.

---

## 6. Fragments

Each fragment replaces or adds one CTE in a template. Keep everything else.

### 6.1 Past deadline (pending), placed by the Planned FLAF Date (Template A)

```sql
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
```

### 6.2 Issued, placed by the FLAF Issue Date (Template A, no Plan series)

```sql
MeasureRows AS
(
    SELECT
        [well_id], [cluster_code], [well_type_id], [well_name],
        [rig_on_date], [planned_flaf_date], [flaf_issue_date], [lead_time_days],
        [flaf_issue_date] AS [period_date]
    FROM FlafDates
    WHERE [flaf_issue_date] <= @as_of
)
```

A measure without a Plan series drops the `0 AS [Plan - ...]` column.

### 6.3 Engineering population (replaces `FlafWells`, `FlafDates` and `MeasureRows` of Template A)

Declare `DECLARE @action_days INT = 10;` after `@as_of`. The drilldown columns are those of SQL contract: Drilldown layout for engineering.

```sql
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
```

- `[cluster_code]` here is the resolved cluster (`cl`), because the well's cluster may come from the task.
- Other engineering measures come from `EngFacts` the same way: received (placed by `received_date`), actioned
  (`action_date IS NOT NULL`, placed by `action_date`), waiting (`action_date IS NULL`).

### 6.4 The state at each period end (replaces `MeasureRows` and the final `SELECT` of Template A)

Instance: FLAFs past their deadline and not issued, as at the end of each period (business rules: "as at each period end").

```sql
SnapshotRows AS
(
    SELECT
        p.[seq],
        fd.[well_id], fd.[cluster_code], fd.[well_type_id], fd.[well_name],
        fd.[rig_on_date], fd.[planned_flaf_date], fd.[flaf_issue_date],
        CASE WHEN p.[period_end] < @as_of THEN p.[period_end] ELSE @as_of END AS [state_date]
    FROM Periods p
    CROSS JOIN FlafDates fd
    WHERE p.[period_start] <= @as_of
      AND fd.[planned_flaf_date] <= CASE WHEN p.[period_end] < @as_of THEN p.[period_end] ELSE @as_of END
      AND (fd.[flaf_issue_date] IS NULL
           OR fd.[flaf_issue_date] > CASE WHEN p.[period_end] < @as_of THEN p.[period_end] ELSE @as_of END)
)
SELECT
    p.[period_label]            AS [Parameter],
    COUNT(DISTINCT s.[well_id]) AS [Pending FLAFs at Period End (Nos)]
FROM Periods p
LEFT JOIN SnapshotRows s
    ON s.[seq] = p.[seq]
GROUP BY p.[seq], p.[period_label]
ORDER BY p.[seq]
OPTION (MAXRECURSION 0);
```

- Name the series as the request names it; the name above only shows the place.
- The drilldown groups `SnapshotRows` by `seq` and well (join `Periods` on `seq` for the label) and shows
  `[state_date]` as `[Status Date]`.

### 6.5 Bands (a status chart of one number fact)

Instance: days to action of the engineering population, cut at `@action_days` (SQL contract: Counting, bands).

```sql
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
```

The chart then counts `Bands b LEFT JOIN CategoryRows r ON r.[sort_order] = b.[sort_order]`, as Template C does with
`Categories`.
