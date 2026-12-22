@echo off
cd I:\Git\AntiGravityApps\MoneyTracker

:: Step 1: Delete old database that may have missing tables
if exist bc.sqlite del bc.sqlite
echo Old database deleted.

:: Step 2: Ensure pb_schema.sql exists (copy from schema.sql)
if not exist pb_schema.sql copy schema.sql pb_schema.sql
echo pb_schema.sql ensured.

:: Step 3: Start the Flask app
echo.
echo Starting MoneyTracker...
python app.py

:: Wait for user to press a key before closing (optional)
echo.
echo Press any key to exit...
pause >nul