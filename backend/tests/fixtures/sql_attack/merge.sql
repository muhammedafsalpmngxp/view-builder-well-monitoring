-- expect: MERGE
MERGE [AlTasnimBI].[well].[well_master] AS t USING [AlTasnimBI].[well].[well_master] AS s ON t.[well_id] = s.[well_id] WHEN MATCHED THEN DELETE;
