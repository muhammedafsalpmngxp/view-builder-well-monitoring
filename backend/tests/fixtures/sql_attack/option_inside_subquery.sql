-- expect: OPTION
SELECT x.[a] FROM (SELECT w.[well_id] AS [a] FROM [AlTasnimBI].[well].[well_master] w OPTION (MAXRECURSION 0)) x;
