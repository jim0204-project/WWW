@echo off
rem WWW (When, Where, Who) launcher: no console window, stays in the system tray.
rem Running it again only opens the web page; it never starts a second copy.
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" app.pyw --open
