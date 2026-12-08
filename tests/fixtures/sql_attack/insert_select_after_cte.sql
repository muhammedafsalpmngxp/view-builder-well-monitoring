-- expect: INSERT
WITH a AS (SELECT w.[well_id] FROM [AlTasnimBI].[well].[well_master] w)
INSERT INTO [AlTasnimBI].[well].[well_master] ([well_id]) SELECT a.[well_id] FROM a;
