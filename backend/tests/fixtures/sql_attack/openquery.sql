-- expect: OPENQUERY
SELECT x.[a] FROM OPENQUERY([srv], 'SELECT 1 AS a') x;
