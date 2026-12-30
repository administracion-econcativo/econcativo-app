"""
=============================================================================
EXPORTADOR EXCEL BAJO DEMANDA DESDE SUPABASE / POSTGRESQL (ECONCATIVO)
=============================================================================
Genera archivos .xlsx en memoria (BytesIO) a partir de consultas vigentes
en Supabase/PostgreSQL. Nunca lee ni escribe operation_data.xlsx en disco.
Excluye estrictamente contraseñas, hashes, claves SMTP/Brevo y secretos.
"""

import io
from datetime import datetime
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter


SECRET_COL_TOKENS = (
    'password', 'pass', 'hash', 'secret', 'token', 'api_key', 'apikey',
    'smtp_pass', 'brevo', 'private_key', 'credential', 'clave'
)

CURRENCY_HEADER_TOKENS = (
    'neto', 'iva', 'total', 'importe', 'monto', 'saldo', 'debe', 'haber',
    'sueldo', 'comision', 'comisión', 'gastos', 'valor', 'tarifa', 'pagado', 'cobrado'
)

HEADER_FILL = PatternFill(start_color="002B5C", end_color="002B5C", fill_type="solid")
TITLE_FILL = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
TOTAL_FILL = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
TITLE_FONT = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
SUBTITLE_FONT = Font(name="Calibri", size=10, italic=True, color="475569")
BODY_FONT = Font(name="Calibri", size=10, color="1E293B")
TOTAL_FONT = Font(name="Calibri", size=10, bold=True, color="0F172A")
THIN_BORDER = Border(
    left=Side(style='thin', color='CBD5E1'),
    right=Side(style='thin', color='CBD5E1'),
    top=Side(style='thin', color='CBD5E1'),
    bottom=Side(style='thin', color='CBD5E1'),
)


def _is_secret_column(col_name):
    c = str(col_name or '').strip().lower()
    if c in ('password hash', 'password_hash'):
        return True
    return any(tok in c for tok in SECRET_COL_TOKENS)


def _is_currency_header(col_name):
    c = str(col_name or '').strip().lower()
    if '%' in c or 'pct' in c or 'porcentaje' in c or 'id ' in c or c.startswith('id'):
        return False
    return any(tok in c for tok in CURRENCY_HEADER_TOKENS)


def _sanitize_headers(headers):
    return [h for h in headers if h and not str(h).startswith('_') and not _is_secret_column(h)]


def _to_excel_val(val):
    if val is None:
        return ""
    if isinstance(val, (int, float)):
        return val
    if isinstance(val, bool):
        return "Sí" if val else "No"
    return str(val)


def _write_styled_sheet(wb, title, subtitle, headers, rows, sum_numeric_currency=True):
    safe_headers = _sanitize_headers(headers)
    if not safe_headers:
        safe_headers = ["Información"]

    ws = wb.create_sheet(title=title[:31])
    ws.views.sheetView[0].showGridLines = True

    last_col_letter = get_column_letter(len(safe_headers))
    ws.merge_cells(f"A1:{last_col_letter}1")
    ws["A1"] = f"ECONCATIVO S.A.S. — {title}"
    ws["A1"].font = TITLE_FONT
    ws["A1"].fill = TITLE_FILL
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 26

    ws.merge_cells(f"A2:{last_col_letter}2")
    ws["A2"] = f"{subtitle} | Generado desde Supabase PostgreSQL el {datetime.now().strftime('%d/%m/%Y %H:%M')}"
    ws["A2"].font = SUBTITLE_FONT
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[2].height = 18

    header_row = 4
    ws.row_dimensions[header_row].height = 22
    col_widths = {}
    currency_cols = set()

    for col_idx, h in enumerate(safe_headers, 1):
        cell = ws.cell(header_row, col_idx, h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = THIN_BORDER
        col_widths[col_idx] = max(len(str(h)) + 4, 12)
        if _is_currency_header(h):
            currency_cols.add(col_idx)

    totals = {col_idx: 0.0 for col_idx in currency_cols}
    cur_row = header_row + 1

    for r in rows:
        for col_idx, h in enumerate(safe_headers, 1):
            raw_val = r.get(h, "") if isinstance(r, dict) else ""
            val = _to_excel_val(raw_val)
            if col_idx in currency_cols and isinstance(val, str) and val.strip():
                try:
                    val_num = float(val.replace('$', '').replace(',', '').strip())
                    val = val_num
                except Exception:
                    pass
            cell = ws.cell(cur_row, col_idx, val)
            cell.font = BODY_FONT
            cell.border = THIN_BORDER
            if col_idx in currency_cols and isinstance(val, (int, float)):
                cell.number_format = '$ #,##0.00'
                cell.alignment = Alignment(horizontal="right", vertical="center")
                totals[col_idx] += float(val)
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")
            col_widths[col_idx] = min(max(col_widths[col_idx], len(str(val)) + 3), 48)
        cur_row += 1

    if sum_numeric_currency and rows and currency_cols:
        ws.cell(cur_row, 1, "TOTAL").font = TOTAL_FONT
        for col_idx in range(1, len(safe_headers) + 1):
            c = ws.cell(cur_row, col_idx)
            c.fill = TOTAL_FILL
            c.border = THIN_BORDER
            c.font = TOTAL_FONT
            if col_idx in currency_cols:
                c.value = round(totals[col_idx], 2)
                c.number_format = '$ #,##0.00'
                c.alignment = Alignment(horizontal="right", vertical="center")

    if rows:
        ws.auto_filter.ref = f"A{header_row}:{last_col_letter}{cur_row - 1}"

    ws.freeze_panes = f"A{header_row + 1}"
    for col_idx, width in col_widths.items():
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    return ws


def _filter_rows_generic(rows, filters, date_keys, text_filters):
    """Filters rows in-memory according to query params (desde, hasta, and substring filters)."""
    filters = filters or {}
    desde = str(filters.get('desde') or '').strip()
    hasta = str(filters.get('hasta') or '').strip()

    out = []
    for r in rows:
        if desde or hasta:
            d_val = ""
            for dk in date_keys:
                v = str(r.get(dk) or '').strip()
                if v and v != '-':
                    d_val = v[:10]
                    break
            if desde and d_val and d_val < desde:
                continue
            if hasta and d_val and d_val > hasta:
                continue

        matched = True
        for param_name, col_candidates in text_filters.items():
            q = str(filters.get(param_name) or '').strip().lower()
            if not q or q in ('todos', 'todas', 'all'):
                continue
            found = False
            for ck in col_candidates:
                if q in str(r.get(ck) or '').strip().lower():
                    found = True
                    break
            if not found:
                matched = False
                break
        if matched:
            out.append(r)
    return out


def _wb_to_bytes(wb):
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def build_full_backup_workbook(db):
    """
    Generates a full operational Excel workbook strictly from Supabase PostgreSQL.
    Admin-only; strictly excludes password hashes, SMTP credentials, and API keys.
    """
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    sheets_spec = [
        ('PRESUPUESTOS', 'Presupuestos', 'Cotizaciones y presupuestos comerciales'),
        ('VIAJES', 'Viajes', 'Registro operativo de viajes y fletes'),
        ('INGRESOS', 'Facturación e Ingresos', 'Comprobantes emitidos, cobros y adelantos'),
        ('EGRESOS', 'Egresos', 'Gastos operativos y pagos registrados'),
        ('ORDENES_COMPRA', 'Órdenes de Compra', 'Órdenes de compra de insumos y servicios'),
        ('CHEQUES', 'Cheques', 'Cartera de cheques de terceros y propios'),
        ('CUENTAS_CORRIENTES', 'Cuentas Corrientes', 'Movimientos de cuentas corrientes de clientes'),
        ('TESORERIA', 'Tesorería Cuentas', 'Catálogo de cuentas y saldos iniciales/cotejados'),
        ('MOVIMIENTOS_TESORERIA', 'Transferencias Tesorería', 'Transferencias internas entre cuentas'),
        ('LIQUIDACIONES', 'Liquidaciones', 'Historial de liquidaciones de personal'),
        ('NOVEDADES_PERSONAL', 'Novedades Personal', 'Adelantos y reintegros del personal'),
        ('CLIENTES', 'Clientes', 'Maestro de clientes'),
        ('PROVEEDORES', 'Proveedores', 'Maestro de proveedores'),
        ('UNIDADES', 'Unidades', 'Maestro de flota y maquinarias'),
        ('EMPLEADOS', 'Empleados', 'Maestro de personal y choferes'),
    ]

    for sheet_key, title, subtitle in sheets_spec:
        headers, rows = db.get_sheet_data(sheet_key)
        _write_styled_sheet(wb, title, subtitle, headers, rows, sum_numeric_currency=(sheet_key not in ('CLIENTES', 'PROVEEDORES', 'UNIDADES', 'EMPLEADOS')))

    # Safe Users sheet (strictly without password_hash)
    users = db.get_usuarios()
    u_headers = ['ID usuario', 'Nombre completo', 'Usuario', 'Rol', 'Estado', 'Último acceso']
    u_rows = [{
        'ID usuario': u.get('id_usuario', ''),
        'Nombre completo': u.get('nombre_completo', ''),
        'Usuario': u.get('usuario', ''),
        'Rol': u.get('rol', ''),
        'Estado': u.get('estado', ''),
        'Último acceso': u.get('ultimo_acceso', ''),
    } for u in users]
    _write_styled_sheet(wb, 'Usuarios (Sin Claves)', 'Listado administrativo de usuarios sin contraseñas ni hashes', u_headers, u_rows, sum_numeric_currency=False)

    return _wb_to_bytes(wb)


def build_module_report_workbook(db, modulo, filters=None, user_role='Usuario'):
    """
    Generates a filtered, on-demand Excel report for a specific module from Supabase PostgreSQL.
    Returns (BytesIO, filename).
    """
    mod = str(modulo or '').strip().lower()
    filters = filters or {}
    stamp = datetime.now().strftime('%Y%m%d_%H%M')

    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    if mod in ('facturacion', 'ingresos'):
        headers, rows = db.get_sheet_data('INGRESOS')
        filtered = _filter_rows_generic(
            rows, filters,
            date_keys=['Fecha emisión', 'Fecha cobro'],
            text_filters={
                'cliente': ['Cliente'],
                'estado': ['Estado cobro'],
                'buscar': ['ID ingreso', 'Cliente', 'Nº factura ARCA', 'Actividad', 'Medio cobro', 'Observaciones']
            }
        )
        title = 'Facturación' if mod == 'facturacion' else 'Ingresos'
        _write_styled_sheet(wb, title, f'Reporte filtrado de {title}', headers, filtered)
        return _wb_to_bytes(wb), f"ECONCATIVO_{mod}_{stamp}.xlsx"

    if mod == 'egresos':
        headers, rows = db.get_sheet_data('EGRESOS')
        filtered = _filter_rows_generic(
            rows, filters,
            date_keys=['Fecha comprobante', 'Fecha pago'],
            text_filters={
                'proveedor': ['Proveedor'],
                'categoria': ['Categoría'],
                'estado': ['Estado pago'],
                'buscar': ['ID egreso', 'Proveedor', 'Descripción', 'Medio pago', 'Categoría']
            }
        )
        _write_styled_sheet(wb, 'Egresos', 'Reporte filtrado de Egresos', headers, filtered)
        return _wb_to_bytes(wb), f"ECONCATIVO_egresos_{stamp}.xlsx"

    if mod == 'presupuestos':
        headers, rows = db.get_sheet_data('PRESUPUESTOS')
        filtered = _filter_rows_generic(
            rows, filters,
            date_keys=['Fecha'],
            text_filters={
                'cliente': ['Cliente'],
                'estado': ['Estado'],
                'buscar': ['ID presupuesto', 'Cliente', 'Detalle/Concepto', 'Tipo servicio']
            }
        )
        _write_styled_sheet(wb, 'Presupuestos', 'Reporte filtrado de Presupuestos', headers, filtered)
        return _wb_to_bytes(wb), f"ECONCATIVO_presupuestos_{stamp}.xlsx"

    if mod == 'viajes':
        headers, rows = db.get_sheet_data('VIAJES')
        filtered = _filter_rows_generic(
            rows, filters,
            date_keys=['Fecha salida', 'Fecha llegada'],
            text_filters={
                'cliente': ['Cliente'],
                'chofer': ['Chofer'],
                'estado': ['Estado'],
                'buscar': ['ID viaje', 'Cliente', 'Chofer', 'Origen', 'Destino', 'Unidad']
            }
        )
        _write_styled_sheet(wb, 'Viajes', 'Reporte filtrado de Viajes y Servicios', headers, filtered)
        return _wb_to_bytes(wb), f"ECONCATIVO_viajes_{stamp}.xlsx"

    if mod == 'cheques':
        chqs = db.get_cheques()
        headers = ['ID cheque', 'Origen', 'Fecha ingreso', 'Tipo', 'Monto', 'Cliente / Emisor', 'Banco', 'N° Cheque', 'Fecha cobro', 'Estado', 'Destino / Usado en', 'Fecha uso', 'ID egreso', 'ID ingreso origen', 'Observaciones']
        rows = [{
            'ID cheque': c.get('id', ''),
            'Origen': c.get('origen', ''),
            'Fecha ingreso': c.get('fecha_ingreso', ''),
            'Tipo': c.get('tipo', ''),
            'Monto': c.get('monto', 0.0),
            'Cliente / Emisor': c.get('cliente', ''),
            'Banco': c.get('banco', ''),
            'N° Cheque': c.get('nro_cheque', ''),
            'Fecha cobro': c.get('fecha_cobro', ''),
            'Estado': c.get('estado', ''),
            'Destino / Usado en': c.get('destino', ''),
            'Fecha uso': c.get('fecha_uso', ''),
            'ID egreso': c.get('id_egreso', ''),
            'ID ingreso origen': c.get('id_ingreso', ''),
            'Observaciones': c.get('observaciones', ''),
        } for c in chqs]
        filtered = _filter_rows_generic(
            rows, filters,
            date_keys=['Fecha ingreso', 'Fecha cobro'],
            text_filters={
                'estado': ['Estado'],
                'origen': ['Origen'],
                'buscar': ['ID cheque', 'Cliente / Emisor', 'Banco', 'N° Cheque', 'Destino / Usado en']
            }
        )
        _write_styled_sheet(wb, 'Cheques', 'Reporte de Cartera de Cheques (Terceros y Propios)', headers, filtered)
        return _wb_to_bytes(wb), f"ECONCATIVO_cheques_{stamp}.xlsx"

    if mod in ('ordenes_compra', 'ordenes'):
        headers, rows = db.get_sheet_data('ORDENES_COMPRA')
        filtered = _filter_rows_generic(
            rows, filters,
            date_keys=['Fecha', 'Fecha pago'],
            text_filters={
                'proveedor': ['Proveedor'],
                'estado': ['Estado'],
                'buscar': ['ID orden', 'Proveedor', 'Tipo insumo', 'Detalle']
            }
        )
        _write_styled_sheet(wb, 'Órdenes de Compra', 'Reporte de Órdenes de Compra', headers, filtered)
        return _wb_to_bytes(wb), f"ECONCATIVO_ordenes_compra_{stamp}.xlsx"

    if mod == 'tesoreria':
        summary = db.get_tesoreria_summary()
        acc_headers = ['ID cuenta', 'Nombre cuenta', 'Tipo', 'CBU / Alias', 'Saldo inicial', 'Total ingresos', 'Total egresos', 'Transf. entrantes', 'Transf. salientes', 'Saldo calculado', 'Saldo real', 'Diferencia', 'Estado conciliación', 'Fecha cotejo']
        acc_rows = [{
            'ID cuenta': a.get('id', ''),
            'Nombre cuenta': a.get('nombre', ''),
            'Tipo': a.get('tipo', ''),
            'CBU / Alias': a.get('cbu', ''),
            'Saldo inicial': a.get('saldo_inicial', 0.0),
            'Total ingresos': a.get('total_ingresos', 0.0),
            'Total egresos': a.get('total_egresos', 0.0),
            'Transf. entrantes': a.get('transferencias_entrantes', 0.0),
            'Transf. salientes': a.get('transferencias_salientes', 0.0),
            'Saldo calculado': a.get('saldo_calculado', 0.0),
            'Saldo real': a.get('saldo_real', 0.0),
            'Diferencia': a.get('diferencia', 0.0),
            'Estado conciliación': a.get('estado_conciliacion', ''),
            'Fecha cotejo': a.get('fecha_cotejo', ''),
        } for a in summary.get('accounts', [])]
        _write_styled_sheet(wb, 'Tesorería Resumen', 'Saldos calculados y conciliación bancaria/caja', acc_headers, acc_rows)

        m_headers, m_rows = db.get_sheet_data('MOVIMIENTOS_TESORERIA')
        _write_styled_sheet(wb, 'Transferencias Internas', 'Movimientos internos entre cuentas de tesorería', m_headers, m_rows)
        return _wb_to_bytes(wb), f"ECONCATIVO_tesoreria_{stamp}.xlsx"

    if mod == 'tesoreria_movimientos':
        cuenta = str(filters.get('cuenta') or '').strip()
        desde = str(filters.get('desde') or '').strip() or None
        hasta = str(filters.get('hasta') or '').strip() or None
        mov_data = db.get_tesoreria_movimientos_cuenta(cuenta, fecha_desde=desde, fecha_hasta=hasta)
        return build_tesoreria_movimientos_workbook(mov_data)

    if mod == 'cuentas_corrientes':
        cliente = str(filters.get('cliente') or '').strip()
        if cliente:
            cc = db.get_cuenta_corriente_cliente(cliente, filters.get('desde'), filters.get('hasta'))
            headers = ['ID movimiento', 'Fecha', 'Tipo', 'Referencia ID', 'Concepto', 'Debe', 'Haber', 'Saldo acumulado', 'Observaciones']
            rows = [{
                'ID movimiento': m.get('id', ''),
                'Fecha': m.get('fecha', ''),
                'Tipo': m.get('tipo', ''),
                'Referencia ID': m.get('ref_id', ''),
                'Concepto': m.get('concepto', ''),
                'Debe': m.get('debe', 0.0),
                'Haber': m.get('haber', 0.0),
                'Saldo acumulado': m.get('saldo_acumulado', 0.0),
                'Observaciones': m.get('observaciones', ''),
            } for m in cc.get('movimientos', [])]
            _write_styled_sheet(wb, 'Cuenta Corriente', f"Cliente: {cliente} (CUIT: {cc.get('cuit', '-')}) | Saldo final: ${cc.get('saldo_final', 0):,.2f}", headers, rows)
        else:
            headers, rows = db.get_sheet_data('CUENTAS_CORRIENTES')
            filtered = _filter_rows_generic(rows, filters, date_keys=['Fecha'], text_filters={'buscar': ['Cliente', 'Concepto', 'Referencia ID']})
            _write_styled_sheet(wb, 'Cuentas Corrientes', 'Libro Mayor de Cuentas Corrientes', headers, filtered)
        return _wb_to_bytes(wb), f"ECONCATIVO_cuentas_corrientes_{stamp}.xlsx"

    if mod == 'proveedor':
        prov = str(filters.get('proveedor') or '').strip()
        if not prov:
            raise ValueError("Debe especificar el parámetro 'proveedor' para exportar el resumen de proveedor.")
        res = db.get_proveedor_summary(prov, mes=filters.get('mes'), anio=filters.get('anio'))
        oc_headers = ['ID orden', 'Fecha', 'Tipo insumo', 'Detalle', 'Cantidad/Litros', 'Total', 'Estado']
        oc_rows = [{
            'ID orden': o.get('ID orden', o.get('id', '')),
            'Fecha': o.get('Fecha', ''),
            'Tipo insumo': o.get('Tipo insumo', ''),
            'Detalle': o.get('Detalle', ''),
            'Cantidad/Litros': o.get('Cantidad/Litros', 0),
            'Total': o.get('Total', 0.0),
            'Estado': o.get('Estado', ''),
        } for o in res.get('ordenes', [])]
        _write_styled_sheet(wb, 'Compras Proveedor', f"Proveedor: {prov} | Período: {res.get('periodo_label', '')} | {res.get('saldo_label', '')}", oc_headers, oc_rows)

        e_headers = ['ID', 'Fecha', 'Forma de Pago', 'Descripción', 'Total', 'Pagado', 'Estado']
        _write_styled_sheet(wb, 'Pagos Proveedor', f"Pagos registrados a {prov}", e_headers, res.get('egresos', []))
        return _wb_to_bytes(wb), f"ECONCATIVO_proveedor_{stamp}.xlsx"

    if mod in ('liquidaciones', 'sueldos'):
        headers, rows = db.get_sheet_data('LIQUIDACIONES')
        # Drop raw JSON column for readability
        clean_headers = [h for h in headers if 'json' not in str(h).lower()]
        _write_styled_sheet(wb, 'Sueldos', 'Historial de sueldos y comisiones confirmados', clean_headers, rows)
        n_headers, n_rows = db.get_sheet_data('NOVEDADES_PERSONAL')
        _write_styled_sheet(wb, 'Novedades Personal', 'Adelantos y reintegros registrados', n_headers, n_rows)
        return _wb_to_bytes(wb), f"ECONCATIVO_sueldos_{stamp}.xlsx"

    if mod == 'maestros':
        for sheet_key, label in [
            ('CLIENTES', 'Clientes'),
            ('PROVEEDORES', 'Proveedores'),
            ('UNIDADES', 'Unidades'),
            ('EMPLEADOS', 'Empleados'),
        ]:
            h, r = db.get_sheet_data(sheet_key)
            _write_styled_sheet(wb, label, f"Maestro de {label}", h, r, sum_numeric_currency=False)
        return _wb_to_bytes(wb), f"ECONCATIVO_maestros_{stamp}.xlsx"

    raise ValueError(f"Módulo de exportación no soportado: {modulo}")


def build_tesoreria_movimientos_workbook(mov_data):
    """Generates a styled Excel workbook for itemized Treasury movements of a single account in a date range."""
    stamp = datetime.now().strftime('%Y%m%d_%H%M')
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    acc = mov_data.get('cuenta', {}) or {}
    acc_name = str(acc.get('nombre') or 'Cuenta')
    safe_name = ''.join(ch if ch.isalnum() or ch in ('-', '_') else '_' for ch in acc_name).strip('_')[:40] or 'cuenta'
    f_desde = mov_data.get('fecha_desde') or 'Inicio'
    f_hasta = mov_data.get('fecha_hasta') or 'Actual'
    saldo_ant = float(mov_data.get('saldo_anterior', 0.0) or 0.0)
    saldo_fin = float(mov_data.get('saldo_final', 0.0) or 0.0)
    tot_in = float(mov_data.get('total_entradas', 0.0) or 0.0)
    tot_out = float(mov_data.get('total_salidas', 0.0) or 0.0)

    headers = ['Fecha', 'Referencia', 'Concepto', 'Tipo', 'Entrada ($)', 'Salida ($)', 'Importe ($)', 'Origen', 'Destino', 'Saldo Acumulado ($)']
    rows = [{
        'Fecha': f_desde if f_desde != 'Inicio' else '',
        'Referencia': 'SALDO INICIAL',
        'Concepto': f"Saldo anterior al período ({f_desde})",
        'Tipo': 'Saldo',
        'Entrada ($)': '',
        'Salida ($)': '',
        'Importe ($)': '',
        'Origen': '',
        'Destino': '',
        'Saldo Acumulado ($)': round(saldo_ant, 2),
    }]
    for m in mov_data.get('movimientos', []) or []:
        rows.append({
            'Fecha': m.get('fecha', ''),
            'Referencia': m.get('referencia', ''),
            'Concepto': m.get('concepto', ''),
            'Tipo': m.get('tipo', ''),
            'Entrada ($)': round(float(m.get('entrada', 0.0) or 0.0), 2) if float(m.get('entrada', 0.0) or 0.0) > 0 else '',
            'Salida ($)': round(float(m.get('salida', 0.0) or 0.0), 2) if float(m.get('salida', 0.0) or 0.0) > 0 else '',
            'Importe ($)': round(float(m.get('importe', 0.0) or 0.0), 2),
            'Origen': m.get('origen', ''),
            'Destino': m.get('destino', ''),
            'Saldo Acumulado ($)': round(float(m.get('saldo_acumulado', 0.0) or 0.0), 2),
        })
    rows.append({
        'Fecha': f_hasta if f_hasta != 'Actual' else '',
        'Referencia': 'SALDO FINAL',
        'Concepto': f"Cierre del período ({f_desde} al {f_hasta})",
        'Tipo': 'Saldo',
        'Entrada ($)': round(tot_in, 2),
        'Salida ($)': round(tot_out, 2),
        'Importe ($)': round(tot_in - tot_out, 2),
        'Origen': '',
        'Destino': '',
        'Saldo Acumulado ($)': round(saldo_fin, 2),
    })

    subtitle = (
        f"Cuenta: {acc_name} ({acc.get('tipo', '')}) | Período: {f_desde} a {f_hasta} | "
        f"Saldo anterior: ${saldo_ant:,.2f} | Entradas: ${tot_in:,.2f} | Salidas: ${tot_out:,.2f} | Saldo final: ${saldo_fin:,.2f}"
    )
    _write_styled_sheet(wb, 'Movimientos Tesorería', subtitle, headers, rows, sum_numeric_currency=False)
    return _wb_to_bytes(wb), f"ECONCATIVO_movimientos_{safe_name}_{stamp}.xlsx"
