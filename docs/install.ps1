# Meisterwerk - instalador para Windows
# Uso (PowerShell):  irm https://maxgarcia399.github.io/meisterwerk/install.ps1 | iex
#
# Que hace: revisa Python (si falta, ofrece instalarlo), baja la ultima version de GitHub, la copia en
# %LOCALAPPDATA%\Meisterwerk, crea el comando "meisterwerk" y te pregunta que IA conectar.
# Tus analisis viven en Documentos\Meisterwerk: actualizar o reinstalar nunca los toca.
#
# Variables para pruebas: MEISTERWERK_ZIP (zip local), MEISTERWERK_DESTINO, MEISTERWERK_SIN_PATH=1,
# MEISTERWERK_NO_PREGUNTAR=1 (sin preguntas: conecta todas las IA que encuentre y no abre el menu).
# El archivo es solo ASCII a proposito: asi funciona igual en PowerShell 5 y 7.

& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'
    try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }

    $Repo = 'MaxGarcia399/meisterwerk'
    $Destino = if ($env:MEISTERWERK_DESTINO) { $env:MEISTERWERK_DESTINO } else { Join-Path $env:LOCALAPPDATA 'Meisterwerk' }
    $Preguntar = -not $env:MEISTERWERK_NO_PREGUNTAR
    $B = [char]0x2588; $Ar = [char]0x2580; $Ab = [char]0x2584; $Ok = [char]0x2713; $Mal = [char]0x2717

    function Linea([string]$t, [string]$c = 'Gray') { Write-Host $t -ForegroundColor $c }
    function Paso([string]$t) { Write-Host '  > ' -ForegroundColor DarkYellow -NoNewline; Write-Host $t }
    function Bien([string]$t) { Write-Host "  $Ok " -ForegroundColor Green -NoNewline; Write-Host $t }
    function Falla([string]$t) { Write-Host "  $Mal " -ForegroundColor Red -NoNewline; Write-Host $t }
    function SiNo([string]$t) {
        if (-not $Preguntar) { return $true }
        $r = Read-Host "  $t [S/n]"
        return ($r -eq '' -or $r -match '^(s|si|y|yes)$')
    }

    # marca en letras de bloque (# = bloque, ^ = mitad de arriba, _ = mitad de abajo)
    $marca = @('#_ _# #^^ # #^^ ^#^ #^^ #^_ #   # #^^ #^_ # _^',
               '# ^ # #^^ # ^^#  #  #^^ #^_ # # # #^^ #^_ #^_',
               '^   ^ ^^^ ^ ^^^  ^  ^^^ ^ ^ #^ ^# ^^^ ^ ^ ^  ^')
    Write-Host ''
    foreach ($l in $marca) { Linea ('  ' + $l.Replace('#', $B).Replace('^', $Ar).Replace('_', $Ab)) 'DarkYellow' }
    Linea '  Analisis y valuacion DCF  -  fuentes oficiales  -  tu IA llena los estados' 'DarkGray'
    Write-Host ''

    # 1. Python 3.9 o mas nuevo
    function Buscar-Python {
        $candidatos = @(@('py', '-3'), @('python'), @('python3'))
        foreach ($c in $candidatos) {
            if (-not (Get-Command $c[0] -ErrorAction SilentlyContinue)) { continue }
            $extra = @($c | Select-Object -Skip 1)
            try { $out = & $c[0] @extra -c 'import sys;print(sys.version_info[0]*100+sys.version_info[1]);print(sys.executable)' 2>$null } catch { continue }
            if ($LASTEXITCODE -eq 0 -and $out -and $out.Count -ge 2 -and [int]$out[0] -ge 309) { return $out[1] }
        }
        foreach ($v in '313', '312', '311', '310') {
            $p = Join-Path $env:LOCALAPPDATA "Programs\Python\Python$v\python.exe"
            if (Test-Path $p) { return $p }
        }
        return $null
    }
    Paso 'Buscando Python...'
    $py = Buscar-Python
    if (-not $py) {
        Falla 'No encontre Python 3.9 o mas nuevo.'
        if ((Get-Command winget -ErrorAction SilentlyContinue) -and (SiNo 'Lo instalo con winget (Python 3.13, solo para tu usuario)?')) {
            winget install -e --id Python.Python.3.13 --scope user --accept-package-agreements --accept-source-agreements | Out-Host
            $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
            $py = Buscar-Python
        }
        if (-not $py) {
            Falla 'Instala Python desde https://www.python.org/downloads/ (marca "Add python.exe to PATH") y vuelve a correr este comando.'
            return
        }
    }
    Bien "Python: $py"

    # 2. Bajar la ultima version
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ('meisterwerk-' + [Guid]::NewGuid().ToString('N').Substring(0, 8))
    New-Item -ItemType Directory -Path $tmp | Out-Null
    try {
        $zip = $env:MEISTERWERK_ZIP
        if (-not $zip) {
            Paso 'Bajando Meisterwerk...'
            $zip = Join-Path $tmp 'meisterwerk.zip'
            Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/$Repo/releases/latest/download/meisterwerk.zip" -OutFile $zip
        }
        Expand-Archive -Path $zip -DestinationPath $tmp -Force
        $src = Join-Path $tmp 'meisterwerk'
        if (-not (Test-Path (Join-Path $src 'app\mw.py'))) { Falla 'El paquete no trae app\mw.py.'; return }

        # 3. Copiar el programa (tus analisis no viven aqui)
        Paso "Instalando en $Destino ..."
        New-Item -ItemType Directory -Path $Destino -Force | Out-Null
        Copy-Item -Path (Join-Path $src '*') -Destination $Destino -Recurse -Force
        Bien 'Programa listo'
    }
    finally { Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue }

    # 4. Comando, carpeta de analisis y conexion con IA (lo hace mw.py)
    $mw = Join-Path $Destino 'app\mw.py'
    $args2 = @($mw, 'instalar')
    if (-not $Preguntar) { $args2 += '--todas' }
    if ($env:MEISTERWERK_MIGRAR_DE) { $args2 += @('--migrar-de', $env:MEISTERWERK_MIGRAR_DE) }
    & $py @args2
    if ($LASTEXITCODE -ne 0) { Falla 'mw.py instalar no termino bien (arriba esta el detalle).'; return }

    # 5. Poner la carpeta del comando en el PATH de tu usuario
    $bin = Join-Path $Destino 'bin'
    if (-not $env:MEISTERWERK_SIN_PATH) {
        $user = [Environment]::GetEnvironmentVariable('Path', 'User')
        if (-not $user) { $user = '' }
        if (($user -split ';') -notcontains $bin) {
            [Environment]::SetEnvironmentVariable('Path', ($user.TrimEnd(';') + ';' + $bin).TrimStart(';'), 'User')
        }
        if (($env:Path -split ';') -notcontains $bin) { $env:Path = $env:Path + ';' + $bin }
    }
    Write-Host ''
    Bien 'Listo. Escribe  meisterwerk  en cualquier terminal (si no lo encuentra, abre una nueva).'
    Write-Host ''
    if ($Preguntar -and (SiNo 'Abro Meisterwerk ahora?')) { & (Join-Path $bin 'meisterwerk.cmd') }
}
