"""
=============================================================================
IMPORTADOR SELECTIVO Y ENSAYABLE: EXCEL CONGELADO -> SUPABASE / POSTGRESQL
=============================================================================
Importa ÚNICAMENTE los registros aprobados explícitamente luego de revisar
el reporte de scripts/audit_excel_vs_supabase.py.

Características de seguridad:
- Modo por defecto: --dry-run (no escribe nada; solo muestra el plan).
- Requiere --apply para confirmar la escritura real.
- Nunca sobrescribe registros existentes (ON CONFLICT DO NOTHING) salvo que
  se especifique explícitamente una lista aprobada.
- Excluye contraseñas, hashes y secretos (CONFIGURACION/USUARIOS) por defecto.
- Ejecuta todos los inserts dentro de una única transacción atómica.

Uso:
    python scripts/import_excel_reconciled.py \
        --excel ruta/a/operation_data_congelado.xlsx \
        --database-url postgresql://... \
        --approve clientes:CLI-000010,ingresos:ING-000025 \
        --dry-run
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, date

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import openpyxl
from sqlalchemy import create_engine, text
from supabase_db import TABLE_MAPPINGS
from scripts.audit_excel_vs_supabase import SHEET_ORDER, _norm_header, _is_secret_field, _read_excel_sheet, _build_engine


TABLE_TO_SHEET = {TABLE_MAPPINGS[k]['table']: (sheet, k) for sheet, k in SHEET_ORDER}

DATE_COLUMN_HINTS = ('fecha', 'vence', 'nacimiento', 'vencimiento', 'ultimo_cotejo')
NUMERIC_COLUMN_HINTS = (
    'neto', 'iva', 'total', 'importe', 'monto', 'saldo', 'debe', 'haber',
    'km_recorridos', 'valor_servicio', 'gastos_viaje', 'cantidad_litros',
    'sueldo_fijo', 'comision_pct', 'cant_viajes', 'total_comisiones', 'sueldo_final',
    'peso_toneladas', 'peso_tn', 'km_estimados', 'anio'
)


def _coerce_value(col_name, val):
    if val is None:
        return None
    s = str(val).strip()
    if s == '' or s.lower() in ('none', 'null', '-'):
        return None
    c_low = col_name.lower()
    if any(h in c_low for h in DATE_COLUMN_HINTS):
        if isinstance(val, (datetime, date)):
            return val.strftime('%Y-%m-%d')
        m_ymd = re.match(r'^(\d{4})[-/](\d{1,2})[-/](\d{1,2})', s)
        if m_ymd:
            return f"{m_ymd.group(1)}-{m_ymd.group(2).zfill(2)}-{m_ymd.group(3).zfill(2)}"
        m_dmy = re.match(r'^(\d{1,2})[-/](\d{1,2})[-/](\d{4})', s)
        if m_dmy:
            return f"{m_dmy.group(3)}-{m_dmy.group(2).zfill(2)}-{m_dmy.group(1).zfill(2)}"
        return None
    if any(h in c_low for h in NUMERIC_COLUMN_HINTS):
        if isinstance(val, (int, float)):
            return val
        cleaned = s.replace('$', '').replace(' ', '')
        if ',' in cleaned and '.' in cleaned:
            if cleaned.rfind('.') > cleaned.rfind(','):
                cleaned = cleaned.replace(',', '')
            else:
                cleaned = cleaned.replace('.', '').replace(',', '.')
        elif ',' in cleaned:
            cleaned = cleaned.replace(',', '.')
        try:
            return int(float(cleaned)) if c_low in ('anio', 'cant_viajes') else float(cleaned)
        except Exception:
            return None
    return s


def parse_approvals(approve_csv=None, approve_file=None):
    """Returns dict { table_name: set([id1, id2, ...]) }."""
    approved = {}
    items = []
    if approve_csv:
        items.extend([x.strip() for x in approve_csv.split(',') if x.strip()])
    if approve_file:
        with open(approve_file, 'r', encoding='utf-8') as f:
            raw = f.read().strip()
        if raw.startswith('{') or raw.startswith('['):
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                for t, ids in parsed.items():
                    approved.setdefault(t.strip().lower(), set()).update(str(i).strip() for i in ids)
            elif isinstance(parsed, list):
                items.extend(str(x).strip() for x in parsed)
        else:
            for line in raw.splitlines():
                line = line.strip()
                if line and not line.startswith('#'):
                    items.append(line)

    for it in items:
        if ':' not in it:
            raise ValueError(f"Formato inválido '{it}'. Use 'tabla:ID' (ej: ingresos:ING-000010).")
        t, rid = it.split(':', 1)
        approved.setdefault(t.strip().lower(), set()).add(rid.strip())
    return approved


def run_selective_import(excel_path, database_url, approved_by_table, apply=False):
    if not approved_by_table:
        raise ValueError("Debe especificar al menos un registro aprobado con --approve o --approve-file.")

    wb = openpyxl.load_workbook(excel_path, data_only=True, read_only=True)
    engine = _build_engine(database_url)
    plan = []
    inserted = []
    skipped_existing = []
    not_found_in_excel = []

    try:
        with engine.connect() as conn:
            col_rows = conn.execute(text("""
                SELECT table_name, column_name
                FROM information_schema.columns
                WHERE table_schema = 'public'
            """)).fetchall()
            db_cols_by_table = {}
            for tname, cname in col_rows:
                db_cols_by_table.setdefault(tname, set()).add(cname)

        for table, wanted_ids in approved_by_table.items():
            if table in ('configuracion', 'usuarios'):
                raise ValueError(f"La tabla '{table}' contiene credenciales/secretos y no está permitida en importación selectiva.")
            if table not in TABLE_TO_SHEET:
                raise ValueError(f"Tabla no reconocida: '{table}'. Tablas válidas: {sorted(TABLE_TO_SHEET.keys())}")

            sheet_name, map_key = TABLE_TO_SHEET[table]
            mapping = TABLE_MAPPINGS[map_key]
            pk_col = mapping['pk']
            col_map = mapping['col_map']
            existing_db_cols = db_cols_by_table.get(table, set())
            norm_to_db = {_norm_header(h): db_c for db_c, h in col_map.items()}
            for db_c in col_map:
                norm_to_db.setdefault(_norm_header(db_c), db_c)

            _, ex_rows = _read_excel_sheet(wb, sheet_name)
            ex_by_pk = {}
            for r in ex_rows:
                row_db = {}
                for h, val in r.items():
                    if _is_secret_field(h):
                        continue
                    db_c = norm_to_db.get(_norm_header(h))
                    if db_c and db_c in existing_db_cols and not _is_secret_field(db_c):
                        row_db[db_c] = _coerce_value(db_c, val)
                pk_val = str(row_db.get(pk_col) or '').strip()
                if pk_val:
                    ex_by_pk[pk_val] = row_db

            for wid in sorted(wanted_ids):
                if wid not in ex_by_pk:
                    not_found_in_excel.append(f"{table}:{wid}")
                else:
                    plan.append((table, pk_col, wid, ex_by_pk[wid]))

        if apply and plan:
            with engine.begin() as conn:
                for table, pk_col, wid, row_db in plan:
                    cols = [c for c in row_db.keys() if row_db[c] is not None]
                    col_list = ", ".join(cols)
                    val_list = ", ".join(f":{c}" for c in cols)
                    sql = f"INSERT INTO {table} ({col_list}) VALUES ({val_list}) ON CONFLICT ({pk_col}) DO NOTHING"
                    res = conn.execute(text(sql), {c: row_db[c] for c in cols})
                    if res.rowcount > 0:
                        inserted.append(f"{table}:{wid}")
                    else:
                        skipped_existing.append(f"{table}:{wid}")
    finally:
        wb.close()
        engine.dispose()

    return {
        'mode': 'APPLY' if apply else 'DRY_RUN',
        'planned_count': len(plan),
        'planned_ids': [f"{t}:{wid}" for t, _, wid, _ in plan],
        'inserted': inserted,
        'skipped_existing': skipped_existing,
        'not_found_in_excel': not_found_in_excel,
    }


def main():
    parser = argparse.ArgumentParser(description="Importador selectivo y ensayable desde Excel congelado hacia Supabase.")
    parser.add_argument("--excel", required=True, help="Ruta a la copia congelada de operation_data.xlsx")
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"), help="URL PostgreSQL/Supabase")
    parser.add_argument("--approve", help="Lista separada por comas de tabla:ID aprobados")
    parser.add_argument("--approve-file", help="Archivo con lista de tabla:ID o JSON {tabla: [IDs]}")
    parser.add_argument("--apply", action="store_true", help="Aplica los inserts reales (sin esto corre en DRY-RUN)")
    args = parser.parse_args()

    if not args.database_url:
        print("ERROR: Debe proporcionar --database-url o configurar DATABASE_URL.", file=sys.stderr)
        sys.exit(2)

    approved = parse_approvals(args.approve, args.approve_file)
    result = run_selective_import(args.excel, args.database_url, approved, apply=args.apply)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
