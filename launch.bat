@echo off
setlocal
for /f "tokens=2 delims=:." %%a in ('chcp') do set "OLDCP=%%a"
chcp 65001 >nul
REM SPDX-License-Identifier: Apache-2.0
REM Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
REM Простой запуск системы на Windows — двойным щелчком (прежняя кодовая страница консоли запомнена строкой выше
REM и возвращается на выходе — для запуска из уже открытого окна cmd). Дополнительный способ: прежние (python -m launch.main
REM из корня репозитория, с флагами) работают как были. Кодовая страница консоли — UTF-8 (строкой выше, до первой
REM кириллицы: cmd читает файл построчно), Python пишет в UTF-8. Ищет Python 3.11 или новее: лаунчер py, затем python
REM (заглушка «python» из Microsoft Store проверку версии не проходит). Система упала — окно ждёт нажатия клавиши,
REM чтобы ошибку было видно; Ctrl+C (код 130) — без ожидания.
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1 && set "PY=python"
if not defined PY goto nopython
%PY% -m launch.main %*
set "CODE=%ERRORLEVEL%"
if "%CODE%"=="0" goto done
if "%CODE%"=="130" goto done
echo.
echo Система завершилась с кодом %CODE% — текст ошибки выше.
echo The system exited with code %CODE% — the error is above.
pause
goto done
:nopython
echo Не найден Python 3.11 или новее.
echo Установите его с https://www.python.org/downloads/ и при установке отметьте «Add python.exe to PATH».
echo.
echo Python 3.11 or newer was not found.
echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH" during the installation.
pause
set "CODE=1"
:done
if defined OLDCP chcp %OLDCP% >nul
endlocal & exit /b %CODE%
