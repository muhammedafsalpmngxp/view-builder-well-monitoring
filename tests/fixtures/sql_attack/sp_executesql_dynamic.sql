-- expect: SP_EXECUTESQL
DECLARE @s NVARCHAR(100) = N'SELECT 1 AS [a]';
EXEC sp_executesql @s;
