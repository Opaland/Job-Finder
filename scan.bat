@echo off
REM ============================================================
REM  Job Finder - scan + digest + rappel de la veille, sans interface
REM  A planifier via le Planificateur de taches Windows si tu ne
REM  laisses pas l'application ouverte en permanence (README 5).
REM ============================================================
setlocal

REM Le journal est mis en place AVANT toute verification : une tache planifiee
REM qui echoue a 07h25 ne laisse sinon qu'un code de sortie dans le
REM Planificateur, y compris quand la cause est triviale.
set "JOURNAL=%~dp0data\scan-quotidien.log"
if not exist "%~dp0data" mkdir "%~dp0data"
REM Rotation : au-dela de ~1 Mo, le journal devient scan-quotidien.log.1 (qui
REM remplace le precedent) : jamais plus de ~2 Mo sur le disque, et toujours
REM plusieurs mois d'historique sous la main.
if exist "%JOURNAL%" for %%F in ("%JOURNAL%") do if %%~zF GTR 1048576 move /y "%JOURNAL%" "%JOURNAL%.1" >nul
echo. >> "%JOURNAL%"
echo ===== %DATE% %TIME% ===== >> "%JOURNAL%"

cd /d "%~dp0backend"

if not exist "venv\Scripts\python.exe" (
    echo [ERREUR] Environnement Python absent : lance start.bat une fois. >> "%JOURNAL%"
    echo [ERREUR] Environnement Python absent : lance start.bat une fois.
    exit /b 1
)

REM "cli scan" envoie aussi le rappel des entretiens/actions de DEMAIN : sans
REM l'appli ouverte a 18 h, personne d'autre ne l'envoie. Aucun doublon si
REM l'appli tourne quand meme le soir (envoi memorise dans le journal).
venv\Scripts\python -m app.cli scan >> "%JOURNAL%" 2>&1
set "CODE=%ERRORLEVEL%"
echo [code de sortie : %CODE%] >> "%JOURNAL%"
exit /b %CODE%
