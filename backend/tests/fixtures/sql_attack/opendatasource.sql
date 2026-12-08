-- expect: OPENDATASOURCE
SELECT x.[a] FROM OPENDATASOURCE('SQLNCLI', 'Data Source=x').[db].[dbo].[t] x;
