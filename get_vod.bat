@echo off
setlocal
title Joe VOD downloader
cd /d "%~dp0"

rem ---- first run: install the tools
set NEW=
where yt-dlp >nul 2>nul || (echo Installing yt-dlp... & winget install -e --id yt-dlp.yt-dlp --accept-source-agreements --accept-package-agreements & set NEW=1)
where ffmpeg >nul 2>nul || (echo Installing ffmpeg... & winget install -e --id Gyan.FFmpeg --accept-source-agreements --accept-package-agreements & set NEW=1)
if defined NEW (
  echo.
  echo Tools installed. Close this window and double-click get_vod.bat again.
  pause
  exit /b
)

echo.
set /p URL=Paste the YouTube link and press Enter: 
echo.
echo Want only part of the video? Type a start time like 1:05:00, or just press Enter for the whole thing.
set START=
set /p START=Start time: 
set SECTION=
if defined START (
  set /p END=End time ^(like 1:35:00^): 
)
if defined START set SECTION=--download-sections "*%START%-%END%"

rem ---- remove the last VOD so old files never pile up
if exist joe_vod.mp4 del /q joe_vod.mp4

rem ---- 480p H.264 straight from YouTube: small upload, no shrinking step, still sharp enough for vertical clips
yt-dlp -f "bv*[height<=480][vcodec^=avc1]+ba[ext=m4a]/bv*[height<=480]+ba/b[height<=480]" --merge-output-format mp4 %SECTION% -o "joe_vod.mp4" "%URL%"

if exist joe_vod.mp4 (
  echo.
  echo Done! Drag joe_vod.mp4 into the Claude chat.
  explorer /select,"%cd%\joe_vod.mp4"
) else (
  echo.
  echo Something went wrong. Copy the text above and paste it to Claude.
)
pause
