# Lanzador de MexcSim para Windows.
# - Usa la carpeta del proyecto y su entorno virtual (.venv); lo crea si falta.
# - Detecta una instancia existente (no crea procesos duplicados).
# - Informa la versión efectivamente cargada y abre el dashboard con inicio de sesión automático.
param([switch]$NoBrowser)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
function Fail($msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; if (-not $NoBrowser) { Read-Host "Pulsa Enter para cerrar" | Out-Null }; exit 1 }

$DataDir = if ($env:MEXCSIM_DATA_DIR) { $env:MEXCSIM_DATA_DIR } else { Join-Path $env:LOCALAPPDATA "MexcSim" }
$Port = 8765
$cfgFile = Join-Path $DataDir "config.json"
if (Test-Path $cfgFile) { try { $Port = (Get-Content $cfgFile -Raw | ConvertFrom-Json).port } catch { Fail "config.json ilegible en $cfgFile : $_" } }
$Base = "http://127.0.0.1:$Port"

# --- entorno -------------------------------------------------------------
$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    Write-Host "Creando entorno virtual (.venv)..." -ForegroundColor Yellow
    $sys = @("$env:LOCALAPPDATA\Programs\Python\Python312\python.exe") + @((Get-Command py -ErrorAction SilentlyContinue).Source) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    if (-not $sys) { Fail "No se encontró Python 3.12. Instálalo con: winget install Python.Python.3.12" }
    & $sys -m venv .venv; if ($LASTEXITCODE) { Fail "No se pudo crear .venv" }
    & $Py -m pip install -q -r requirements.txt; if ($LASTEXITCODE) { Fail "No se pudieron instalar las dependencias (requirements.txt)" }
}

function Get-Health { try { Invoke-RestMethod "$Base/api/health" -TimeoutSec 3 } catch { $null } }
function Get-LocalCommit { try { (& "C:\Program Files\Git\cmd\git.exe" -C $Root rev-parse --short HEAD 2>$null) } catch { $null } }

# --- instancia existente ---------------------------------------------------
$h = Get-Health
if ($h) {
    if ($h.app -ne "mexcsim") { Fail "El puerto $Port está ocupado por otro programa. Cambia 'port' en $cfgFile" }
    Write-Host "MexcSim ya está en ejecución (PID $($h.pid), versión $($h.version), commit $($h.commit), huella $($h.huella_codigo))." -ForegroundColor Cyan
    $lc = Get-LocalCommit
    if ($lc -and $h.commit -and $lc -ne $h.commit) { Write-Host "AVISO: la instancia usa el commit $($h.commit) pero la carpeta tiene $lc. Apágala desde el dashboard y vuelve a ejecutar este lanzador para cargar la versión nueva." -ForegroundColor Yellow }
} else {
    $busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($busy) { Fail "El puerto $Port está ocupado (PID $($busy[0].OwningProcess)). Cámbialo en $cfgFile" }
    Write-Host "Iniciando MexcSim (datos en $DataDir)..." -ForegroundColor Green
    New-Item -ItemType Directory -Force (Join-Path $DataDir "logs") | Out-Null
    $out = Join-Path $DataDir "logs\consola.log"
    $err = Join-Path $DataDir "logs\consola-error.log"
    $p = Start-Process -FilePath $Py -ArgumentList "-m", "mexcsim" -WorkingDirectory $Root -WindowStyle Hidden `
        -RedirectStandardOutput $out -RedirectStandardError $err -PassThru
    $deadline = (Get-Date).AddSeconds(60)
    while (-not ($h = Get-Health)) {
        if ($p.HasExited) {
            $tail = if (Test-Path $err) { (Get-Content $err -Tail 15) -join "`n" } else { "" }
            Fail "El proceso terminó al iniciar (código $($p.ExitCode)).`n$tail"
        }
        if ((Get-Date) -gt $deadline) { Fail "El servidor no respondió en 60 s. Revisa $err" }
        Start-Sleep -Milliseconds 500
    }
    Write-Host "Cargado: versión $($h.version), commit $($h.commit), huella $($h.huella_codigo), PID $($h.pid)." -ForegroundColor Green
}

# --- abrir dashboard con inicio de sesión de un solo uso --------------------
if (-not $NoBrowser) {
    $tokFile = Join-Path $DataDir "auth_token.txt"
    if (-not (Test-Path $tokFile)) {
        Fail ("No existe $tokFile, pero hay una instancia en el puerto $Port. Probablemente se inició desde otro usuario " +
              "o entorno con otra carpeta de datos. Ciérrala (Apagar sistema en su dashboard, o termina el proceso PID $($h.pid)) " +
              "y vuelve a ejecutar este lanzador.")
    }
    $tok = (Get-Content $tokFile -Raw).Trim()
    try {
        $n = (Invoke-RestMethod "$Base/api/auth/once" -Method Post -Headers @{ Authorization = "Bearer $tok" } -TimeoutSec 5).nonce
        Start-Process "$Base/auth/once/$n"
    } catch { Write-Host "No se pudo iniciar sesión automáticamente; abre $Base e introduce la clave de $DataDir\auth_token.txt" -ForegroundColor Yellow; Start-Process $Base }
    Write-Host "Dashboard: $Base   (el sistema sigue en segundo plano; apágalo desde el dashboard: Mercado > Apagar sistema)"
}
