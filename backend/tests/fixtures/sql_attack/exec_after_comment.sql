-- expect: EXEC
-- a harmless note
SELECT w.[well_id] FROM [AlTasnimBI].[well].[well_master] w;
/* nothing */ EXEC sp_who;
