-- expect: INTO
SELECT x.[a] FROM (SELECT w.[well_id] AS [a] INTO #t FROM [AlTasnimBI].[well].[well_master] w) x;
