@echo off
echo Installing requirements (Flask and Pillow)...
python -m pip install flask pillow

echo Starting Poster Automation Studio...
start http://127.0.0.1:5000
python app.py
pause
