-- expect: one variable per statement
DECLARE @a INT = 1, @b INT = 2;
SELECT @a AS [a];
