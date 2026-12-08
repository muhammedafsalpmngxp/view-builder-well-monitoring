-- expect: function
SELECT HASHBYTES('SHA1', w.[well_id]) AS [h] FROM [AlTasnimBI].[well].[well_master] w;
