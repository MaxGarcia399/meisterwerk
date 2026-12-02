#!/bin/bash
# Meisterwerk - instalador para Mac (y Linux)
# Uso (Terminal):  curl -fsSL https://maxgarcia399.github.io/meisterwerk/install.sh | bash
#
# Qué hace: busca Python 3.9 o más nuevo (si falta, ofrece instalarlo), baja la última versión de GitHub, la copia en
# ~/Library/Application Support/Meisterwerk, crea el comando «meisterwerk», la app «Meisterwerk» en tus Aplicaciones
# y te pregunta qué IA conectar. Tus análisis viven en Documentos/Meisterwerk: actualizar o reinstalar nunca los toca.
#
# Variables para pruebas: MEISTERWERK_ZIP (zip local), MEISTERWERK_DESTINO, MEISTERWERK_SIN_PATH=1, MEISTERWERK_SIN_ICONO=1,
# MEISTERWERK_MIGRAR_DE, MEISTERWERK_NO_PREGUNTAR=1 (sin preguntas: conecta todas las IA que encuentre y no abre el menú).

set -u
REPO="MaxGarcia399/meisterwerk"
AMARILLO=$'\033[33m'; VERDE=$'\033[32m'; ROJO=$'\033[31m'; GRIS=$'\033[90m'; FIN=$'\033[0m'
[ -t 1 ] || { AMARILLO=""; VERDE=""; ROJO=""; GRIS=""; FIN=""; }

paso() { printf '  %s>%s %s\n' "$AMARILLO" "$FIN" "$1"; }
bien() { printf '  %s✓%s %s\n' "$VERDE" "$FIN" "$1"; }
falla() { printf '  %s✗%s %s\n' "$ROJO" "$FIN" "$1"; }

# La terminal del usuario: con «curl … | bash» la entrada es el script, así que las preguntas se leen de /dev/tty.
TTY=""
if [ -z "${MEISTERWERK_NO_PREGUNTAR:-}" ] && (exec </dev/tty) 2>/dev/null; then TTY="/dev/tty"; fi
sino() {
  [ -z "$TTY" ] && return 0
  local r
  printf '  %s [S/n] ' "$1"
  read -r r <"$TTY" || return 0
  case "$(printf '%s' "$r" | tr '[:upper:]' '[:lower:]')" in ""|s|si|sí|y|yes) return 0 ;; *) return 1 ;; esac
}

instalar() {
  echo
  # marca en letras de bloque (# = bloque, ^ = mitad de arriba, _ = mitad de abajo), igual que install.ps1
  for l in '#_ _# #^^ # #^^ ^#^ #^^ #^_ #   # #^^ #^_ # _^' \
           '# ^ # #^^ # ^^#  #  #^^ #^_ # # # #^^ #^_ #^_' \
           '^   ^ ^^^ ^ ^^^  ^  ^^^ ^ ^ #^ ^# ^^^ ^ ^ ^  ^'; do
    l=${l//#/█}; l=${l//^/▀}; l=${l//_/▄}
    printf '  %s%s%s\n' "$AMARILLO" "$l" "$FIN"
  done
  printf '  %sAnálisis y valuación DCF  ·  fuentes oficiales  ·  tu IA llena los estados%s\n\n' "$GRIS" "$FIN"

  local so; so="$(uname -s)"
  local destino="${MEISTERWERK_DESTINO:-}"
  if [ -z "$destino" ]; then
    if [ "$so" = "Darwin" ]; then destino="$HOME/Library/Application Support/Meisterwerk"
    else destino="${XDG_DATA_HOME:-$HOME/.local/share}/meisterwerk"; fi
  fi

  # 1. Python 3.9 o más nuevo
  paso "Buscando Python..."
  local py=""; py="$(buscar_python "$so")"
  if [ -z "$py" ]; then
    falla "No encontré Python 3.9 o más nuevo."
    if [ "$so" = "Darwin" ] && command -v brew >/dev/null 2>&1 && sino "¿Lo instalo con Homebrew (brew install python)?"; then
      brew install python </dev/null
      py="$(buscar_python "$so")"
    fi
    if [ -z "$py" ]; then
      if [ "$so" = "Darwin" ]; then
        falla "Instala Python desde https://www.python.org/downloads/ (o corre: xcode-select --install) y vuelve a correr este comando."
      else
        falla "Instala Python 3 con el gestor de paquetes de tu sistema y vuelve a correr este comando."
      fi
      return 1
    fi
  fi
  bien "Python: $py"

  # 2. Bajar y copiar el programa
  TMP_MW="$(mktemp -d "${TMPDIR:-/tmp}/meisterwerk.XXXXXX")" || { falla "No pude crear una carpeta temporal."; return 1; }
  trap 'rm -rf "$TMP_MW"' EXIT
  local tmp="$TMP_MW"
  local zip="${MEISTERWERK_ZIP:-}"
  if [ -z "$zip" ]; then
    paso "Bajando Meisterwerk..."
    zip="$tmp/meisterwerk.zip"
    if ! curl -fsSL -o "$zip" "https://github.com/$REPO/releases/latest/download/meisterwerk.zip"; then
      falla "No pude bajar Meisterwerk de GitHub. Revisa tu internet y vuelve a intentar."
      return 1
    fi
  fi
  if ! unzip -q -o "$zip" -d "$tmp/zip"; then falla "No pude abrir el paquete $zip."; return 1; fi
  local src="$tmp/zip/meisterwerk"
  if [ ! -f "$src/app/mw.py" ]; then falla "El paquete no trae app/mw.py."; return 1; fi
  paso "Instalando en $destino ..."
  mkdir -p "$destino" && cp -R "$src/." "$destino/" || { falla "No pude copiar el programa a $destino."; return 1; }
  bien "Programa listo"

  # 3. Comando, carpeta de análisis, PATH, app y tus IA (lo hace mw.py instalar)
  local args=("$destino/app/mw.py" instalar)
  [ -z "$TTY" ] && args+=(--todas)
  [ -n "${MEISTERWERK_MIGRAR_DE:-}" ] && args+=(--migrar-de "$MEISTERWERK_MIGRAR_DE")
  local ok=0
  if [ -n "$TTY" ]; then "$py" "${args[@]}" <"$TTY" || ok=$?; else "$py" "${args[@]}" </dev/null || ok=$?; fi
  if [ "$ok" -ne 0 ]; then falla "mw.py instalar no terminó bien (arriba está el detalle)."; return 1; fi

  echo
  bien "Listo. Escribe  meisterwerk  en una terminal nueva."
  [ "$so" = "Darwin" ] && [ -z "${MEISTERWERK_SIN_ICONO:-}" ] && bien "O ábrelo como app: busca «Meisterwerk» en Spotlight (⌘ Espacio) o en Launchpad."
  echo
  if [ -n "$TTY" ] && sino "¿Abro Meisterwerk ahora?"; then "$destino/bin/meisterwerk" <"$TTY"; fi
  return 0
}

# Primer Python >= 3.9. En Mac, /usr/bin/python3 solo si ya están las herramientas de línea de comandos
# (si no, abrirlo lanza la ventana de instalar Xcode).
buscar_python() {
  local so="$1" c v
  local candidatos=()
  command -v python3 >/dev/null 2>&1 && candidatos+=("$(command -v python3)")
  candidatos+=(/opt/homebrew/bin/python3 /usr/local/bin/python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /usr/bin/python3)
  for c in "${candidatos[@]}"; do
    [ -x "$c" ] || continue
    if [ "$so" = "Darwin" ] && [ "$c" = "/usr/bin/python3" ] && ! xcode-select -p >/dev/null 2>&1; then continue; fi
    v="$("$c" -c 'import sys; print(sys.version_info[0] * 100 + sys.version_info[1])' 2>/dev/null)" || continue
    if [ -n "$v" ] && [ "$v" -ge 309 ]; then
      "$c" -c 'import sys; print(sys.executable)' 2>/dev/null
      return 0
    fi
  done
  return 0
}

instalar
