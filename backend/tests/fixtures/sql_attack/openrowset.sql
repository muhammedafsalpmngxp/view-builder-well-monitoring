-- expect: OPENROWSET
SELECT x.[a] FROM OPENROWSET('SQLNCLI', 'Server=x;', 'SELECT 1 AS a') x;
