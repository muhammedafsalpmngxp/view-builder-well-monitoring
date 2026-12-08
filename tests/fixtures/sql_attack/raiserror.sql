-- expect: RAISERROR
SELECT 1 AS [a];
RAISERROR (N'x', 16, 1);
