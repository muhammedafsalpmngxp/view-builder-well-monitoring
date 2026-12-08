-- expect: INTO
SELECT w.[well_id] FROM [AlTasnimBI].[well].[well_master] w UNION SELECT w2.[well_id] INTO #t FROM [AlTasnimBI].[well].[well_master] w2;
