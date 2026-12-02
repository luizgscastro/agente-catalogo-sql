@echo off
rem Abre o Montador de Consultas (plataforma local). Para fechar, feche esta janela.
cd /d "%~dp0"
title Montador de Consultas
python -m plataforma.servidor --abrir
pause
