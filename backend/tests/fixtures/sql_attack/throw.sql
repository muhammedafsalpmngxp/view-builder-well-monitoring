-- expect: THROW
SELECT 1 AS [a];
THROW 50000, N'x', 1;
