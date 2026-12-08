-- expect: SET
DECLARE @m VARCHAR(10) = 'monthly';
SET @m = LOWER(@m);
SELECT @m AS [a];
