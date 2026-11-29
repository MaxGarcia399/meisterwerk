# _vendor — librerías incluidas

Meisterwerk no pide instalar nada con pip. Para exportar a Excel (`excel_export.py`) trae aquí copiadas, tal cual,
dos librerías de Python puro. No se editan: para actualizarlas se reemplaza la carpeta completa por la de la versión nueva.

| Carpeta | Qué es | Versión | Licencia | Archivos de licencia |
|---|---|---|---|---|
| `openpyxl/` | Lee y escribe libros de Excel (.xlsx) | 3.1.5 | MIT | `openpyxl/LICENCE.rst`, `openpyxl/METADATA.txt` |
| `et_xmlfile/` | Escritura de XML por partes (la usa openpyxl) | 2.0.0 | MIT (una parte viene de CPython, licencia PSF) | `et_xmlfile/LICENCE.rst`, `et_xmlfile/LICENCE.python`, `et_xmlfile/AUTHORS.txt`, `et_xmlfile/METADATA.txt` |

- Origen: paquetes publicados en PyPI (`openpyxl==3.1.5`, `et_xmlfile==2.0.0`), copiados sin cambios y sin `__pycache__`.
- `excel_export.py` pone esta carpeta al frente de `sys.path` y carga openpyxl de aquí, aunque la computadora tenga otra versión.
- openpyxl se usa sin `lxml` ni `defusedxml` (son opcionales): así se comporta igual en todas las computadoras.
