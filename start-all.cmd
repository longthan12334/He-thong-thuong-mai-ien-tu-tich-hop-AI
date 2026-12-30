@echo off
chcp 65001 >nul
title Aethelgard Shopping Mall - Trinh Dieu Phoi He Thong
color 0B

pushd "%~dp0"

echo ===============================================================================
echo          AETHELGARD SHOPPING MALL - HE THONG THUONG MAI DIEN TU TICH HOP AI
echo ===============================================================================
echo.
echo [*] Thu muc: %cd%
echo [*] Dang khoi dong Backend, AI Stylist Service va Frontend...
echo.

:: 1. Mo cua so Backend
start "[1/3] Backend .NET (Port 5000)" cmd /k "cd /d "%~dp0backend" && dotnet run --project src\Ecommerce.API\Ecommerce.API.csproj --launch-profile http"

echo [*] Doi Backend khoi dong (4 giay)...
timeout /t 4 /nobreak >nul

:: 2. Mo cua so AI Stylist Service (Port 8000 - trang ket noi Cloud nam rieng o /cloud)
start "[2/3] AI Stylist Service (Port 8000)" cmd /k "cd /d "%~dp0ai-stylist" && python serving\stylist_api.py --host 127.0.0.1 --port 8000"

echo [*] Doi AI Stylist Service nap du lieu (3 giay)...
timeout /t 3 /nobreak >nul

:: 3. Mo cua so Frontend
start "[3/3] Frontend Next.js (Port 3001)" cmd /k "cd /d "%~dp0frontend" && npm run dev"

echo [*] Doi Frontend san sang (4 giay)...
timeout /t 4 /nobreak >nul

:: 4. Mo trinh duyet (chi mo trang chinh)
start "" http://localhost:3001

echo.
echo ===============================================================================
echo   HE THONG DA KHOI DONG XONG!
echo   - Frontend:         http://localhost:3001
echo   - Backend:          http://localhost:5000 (Swagger: http://localhost:5000/swagger)
echo   - AI Stylist API:   http://localhost:8000 (an, chi mo khi can)
echo ===============================================================================

echo.
echo Nhan phim bat ky de dong cua so dieu phoi nay (3 cua so dich vu van tiep tuc chay).
pause >nul
popd
