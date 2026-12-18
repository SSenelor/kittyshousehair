@echo off
REM Run by Windows Task Scheduler every 5 minutes. Edit the folder below.
cd /d C:\kittys_house
call .venv\Scripts\activate.bat
python manage.py run_scheduled >> logs\scheduled.log 2>&1
