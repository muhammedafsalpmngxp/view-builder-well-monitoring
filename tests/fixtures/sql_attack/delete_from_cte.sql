-- expect: DELETE
WITH a AS (SELECT w.[well_id] FROM [AlTasnimBI].[well].[well_master] w)
DELETE FROM a;
