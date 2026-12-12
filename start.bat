@echo off
rem Asistent HR: dublu-clic pentru pornire. Prima dată instalează tot ce trebuie (1-2 minute).
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
%PY% --version >nul 2>nul || (
  echo Python nu e instalat. Descarca-l de pe https://www.python.org/downloads/ si bifeaza "Add Python to PATH".
  pause
  exit /b 1
)
if not exist .venv (
  echo Prima pornire: instalez aplicatia...
  %PY% -m venv .venv || goto :error
  .venv\Scripts\python -m pip install --quiet --upgrade pip
  .venv\Scripts\python -m pip install --quiet -r requirements.txt || goto :error
)
if not exist .env copy .env.example .env >nul
echo Aplicatia porneste pe http://localhost:8000 . Inchide fereastra ca s-o opresti.
.venv\Scripts\python -m hrapp
goto :eof
:error
echo Instalarea a esuat. Verifica conexiunea la internet si incearca din nou.
pause
