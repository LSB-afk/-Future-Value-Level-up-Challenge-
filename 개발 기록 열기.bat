@echo off
chcp 65001 >nul
rem 핏홈 개발 기록 대시보드(8791)를 이 PC에서 엽니다. 이 PC의 Claude Code·Codex 작업과 GitHub 커밋이 실시간으로 쌓입니다.
rem 이미 켜져 있으면 새 서버 창은 바로 닫히고 화면만 열립니다. 끄려면 열린 서버 창을 닫으세요.
start "핏홈 개발 기록 서버" wsl.exe --cd "%~dp0devboard" python3 server.py
timeout /t 5 /nobreak >nul
start "" http://127.0.0.1:8791/
