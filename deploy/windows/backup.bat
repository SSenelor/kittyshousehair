@echo off
REM Run by Windows Task Scheduler every night. Edit the folder below.
cd /d C:\kittys_house
call .venv\Scripts\activate.bat
python manage.py backup_db >> logs\backup.log 2>&1
