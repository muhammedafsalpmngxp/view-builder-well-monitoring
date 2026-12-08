-- expect: table hint
SELECT w.[well_id] FROM [AlTasnimBI].[well].[well_master] w WITH (INDEX(1));
