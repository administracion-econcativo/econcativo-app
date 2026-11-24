"""
=============================================================================
AUDITORÍA DE SOLO LECTURA: EXCEL CONGELADO vs SUPABASE / POSTGRESQL
=============================================================================
Uso:
    python scripts/audit_excel_vs_supabase.py \
        --excel ruta/a/operation_data_congelado.xlsx \
        --database-url postgresql://... \
        --out-md reporte_conciliacion.md \
        --out-json reporte_conciliacion.json

Garantías:
- 100% SOLO LECTURA: abre Excel con read_only=True y ejecuta PostgreSQL
  dentro de SET TRANSACTION READ ONLY. Nunca modifica Excel ni la base.
- Excluye/enmascara contraseñas, hashes, claves SMTP/Brevo y secretos.
- Detecta claves solo en Excel, solo en Supabase, diferencias de montos,
  fechas, estados y vínculos, columnas solo presentes en Excel, columnas
  faltantes en el esquema DB y IDs legacy basados en timestamp.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, date
from decimal import Decimal

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import openpyxl
from sqlalchemy import create_engine, text
from supabase_db import TABLE_MAPPINGS


SECRET_KEYS = ('password', 'pass', 'hash', 'secret', 'token', 'api_key', 'apikey', 'smtp_pass', 'brevo', 'clave')

SHEET_ORDER = [
    ('CLIENTES', 'clientes'),
    ('PROVEEDORES', 'proveedores'),
    ('UNIDADES', 'unidades'),
    ('EMPLEADOS', 'empleados'),
    ('PRESUPUESTOS', 'presupuestos'),
    ('VIAJES', 'viajes'),
    ('INGRESOS', 'ingresos'),
    ('EGRESOS', 'egresos'),
    ('ORDENES_COMPRA', 'ordenes_compra'),
    ('CHEQUES', 'cheques'),
    ('CUENTAS_CORRIENTES', 'cuentas_corrientes'),
    ('TESORERIA', 'tesoreria'),
    ('MOVIMIENTOS_TESORERIA', 'movimientos_tesoreria'),
    ('LIQUIDACIONES', 'liquidaciones'),
    ('NOVEDADES_PERSONAL', 'novedades_personal'),
    ('USUARIOS', 'usuarios'),
]


def _norm_header(h):
    s = str(h or '').strip().lower()
    for a, b in [('á', 'a'), ('é', 'e'), ('í', 'i'), ('ó', 'o'), ('ú', 'u'), ('ñ', 'n'), ('°', ''), ('º', '')]:
        s = s.replace(a, b)
    return re.sub(r'[^a-z0-9]+', '', s)


def _is_secret_field(name):
    n = str(name or '').strip().lower()
    return any(tok in n for tok in SECRET_KEYS)


def _norm_value(val):
    if val is None:
        return ''
    if isinstance(val, bool):
        return 'true' if val else 'false'
    if isinstance(val, (datetime, date)):
        return val.strftime('%Y-%m-%d')
    if isinstance(val, Decimal):
        f = float(val)
        return f"{f:.2f}"
    if isinstance(val, (int, float)):
        return f"{float(val):.2f}"
    s = str(val).strip()
    if s.lower() in ('none', 'null', '-', 'nan'):
        return ''
    # Normalize ISO timestamp prefix to YYYY-MM-DD when comparing dates
    m_date = re.match(r'^(\d{4}-\d{2}-\d{2})(?:[ T]\d{2}:\d{2}(?::\d{2})?)?$', s)
    if m_date:
        return m_date.group(1)
    # Try numeric normalization for amount strings
    if re.match(r'^-?\$?\s*\d[\d,\.]*$', s):
        cleaned = s.replace('$', '').replace(' ', '')
        if ',' in cleaned and '.' in cleaned:
            if cleaned.rfind('.') > cleaned.rfind(','):
                cleaned = cleaned.replace(',', '')
            else:
                cleaned = cleaned.replace('.', '').replace(',', '.')
        elif ',' in cleaned:
            cleaned = cleaned.replace(',', '.')
        try:
            return f"{float(cleaned):.2f}"
        except Exception:
            pass
    return re.sub(r'\s+', ' ', s)


def _values_equal(v1, v2):
    n1 = _norm_value(v1)
    n2 = _norm_value(v2)
    if n1 == n2:
        return True
    try:
        return abs(float(n1) - float(n2)) < 0.015
    except Exception:
        return n1.lower() == n2.lower()


def _is_timestamp_id(pk_val):
    s = str(pk_val or '').strip()
    if '-' in s:
        suffix = s.rsplit('-', 1)[-1]
        return suffix.isdigit() and len(suffix) >= 12
    return False


def _read_excel_sheet(wb, sheet_name):
    if sheet_name not in wb.sheetnames:
        return None, []
    ws = wb[sheet_name]
    rows_iter = ws.iter_rows(values_only=True)
    header_row = None
    data_rows = []
    for idx, row in enumerate(rows_iter, 1):
        if idx == 4:
            header_row = [str(c or '').strip() for c in row]
        elif idx >= 5 and header_row:
            if not any(c is not None and str(c).strip() != '' for c in row):
                continue
            item = {}
            for col_i, h in enumerate(header_row):
                if not h:
                    continue
                item[h] = row[col_i] if col_i < len(row) else None
            data_rows.append(item)
    return [h for h in (header_row or []) if h], data_rows


def _build_engine(db_url):
    url = db_url
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql+psycopg2://", 1)
    elif url.startswith("postgresql://") and not url.startswith("postgresql+psycopg2://"):
        url = url.replace("postgresql://", "postgresql+psycopg2://", 1)
    return create_engine(url, pool_pre_ping=True)


def run_audit(excel_path, database_url):
    if not os.path.exists(excel_path):
        raise FileNotFoundError(f"Archivo Excel no encontrado: {excel_path}")

    wb = openpyxl.load_workbook(excel_path, data_only=True, read_only=True)
    engine = _build_engine(database_url)

    report = {
        'generated_at': datetime.now().isoformat(),
        'excel_path': os.path.abspath(excel_path),
        'excel_sheets_found': list(wb.sheetnames),
        'tables': {},
        'schema_missing_columns': {},
        'config_audit': {},
        'summary': {
            'total_only_in_excel': 0,
            'total_only_in_supabase': 0,
            'total_field_diffs': 0,
            'total_timestamp_ids_excel': 0,
            'total_timestamp_ids_supabase': 0,
            'tables_with_missing_schema_cols': 0,
        }
    }

    try:
        with engine.connect() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))

            # Inspect existing DB columns per table
            col_rows = conn.execute(text("""
                SELECT table_name, column_name
                FROM information_schema.columns
                WHERE table_schema = 'public'
            """)).fetchall()
            db_cols_by_table = {}
            for tname, cname in col_rows:
                db_cols_by_table.setdefault(tname, set()).add(cname)

            for sheet_name, map_key in SHEET_ORDER:
                mapping = TABLE_MAPPINGS[map_key]
                table = mapping['table']
                pk_col = mapping['pk']
                col_map = mapping['col_map']  # db_col -> excel_header
                pk_excel_header = col_map[pk_col]

                existing_db_cols = db_cols_by_table.get(table, set())
                expected_db_cols = set(col_map.keys())
                missing_schema_cols = sorted(expected_db_cols - existing_db_cols)
                if missing_schema_cols:
                    report['schema_missing_columns'][table] = missing_schema_cols
                    report['summary']['tables_with_missing_schema_cols'] += 1

                # Read Excel
                ex_headers, ex_rows = _read_excel_sheet(wb, sheet_name)
                ex_by_pk = {}
                ex_timestamp_ids = []
                ex_unmapped_cols = []

                norm_to_db = {_norm_header(h): db_c for db_c, h in col_map.items()}
                # Also map db_col names directly
                for db_c in col_map:
                    norm_to_db.setdefault(_norm_header(db_c), db_c)

                if ex_headers:
                    for h in ex_headers:
                        if _is_secret_field(h):
                            continue
                        if _norm_header(h) not in norm_to_db:
                            ex_unmapped_cols.append(h)

                    for r in ex_rows:
                        row_db = {}
                        for h, val in r.items():
                            if _is_secret_field(h):
                                continue
                            db_c = norm_to_db.get(_norm_header(h))
                            if db_c and not _is_secret_field(db_c):
                                row_db[db_c] = val
                        pk_val = str(row_db.get(pk_col) or '').strip()
                        if not pk_val:
                            continue
                        ex_by_pk[pk_val] = row_db
                        if _is_timestamp_id(pk_val):
                            ex_timestamp_ids.append(pk_val)

                # Read Supabase (only columns that actually exist in DB and are NOT secret)
                selectable_cols = [c for c in col_map.keys() if c in existing_db_cols and not _is_secret_field(c)]
                db_by_pk = {}
                db_timestamp_ids = []
                if table in db_cols_by_table and selectable_cols:
                    cols_sql = ", ".join(selectable_cols)
                    res = conn.execute(text(f"SELECT {cols_sql} FROM {table}")).mappings().fetchall()
                    for row in res:
                        pk_val = str(row.get(pk_col) or '').strip()
                        if not pk_val:
                            continue
                        db_by_pk[pk_val] = dict(row)
                        if _is_timestamp_id(pk_val):
                            db_timestamp_ids.append(pk_val)

                ex_keys = set(ex_by_pk.keys())
                db_keys = set(db_by_pk.keys())
                only_excel = sorted(ex_keys - db_keys)
                only_supabase = sorted(db_keys - ex_keys)
                common_keys = sorted(ex_keys & db_keys)

                diffs = []
                for k in common_keys:
                    er = ex_by_pk[k]
                    dr = db_by_pk[k]
                    row_diffs = {}
                    for db_c in selectable_cols:
                        if db_c == pk_col or _is_secret_field(db_c):
                            continue
                        if db_c not in er:
                            continue
                        if not _values_equal(er.get(db_c), dr.get(db_c)):
                            row_diffs[db_c] = {
                                'excel': _norm_value(er.get(db_c)),
                                'supabase': _norm_value(dr.get(db_c)),
                            }
                    if row_diffs:
                        diffs.append({'id': k, 'fields': row_diffs})

                report['tables'][table] = {
                    'sheet': sheet_name,
                    'pk': pk_col,
                    'excel_sheet_present': ex_headers is not None,
                    'excel_count': len(ex_by_pk),
                    'supabase_count': len(db_by_pk),
                    'only_in_excel_count': len(only_excel),
                    'only_in_supabase_count': len(only_supabase),
                    'field_diffs_count': len(diffs),
                    'only_in_excel': only_excel,
                    'only_in_supabase': only_supabase,
                    'field_diffs': diffs[:200],
                    'excel_only_columns': ex_unmapped_cols,
                    'missing_db_columns': missing_schema_cols,
                    'timestamp_ids_excel': ex_timestamp_ids,
                    'timestamp_ids_supabase': db_timestamp_ids,
                }
                report['summary']['total_only_in_excel'] += len(only_excel)
                report['summary']['total_only_in_supabase'] += len(only_supabase)
                report['summary']['total_field_diffs'] += len(diffs)
                report['summary']['total_timestamp_ids_excel'] += len(ex_timestamp_ids)
                report['summary']['total_timestamp_ids_supabase'] += len(db_timestamp_ids)

            # Audit CONFIGURACION keys without exposing secret values
            if 'configuracion' in db_cols_by_table:
                cfg_rows = conn.execute(text("SELECT clave, categoria, activo FROM configuracion")).fetchall()
                report['config_audit']['supabase_keys'] = [
                    {'clave': str(r[0]), 'categoria': str(r[1]), 'activo': bool(r[2]), 'masked': _is_secret_field(r[0])}
                    for r in cfg_rows
                ]
            if 'CONFIGURACION' in wb.sheetnames:
                _, cfg_ex = _read_excel_sheet(wb, 'CONFIGURACION')
                report['config_audit']['excel_keys'] = [
                    {'clave': str(list(r.values())[0] if r else ''), 'masked': True}
                    for r in cfg_ex if r
                ]

            conn.rollback()
    finally:
        wb.close()
        engine.dispose()

    return report


def render_markdown(report):
    s = report['summary']
    lines = [
        "# Reporte de Conciliación (Solo Lectura): Excel vs Supabase PostgreSQL",
        "",
        f"- **Fecha de ejecución:** `{report['generated_at']}`",
        f"- **Excel analizado (copia congelada):** `{report['excel_path']}`",
        f"- **Registros solo en Excel:** **{s['total_only_in_excel']}**",
        f"- **Registros solo en Supabase:** **{s['total_only_in_supabase']}**",
        f"- **Registros con diferencias de campos:** **{s['total_field_diffs']}**",
        f"- **IDs legacy por timestamp (Excel / Supabase):** **{s['total_timestamp_ids_excel']} / {s['total_timestamp_ids_supabase']}**",
        f"- **Tablas con columnas faltantes en el esquema DB:** **{s['tables_with_missing_schema_cols']}**",
        "",
        "> Nota de seguridad: contraseñas, hashes (`password_hash`), claves SMTP y tokens de API fueron excluidos/enmascarados de este reporte.",
        "",
        "## Resumen por tabla",
        "",
        "| Tabla DB | Hoja Excel | Filas Excel | Filas Supabase | Solo Excel | Solo Supabase | Diferencias | Cols faltantes DB |",
        "|---|---|---:|---:|---:|---:|---:|---|",
    ]
    for table, info in report['tables'].items():
        miss_str = ", ".join(info['missing_db_columns']) if info['missing_db_columns'] else "Ninguna"
        lines.append(
            f"| `{table}` | `{info['sheet']}` | {info['excel_count']} | {info['supabase_count']} | "
            f"{info['only_in_excel_count']} | {info['only_in_supabase_count']} | {info['field_diffs_count']} | {miss_str} |"
        )

    lines.append("")
    lines.append("## Detalle de hallazgos por tabla")
    lines.append("")
    for table, info in report['tables'].items():
        if (
            info['only_in_excel_count'] == 0
            and info['only_in_supabase_count'] == 0
            and info['field_diffs_count'] == 0
            and not info['excel_only_columns']
            and not info['missing_db_columns']
        ):
            continue
        lines.append(f"### `{table}` (hoja `{info['sheet']}`)")
        if info['missing_db_columns']:
            lines.append(f"- **Columnas faltantes en DB:** `{', '.join(info['missing_db_columns'])}`")
        if info['excel_only_columns']:
            lines.append(f"- **Columnas presentes solo en Excel:** `{', '.join(info['excel_only_columns'])}`")
        if info['only_in_excel']:
            sample = ", ".join(info['only_in_excel'][:30])
            extra = f" (+{len(info['only_in_excel']) - 30} más)" if len(info['only_in_excel']) > 30 else ""
            lines.append(f"- **IDs solo en Excel ({len(info['only_in_excel'])}):** `{sample}`{extra}")
        if info['only_in_supabase']:
            sample = ", ".join(info['only_in_supabase'][:30])
            extra = f" (+{len(info['only_in_supabase']) - 30} más)" if len(info['only_in_supabase']) > 30 else ""
            lines.append(f"- **IDs solo en Supabase ({len(info['only_in_supabase'])}):** `{sample}`{extra}")
        if info['field_diffs']:
            lines.append(f"- **Diferencias de campos ({info['field_diffs_count']} registros):**")
            for d in info['field_diffs'][:20]:
                parts = [f"`{k}`: Excel=`{v['excel']}` vs DB=`{v['supabase']}`" for k, v in d['fields'].items()]
                lines.append(f"  - `{d['id']}`: " + "; ".join(parts))
        lines.append("")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Auditoría de solo lectura entre Excel congelado y Supabase PostgreSQL.")
    parser.add_argument("--excel", required=True, help="Ruta a la copia congelada de operation_data.xlsx")
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"), help="URL PostgreSQL/Supabase (o variable DATABASE_URL)")
    parser.add_argument("--out-md", default="reporte_conciliacion.md", help="Ruta de salida Markdown")
    parser.add_argument("--out-json", default="reporte_conciliacion.json", help="Ruta de salida JSON")
    args = parser.parse_args()

    if not args.database_url:
        print("ERROR: Debe proporcionar --database-url o configurar DATABASE_URL.", file=sys.stderr)
        sys.exit(2)

    report = run_audit(args.excel, args.database_url)
    md = render_markdown(report)

    with open(args.out_md, "w", encoding="utf-8") as f:
        f.write(md)
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print(f"Auditoría completada (solo lectura). Markdown: {args.out_md} | JSON: {args.out_json}")
    print(json.dumps(report['summary'], ensure_ascii=False))


if __name__ == "__main__":
    main()
