import os
import re
import json
import hashlib
import threading
from datetime import datetime, timedelta
from dotenv import load_dotenv
load_dotenv()

from flask import Flask, render_template, jsonify, request, send_file, make_response, redirect, url_for, session, g
from data_manager import DataManager
from email_manager import EmailManager
from pdf_generator import generate_presupuesto_pdf, generate_resumen_cuenta_corriente_pdf
from excel_exporter import build_full_backup_workbook, build_module_report_workbook
from supabase_db import DatabaseUnavailableError, WriteUnconfirmedError

app = Flask(__name__, static_folder="static", template_folder="templates")
app.secret_key = os.environ.get('SECRET_KEY', 'econcativo_secret_key_2026_auth')
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(hours=12)
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['JSON_SORT_KEYS'] = False
try:
    app.json.sort_keys = False
except Exception:
    pass

db = DataManager()
try:
    db.init_default_users()
except DatabaseUnavailableError as _boot_err:
    print(f"[App] Aviso al iniciar: base de datos Supabase no disponible ({_boot_err})")
email_mgr = EmailManager(db)

PUBLIC_PATHS = ['/login', '/api/login', '/favicon.ico', '/health', '/api/health', '/api/db/status']

# Reference-counted per-key in-process locks to serialize simultaneous requests with the same X-Idempotency-Key
# (complementing PostgreSQL pg_advisory_xact_lock across workers and protecting pre-TX validations)
_IDEM_LOCKS_GUARD = threading.Lock()
_IDEM_LOCKS = {}

def _acquire_idem_lock(key):
    if not key:
        return None
    with _IDEM_LOCKS_GUARD:
        entry = _IDEM_LOCKS.get(key)
        if entry is None:
            entry = [threading.Lock(), 0]
            _IDEM_LOCKS[key] = entry
        entry[1] += 1
        lock_obj = entry[0]
    lock_obj.acquire()
    return key

def _release_idem_lock(key):
    if not key:
        return
    with _IDEM_LOCKS_GUARD:
        entry = _IDEM_LOCKS.get(key)
        if not entry:
            return
        lock_obj = entry[0]
        try:
            lock_obj.release()
        except RuntimeError:
            pass
        entry[1] -= 1
        if entry[1] <= 0:
            _IDEM_LOCKS.pop(key, None)

def _compute_request_payload_hash():
    """Computes a canonical SHA-256 fingerprint of the current mutating request body."""
    try:
        if request.is_json:
            body_obj = request.get_json(silent=True)
            if isinstance(body_obj, dict):
                clean_obj = {k: v for k, v in body_obj.items() if k != 'idempotency_key'}
            else:
                clean_obj = body_obj
            canonical = json.dumps(clean_obj, sort_keys=True, ensure_ascii=False, separators=(',', ':'), default=str)
            return hashlib.sha256(canonical.encode('utf-8')).hexdigest()
        if request.form or request.files:
            parts = []
            for k in sorted(request.form.keys()):
                if k == 'idempotency_key':
                    continue
                parts.append((k, request.form.getlist(k)))
            for k in sorted(request.files.keys()):
                fl = request.files.getlist(k)
                parts.append((f"file:{k}", [(f.filename or '', f.content_type or '') for f in fl]))
            canonical = json.dumps(parts, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
            return hashlib.sha256(canonical.encode('utf-8')).hexdigest()
        raw_bytes = request.get_data(cache=True) or b''
        return hashlib.sha256(raw_bytes).hexdigest()
    except Exception:
        return ''

@app.before_request
def check_authentication():
    # Capturar clave de idempotencia (header o body) para escrituras seguras ante cortes de conexión y reenvíos
    idem_key = request.headers.get('X-Idempotency-Key')
    if not idem_key and request.is_json:
        try:
            body_tmp = request.get_json(silent=True) or {}
            if isinstance(body_tmp, dict):
                idem_key = body_tmp.get('idempotency_key')
        except (DatabaseUnavailableError, WriteUnconfirmedError):
            raise
        except Exception:
            idem_key = None
    idem_key = str(idem_key).strip()[:120] if idem_key else None

    path = request.path
    if path in PUBLIC_PATHS or path.startswith('/static/'):
        db.set_request_idempotency_key(None)
        return None
    
    if not session.get('user_id'):
        db.set_request_idempotency_key(None)
        if path.startswith('/api/'):
            return jsonify({"status": "error", "message": "Acceso no autorizado o sesión expirada. Inicie sesión.", "session_expired": True}), 401
        return redirect(url_for('login_page', expired=1))
    
    session.modified = True

    # Coordinación distribuida multi-proceso (PostgreSQL) + vinculación estricta a usuario, operación y payload
    if idem_key and request.method in ('POST', 'PUT', 'PATCH', 'DELETE') and path.startswith('/api/'):
        user_id = str(session.get('user_id') or '').strip()
        op_scope = f"{request.method.upper()} {path}"
        payload_hash = _compute_request_payload_hash()
        idem_meta = {"user_id": user_id, "op_scope": op_scope, "payload_hash": payload_hash}

        g._held_idem_lock_key = _acquire_idem_lock(idem_key)
        claim = db._db().claim_idempotency_key(
            idem_key, user_id=user_id, op_scope=op_scope, payload_hash=payload_hash
        )
        state = claim.get('state')
        if state == 'forbidden_user':
            db.set_request_idempotency_key(None)
            return jsonify({
                "status": "error",
                "error_code": "IDEMPOTENCY_FORBIDDEN",
                "message": "La clave de idempotencia pertenece a otro usuario y no puede reutilizarse."
            }), 403
        if state == 'conflict_mismatch':
            db.set_request_idempotency_key(None)
            return jsonify({
                "status": "error",
                "error_code": "IDEMPOTENCY_KEY_CONFLICT",
                "message": "La clave de idempotencia ya fue utilizada para otra operación o con datos distintos. Generá un envío nuevo."
            }), 409
        if state == 'in_progress_timeout':
            db.set_request_idempotency_key(None)
            return jsonify({
                "status": "error",
                "error_code": "IDEMPOTENCY_IN_PROGRESS",
                "message": "Esta operación todavía se está procesando. Esperá unos segundos y verificá el estado."
            }), 409
        if state == 'replay':
            db.set_request_idempotency_key(None)
            return jsonify(claim.get('response') or {"status": "success", "idempotent_replay": True}), 200
        if state == 'claimed':
            g._idem_claim_key = idem_key
            g._idem_claim_token = claim.get('claim_token')
            db.set_request_idempotency_key(idem_key, meta=idem_meta)
    else:
        db.set_request_idempotency_key(idem_key)

@app.teardown_request
def clear_request_idempotency(exception=None):
    claim_key = getattr(g, '_idem_claim_key', None)
    claim_token = getattr(g, '_idem_claim_token', None)
    if claim_key:
        g._idem_claim_key = None
        g._idem_claim_token = None
        # Solo elimina si quedó en estado 'processing' con el token de este worker (nunca borra 'completed' ni otro worker)
        db._db().release_processing_claim(claim_key, claim_token=claim_token)
    held_key = getattr(g, '_held_idem_lock_key', None)
    if held_key:
        g._held_idem_lock_key = None
        _release_idem_lock(held_key)
    db.set_request_idempotency_key(None)

@app.errorhandler(DatabaseUnavailableError)
def handle_db_unavailable(err):
    return jsonify({
        "status": "error",
        "error_code": "DB_UNAVAILABLE",
        "db_unavailable": True,
        "unconfirmed": False,
        "message": str(err) or "Sin conexión con la base de datos (Supabase). No se guardaron datos locales; reintentá cuando vuelva la conexión."
    }), 503

@app.errorhandler(WriteUnconfirmedError)
def handle_write_unconfirmed(err):
    return jsonify({
        "status": "error",
        "error_code": "WRITE_UNCONFIRMED",
        "db_unavailable": True,
        "unconfirmed": True,
        "operacion": getattr(err, 'operacion', None),
        "idempotency_key": getattr(err, 'idempotency_key', None),
        "message": str(err)
    }), 503

@app.after_request
def add_no_cache_headers(response):
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

@app.route('/login', methods=['GET'])
def login_page():
    if session.get('user_id'):
        return redirect(url_for('index'))
    return render_template('login.html')

@app.route('/api/login', methods=['POST'])
def api_login():
    payload = request.json or {}
    username = payload.get('username')
    password = payload.get('password')

    user = db.authenticate_user(username, password)
    if user:
        session.permanent = True
        session['user_id'] = user['id']
        session['user_name'] = user['nombre']
        session['user_role'] = user['rol']
        return jsonify({"status": "success", "user": user})

    return jsonify({"status": "error", "message": "Usuario o contraseña incorrectos."}), 401

@app.route('/logout')
@app.route('/api/logout')
def logout():
    session.clear()
    return redirect(url_for('login_page'))

@app.route('/')
def index():
    user_name = session.get('user_name', 'Ailen Avalle')
    user_role = session.get('user_role', 'Administrador')
    return render_template('index.html', user_name=user_name, user_role=user_role)

@app.route('/api/manual_pdf')
def api_pdf_manual_instructivo():
    try:
        from pdf_generator import generate_manual_instructivo_pdf
        pdf_bytes = generate_manual_instructivo_pdf()
        response = make_response(pdf_bytes)
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = 'inline; filename=Instructivo_Manual_ECONCATIVO.pdf'
        return response
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/favicon.ico')
def favicon():
    return send_file(os.path.join(app.static_folder, 'favicon.ico'), mimetype='image/vnd.microsoft.icon')

@app.route('/health')
@app.route('/api/health')
def health():
    return jsonify({
        "service": "ECONCATIVO Management System",
        "status": "healthy",
        "version": "1.5.0"
    })

@app.route('/api/db/status')
def api_db_status():
    is_sb = False
    if hasattr(db, 'supabase_service') and db.supabase_service:
        is_sb = db.supabase_service.is_connected()
    return jsonify({
        "status": "success" if is_sb else "error",
        "engine": "Supabase PostgreSQL" if is_sb else "Sin conexión a Supabase",
        "supabase_connected": is_sb,
        "db_unavailable": not is_sb,
        "message": "Conectado a Supabase PostgreSQL." if is_sb else "Sin conexión con la base de datos Supabase. Los datos no se guardan en Excel local."
    }), (200 if is_sb else 503)

@app.route('/api/operaciones/estado/<idem_key>', methods=['GET'])
def api_operacion_estado(idem_key):
    """Permite verificar si una escritura interrumpida llegó a confirmarse en Supabase (limitado al usuario y operación originales)."""
    user_id = str(session.get('user_id') or '').strip()
    op_scope = str(request.args.get('op_scope') or '').strip() or None
    status_info = db._db().get_idempotency_status(idem_key, user_id=user_id, op_scope=op_scope)
    if status_info and status_info.get("forbidden"):
        return jsonify({
            "status": "error",
            "error_code": "IDEMPOTENCY_FORBIDDEN",
            "idempotency_key": idem_key,
            "found": False,
            "message": "No tenés permisos para consultar el estado de una operación de otro usuario."
        }), 403
    if status_info and status_info.get("mismatch"):
        return jsonify({
            "status": "error",
            "error_code": "IDEMPOTENCY_KEY_CONFLICT",
            "idempotency_key": idem_key,
            "found": False,
            "message": "La clave de idempotencia corresponde a una operación distinta."
        }), 409
    is_found = bool(status_info and status_info.get("found"))
    return jsonify({
        "status": "success",
        "idempotency_key": idem_key,
        "found": is_found,
        "in_progress": bool(status_info and status_info.get("in_progress")),
        "operation": status_info if is_found else None,
        "response": status_info.get("response") if is_found else None
    })


@app.route('/api/dashboard')
def api_dashboard():
    try:
        anio = request.args.get('anio', 'todos')
        data = db.get_dashboard_data(anio=anio)
        return jsonify({"status": "success", "data": data})
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/dashboard/combustible_por_unidad', methods=['GET'])
def api_dashboard_combustible_por_unidad():
    try:
        fecha_desde = request.args.get('fecha_desde', '').strip() or None
        fecha_hasta = request.args.get('fecha_hasta', '').strip() or None
        anio = request.args.get('anio', '').strip() or None
        res = db.get_combustible_por_unidad(
            fecha_desde=fecha_desde,
            fecha_hasta=fecha_hasta,
            anio=anio
        )
        if res.get('status') == 'error':
            return jsonify(res), res.get('http_status', 400)
        return jsonify({"status": "success", "data": res})
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/masters')
def api_masters():
    try:
        masters = db.get_master_lists()
        return jsonify({"status": "success", "data": masters})
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/categorias/add', methods=['POST'])
def api_add_categoria():
    try:
        data = request.get_json() or {}
        cat_name = data.get('categoria')
        res = db.add_categoria(cat_name)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/sheet/<sheet_name>')
def api_get_sheet(sheet_name):
    try:
        s_upper = sheet_name.upper()
        if s_upper == 'USUARIOS':
            if session.get('user_role') != 'Administrador':
                return jsonify({"status": "error", "message": "Acceso restringido únicamente a usuarios con rol Administrador."}), 403
            headers = ['ID usuario', 'Nombre completo', 'Usuario', 'Rol', 'Estado', 'Último acceso']
            users = db.get_usuarios()
            rows = []
            for u in users:
                rows.append({
                    'ID usuario': u['id_usuario'],
                    'Nombre completo': u['nombre_completo'],
                    'Usuario': u['usuario'],
                    'Rol': u['rol'],
                    'Estado': u['estado'],
                    'Último acceso': u['ultimo_acceso']
                })
            return jsonify({"status": "success", "headers": headers, "rows": rows})

        headers, rows = db.get_sheet_data(s_upper)
        if s_upper == 'INGRESOS':
            rows, total_cobrado_efectivo = db.enrich_ingresos_effective_cobrado(rows)
            return jsonify({
                "status": "success",
                "headers": headers,
                "rows": rows,
                "total_cobrado_efectivo": total_cobrado_efectivo
            })
        return jsonify({"status": "success", "headers": headers, "rows": rows})
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# PRESUPUESTOS ENDPOINTS
@app.route('/api/presupuestos', methods=['GET'])
def api_get_presupuestos():
    try:
        headers, rows = db.get_presupuestos()
        return jsonify({"status": "success", "headers": headers, "rows": rows})
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/presupuestos/add', methods=['POST'])
def api_add_presupuesto():
    try:
        payload = request.json or {}
        items = payload.get('items', [])
        if not items:
            return jsonify({"status": "error", "message": "El presupuesto debe incluir al menos una actividad o ítem cotizado."}), 400
        
        subtotal = 0.0
        for idx, it in enumerate(items, 1):
            try:
                neto = float(it.get('neto', 0))
            except (ValueError, TypeError):
                return jsonify({"status": "error", "message": f"El importe neto de la actividad #{idx} no es un número válido."}), 400
            if neto < 0:
                return jsonify({"status": "error", "message": f"El importe neto de la actividad #{idx} no puede ser negativo (${neto:,.2f})."}), 400
            if neto == 0:
                return jsonify({"status": "error", "message": f"La actividad #{idx} debe tener un importe neto mayor a cero."}), 400
            
            for field, label in [('km', 'distancia (km)'), ('toneladas', 'toneladas'), ('horas', 'horas')]:
                val = it.get(field)
                if val is not None and str(val).strip() != '':
                    try:
                        if float(val) < 0:
                            return jsonify({"status": "error", "message": f"El campo {label} de la actividad #{idx} no puede ser negativo."}), 400
                    except (ValueError, TypeError):
                        pass
            subtotal += neto

        if subtotal <= 0:
            return jsonify({"status": "error", "message": "El importe total del presupuesto debe ser mayor a cero ($0.00)."}), 400

        res = db.add_presupuesto(payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/presupuestos/update', methods=['POST'])
def api_update_presupuesto():
    try:
        payload = request.json or {}
        p_id = payload.get('id')
        if not p_id:
            return jsonify({"status": "error", "message": "ID de presupuesto requerido"}), 400

        items = payload.get('items', [])
        if items:
            subtotal = 0.0
            for idx, it in enumerate(items, 1):
                try:
                    neto = float(it.get('neto', 0))
                except (ValueError, TypeError):
                    return jsonify({"status": "error", "message": f"El importe neto de la actividad #{idx} no es un número válido."}), 400
                if neto < 0:
                    return jsonify({"status": "error", "message": f"El importe neto de la actividad #{idx} no puede ser negativo (${neto:,.2f})."}), 400
                if neto == 0:
                    return jsonify({"status": "error", "message": f"La actividad #{idx} debe tener un importe neto mayor a cero."}), 400
                
                for field, label in [('km', 'distancia (km)'), ('toneladas', 'toneladas'), ('horas', 'horas')]:
                    val = it.get(field)
                    if val is not None and str(val).strip() != '':
                        try:
                            if float(val) < 0:
                                return jsonify({"status": "error", "message": f"El campo {label} de la actividad #{idx} no puede ser negativo."}), 400
                        except (ValueError, TypeError):
                            pass
                subtotal += neto

            if subtotal <= 0:
                return jsonify({"status": "error", "message": "El importe total del presupuesto debe ser mayor a cero ($0.00)."}), 400

        res = db.update_presupuesto(p_id, payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/presupuestos/delete', methods=['POST'])
def api_delete_presupuesto():
    try:
        payload = request.json or {}
        p_id = payload.get('id')
        if not p_id:
            return jsonify({"status": "error", "message": "ID de presupuesto requerido"}), 400
        res = db.delete_presupuesto(p_id)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/presupuestos/aprobar', methods=['POST'])
def api_aprobar_presupuesto():
    try:
        payload = request.json or {}
        p_id = payload.get('id')
        if not p_id:
            return jsonify({"status": "error", "message": "ID de presupuesto requerido"}), 400
        res = db.aprobar_presupuesto(p_id)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/presupuestos/rechazar', methods=['POST'])
def api_rechazar_presupuesto():
    try:
        payload = request.json or {}
        p_id = payload.get('id')
        if not p_id:
            return jsonify({"status": "error", "message": "ID de presupuesto requerido"}), 400
        res = db.rechazar_presupuesto(p_id)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/presupuestos/<p_id>/pdf')
def api_pdf_presupuesto(p_id):
    try:
        headers, rows = db.get_presupuestos()
        target = None
        for r in rows:
            if str(r.get('ID presupuesto', '')).strip() == str(p_id).strip():
                target = r
                break
        
        pdata = {
            "id": p_id,
            "fecha": target.get('Fecha', '') if target else '',
            "cliente": target.get('Cliente', 'Cliente') if target else 'Cliente',
            "cuit": target.get('CUIT', '') if target else '',
            "validez": target.get('Validez', '15 días') if target else '15 días',
            "forma_pago": target.get('Forma pago', 'Cuenta Corriente') if target else 'Cuenta Corriente',
            "detalle": target.get('Detalle/Concepto', 'Servicio Cotizado') if target else 'Servicio Cotizado',
            "total": float(target.get('Total', 0)) if target else 0.0,
            "iva_pct": float(target.get('IVA %')) if (target and target.get('IVA %') is not None and str(target.get('IVA %')).strip() != '') else 21.0,
            "observaciones": target.get('Observaciones', '') if target else ''
        }

        items_str = str(target.get('Items JSON', '') or target.get('items_json', '') or target.get('ID viaje asociado / Items JSON', '') or target.get('ID viaje asociado', '') or '').strip() if target else ''
        if items_str and items_str.startswith('['):
            import json
            try:
                pdata['items'] = json.loads(items_str)
            except (DatabaseUnavailableError, WriteUnconfirmedError):
                raise
            except Exception:
                pass

        pdf_bytes = generate_presupuesto_pdf(pdata)
        response = make_response(pdf_bytes)
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = f'inline; filename=Presupuesto_{p_id}.pdf'
        return response
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/ingresos/<target_id>/recibo_pdf')
def api_pdf_recibo(target_id):
    try:
        from pdf_generator import generate_recibo_pdf
        rdata = db.get_recibo_data(target_id)
        if not rdata:
            return jsonify({"status": "error", "message": f"Registro de cobro o recibo {target_id} no encontrado."}), 404

        pdf_bytes = generate_recibo_pdf(rdata)
        response = make_response(pdf_bytes)
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = f"inline; filename=Recibo_{rdata.get('recibo_id', target_id)}.pdf"
        return response
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# VIAJES ENDPOINTS
@app.route('/api/viajes/add', methods=['POST'])
def api_add_viaje():
    try:
        payload = request.json or {}
        res = db.add_viaje(payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/viajes/update', methods=['POST'])
def api_update_viaje():
    try:
        payload = request.json or {}
        v_id = payload.get('id')
        if not v_id:
            return jsonify({"status": "error", "message": "ID de viaje requerido"}), 400
        res = db.update_viaje(v_id, payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/viajes/finalizar', methods=['POST'])
def api_finalizar_viaje():
    try:
        payload = request.json or {}
        v_id = payload.get('id')
        if not v_id:
            return jsonify({"status": "error", "message": "ID de viaje requerido"}), 400
        res = db.finalizar_viaje(v_id)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/viajes/add_adelanto', methods=['POST'])
def api_add_adelanto_viaje():
    try:
        payload = request.json or {}
        v_id = payload.get('viaje_id') or payload.get('id')
        if not v_id:
            return jsonify({"status": "error", "message": "ID de viaje requerido"}), 400
        fecha = payload.get('fecha')
        monto = payload.get('monto')
        medio_pago = payload.get('medio_pago')
        cuenta_tesoreria = payload.get('cuenta_tesoreria', '')
        comprobante = payload.get('comprobante', '')
        observaciones = payload.get('observaciones', '')
        cheque_banco = payload.get('cheque_banco', '')
        cheque_numero = payload.get('cheque_numero', '')
        cheque_vencimiento = payload.get('cheque_vencimiento', '')
        res = db.add_adelanto_viaje(
            v_id, fecha, monto, medio_pago, comprobante, observaciones,
            cuenta_tesoreria=cuenta_tesoreria,
            cheque_banco=cheque_banco,
            cheque_numero=cheque_numero,
            cheque_vencimiento=cheque_vencimiento
        )
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/viajes/add_adicional', methods=['POST'])
def api_add_adicional_viaje():
    try:
        payload = request.json or {}
        v_id = payload.get('viaje_id') or payload.get('id')
        if not v_id:
            return jsonify({"status": "error", "message": "ID de viaje requerido"}), 400
        concepto = payload.get('concepto')
        monto = payload.get('monto')
        res = db.add_adicional_viaje(v_id, concepto, monto)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/viajes/<vid>/summary', methods=['GET'])
def api_viaje_summary(vid):
    try:
        summary = db.get_viaje_facturacion_summary(vid)
        if not summary:
            return jsonify({"status": "error", "message": f"Resumen no encontrado para viaje {vid}"}), 404
        return jsonify({"status": "success", "summary": summary})
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/viajes/<vid>/resumen_pdf', methods=['GET'])
def api_viaje_resumen_pdf(vid):
    try:
        from pdf_generator import generate_resumen_facturacion_pdf
        summary = db.get_viaje_facturacion_summary(vid)
        if not summary:
            return jsonify({"status": "error", "message": f"Resumen no encontrado para viaje {vid}"}), 404
        pdf_bytes = generate_resumen_facturacion_pdf(summary)
        response = make_response(pdf_bytes)
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = f'inline; filename=Resumen_Facturacion_{vid}.pdf'
        return response
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/viajes/delete', methods=['POST'])
def api_delete_viaje():
    try:
        payload = request.json or {}
        v_id = payload.get('id')
        if not v_id:
            return jsonify({"status": "error", "message": "ID de viaje requerido"}), 400
        res = db.delete_viaje(v_id)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/viajes/<vid>/pdf', methods=['GET'])
def api_pdf_viaje(vid):
    try:
        from pdf_generator import generate_viaje_pdf
        row = db.get_viaje_by_id(vid)
        if not row:
            return jsonify({"status": "error", "message": f"Registro de Operación {vid} no encontrado"}), 404
        
        origen_val = str(row.get('Origen', '') or '').strip()
        destino_val = str(row.get('Destino', '') or '').strip()

        # If Origen or Destino is 'POR DEFINIR' or missing, attempt to recover from linked Presupuesto
        if origen_val in ('', 'POR DEFINIR', '-') or destino_val in ('', 'POR DEFINIR', '-'):
            carga_str = str(row.get('Carga', ''))
            import re
            m = re.search(r'PRE-\d+', carga_str)
            if m:
                p_id = m.group(0)
                try:
                    _, p_rows = db.get_presupuestos()
                    for p in p_rows:
                        if str(p.get('ID presupuesto', '')).strip() == p_id:
                            p_items_str = str(p.get('Items JSON', '') or p.get('items_json', '') or p.get('ID viaje asociado', '') or '').strip()
                            if p_items_str and p_items_str.startswith('['):
                                import json
                                p_items = json.loads(p_items_str)
                                for pit in p_items:
                                    if pit.get('origen') and origen_val in ('', 'POR DEFINIR', '-'):
                                        origen_val = str(pit.get('origen')).strip()
                                    if pit.get('destino') and destino_val in ('', 'POR DEFINIR', '-'):
                                        destino_val = str(pit.get('destino')).strip()
                                    if pit.get('ubicacion') and origen_val in ('', 'POR DEFINIR', '-'):
                                        origen_val = str(pit.get('ubicacion')).strip()
                                        destino_val = str(pit.get('ubicacion')).strip()
                except (DatabaseUnavailableError, WriteUnconfirmedError):
                    raise
                except Exception:
                    pass

        vdata = {
            "id": vid,
            "tipo": row.get('Actividad', ''),
            "fecha_emision": row.get('Fecha salida', datetime.now().strftime('%d/%m/%Y')),
            "fecha_salida": row.get('Fecha salida', datetime.now().strftime('%d/%m/%Y')),
            "chofer": row.get('Chofer', 'POR ASIGNAR'),
            "unidad": row.get('Unidad', 'POR ASIGNAR'),
            "cliente": row.get('Cliente', '-'),
            "origen": origen_val if origen_val else '-',
            "destino": destino_val if destino_val else '-',
            "carga": row.get('Carga', '-'),
            "remito": row.get('N° remito', row.get('Remito', 'PENDIENTE')),
            "observaciones": row.get('Observaciones', '')
        }
        
        pdf_bytes = generate_viaje_pdf(vdata)
        response = make_response(pdf_bytes)
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = f'inline; filename=Hoja_de_Ruta_{vid}.pdf'
        return response
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/ingresos/pasar_a_ingresos', methods=['POST'])
def api_pasar_a_ingresos():
    try:
        payload = request.json or {}
        i_id = payload.get('id')
        if not i_id:
            return jsonify({"status": "error", "message": "ID de ingreso requerido"}), 400
        res = db.pasar_a_ingresos(i_id)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# MASTER ADDERS ENDPOINTS
@app.route('/api/maestros/cliente/add', methods=['POST'])
def api_add_cliente():
    try:
        payload = request.json or {}
        res = db.add_cliente(payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/cliente/update', methods=['POST'])
def api_update_cliente():
    try:
        payload = request.json or {}
        c_id = payload.get('id') or payload.get('id_cliente')
        res = db.update_cliente(c_id, payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/cliente/delete', methods=['POST'])
def api_delete_cliente():
    try:
        payload = request.json or {}
        c_id = payload.get('id') or payload.get('id_cliente')
        res = db.delete_cliente(c_id)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/unidad/add', methods=['POST'])
def api_add_unidad():
    try:
        payload = request.json or {}
        patente = str(payload.get('patente') or '').strip().upper().replace(' ', '')
        if patente and len(patente) > 20:
            return jsonify({"status": "error", "message": "La patente o identificación no puede superar los 20 caracteres."}), 400
        payload['patente'] = patente
        res = db.add_unidad(payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/unidad/update', methods=['POST'])
def api_update_unidad():
    try:
        payload = request.json or {}
        u_id = payload.get('id')
        if not u_id:
            return jsonify({"status": "error", "message": "ID de unidad requerido"}), 400
        patente = str(payload.get('patente') or '').strip().upper().replace(' ', '')
        if patente and len(patente) > 20:
            return jsonify({"status": "error", "message": "La patente o identificación no puede superar los 20 caracteres."}), 400
        payload['patente'] = patente
        res = db.update_unidad(u_id, payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/unidad/delete', methods=['POST'])
def api_delete_unidad():
    try:
        payload = request.json or {}
        u_id = payload.get('id')
        if not u_id:
            return jsonify({"status": "error", "message": "ID de unidad requerido"}), 400
        res = db.delete_unidad(u_id)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/empleado/add', methods=['POST'])
def api_add_empleado():
    try:
        payload = request.json or {}
        comision_pct = payload.get('comision_pct')
        if comision_pct is not None and str(comision_pct).strip() != '':
            try:
                c_val = float(comision_pct)
                if c_val < 0 or c_val > 100:
                    return jsonify({"status": "error", "message": "El porcentaje de comisión debe estar entre 0% y 100%."}), 400
                payload['comision_pct'] = round(min(100.0, max(0.0, c_val)), 2)
            except (ValueError, TypeError):
                payload['comision_pct'] = 0.0
        res = db.add_empleado(payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/empleado/update', methods=['POST'])
def api_update_empleado():
    try:
        payload = request.json or {}
        e_id = payload.get('id')
        if not e_id:
            return jsonify({"status": "error", "message": "ID de empleado requerido"}), 400
        comision_pct = payload.get('comision_pct')
        if comision_pct is not None and str(comision_pct).strip() != '':
            try:
                c_val = float(comision_pct)
                if c_val < 0 or c_val > 100:
                    return jsonify({"status": "error", "message": "El porcentaje de comisión debe estar entre 0% y 100%."}), 400
                payload['comision_pct'] = round(min(100.0, max(0.0, c_val)), 2)
            except (ValueError, TypeError):
                payload['comision_pct'] = 0.0
        res = db.update_empleado(e_id, payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/empleado/delete', methods=['POST'])
def api_delete_empleado():
    try:
        payload = request.json or {}
        e_id = payload.get('id')
        if not e_id:
            return jsonify({"status": "error", "message": "ID de empleado requerido"}), 400
        res = db.delete_empleado(e_id)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/empleado/estado', methods=['POST'])
def api_toggle_empleado_estado():
    try:
        payload = request.json or {}
        e_id = payload.get('id')
        nuevo_estado = payload.get('estado', 'Baja')
        if not e_id:
            return jsonify({"status": "error", "message": "ID de empleado requerido"}), 400
        res = db.update_empleado(e_id, {'estado': nuevo_estado})
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/empleado/liquidaciones', methods=['GET'])
def api_liquidaciones_empleados():
    try:
        quincena = request.args.get('quincena', 'todas')
        mes = request.args.get('mes')
        anio = request.args.get('anio')
        fecha_desde = request.args.get('fecha_desde') or request.args.get('desde')
        fecha_hasta = request.args.get('fecha_hasta') or request.args.get('hasta')
        liquidaciones = db.get_liquidaciones_personal(
            quincena=quincena, mes=mes, anio=anio, fecha_desde=fecha_desde, fecha_hasta=fecha_hasta
        )
        return jsonify({"status": "success", "data": liquidaciones})
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/liquidaciones/novedades', methods=['GET'])
def api_get_novedades_personal():
    try:
        quincena = request.args.get('quincena', 'todas')
        empleado = request.args.get('empleado')
        estado = request.args.get('estado')
        mes = request.args.get('mes')
        anio = request.args.get('anio')
        fecha_desde = request.args.get('fecha_desde') or request.args.get('desde')
        fecha_hasta = request.args.get('fecha_hasta') or request.args.get('hasta')
        novedades = db.get_novedades_personal(
            quincena=quincena, empleado_nombre=empleado, estado=estado, mes=mes, anio=anio,
            fecha_desde=fecha_desde, fecha_hasta=fecha_hasta
        )
        return jsonify({"status": "success", "data": novedades})
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/liquidaciones/novedades/add', methods=['POST'])
def api_add_novedad_personal():
    try:
        payload = request.json or {}
        res = db.add_novedad_personal(payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/liquidaciones/novedades/delete', methods=['POST'])
def api_delete_novedad_personal():
    try:
        payload = request.json or {}
        nov_id = payload.get('id') or payload.get('nov_id')
        res = db.delete_novedad_personal(nov_id)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cheques/disponibles', methods=['GET'])
def api_get_cheques_disponibles():
    try:
        disponibles = db.get_available_cheques()
        return jsonify({"status": "success", "data": disponibles})
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/liquidaciones/planilla_pdf')
def api_pdf_planilla_liquidaciones():
    try:
        from pdf_generator import generate_planilla_liquidaciones_pdf
        quincena = request.args.get('quincena', 'q1')
        mes = request.args.get('mes')
        anio = request.args.get('anio')
        fecha_desde = request.args.get('fecha_desde') or request.args.get('desde')
        fecha_hasta = request.args.get('fecha_hasta') or request.args.get('hasta')
        liquidaciones = db.get_liquidaciones_personal(
            quincena=quincena, mes=mes, anio=anio, fecha_desde=fecha_desde, fecha_hasta=fecha_hasta
        )
        
        q_labels = {
            'q1': '1ª Quincena (Días 1 al 15)',
            'q2': '2ª Quincena (Días 16 al 30/31)',
            'todas': 'Mes Completo (1ª y 2ª Quincena)'
        }
        q_label = q_labels.get(quincena, 'Período Liquidado')
        if fecha_desde and fecha_hasta:
            q_label = f"{q_label} ({fecha_desde} al {fecha_hasta})"

        pdf_bytes = generate_planilla_liquidaciones_pdf(liquidaciones, quincena_label=q_label)
        response = make_response(pdf_bytes)
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = f'inline; filename=Planilla_Liquidacion_Sueldos_{quincena}.pdf'
        return response
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/liquidaciones/<eid>/pdf')
def api_pdf_liquidacion_individual(eid):
    try:
        from pdf_generator import generate_recibo_sueldo_pdf
        quincena = request.args.get('quincena', 'q1')
        mes = request.args.get('mes')
        anio = request.args.get('anio')
        fecha_desde = request.args.get('fecha_desde') or request.args.get('desde')
        fecha_hasta = request.args.get('fecha_hasta') or request.args.get('hasta')

        item = None
        eid_str = str(eid or '').strip()
        # If requesting a specific historical settlement ID (LIQ-...), prioritize snapshot in historial
        if eid_str.upper().startswith('LIQ-'):
            hist_all = db.get_historial_liquidaciones()
            item = next((h for h in hist_all if str(h.get('id_liquidacion')).strip().upper() == eid_str.upper()), None)

        if not item and (fecha_desde or fecha_hasta or mes or anio or quincena):
            live_items = db.get_liquidaciones_personal(
                quincena=quincena, mes=mes, anio=anio, fecha_desde=fecha_desde, fecha_hasta=fecha_hasta
            )
            item = next((l for l in live_items if str(l.get('id_empleado')) == eid_str), None)

        if not item:
            hist = db.get_historial_liquidaciones(
                mes=mes, anio=anio, fecha_desde=fecha_desde, fecha_hasta=fecha_hasta
            )
            item = next((h for h in hist if str(h.get('id_liquidacion')) == eid_str or str(h.get('id_empleado')) == eid_str), None)

        if not item:
            hist_all = db.get_historial_liquidaciones()
            item = next((h for h in hist_all if str(h.get('id_liquidacion')) == eid_str or str(h.get('id_empleado')) == eid_str), None)

        if not item:
            return jsonify({"status": "error", "message": "Registro de sueldo no encontrado para el empleado y período seleccionados."}), 404

        pdf_bytes = generate_recibo_sueldo_pdf(item)
        response = make_response(pdf_bytes)
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = f'inline; filename=Recibo_Sueldo_{eid_str}.pdf'
        return response
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/liquidaciones/confirmar', methods=['POST'])
def api_confirmar_liquidacion():
    try:
        payload = request.json or {}
        res = db.confirmar_liquidacion(payload)
        code = 400 if isinstance(res, dict) and res.get('status') == 'error' else 200
        return jsonify(res), code
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/liquidaciones/historial', methods=['GET'])
def api_historial_liquidaciones():
    try:
        mes = request.args.get('mes')
        anio = request.args.get('anio')
        fecha_desde = request.args.get('fecha_desde') or request.args.get('desde')
        fecha_hasta = request.args.get('fecha_hasta') or request.args.get('hasta')
        data = db.get_historial_liquidaciones(
            mes=mes, anio=anio, fecha_desde=fecha_desde, fecha_hasta=fecha_hasta
        )
        return jsonify({"status": "success", "data": data})
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/liquidaciones/delete', methods=['POST'])
def api_delete_liquidacion():
    try:
        payload = request.json or {}
        lid = payload.get('id') or payload.get('id_liquidacion')
        if not lid:
            return jsonify({"status": "error", "message": "ID de sueldo requerido"}), 400
        res = db.delete_liquidacion_historica(lid)
        code = 400 if isinstance(res, dict) and res.get('status') == 'error' else 200
        return jsonify(res), code
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# ÓRDENES DE COMPRA ENDPOINTS
@app.route('/api/ordenes_compra', methods=['GET'])
def api_get_ordenes_compra():
    try:
        rows = db.get_ordenes_compra()
        return jsonify({"status": "success", "data": rows})
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/ordenes_compra/add', methods=['POST'])
def api_add_orden_compra():
    try:
        payload = request.json or {}
        res = db.add_orden_compra(payload)
        code = 400 if isinstance(res, dict) and res.get('status') == 'error' else 200
        return jsonify(res), code
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/ordenes_compra/update', methods=['POST'])
def api_update_orden_compra():
    try:
        payload = request.json or {}
        oid = payload.get('id')
        if not oid:
            return jsonify({"status": "error", "message": "ID de orden de compra requerido"}), 400
        res = db.update_orden_compra(oid, payload)
        code = 400 if isinstance(res, dict) and res.get('status') == 'error' else 200
        return jsonify(res), code
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/ordenes_compra/confirmar_pago', methods=['POST'])
def api_confirmar_pago_orden_compra():
    try:
        payload = request.json or {}
        oid = payload.get('id')
        if not oid:
            return jsonify({"status": "error", "message": "ID de orden de compra requerido"}), 400
        res = db.confirmar_pago_orden_compra(oid, pdata=payload)
        code = 400 if isinstance(res, dict) and res.get('status') == 'error' else 200
        return jsonify(res), code
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/ordenes_compra/delete', methods=['POST'])
def api_delete_orden_compra():
    try:
        payload = request.json or {}
        oid = payload.get('id')
        if not oid:
            return jsonify({"status": "error", "message": "ID de orden de compra requerido"}), 400
        res = db.delete_orden_compra(oid)
        code = 400 if isinstance(res, dict) and res.get('status') == 'error' else 200
        return jsonify(res), code
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/proveedor/resumen_pdf', methods=['GET'])
def api_proveedor_resumen_pdf():
    try:
        from pdf_generator import generate_resumen_proveedor_pdf
        prov_nombre = request.args.get('proveedor')
        if not prov_nombre:
            return jsonify({"status": "error", "message": "Nombre de proveedor requerido"}), 400

        mes = request.args.get('mes', 'todas')
        anio = request.args.get('anio', 'todos')

        summary = db.get_proveedor_summary(prov_nombre, mes=mes, anio=anio)
        pdf_bytes = generate_resumen_proveedor_pdf(summary)

        safe_name = prov_nombre.replace(' ', '_').replace('/', '_')
        period_str = str(summary.get('periodo_label', 'Todas')).replace(' ', '_')

        response = make_response(pdf_bytes)
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = f'inline; filename=Resumen_Proveedor_{safe_name}_{period_str}.pdf'
        return response
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/proveedores/saldo/<path:prov_nombre>')
def api_get_proveedor_saldo(prov_nombre):
    try:
        if not prov_nombre:
            return jsonify({"status": "error", "message": "Nombre de proveedor requerido"}), 400
        summary = db.get_proveedor_summary(prov_nombre)
        saldo_val = summary.get('saldo', 0.0)
        saldo_favor = summary.get('saldo_favor', 0.0)
        saldo_deudor = summary.get('saldo_deudor', 0.0)
        return jsonify({
            "status": "success",
            "proveedor": prov_nombre,
            "saldo_consolidado": saldo_val,
            "saldo_favor": saldo_favor,
            "saldo_adeudado": saldo_deudor,
            "tot_comprado": summary.get('total_comprado', 0.0),
            "tot_pagado": summary.get('total_pagado', 0.0),
            "estado_label": summary.get('saldo_label', '')
        })
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

def _resolve_empleado_dni(emp_name):
    emp_clean = str(emp_name or '').strip()
    if not emp_clean:
        return ''
    try:
        _, emp_rows = db.get_sheet_data('EMPLEADOS')
        e_match = next(
            (e for e in emp_rows if str(db._get_row_prop(e, ['Apellido y nombre', 'apellido_nombre', 'Nombre']) or '').strip().lower() == emp_clean.lower()),
            None
        )
        if e_match:
            return str(db._get_row_prop(e_match, ['DNI', 'dni']) or '').strip()
    except Exception:
        pass
    return ''

@app.route('/api/ordenes_compra/<oid>/pdf')
def api_pdf_orden_compra(oid):
    try:
        from pdf_generator import generate_orden_compra_pdf
        rows = db.get_ordenes_compra()
        target = None
        for r in rows:
            if str(r.get('ID orden', '')).strip().lower() == str(oid).strip().lower():
                target = r
                break
        
        if not target:
            return jsonify({"status": "error", "message": f"Orden de Compra {oid} no encontrada."}), 404

        emp_aut = str(target.get('Empleado autorizado') or target.get('empleado_autorizado') or '').strip()
        odata = {
            "id": oid,
            "fecha": target.get('Fecha', datetime.now().strftime('%Y-%m-%d')),
            "proveedor": target.get('Proveedor', 'Proveedor'),
            "cuit": target.get('CUIT proveedor', ''),
            "tipo_insumo": target.get('Tipo insumo', 'Insumos Generales'),
            "unidad": target.get('Unidad', 'General'),
            "empleado_autorizado": emp_aut,
            "empleado_autorizado_dni": _resolve_empleado_dni(emp_aut),
            "detalle": target.get('Detalle', ''),
            "neto": db._to_float(target.get('Neto')),
            "iva_pct": db._to_float(target.get('IVA %'), 21.0) if (target.get('IVA %') is not None and str(target.get('IVA %')).strip() != '') else 21.0,
            "total": db._to_float(target.get('Total')),
            "importe_pendiente": bool(target.get('importe_pendiente') or target.get('Importe pendiente')) or (db._to_float(target.get('Total')) <= 0 and db._to_float(target.get('Neto')) <= 0),
            "cantidad_litros": db._to_float(target.get('Cantidad/Litros') or target.get('cantidad_litros')),
            "nro_factura_proveedor": target.get('Nº factura proveedor') or target.get('nro_factura_proveedor') or '',
            "forma_pago": target.get('Forma pago', 'Cuenta Corriente 30 días'),
            "estado": target.get('Estado', 'Pendiente'),
            "observaciones": target.get('Observaciones', '')
        }

        pdf_bytes = generate_orden_compra_pdf(odata)
        response = make_response(pdf_bytes)
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = f'inline; filename=Orden_Compra_{oid}.pdf'
        return response
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/ordenes_compra/<oid>/email_preview', methods=['GET'])
def api_orden_compra_email_preview(oid):
    try:
        rows = db.get_ordenes_compra()
        target = next((r for r in rows if str(r.get('ID orden', '')).strip().lower() == str(oid).strip().lower()), None)
        if not target:
            return jsonify({"status": "error", "message": f"Orden de Compra {oid} no encontrada."}), 404
        prov_nombre = str(target.get('Proveedor') or '').strip()
        _, p_rows = db.get_sheet_data('PROVEEDORES')
        p_match = next((p for p in p_rows if str(db._get_row_prop(p, ['razon_social', 'Razón social', 'Nombre']) or '').strip().lower() == prov_nombre.lower()), None)
        to_email = str(db._get_row_prop(p_match, ['correo', 'Correo', 'Email']) or '').strip() if p_match else ''
        telefono = str(db._get_row_prop(p_match, ['telefono', 'Teléfono']) or '').strip() if p_match else ''
        tot = db._to_float(target.get('Total'))
        imp_pend = bool(target.get('importe_pendiente') or target.get('Importe pendiente')) or tot <= 0
        monto_txt = "Importe pendiente (a confirmar según factura)" if imp_pend else f"${tot:,.2f}"
        emp_aut = str(target.get('Empleado autorizado') or target.get('empleado_autorizado') or '').strip()
        emp_dni = _resolve_empleado_dni(emp_aut) if emp_aut else ''
        emp_line = f"Personal autorizado a comprar / retirar: {emp_aut}{f' (DNI {emp_dni})' if emp_dni else ''}\n" if emp_aut else ""
        subject = f"Orden de Compra {oid} - ECONCATIVO S.A.S."
        message = (
            f"Estimados {prov_nombre},\n\n"
            f"Adjuntamos la Orden de Compra N° {oid} emitida por ECONCATIVO S.A.S.\n"
            f"Detalle: {target.get('Detalle', '-')}\n"
            f"{emp_line}"
            f"Importe: {monto_txt}\n\n"
            f"Por favor indicar el número {oid} en el remito y factura correspondiente.\n\n"
            f"Saludos cordiales,\nAdministración — ECONCATIVO S.A.S."
        )
        return jsonify({
            "status": "success",
            "id": oid,
            "proveedor": prov_nombre,
            "to_email": to_email,
            "telefono": telefono,
            "subject": subject,
            "message": message,
            "importe_pendiente": imp_pend
        })
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/ordenes_compra/<oid>/send_email', methods=['POST'])
def api_orden_compra_send_email(oid):
    try:
        from pdf_generator import generate_orden_compra_pdf
        payload = request.json or {}
        to_email = str(payload.get('to_email') or '').strip()
        if not to_email:
            return jsonify({"status": "error", "message": "Debe especificar el correo del proveedor."}), 400
        rows = db.get_ordenes_compra()
        target = next((r for r in rows if str(r.get('ID orden', '')).strip().lower() == str(oid).strip().lower()), None)
        if not target:
            return jsonify({"status": "error", "message": f"Orden de Compra {oid} no encontrada."}), 404
        emp_aut = str(target.get('Empleado autorizado') or target.get('empleado_autorizado') or '').strip()
        odata = {
            "id": oid,
            "fecha": target.get('Fecha', datetime.now().strftime('%Y-%m-%d')),
            "proveedor": target.get('Proveedor', 'Proveedor'),
            "cuit": target.get('CUIT proveedor', ''),
            "tipo_insumo": target.get('Tipo insumo', 'Insumos Generales'),
            "unidad": target.get('Unidad', 'General'),
            "empleado_autorizado": emp_aut,
            "empleado_autorizado_dni": _resolve_empleado_dni(emp_aut),
            "detalle": target.get('Detalle', ''),
            "neto": db._to_float(target.get('Neto')),
            "iva_pct": db._to_float(target.get('IVA %'), 21.0) if (target.get('IVA %') is not None and str(target.get('IVA %')).strip() != '') else 21.0,
            "total": db._to_float(target.get('Total')),
            "importe_pendiente": bool(target.get('importe_pendiente') or target.get('Importe pendiente')) or (db._to_float(target.get('Total')) <= 0 and db._to_float(target.get('Neto')) <= 0),
            "cantidad_litros": db._to_float(target.get('Cantidad/Litros') or target.get('cantidad_litros')),
            "nro_factura_proveedor": target.get('Nº factura proveedor') or target.get('nro_factura_proveedor') or '',
            "forma_pago": target.get('Forma pago', 'Cuenta Corriente 30 días'),
            "estado": target.get('Estado', 'Pendiente'),
            "observaciones": target.get('Observaciones', '')
        }
        pdf_bytes = generate_orden_compra_pdf(odata)
        subject = str(payload.get('subject') or f"Orden de Compra {oid} - ECONCATIVO S.A.S.")
        body_text = str(payload.get('message') or f"Se adjunta Orden de Compra {oid} de ECONCATIVO S.A.S.")
        res = email_mgr.send_email_with_pdf(
            to_email=to_email,
            subject=subject,
            body_text=body_text,
            pdf_bytes=pdf_bytes,
            pdf_filename=f"Orden_Compra_{oid}.pdf"
        )
        code = 400 if isinstance(res, dict) and res.get('status') == 'error' else 200
        return jsonify(res), code
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/egresos/ordenes_pendientes', methods=['GET'])
def api_egresos_ordenes_pendientes():
    try:
        prov = str(request.args.get('proveedor') or '').strip()
        if not prov:
            return jsonify({"status": "success", "ordenes": []})
        ordenes = db.get_ordenes_pendientes_proveedor(prov)
        return jsonify({"status": "success", "ordenes": ordenes})
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# CHEQUES ENDPOINTS
@app.route('/api/cheques', methods=['GET'])
def api_get_cheques():
    try:
        data = db.get_cheques()
        return jsonify({"status": "success", "data": data})
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cheques/update', methods=['POST'])
def api_update_cheque():
    try:
        payload = request.json or {}
        cid = payload.get('id')
        if not cid:
            return jsonify({"status": "error", "message": "ID de cheque requerido"}), 400
        res = db.update_cheque(cid, payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cheques/usar', methods=['POST'])
def api_usar_cheque():
    try:
        payload = request.json or {}
        cid = payload.get('id')
        if not cid:
            return jsonify({"status": "error", "message": "ID de cheque requerido"}), 400
        res = db.usar_cheque(payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cheques/revertir', methods=['POST'])
def api_revertir_cheque():
    try:
        payload = request.json or {}
        cid = payload.get('id')
        if not cid:
            return jsonify({"status": "error", "message": "ID de cheque requerido"}), 400
        res = db.revertir_uso_cheque(payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cheques/regularizar', methods=['POST'])
def api_regularizar_cheque():
    try:
        payload = request.json or {}
        cid = payload.get('id')
        if not cid:
            return jsonify({"status": "error", "message": "ID de cheque requerido"}), 400
        res = db.regularizar_cheque(payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cheques/representar', methods=['POST'])
def api_representar_cheque():
    try:
        payload = request.json or {}
        cid = payload.get('id')
        if not cid:
            return jsonify({"status": "error", "message": "ID de cheque requerido"}), 400
        res = db.representar_cheque(payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cheques/incobrable', methods=['POST'])
def api_incobrable_cheque():
    try:
        payload = request.json or {}
        cid = payload.get('id')
        if not cid:
            return jsonify({"status": "error", "message": "ID de cheque requerido"}), 400
        res = db.marcar_incobrable_cheque(payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cheques/delete', methods=['POST'])
def api_delete_cheque():
    try:
        payload = request.json or {}
        cid = payload.get('id')
        if not cid:
            return jsonify({"status": "error", "message": "ID de cheque requerido"}), 400
        res = db.delete_cheque(cid)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# CUENTAS CORRIENTES DE CLIENTES, COMPENSACIONES Y ESTADO GENERAL ENDPOINTS
@app.route('/api/cuentas_corrientes/compensacion/candidatos', methods=['GET'])
def api_compensacion_candidatos():
    try:
        res = db.get_compensacion_candidatos()
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cuentas_corrientes/compensar', methods=['POST'])
def api_registrar_compensacion_cc():
    try:
        payload = dict(request.json or {})
        payload['usuario'] = session.get('user_name') or session.get('user_id') or 'Sistema'
        res = db.registrar_compensacion_cc(payload)
        code = res.get('http_status', 400) if isinstance(res, dict) and res.get('status') == 'error' else 200
        return jsonify(res), code
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cuentas_corrientes/compensaciones', methods=['GET'])
def api_listar_compensaciones_cc():
    try:
        res = db.get_compensaciones_cc(
            cliente=request.args.get('cliente'),
            proveedor=request.args.get('proveedor'),
            fecha_desde=request.args.get('fecha_desde'),
            fecha_hasta=request.args.get('fecha_hasta'),
            estado=request.args.get('estado'),
            solo_distinto_cuit=request.args.get('solo_distinto_cuit')
        )
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cuentas_corrientes/compensaciones/<cid>/anular', methods=['POST'])
def api_anular_compensacion_cc(cid):
    if session.get('user_role') != 'Administrador':
        return jsonify({
            "status": "error",
            "message": "Acceso denegado: solo usuarios con rol Administrador pueden anular compensaciones de cuentas corrientes."
        }), 403
    try:
        payload = dict(request.json or {})
        payload['usuario'] = session.get('user_name') or session.get('user_id') or 'Sistema'
        res = db.anular_compensacion_cc(cid, payload)
        code = res.get('http_status', 400) if isinstance(res, dict) and res.get('status') == 'error' else 200
        return jsonify(res), code
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cuentas_corrientes/estado_general', methods=['GET'])
def api_estado_general_cc():
    try:
        res = db.get_estado_general_cuentas_corrientes()
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cuentas_corrientes/estado_general/pdf', methods=['GET'])
def api_pdf_estado_general_cc():
    try:
        from pdf_generator import generate_estado_general_cc_pdf
        data = db.get_estado_general_cuentas_corrientes()
        pdf_bytes = generate_estado_general_cc_pdf(data)
        stamp = datetime.now().strftime('%Y%m%d')
        response = make_response(pdf_bytes)
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = f'inline; filename=Estado_General_Cuentas_Corrientes_{stamp}.pdf'
        return response
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cuentas_corrientes/<path:cliente_nombre>', methods=['GET'])
def api_get_cuenta_corriente(cliente_nombre):
    try:
        f_desde = request.args.get('fecha_desde')
        f_hasta = request.args.get('fecha_hasta')
        res = db.get_cuenta_corriente_cliente(cliente_nombre, f_desde, f_hasta)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cuentas_corrientes/<path:cliente_nombre>/unpaid_invoices', methods=['GET'])
def api_unpaid_invoices_cuenta_corriente(cliente_nombre):
    try:
        invoices = db.get_unpaid_invoices_client(cliente_nombre)
        return jsonify({"status": "success", "data": invoices})
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cuentas_corrientes/pago', methods=['POST'])
def api_add_pago_cuenta_corriente():
    try:
        payload = request.json or {}
        res = db.add_pago_cuenta_corriente(payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cuentas_corrientes/<path:cliente_nombre>/pdf', methods=['GET'])
def api_pdf_cuenta_corriente(cliente_nombre):
    try:
        f_desde = request.args.get('fecha_desde')
        f_hasta = request.args.get('fecha_hasta')
        cc_data = db.get_cuenta_corriente_cliente(cliente_nombre, f_desde, f_hasta)
        pdf_bytes = generate_resumen_cuenta_corriente_pdf(cc_data)
        
        response = make_response(pdf_bytes)
        safe_name = str(cliente_nombre).replace(' ', '_').replace('/', '_')
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = f'inline; filename=Resumen_Cuenta_Corriente_{safe_name}.pdf'
        return response
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/proveedor/add', methods=['POST'])
def api_add_proveedor():
    try:
        payload = request.json or {}
        razon = str(payload.get('razon_social', '')).strip()
        rubro = str(payload.get('rubro', '')).strip()
        cuit = str(payload.get('cuit', '')).strip()
        clean_cuit = re.sub(r'\D', '', cuit)

        if not razon:
            return jsonify({"status": "error", "message": "La Razón Social del proveedor es obligatoria.", "field": "razon"}), 400
        if not rubro:
            return jsonify({"status": "error", "message": "El Tipo de Proveedor / Rubro es obligatorio.", "field": "rubro"}), 400
        if not clean_cuit or len(clean_cuit) != 11:
            return jsonify({"status": "error", "message": "El CUIT / CUIL del proveedor es obligatorio y debe contener exactamente 11 dígitos numéricos.", "field": "cuit"}), 400

        payload['cuit'] = f"{clean_cuit[:2]}-{clean_cuit[2:10]}-{clean_cuit[10:]}"
        payload['razon_social'] = razon
        payload['rubro'] = rubro

        res = db.add_proveedor(payload)
        if res.get('status') == 'error':
            return jsonify(res), 400
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/proveedor/update', methods=['POST'])
def api_update_proveedor():
    try:
        payload = request.json or {}
        p_id = payload.get('id') or payload.get('id_proveedor')
        if not p_id:
            return jsonify({"status": "error", "message": "ID de proveedor requerido."}), 400

        razon = str(payload.get('razon_social', '')).strip()
        rubro = str(payload.get('rubro', '')).strip()
        cuit = str(payload.get('cuit', '')).strip()
        clean_cuit = re.sub(r'\D', '', cuit)

        if not razon:
            return jsonify({"status": "error", "message": "La Razón Social del proveedor es obligatoria.", "field": "razon"}), 400
        if not rubro:
            return jsonify({"status": "error", "message": "El Tipo de Proveedor / Rubro es obligatorio.", "field": "rubro"}), 400
        if not clean_cuit or len(clean_cuit) != 11:
            return jsonify({"status": "error", "message": "El CUIT / CUIL del proveedor es obligatorio y debe contener exactamente 11 dígitos numéricos.", "field": "cuit"}), 400

        payload['cuit'] = f"{clean_cuit[:2]}-{clean_cuit[2:10]}-{clean_cuit[10:]}"
        payload['razon_social'] = razon
        payload['rubro'] = rubro

        res = db.update_proveedor(p_id, payload)
        if res.get('status') == 'error':
            return jsonify(res), 400
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/proveedor/delete', methods=['POST'])
def api_delete_proveedor():
    try:
        payload = request.json or {}
        p_id = payload.get('id') or payload.get('id_proveedor')
        res = db.delete_proveedor(p_id)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# USUARIOS DEL SISTEMA ENDPOINTS (Solo Administradores)
@app.route('/api/maestros/usuario/add', methods=['POST'])
def api_add_usuario():
    try:
        if session.get('user_role') != 'Administrador':
            return jsonify({"status": "error", "message": "Acceso restringido: Solo un Administrador puede crear usuarios."}), 403
        payload = request.json or {}
        res = db.add_usuario(payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/usuario/change_password', methods=['POST'])
def api_change_password_usuario():
    try:
        if session.get('user_role') != 'Administrador':
            return jsonify({"status": "error", "message": "Acceso restringido: Solo un Administrador puede cambiar contraseñas."}), 403
        payload = request.json or {}
        uid = payload.get('id_usuario') or payload.get('id')
        pwd = payload.get('password') or payload.get('new_password')
        res = db.update_usuario_password(uid, pwd)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/usuario/toggle_estado', methods=['POST'])
def api_toggle_estado_usuario():
    try:
        if session.get('user_role') != 'Administrador':
            return jsonify({"status": "error", "message": "Acceso restringido: Solo un Administrador puede modificar estados de usuario."}), 403
        payload = request.json or {}
        uid = payload.get('id_usuario') or payload.get('id')
        current_uid = session.get('user_id')
        res = db.toggle_usuario_estado(uid, current_uid)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/maestros/usuario/delete', methods=['POST'])
def api_delete_usuario():
    try:
        if session.get('user_role') != 'Administrador':
            return jsonify({"status": "error", "message": "Acceso restringido: Solo un Administrador puede eliminar usuarios."}), 403
        payload = request.json or {}
        uid = payload.get('id_usuario') or payload.get('id')
        current_uid = session.get('user_id')
        res = db.delete_usuario(uid, current_uid)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# INGRESOS & EGRESOS ADDERS
@app.route('/api/ingresos/factura/update', methods=['POST'])
@app.route('/api/ingresos/factura/add', methods=['POST'])
@app.route('/api/ingresos/add', methods=['POST'])
def api_update_ingreso_factura():
    try:
        payload = request.json or {}
        i_id = payload.get('id')
        if not i_id:
            res = db.add_ingreso_factura(payload)
        else:
            res = db.update_ingreso_factura(i_id, payload)
        if isinstance(res, dict) and res.get('status') == 'error':
            status_code = 409 if res.get('error_code') == 'INVOICE_HAS_PAYMENTS' else 400
            return jsonify(res), status_code
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/ingresos/cobro/add', methods=['POST'])
def api_registrar_cobro_ingreso():
    try:
        payload = request.json or {}
        i_id = payload.get('id')
        if not i_id:
            return jsonify({"status": "error", "message": "ID de ingreso requerido"}), 400
        res = db.registrar_cobro_ingreso(i_id, payload)
        status_code = 400 if isinstance(res, dict) and res.get('status') == 'error' else 200
        return jsonify(res), status_code
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/ingresos/delete', methods=['POST'])
def api_delete_ingreso():
    try:
        payload = request.json or {}
        i_id = payload.get('id')
        if not i_id:
            return jsonify({"status": "error", "message": "ID de factura / ingreso requerido"}), 400
        delete_cascade = bool(payload.get('delete_viaje_cascade', False))
        res = db.delete_ingreso_factura(i_id, delete_viaje_cascade=delete_cascade)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/egresos/add', methods=['POST'])
def api_add_egreso():
    try:
        payload = request.json or {}
        res = db.add_egreso(payload)
        http_code = res.pop('http_status', 200) if isinstance(res, dict) else 200
        if res.get('status') == 'error' and http_code == 200:
            http_code = 400
        return jsonify(res), http_code
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/backup/download')
def download_backup_excel():
    """Exportación completa bajo demanda desde Supabase PostgreSQL (solo Administrador, sin secretos)."""
    if session.get('user_role') != 'Administrador':
        return jsonify({
            "status": "error",
            "message": "Acceso denegado. La exportación completa está restringida a usuarios con rol Administrador."
        }), 403
    try:
        buf = build_full_backup_workbook(db)
        return send_file(
            buf,
            as_attachment=True,
            download_name=f"ECONCATIVO_SUPABASE_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx",
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/reportes/excel/<modulo>', methods=['GET'])
def api_export_module_excel(modulo):
    """Exportación filtrada bajo demanda por módulo desde Supabase PostgreSQL (en memoria, sin secretos)."""
    try:
        filters = {k: v for k, v in request.args.items() if v is not None and str(v).strip() != ''}
        buf, filename = build_module_report_workbook(
            db,
            modulo=modulo,
            filters=filters,
            user_role=session.get('user_role', 'Usuario')
        )
        return send_file(
            buf,
            as_attachment=True,
            download_name=filename,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except ValueError as ve:
        return jsonify({"status": "error", "message": str(ve)}), 400
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# TESORERIA & CONCILIACION API ENDPOINTS
@app.route('/api/tesoreria/summary', methods=['GET'])
def api_tesoreria_summary():
    try:
        data = db.get_tesoreria_summary()
        return jsonify(data)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/tesoreria/movimientos', methods=['GET'])
def api_tesoreria_movimientos():
    try:
        cuenta = str(request.args.get('cuenta') or '').strip()
        desde = str(request.args.get('desde') or '').strip() or None
        hasta = str(request.args.get('hasta') or '').strip() or None
        if not cuenta:
            return jsonify({"status": "error", "message": "Debe especificar una cuenta de Tesorería."}), 400
        res = db.get_tesoreria_movimientos_cuenta(cuenta, fecha_desde=desde, fecha_hasta=hasta)
        code = 400 if isinstance(res, dict) and res.get('status') == 'error' else 200
        return jsonify(res), code
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/tesoreria/movimientos/excel', methods=['GET'])
def api_tesoreria_movimientos_excel():
    try:
        from excel_exporter import build_tesoreria_movimientos_workbook
        cuenta = str(request.args.get('cuenta') or '').strip()
        desde = str(request.args.get('desde') or '').strip() or None
        hasta = str(request.args.get('hasta') or '').strip() or None
        if not cuenta:
            return jsonify({"status": "error", "message": "Debe especificar una cuenta de Tesorería."}), 400
        mov_data = db.get_tesoreria_movimientos_cuenta(cuenta, fecha_desde=desde, fecha_hasta=hasta)
        if mov_data.get('status') == 'error':
            return jsonify(mov_data), 400
        buf, filename = build_tesoreria_movimientos_workbook(mov_data)
        return send_file(
            buf,
            as_attachment=True,
            download_name=filename,
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/tesoreria/saldos_iniciales', methods=['POST'])
def api_tesoreria_saldos_iniciales():
    try:
        payload = request.json or {}
        res = db.update_saldos_iniciales_tesoreria(payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/tesoreria/gastos_bancarios', methods=['POST'])
def api_tesoreria_gastos_bancarios():
    try:
        payload = request.json or {}
        cuenta_nombre = payload.get('cuenta_nombre')
        monto = payload.get('monto')
        if not cuenta_nombre or not monto:
            return jsonify({"status": "error", "message": "Cuenta y monto son obligatorios."}), 400
        res = db.add_gasto_bancario_tesoreria(
            cuenta_nombre=cuenta_nombre,
            monto=monto,
            fecha=payload.get('fecha'),
            concepto=payload.get('concepto'),
            observaciones=payload.get('observaciones')
        )
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/tesoreria/transferencia', methods=['POST'])
def api_tesoreria_transferencia():
    try:
        payload = request.json or {}
        origen = payload.get('origen')
        destino = payload.get('destino')
        monto = payload.get('monto')
        if not origen or not destino or not monto:
            return jsonify({"status": "error", "message": "Origen, destino y monto son requeridos."}), 400
        
        # Enforce funds availability check for outgoing transfers
        is_valid, disp_amt, acc_name, err_msg = db.validate_treasury_disponibilidad(origen, monto)
        if not is_valid:
            return jsonify({"status": "error", "message": err_msg}), 400
        res = db.registrar_transferencia_tesoreria(
            origen=origen,
            destino=destino,
            monto=monto,
            fecha=payload.get('fecha'),
            concepto=payload.get('concepto'),
            observaciones=payload.get('observaciones')
        )
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/tesoreria/conciliar', methods=['POST'])
def api_tesoreria_conciliar():
    try:
        payload = request.json or {}
        account_id = payload.get('account_id')
        saldo_real = payload.get('saldo_real')
        if not account_id or saldo_real is None:
            return jsonify({"status": "error", "message": "account_id y saldo_real son requeridos."}), 400
        res = db.update_saldo_real_tesoreria(
            account_id=account_id,
            saldo_real=saldo_real,
            fecha_cotejo=payload.get('fecha_cotejo')
        )
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/tesoreria/account/add', methods=['POST'])
def api_tesoreria_account_add():
    try:
        payload = request.json or {}
        nombre = payload.get('nombre')
        if not nombre:
            return jsonify({"status": "error", "message": "El nombre de la cuenta es requerido."}), 400
        
        banco = str(payload.get('banco') or '').strip()
        nro_cuenta = str(payload.get('nro_cuenta') or '').strip()
        cbu_num = str(payload.get('cbu_num') or payload.get('cbu') or '').strip()
        alias = str(payload.get('alias') or '').strip()
        titular = str(payload.get('titular') or '').strip()
        cuit = str(payload.get('cuit') or '').strip()

        parts = []
        if banco:
            parts.append(f"Banco: {banco}")
        if nro_cuenta:
            parts.append(f"Cta: {nro_cuenta}")
        if cbu_num:
            parts.append(f"CBU: {cbu_num}")
        if alias:
            parts.append(f"ALIAS: {alias}")
        if titular:
            tit_str = f"Titular: {titular}"
            if cuit:
                tit_str += f" ({cuit})"
            parts.append(tit_str)

        combined_cbu = " | ".join(parts) if parts else (payload.get('cbu') or '')

        res = db.add_tesoreria_account(
            nombre=nombre,
            tipo=payload.get('tipo', 'Banco'),
            cbu=combined_cbu,
            saldo_inicial=payload.get('saldo_inicial', 0.0),
            observaciones=payload.get('observaciones', '')
        )
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/tesoreria/account/delete', methods=['POST'])
def api_tesoreria_account_delete():
    try:
        payload = request.json or {}
        account_id = payload.get('account_id')
        if not account_id:
            return jsonify({"status": "error", "message": "account_id es requerido."}), 400
        res = db.delete_tesoreria_account(account_id)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cheques/emitir_propio', methods=['POST'])
def api_emitir_cheque_propio():
    try:
        payload = request.json or {}
        banco = payload.get('banco')
        monto = payload.get('monto')
        if not banco or not monto:
            return jsonify({"status": "error", "message": "Banco emisor y monto son obligatorios."}), 400
        res = db.add_cheque_propio(payload)
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/cheques/marcar_debitado', methods=['POST'])
def api_marcar_cheque_debitado():
    try:
        payload = request.json or {}
        cheque_id = payload.get('cheque_id')
        if not cheque_id:
            return jsonify({"status": "error", "message": "cheque_id es requerido."}), 400
        res = db.marcar_cheque_propio_debitado(cheque_id, fecha_debito=payload.get('fecha_debito'))
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/config/smtp', methods=['GET', 'POST'])
def api_config_smtp():
    if session.get('user_role') != 'Administrador':
        return jsonify({
            "status": "error",
            "message": "Acceso restringido únicamente a usuarios con rol Administrador."
        }), 403
    try:
        if request.method == 'POST':
            payload = request.json or {}
            res = db.save_configuracion({
                'smtp_email': payload.get('smtp_email', ''),
                'smtp_password': payload.get('smtp_password', ''),
                'telefono_administracion': payload.get('telefono_administracion', ''),
                'nombre_empresa': payload.get('nombre_empresa', 'ECONCATIVO S.A.S.'),
                'brevo_api_key': payload.get('brevo_api_key', '')
            })
            return jsonify(res)
        else:
            cfg = db.get_configuracion()
            return jsonify({
                "status": "success",
                "data": {
                    "smtp_email": cfg.get('smtp_email') or cfg.get('correo_empresa') or '',
                    "smtp_password": cfg.get('smtp_password') or cfg.get('clave_gmail') or '',
                    "telefono_administracion": cfg.get('telefono_administracion') or cfg.get('telefono') or '',
                    "nombre_empresa": cfg.get('nombre_empresa') or 'ECONCATIVO S.A.S.',
                    "brevo_api_key": cfg.get('brevo_api_key') or os.environ.get('BREVO_API_KEY', '')
                }
            })
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/facturacion/send_email', methods=['POST'])
def api_send_factura_email():
    try:
        to_email = None
        subject = None
        message = None
        pdf_bytes = None
        pdf_filename = "Factura_ARCA.pdf"
        ingreso_id = None

        if request.form:
            to_email = request.form.get('to_email')
            subject = request.form.get('subject')
            message = request.form.get('message')
            ingreso_id = request.form.get('ingreso_id')
        elif request.is_json:
            payload = request.get_json(silent=True) or {}
            to_email = payload.get('to_email')
            subject = payload.get('subject')
            message = payload.get('message')
            ingreso_id = payload.get('ingreso_id')
        else:
            payload = request.get_json(silent=True) or request.form.to_dict() or {}
            to_email = payload.get('to_email') or request.form.get('to_email')
            subject = payload.get('subject') or request.form.get('subject')
            message = payload.get('message') or request.form.get('message')
            ingreso_id = payload.get('ingreso_id') or request.form.get('ingreso_id')

        if request.files and 'pdf_file' in request.files:
            pdf_file = request.files.get('pdf_file')
            if pdf_file and pdf_file.filename:
                raw_bytes = pdf_file.read()
                if raw_bytes:
                    pdf_bytes = raw_bytes
                    pdf_filename = pdf_file.filename

        if not to_email:
            return jsonify({"status": "error", "message": "Debe especificar el correo electrónico destinatario."}), 400

        # Build request-scoped text & HTML body respecting user edits (never overwrite with hardcoded template)
        message_clean = email_mgr._normalize_text(message) if message is not None else ''
        final_body_text = message_clean.strip() or "Se remite comprobante de facturación de ECONCATIVO S.A.S."
        final_html_body = None

        if ingreso_id:
            try:
                _, facturacion_rows = db.get_sheet_data('INGRESOS')
                target = next((r for r in facturacion_rows if str(db._get_row_prop(r, ['id_ingreso', 'ID ingreso/factura', 'ID ingreso', 'ID']) or '').strip() == str(ingreso_id).strip()), None)
                if target:
                    cliente_nombre = db._get_row_prop(target, ['cliente', 'Cliente']) or "Cliente"
                    nro_factura = db._get_row_prop(target, ['nro_factura_arca', 'N° factura ARCA', 'Factura']) or ingreso_id
                    total_val = db._get_row_prop(target, ['total', 'Total']) or 0
                    try:
                        total_val = float(total_val)
                    except (ValueError, TypeError):
                        pass
                    final_body_text, final_html_body = email_mgr.build_factura_email_template(
                        cliente_nombre,
                        nro_factura,
                        total_val,
                        message_override=message_clean,
                        return_html=True
                    )
            except (DatabaseUnavailableError, WriteUnconfirmedError):
                raise
            except Exception as bld_err:
                print(f"[api_send_factura_email build template error] {bld_err}")

        if not final_html_body:
            final_html_body = email_mgr._text_to_html_body(final_body_text)

        final_subject = str(subject).strip() if subject and str(subject).strip() else "Factura de Venta / Comprobante - ECONCATIVO S.A.S."

        res = email_mgr.send_email_with_pdf(
            to_email=str(to_email).strip(),
            subject=final_subject,
            body_text=final_body_text,
            pdf_bytes=pdf_bytes,
            pdf_filename=pdf_filename,
            html_body=final_html_body
        )
        return jsonify(res)
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/facturacion/<target_id>/email_preview', methods=['GET'])
def api_factura_email_preview(target_id):
    try:
        _, facturacion_rows = db.get_sheet_data('INGRESOS')
        target = next((r for r in facturacion_rows if str(db._get_row_prop(r, ['id_ingreso', 'ID ingreso/factura', 'ID ingreso', 'ID']) or '').strip() == str(target_id).strip()), None)
        
        cliente_nombre = db._get_row_prop(target, ['cliente', 'Cliente']) if target else ''
        nro_factura = db._get_row_prop(target, ['nro_factura_arca', 'N° factura ARCA', 'Factura']) if target else ''
        total = db._get_row_prop(target, ['total', 'Total']) if target else 0
        try:
            total_val = float(total)
        except (ValueError, TypeError):
            total_val = total

        # Recipient email lookup from Clientes master list
        recipient_email = ""
        email_found = False
        if cliente_nombre:
            _, c_rows = db.get_sheet_data('CLIENTES')
            c_name_norm = str(cliente_nombre).strip().lower()
            match = next((c for c in c_rows if str(db._get_row_prop(c, ['razon_social', 'Razón social / Nombre', 'Razon social / Nombre', 'Razon Social', 'Nombre', 'Cliente']) or '').strip().lower() == c_name_norm), None)
            if not match:
                match = next((c for c in c_rows if c_name_norm in str(db._get_row_prop(c, ['razon_social', 'Razón social / Nombre', 'Razon social / Nombre', 'Razon Social', 'Nombre', 'Cliente']) or '').strip().lower() or str(db._get_row_prop(c, ['razon_social', 'Razón social / Nombre', 'Razon social / Nombre', 'Razon Social', 'Nombre', 'Cliente']) or '').strip().lower() in c_name_norm), None)
            
            if match:
                recipient_email = str(db._get_row_prop(match, ['correo', 'Correo', 'Email', 'Correo electrónico', 'Correo electronico']) or '').strip()
                if recipient_email:
                    email_found = True

        # Also check cuit_cuil on target invoice to see if client can be matched by CUIT
        if not email_found and target:
            target_cuit = str(db._get_row_prop(target, ['cuit_cuil', 'CUIT/CUIL', 'cuit']) or '').strip()
            if target_cuit:
                _, c_rows = db.get_sheet_data('CLIENTES')
                clean_target_cuit = target_cuit.replace('-', '').replace(' ', '')
                for c in c_rows:
                    c_cuit = str(db._get_row_prop(c, ['cuit_cuil', 'CUIT/CUIL', 'cuit']) or '').strip().replace('-', '').replace(' ', '')
                    if c_cuit and c_cuit == clean_target_cuit:
                        found_em = str(db._get_row_prop(c, ['correo', 'Correo', 'Email']) or '').strip()
                        if found_em:
                            recipient_email = found_em
                            email_found = True
                            break

        subject = f"Factura de Venta / Comprobante - ECONCATIVO S.A.S. ({nro_factura or target_id})"
        body_text = email_mgr.build_factura_email_template(cliente_nombre or "Cliente", nro_factura or target_id, total_val)

        return jsonify({
            "status": "success",
            "cliente_nombre": cliente_nombre,
            "to_email": recipient_email,
            "email_found": email_found,
            "subject": subject,
            "message": body_text
        })
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/facturacion/clientes_pendientes', methods=['GET'])
def api_facturacion_clientes_pendientes():
    try:
        clientes = db.get_clientes_con_facturas_pendientes()
        return jsonify({"status": "success", "clientes": clientes})
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/facturacion/facturas_pendientes', methods=['GET'])
def api_facturacion_facturas_pendientes():
    try:
        cliente = request.args.get('cliente', '').strip()
        if not cliente:
            return jsonify({"status": "error", "message": "Parámetro 'cliente' requerido."}), 400
        facturas = db.get_facturas_pendientes_cliente(cliente)
        return jsonify({"status": "success", "facturas": facturas})
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/facturacion/cobranza_multiple', methods=['POST'])
def api_facturacion_cobranza_multiple():
    try:
        payload = request.json or {}
        res = db.registrar_cobranza_multiple(payload)
        status_code = 400 if isinstance(res, dict) and res.get('status') == 'error' else 200
        return jsonify(res), status_code
    except (DatabaseUnavailableError, WriteUnconfirmedError):
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"status": "error", "message": str(e)}), 500

if __name__ == '__main__':
    print("Iniciando ECONCATIVO System Server en puerto 5000...")
    app.run(host='0.0.0.0', port=5000, debug=True)



