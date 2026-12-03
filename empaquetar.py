"""Arma dist/meisterwerk.zip: lo que baja el instalador (el asset del Release de GitHub).
Uso: python empaquetar.py   → dist/meisterwerk.zip  (carpeta interna «meisterwerk/»)"""
import os
import sys
import zipfile

AQUI = os.path.dirname(os.path.abspath(__file__))
INCLUIR = ["app/mw.py", "app/terminal.py", "app/valuacion.py", "app/instalador.py", "app/Meisterwerk.html",
           "app/cartera.py", "app/perfiles.py", "app/impuestos.py", "app/tablas_fiscales.json", "app/excel_export.py", "app/exportar.py", "app/tesis.py", "app/tesis2.py", "app/tesis_ia.py", "app/fuentes_v1.json", "app/tesis_doc.css", "app/trimestres.py", "app/rutas_v2.py", "app/mapa.py", "app/patrimonio.py", "app/documentos.py", "app/guias_documentos.json",  # Inicio: cartera, impuestos y Excel
           "ia/AGENTS.md", "ia/skill/SKILL.md", "README.md", "CHANGELOG.md"]
# librerías que viajan con la app (para armar el Excel sin instalar nada)
for base, carpetas, archivos in os.walk(os.path.join(AQUI, "app", "_vendor")):
    carpetas[:] = [c for c in carpetas if c != "__pycache__"]
    INCLUIR += [os.path.relpath(os.path.join(base, f), AQUI) for f in sorted(archivos) if not f.endswith(".pyc")]
destino = os.path.join(AQUI, "dist", "meisterwerk.zip")
os.makedirs(os.path.dirname(destino), exist_ok=True)
faltan = [f for f in INCLUIR if not os.path.isfile(os.path.join(AQUI, f))]
if faltan:
    sys.exit("Faltan: " + ", ".join(faltan))
ejemplos = sorted(os.path.join("ejemplos", f) for f in os.listdir(os.path.join(AQUI, "ejemplos")) if f.endswith(".mwk.json"))
with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
    for f in INCLUIR + ejemplos:
        z.write(os.path.join(AQUI, f), "meisterwerk/" + f.replace(os.sep, "/"))
print(destino, os.path.getsize(destino) // 1024, "KB ·", len(INCLUIR) + len(ejemplos), "archivos")
