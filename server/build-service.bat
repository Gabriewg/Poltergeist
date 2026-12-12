@echo off
rem Gera dist\PoltergeistService.exe + .sha256 (host do servico + broker).
rem Nao instala nada e nao registra o servico: use "PoltergeistService.exe --install".
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Criando ambiente Python...
    python -m venv .venv || goto :erro
)

echo Instalando dependencias...
".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
".venv\Scripts\python.exe" -m pip install -r requirements.txt --quiet || goto :erro
".venv\Scripts\python.exe" -m pip install pyinstaller --quiet || goto :erro

echo Gerando icones...
".venv\Scripts\python.exe" gerar_icone_exe.py || goto :erro

echo Empacotando o servico...
".venv\Scripts\python.exe" -m PyInstaller PoltergeistService.spec --noconfirm --clean || goto :erro

echo Gerando checksum SHA-256...
".venv\Scripts\python.exe" -c "import hashlib, pathlib; p = pathlib.Path('dist/PoltergeistService.exe'); h = hashlib.sha256(p.read_bytes()).hexdigest(); pathlib.Path('dist/PoltergeistService.exe.sha256').write_text(h + '  PoltergeistService.exe\n', encoding='utf-8'); print('SHA-256:', h)" || goto :erro

echo.
echo Pronto: dist\PoltergeistService.exe
echo Checksum: dist\PoltergeistService.exe.sha256
goto :fim

:erro
echo.
echo Falha ao gerar o executavel do servico.
exit /b 1

:fim
endlocal
