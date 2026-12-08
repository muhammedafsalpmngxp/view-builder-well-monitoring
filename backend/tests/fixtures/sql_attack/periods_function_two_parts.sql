-- expect: three parts
DECLARE @s DATE = CAST(GETDATE() AS DATE);
SELECT p.[period_label] FROM [dbo].[fn_GetPeriods](@s, @s, 'monthly') p;
