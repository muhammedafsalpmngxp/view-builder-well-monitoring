-- expect: CURSOR
DECLARE c CURSOR FOR SELECT w.[well_id] FROM [AlTasnimBI].[well].[well_master] w;
OPEN c;
