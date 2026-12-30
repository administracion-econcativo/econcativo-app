import os
import json
import threading
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import re
from dotenv import load_dotenv
from sqlalchemy import text
from supabase_db import (
    SupabaseService,
    DatabaseUnavailableError,
    WriteUnconfirmedError,
    is_connection_error,
)

try:
    from zoneinfo import ZoneInfo
    ARG_TZ = ZoneInfo("America/Argentina/Buenos_Aires")
except Exception:
    ARG_TZ = timezone(timedelta(hours=-3))

def format_datetime_ar(dt_val):
    if not dt_val:
        return '-'
    if isinstance(dt_val, str):
        s = dt_val.strip()
        if not s or s == '-' or s.lower() in ('none', 'null'):
            return '-'
        m_dmy = re.match(r'^(\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{1,2})(:\d{1,2})?$', s)
        if m_dmy:
            return m_dmy.group(1)
        if len(s) == 10 and s[2] == '/' and s[5] == '/':
            return s
        try:
            dt_val = datetime.fromisoformat(s.replace('Z', '+00:00'))
        except Exception:
            try:
                dt_val = datetime.strptime(s[:19], '%Y-%m-%d %H:%M:%S')
            except Exception:
                return s

    if isinstance(dt_val, datetime):
        if dt_val.tzinfo is not None:
            dt_ar = dt_val.astimezone(ARG_TZ)
        else:
            dt_ar = dt_val.replace(tzinfo=timezone.utc).astimezone(ARG_TZ)
        return dt_ar.strftime('%d/%m/%Y %H:%M')

    return str(dt_val)

def sanitize_date_str(d_val):
    """Ensures a date string has a valid 4-digit year between 1900 and 2099.
    Corrects out-of-range typos like 82026-12-20 -> 2026-12-20.
    """
    if not d_val:
        return datetime.now().strftime('%Y-%m-%d')
    s = str(d_val).strip()
    if not s or s == '-' or s.lower() in ('none', 'null'):
        return datetime.now().strftime('%Y-%m-%d')
    sep = '-' if '-' in s else ('/' if '/' in s else None)
    if sep:
        parts = s.split(sep)
        if len(parts) == 3:
            try:
                if len(parts[0]) >= 4:
                    y_str, m_str, d_str = parts[0], parts[1], parts[2]
                else:
                    d_str, m_str, y_str = parts[0], parts[1], parts[2]
                y = int(y_str)
                m = max(1, min(12, int(m_str)))
                d = max(1, min(31, int(d_str)))
                if y > 2099 or y < 1900:
                    import re
                    m_yr = re.search(r'(19\d{2}|20\d{2})', y_str)
                    if m_yr:
                        y = int(m_yr.group(1))
                    else:
                        y = datetime.now().year
                return f"{y:04d}-{m:02d}-{d:02d}"
            except Exception:
                pass
    return s[:10]

load_dotenv()

# GOOGLE DRIVE CONFIGURATION FOR PRESUPUESTOS PDF (referencia histórica)
GOOGLE_DRIVE_PRESUPUESTOS_FOLDER_ID = "1dUuP47Qeznou-FGsdUgemOIG8dF6XbJX"
GOOGLE_DRIVE_PRESUPUESTOS_FOLDER_URL = "https://drive.google.com/drive/folders/1dUuP47Qeznou-FGsdUgemOIG8dF6XbJX"

PDF_OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "presupuestos_pdf")
if not os.path.exists(PDF_OUTPUT_DIR):
    os.makedirs(PDF_OUTPUT_DIR, exist_ok=True)


class DataManager:
    def __init__(self, excel_path=None, database_url=None):
        self.excel_path = excel_path
        self.drive_folder_id = GOOGLE_DRIVE_PRESUPUESTOS_FOLDER_ID
        self.drive_folder_url = GOOGLE_DRIVE_PRESUPUESTOS_FOLDER_URL
        self._req_local = threading.local()

        # Supabase / PostgreSQL es la única fuente de datos operativos.
        db_url = database_url if database_url is not None else os.environ.get("DATABASE_URL")
        self.supabase_service = SupabaseService(db_url) if db_url else SupabaseService(database_url="")
        if self.supabase_service.engine and self.supabase_service.is_connected():
            print("[DataManager] Conexión establecida con Supabase PostgreSQL (fuente única operativa).")
        else:
            print("[DataManager] ADVERTENCIA: Sin conexión inicial con Supabase PostgreSQL. No se usará fallback operativo a Excel.")

    def set_request_idempotency_key(self, key, meta=None):
        self._req_local.idempotency_key = str(key).strip()[:120] if key else None
        self._req_local.idempotency_meta = meta if (key and isinstance(meta, dict)) else None

    def get_request_idempotency_key(self):
        return getattr(self._req_local, 'idempotency_key', None)

    def get_request_idempotency_meta(self):
        return getattr(self._req_local, 'idempotency_meta', None)

    def _db(self):
        if not self.supabase_service or not self.supabase_service.engine:
            raise DatabaseUnavailableError(
                "DATABASE_URL no está configurada. La aplicación requiere conexión activa con Supabase/PostgreSQL."
            )
        return self.supabase_service

    @contextmanager
    def _read_conn(self):
        engine = self._db().require_engine()
        try:
            with engine.connect() as conn:
                yield conn
        except DatabaseUnavailableError:
            raise
        except Exception as e:
            if is_connection_error(e):
                raise DatabaseUnavailableError(f"Sin conexión con Supabase/PostgreSQL: {e}") from e
            raise

    def _run_tx(self, operacion, fn, idempotency_key=None):
        key = idempotency_key if idempotency_key is not None else self.get_request_idempotency_key()
        meta = self.get_request_idempotency_meta() if key else None
        return self._db().run_write_tx(fn, operacion=operacion, idempotency_key=key, idempotency_meta=meta)

    def _invalidate_cache(self):
        # Ya no existe caché de libro Excel operativo.
        pass

    def load_wb(self, data_only=True):
        raise RuntimeError(
            "El acceso operativo a operation_data.xlsx fue deshabilitado: "
            "Supabase/PostgreSQL es la única fuente de datos operativos."
        )

    def init_default_users(self):
        """
        Asegura que exista el usuario administrador por defecto en Supabase únicamente
        si la tabla `usuarios` está completamente vacía y hay conexión disponible.
        No crea ni modifica archivos Excel locales.
        """
        from werkzeug.security import generate_password_hash
        if not self.supabase_service or not self.supabase_service.is_connected():
            return
        try:
            def _seed(conn):
                count = conn.execute(text("SELECT COUNT(*) FROM usuarios")).scalar() or 0
                if count > 0:
                    return {"status": "exists"}
                pwd_hash = generate_password_hash('Ailen.1234')
                conn.execute(text("""
                    INSERT INTO usuarios (id_usuario, nombre_completo, usuario, password_hash, rol, estado, ultimo_acceso)
                    VALUES ('USR-000001', 'Ailen Avalle', 'Ailen Avalle', :ph, 'Administrador', 'Activo', NOW())
                    ON CONFLICT (id_usuario) DO NOTHING
                """), {"ph": pwd_hash})
                return {"status": "seeded"}
            self._db().run_write_tx(_seed, operacion="init_default_users")
        except Exception as e:
            print(f"[DataManager] Advertencia al inicializar usuarios en Supabase: {e}")

    def get_usuarios(self):
        """Returns all registered users without password hashes, with Argentine formatted dates (100% Supabase)."""
        users = []
        with self._read_conn() as conn:
            rows = conn.execute(text("""
                SELECT id_usuario, nombre_completo, usuario, rol, estado, ultimo_acceso, created_at
                FROM usuarios
                ORDER BY id_usuario ASC
            """)).mappings().fetchall()
            for r in rows:
                users.append({
                    'id_usuario': str(r.get('id_usuario') or '').strip(),
                    'nombre_completo': str(r.get('nombre_completo') or '').strip(),
                    'usuario': str(r.get('usuario') or '').strip(),
                    'rol': str(r.get('rol') or 'Usuario').strip(),
                    'estado': str(r.get('estado') or 'Activo').strip(),
                    'ultimo_acceso': format_datetime_ar(r.get('ultimo_acceso')),
                    'created_at': format_datetime_ar(r.get('created_at'))
                })
        return users

    def add_usuario(self, data):
        """Registers a new user, hashes password, saves atomically in Supabase."""
        from werkzeug.security import generate_password_hash
        nombre = str(data.get('nombre_completo') or data.get('nombre', '')).strip()
        uname = str(data.get('usuario', '')).strip()
        pwd = str(data.get('password', '')).strip()
        rol = str(data.get('rol', 'Usuario')).strip()

        if not nombre:
            return {"status": "error", "message": "El nombre completo es obligatorio."}
        if not uname:
            return {"status": "error", "message": "El nombre de usuario (login) es obligatorio."}
        if not pwd or len(pwd) < 4:
            return {"status": "error", "message": "La contraseña debe tener al menos 4 caracteres."}
        if rol != 'Administrador':
            rol = 'Usuario'

        u_clean = uname.lower()
        pwd_hash = generate_password_hash(pwd)

        def _tx(conn):
            exists = conn.execute(
                text("SELECT id_usuario FROM usuarios WHERE LOWER(TRIM(usuario)) = :u"),
                {'u': u_clean}
            ).fetchone()
            if exists:
                return {"status": "error", "message": f"El usuario '{uname}' ya existe en el sistema."}

            new_id = self._db().next_id_in_tx(conn, 'usuarios', 'USR', 'id_usuario')
            conn.execute(text("""
                INSERT INTO usuarios (id_usuario, nombre_completo, usuario, password_hash, rol, estado, ultimo_acceso, created_at, updated_at)
                VALUES (:id, :nom, :u, :hash, :rol, 'Activo', NULL, NOW(), NOW())
            """), {
                'id': new_id,
                'nom': nombre,
                'u': uname,
                'hash': pwd_hash,
                'rol': rol
            })
            return {
                "status": "success",
                "id": new_id,
                "message": f"Usuario '{uname}' registrado exitosamente.",
                "data": {
                    "id_usuario": new_id,
                    "nombre_completo": nombre,
                    "usuario": uname,
                    "rol": rol,
                    "estado": "Activo"
                }
            }

        return self._run_tx("add_usuario", _tx)

    def update_usuario_password(self, id_usuario, new_password):
        """Updates user password hash in Supabase."""
        from werkzeug.security import generate_password_hash
        uid = str(id_usuario or '').strip()
        pwd = str(new_password or '').strip()
        if not uid:
            return {"status": "error", "message": "ID de usuario requerido."}
        if not pwd or len(pwd) < 4:
            return {"status": "error", "message": "La nueva contraseña debe tener al menos 4 caracteres."}

        pwd_hash = generate_password_hash(pwd)

        def _tx(conn):
            res = conn.execute(text("""
                UPDATE usuarios
                SET password_hash = :hash, updated_at = NOW()
                WHERE id_usuario = :uid
            """), {'hash': pwd_hash, 'uid': uid})
            if res.rowcount == 0:
                return {"status": "error", "message": f"Usuario {uid} no encontrado."}
            return {"status": "success", "id": uid, "message": "Contraseña actualizada exitosamente."}

        return self._run_tx("update_usuario_password", _tx)

    def toggle_usuario_estado(self, id_usuario, current_user_id=None):
        """Toggles user status between Activo and Inactivo atomically in Supabase."""
        uid = str(id_usuario or '').strip()
        if not uid:
            return {"status": "error", "message": "ID de usuario requerido."}
        if current_user_id and uid == current_user_id:
            return {"status": "error", "message": "No puedes desactivar tu propia cuenta en uso."}

        def _tx(conn):
            row = conn.execute(
                text("SELECT estado FROM usuarios WHERE id_usuario = :uid FOR UPDATE"),
                {'uid': uid}
            ).mappings().fetchone()
            if not row:
                return {"status": "error", "message": f"Usuario {uid} no encontrado."}
            curr = str(row.get('estado') or 'Activo').strip()
            nuevo_estado = 'Inactivo' if curr.lower() == 'activo' else 'Activo'
            conn.execute(
                text("UPDATE usuarios SET estado = :est, updated_at = NOW() WHERE id_usuario = :uid"),
                {'est': nuevo_estado, 'uid': uid}
            )
            return {
                "status": "success",
                "id": uid,
                "message": f"Estado del usuario cambiado a {nuevo_estado}.",
                "nuevo_estado": nuevo_estado
            }

        return self._run_tx("toggle_usuario_estado", _tx)

    def delete_usuario(self, id_usuario, current_user_id=None):
        """Deletes user from Supabase."""
        uid = str(id_usuario or '').strip()
        if not uid:
            return {"status": "error", "message": "ID de usuario requerido."}
        if current_user_id and uid == current_user_id:
            return {"status": "error", "message": "No puedes eliminar tu propia cuenta en uso."}

        def _tx(conn):
            res = conn.execute(text("DELETE FROM usuarios WHERE id_usuario = :uid"), {'uid': uid})
            if res.rowcount == 0:
                return {"status": "error", "message": f"Usuario {uid} no encontrado."}
            return {"status": "success", "id": uid, "message": "Usuario eliminado correctamente."}

        return self._run_tx("delete_usuario", _tx)

    def authenticate_user(self, username, password):
        """Authenticates user exclusively against Supabase PostgreSQL. Returns dict user info or None."""
        from werkzeug.security import check_password_hash
        if not username or not password:
            return None

        u_clean = str(username).strip().lower()
        with self._read_conn() as conn:
            users = conn.execute(
                text("SELECT id_usuario, nombre_completo, usuario, password_hash, rol, estado FROM usuarios WHERE LOWER(estado) = 'activo'")
            ).mappings().fetchall()

        for u in users:
            uid = str(u.get('id_usuario') or '').strip()
            nombre = str(u.get('nombre_completo') or '').strip()
            uname = str(u.get('usuario') or '').strip()
            pwd_hash = str(u.get('password_hash') or '').strip()
            rol = str(u.get('rol') or 'Administrador').strip()

            match_username = (
                u_clean == uname.lower() or
                u_clean == nombre.lower() or
                u_clean == uname.lower().replace(' ', '') or
                u_clean == nombre.lower().replace(' ', '.') or
                (u_clean == 'ailen' and 'ailen' in nombre.lower())
            )
            if match_username and check_password_hash(pwd_hash, str(password).strip()):
                try:
                    def _touch(c):
                        c.execute(text("UPDATE usuarios SET ultimo_acceso = NOW() WHERE id_usuario = :uid"), {'uid': uid})
                        return {"status": "success"}
                    self._db().run_write_tx(_touch, operacion="touch_ultimo_acceso")
                except Exception as e:
                    print(f"[authenticate_user ultimo_acceso warning] {e}")
                return {
                    'id': uid,
                    'nombre': nombre or uname,
                    'usuario': uname or username,
                    'rol': rol or 'Usuario'
                }
        return None

    def get_presupuestos(self):
        return self.get_sheet_data('presupuestos')

    def add_presupuesto(self, pdata):
        items = pdata.get('items', [])
        if items:
            total = sum(float(it.get('neto', 0)) for it in items)
            if len(items) > 1:
                tipo_servicio = f"Multi-Actividad ({len(items)} ítems)"
                detalle_parts = []
                for i, it in enumerate(items, 1):
                    t_op = it.get('tipo', 'Servicio')
                    act = it.get('actividad', '')
                    n_amt = float(it.get('neto', 0))
                    detalle_parts.append(f"[{i}] {t_op}: {act} (${n_amt:,.2f})")
                detalle_summary = " // ".join(detalle_parts)
            else:
                it = items[0]
                tipo_servicio = it.get('tipo', 'Viaje')
                detalle_summary = pdata.get('detalle') or it.get('descripcion') or it.get('detalle_trabajo') or 'Cotización de Servicio'
            items_json = json.dumps(items, ensure_ascii=False)
        else:
            total = float(pdata.get('total', 0))
            tipo_servicio = pdata.get('tipo_servicio', 'Viaje')
            detalle_summary = pdata.get('detalle', '')
            items_json = ''

        raw_iva_p = pdata.get('iva_pct')
        iva_pct = float(raw_iva_p) if (raw_iva_p is not None and str(raw_iva_p).strip() != '') else 21.0

        comb_mod = pdata.get('modalidad_combustible', '')
        obs = pdata.get('observaciones', '')
        if comb_mod and comb_mod not in obs:
            obs = f"[{comb_mod}] {obs}".strip()

        fecha_val = sanitize_date_str(pdata.get('fecha'))
        cliente_val = str(pdata.get('cliente', '') or '').strip()
        cuit_val = str(pdata.get('cuit', '') or '').strip()
        validez_val = str(pdata.get('validez', '15 días') or '15 días').strip()
        forma_pago_val = str(pdata.get('forma_pago', 'Cuenta Corriente') or 'Cuenta Corriente').strip()
        estado_val = str(pdata.get('estado', 'Pendiente') or 'Pendiente').strip()
        id_viaje_val = str(pdata.get('id_viaje_asociado', '') or '').strip() or None

        def _tx(conn):
            new_id = self._db().next_id_in_tx(conn, 'presupuestos', 'PRE', 'id_presupuesto')
            conn.execute(text("""
                INSERT INTO presupuestos (
                    id_presupuesto, fecha, cliente, cuit, tipo_servicio,
                    detalle_concepto, total, iva_pct, validez, forma_pago,
                    estado, id_viaje_asociado, observaciones, items_json,
                    created_at, updated_at
                ) VALUES (
                    :id, CAST(:fecha AS date), :cliente, :cuit, :tipo_servicio,
                    :detalle_concepto, :total, :iva_pct, :validez, :forma_pago,
                    :estado, :id_viaje_asociado, :observaciones, :items_json,
                    NOW(), NOW()
                )
            """), {
                'id': new_id, 'fecha': fecha_val, 'cliente': cliente_val, 'cuit': cuit_val,
                'tipo_servicio': tipo_servicio, 'detalle_concepto': detalle_summary,
                'total': total, 'iva_pct': iva_pct, 'validez': validez_val,
                'forma_pago': forma_pago_val, 'estado': estado_val,
                'id_viaje_asociado': id_viaje_val, 'observaciones': obs, 'items_json': items_json
            })
            return {"status": "success", "id": new_id}

        return self._run_tx("add_presupuesto", _tx)

    def update_presupuesto(self, p_id, pdata):
        pid_clean = str(p_id or '').strip()

        def _tx(conn):
            row = conn.execute(
                text("SELECT * FROM presupuestos WHERE id_presupuesto = :pid FOR UPDATE"),
                {'pid': pid_clean}
            ).mappings().fetchone()
            if not row:
                return {"status": "error", "message": f"Presupuesto {pid_clean} no encontrado."}
            if str(row.get('estado') or '').strip().lower() == 'aprobado':
                return {"status": "error", "message": f"El Presupuesto {pid_clean} ya fue APROBADO y no se puede modificar para preservar la integridad del proceso."}

            items = pdata.get('items', [])
            if items:
                total = sum(float(it.get('neto', 0)) for it in items)
                if len(items) > 1:
                    tipo_servicio = f"Multi-Actividad ({len(items)} ítems)"
                    detalle_parts = []
                    for i, it in enumerate(items, 1):
                        t_op = it.get('tipo', 'Servicio')
                        act = it.get('actividad', '')
                        n_amt = float(it.get('neto', 0))
                        detalle_parts.append(f"[{i}] {t_op}: {act} (${n_amt:,.2f})")
                    detalle_summary = " // ".join(detalle_parts)
                else:
                    it = items[0]
                    tipo_servicio = it.get('tipo', 'Viaje')
                    detalle_summary = pdata.get('detalle') or it.get('descripcion') or it.get('detalle_trabajo') or 'Cotización de Servicio'
                items_json = json.dumps(items, ensure_ascii=False)
            else:
                tipo_servicio = pdata.get('tipo_servicio', row.get('tipo_servicio'))
                detalle_summary = pdata.get('detalle', row.get('detalle_concepto'))
                total = float(pdata['total']) if 'total' in pdata else float(row.get('total') or 0)
                items_json = row.get('items_json') or ''

            cliente_val = pdata.get('cliente', row.get('cliente'))
            cuit_val = pdata.get('cuit', row.get('cuit'))
            raw_upd_iva = pdata.get('iva_pct')
            if raw_upd_iva is not None and str(raw_upd_iva).strip() != '':
                iva_pct = float(raw_upd_iva)
            elif row.get('iva_pct') is None:
                iva_pct = 21.0
            else:
                iva_pct = float(row.get('iva_pct'))
            validez_val = pdata.get('validez', row.get('validez'))
            forma_pago_val = pdata.get('forma_pago', row.get('forma_pago'))
            estado_val = pdata.get('estado', row.get('estado'))
            viaje_val = pdata.get('id_viaje_asociado', row.get('id_viaje_asociado'))
            obs_val = pdata.get('observaciones', row.get('observaciones') or '')

            conn.execute(text("""
                UPDATE presupuestos SET
                    cliente = :cliente,
                    cuit = :cuit,
                    tipo_servicio = :tipo_servicio,
                    detalle_concepto = :detalle_concepto,
                    total = :total,
                    iva_pct = :iva_pct,
                    validez = :validez,
                    forma_pago = :forma_pago,
                    estado = :estado,
                    id_viaje_asociado = :id_viaje,
                    observaciones = :observaciones,
                    items_json = :items_json,
                    updated_at = NOW()
                WHERE id_presupuesto = :id
            """), {
                'id': pid_clean, 'cliente': cliente_val, 'cuit': cuit_val,
                'tipo_servicio': tipo_servicio, 'detalle_concepto': detalle_summary,
                'total': total, 'iva_pct': iva_pct, 'validez': validez_val,
                'forma_pago': forma_pago_val, 'estado': estado_val,
                'id_viaje': viaje_val, 'observaciones': obs_val, 'items_json': items_json
            })
            return {"status": "success", "id": pid_clean}

        return self._run_tx("update_presupuesto", _tx)

    def delete_presupuesto(self, p_id):
        p_id_clean = str(p_id or '').strip()

        def _tx(conn):
            p_res = conn.execute(
                text("SELECT id_viaje_asociado FROM presupuestos WHERE id_presupuesto = :pid FOR UPDATE"),
                {'pid': p_id_clean}
            ).fetchone()
            if not p_res:
                return {"status": "error", "message": f"Presupuesto {p_id_clean} no encontrado."}

            assoc_viaje_id = str(p_res[0] or '').strip()
            if assoc_viaje_id:
                v_res = conn.execute(
                    text("SELECT id_ingreso_factura FROM viajes WHERE id_viaje = :vid"),
                    {'vid': assoc_viaje_id}
                ).fetchone()
                id_ingreso = str(v_res[0] or '').strip() if v_res else ''
                if id_ingreso.startswith('ING-'):
                    return {
                        "status": "error",
                        "message": f"No se puede eliminar el presupuesto {p_id_clean}: su viaje {assoc_viaje_id} ya tiene la factura {id_ingreso} asociada. Primero debe eliminar dicha factura desde Facturación."
                    }
                conn.execute(text("DELETE FROM viajes WHERE id_viaje = :vid"), {'vid': assoc_viaje_id})

            conn.execute(text("DELETE FROM presupuestos WHERE id_presupuesto = :pid"), {'pid': p_id_clean})
            return {"status": "success", "id": p_id_clean, "message": f"Presupuesto {p_id_clean} eliminado correctamente."}

        return self._run_tx("delete_presupuesto", _tx)

    def delete_viaje(self, viaje_id):
        viaje_id_clean = str(viaje_id or '').strip()

        def _tx(conn):
            v_res = conn.execute(
                text("SELECT id_ingreso_factura FROM viajes WHERE id_viaje = :vid FOR UPDATE"),
                {'vid': viaje_id_clean}
            ).fetchone()
            if not v_res:
                return {"status": "error", "message": f"Viaje {viaje_id_clean} no encontrado."}
            id_ingreso = str(v_res[0] or '').strip()
            if id_ingreso.startswith('ING-'):
                return {
                    "status": "error",
                    "message": f"El viaje {viaje_id_clean} tiene la factura {id_ingreso} asociada. Para eliminarlo, primero elimine dicha factura desde la sección Facturación."
                }
            conn.execute(text("""
                UPDATE presupuestos
                SET estado = 'Pendiente', id_viaje_asociado = NULL, updated_at = NOW()
                WHERE id_viaje_asociado = :vid
            """), {'vid': viaje_id_clean})
            conn.execute(text("DELETE FROM viajes WHERE id_viaje = :vid"), {'vid': viaje_id_clean})
            return {"status": "success", "id": viaje_id_clean, "message": f"Viaje {viaje_id_clean} eliminado correctamente."}

        return self._run_tx("delete_viaje", _tx)

    def _save_pdf_file(self, p_id, status_label):
        """Generates and saves the final official PDF to the Drive folder upon APROBADO or RECHAZADO."""
        try:
            from pdf_generator import generate_presupuesto_pdf
            headers, rows = self.get_presupuestos()
            target = None
            for r in rows:
                if str(r.get('ID presupuesto', '')).strip() == str(p_id).strip():
                    target = r
                    break
            if not target:
                return None

            pdata = {
                "id": p_id,
                "fecha": target.get('Fecha', ''),
                "cliente": target.get('Cliente', 'Cliente'),
                "cuit": target.get('CUIT', ''),
                "validez": target.get('Validez', '15 días'),
                "forma_pago": target.get('Forma pago', 'Cuenta Corriente'),
                "detalle": target.get('Detalle/Concepto', 'Servicio Cotizado'),
                "total": float(target.get('Total', 0)),
                "iva_pct": float(target.get('IVA %', 21)),
                "observaciones": target.get('Observaciones', '')
            }

            pdf_bytes = generate_presupuesto_pdf(pdata)
            cliente_sanitized = "".join(c for c in str(pdata['cliente']) if c.isalnum() or c in (' ', '_', '-')).strip().replace(' ', '_')
            filename = f"{p_id}_{cliente_sanitized}_{status_label.upper()}.pdf"
            file_path = os.path.join(PDF_OUTPUT_DIR, filename)

            with open(file_path, 'wb') as f:
                f.write(pdf_bytes)

            return file_path
        except Exception as e:
            print(f"[ERROR PDF PRESUPUESTO] {e}")
            return None

    def aprobar_presupuesto(self, p_id):
        pid_clean = str(p_id or '').strip()

        def _tx(conn):
            row = conn.execute(
                text("SELECT * FROM presupuestos WHERE id_presupuesto = :pid FOR UPDATE"),
                {'pid': pid_clean}
            ).mappings().fetchone()
            if not row:
                return {"status": "error", "message": f"Presupuesto {pid_clean} no encontrado."}

            if str(row.get('estado') or '').strip().lower() == 'aprobado':
                existing_viaje = str(row.get('id_viaje_asociado') or '').strip()
                return {
                    "status": "success",
                    "message": f"El Presupuesto {pid_clean} ya fue Aprobado anteriormente.",
                    "id": pid_clean,
                    "viaje_id": existing_viaje or "OK"
                }

            tipo_srv = str(row.get('tipo_servicio') or 'Transporte')
            tipo_op = "Servicio" if tipo_srv.lower() == 'servicio' else "Viaje"
            prefix = "VIA" if tipo_op == "Viaje" else "SRV"
            viaje_id = self._db().next_id_in_tx(conn, 'viajes', prefix, 'id_viaje')

            items = []
            raw_items = str(row.get('items_json') or '').strip()
            if raw_items.startswith('['):
                try:
                    items = json.loads(raw_items)
                except Exception:
                    items = []

            final_origen = ''
            final_destino = ''
            km_sum = 0.0
            ton_sum = 0.0
            cargas = []
            for it in items:
                if it.get('origen') and not final_origen:
                    final_origen = str(it.get('origen')).strip()
                if it.get('destino') and not final_destino:
                    final_destino = str(it.get('destino')).strip()
                if it.get('ubicacion') and not final_origen:
                    final_origen = str(it.get('ubicacion')).strip()
                    final_destino = str(it.get('ubicacion')).strip()
                try:
                    if it.get('km'): km_sum += float(it.get('km'))
                except Exception:
                    pass
                try:
                    if it.get('toneladas'): ton_sum += float(it.get('toneladas'))
                except Exception:
                    pass
                c_desc = it.get('descripcion') or it.get('subtipo_granel') or it.get('detalle_trabajo')
                if c_desc and c_desc not in cargas:
                    cargas.append(str(c_desc).strip())

            if not final_origen: final_origen = 'POR DEFINIR'
            if not final_destino: final_destino = 'POR DEFINIR'
            carga_text = " // ".join(cargas) if cargas else str(row.get('detalle_concepto') or '')
            total_val = float(row.get('total') or 0)
            today_str = datetime.now().strftime('%Y-%m-%d')

            conn.execute(text("""
                UPDATE presupuestos
                SET estado = 'Aprobado', id_viaje_asociado = :vid, updated_at = NOW()
                WHERE id_presupuesto = :pid
            """), {'vid': viaje_id, 'pid': pid_clean})

            conn.execute(text("""
                INSERT INTO viajes (
                    id_viaje, fecha_salida, chofer, unidad, origen, destino,
                    cliente, actividad, carga, cpe, km_inicial, km_recorridos,
                    toneladas, adelanto, adicionales_json, valor_servicio, estado_facturacion,
                    observaciones, created_at, updated_at
                ) VALUES (
                    :vid, CAST(:fecha AS date), 'POR ASIGNAR', 'POR ASIGNAR', :origen, :destino,
                    :cliente, :actividad, :carga, 'PENDIENTE', 0, :km,
                    :ton, 0, '[]'::jsonb, :valor, 'Pendiente',
                    :obs, NOW(), NOW()
                )
            """), {
                'vid': viaje_id, 'fecha': today_str, 'origen': final_origen, 'destino': final_destino,
                'cliente': row.get('cliente') or '', 'actividad': tipo_srv,
                'carga': f"[PRESUPUESTO APROBADO {pid_clean}] {carga_text}",
                'km': km_sum if km_sum > 0 else None,
                'ton': ton_sum if ton_sum > 0 else None,
                'valor': total_val,
                'obs': f"Presupuesto de origen: {pid_clean}"
            })
            return {"status": "success", "id": pid_clean, "viaje_id": viaje_id, "drive_url": GOOGLE_DRIVE_PRESUPUESTOS_FOLDER_URL}

        res = self._run_tx("aprobar_presupuesto", _tx)
        if res.get("status") == "success" and not res.get("idempotent_replay"):
            res["pdf_path"] = self._save_pdf_file(pid_clean, 'APROBADO')
        return res

    def rechazar_presupuesto(self, p_id):
        pid_clean = str(p_id or '').strip()

        def _tx(conn):
            res = conn.execute(text("""
                UPDATE presupuestos
                SET estado = 'Rechazado', updated_at = NOW()
                WHERE id_presupuesto = :pid
            """), {'pid': pid_clean})
            if res.rowcount == 0:
                return {"status": "error", "message": f"Presupuesto {pid_clean} no encontrado."}
            return {"status": "success", "id": pid_clean, "drive_url": GOOGLE_DRIVE_PRESUPUESTOS_FOLDER_URL}

        res = self._run_tx("rechazar_presupuesto", _tx)
        if res.get("status") == "success" and not res.get("idempotent_replay"):
            res["pdf_path"] = self._save_pdf_file(pid_clean, 'RECHAZADO')
        return res

    def add_viaje(self, vdata):
        tipo_op = vdata.get('tipo_operacion', 'Viaje')
        prefix = "VIA" if tipo_op == "Viaje" else "SRV"
        fecha_salida = sanitize_date_str(vdata.get('fecha_salida'))
        chofer = str(vdata.get('chofer') or 'POR ASIGNAR').strip()
        unidad_raw = str(vdata.get('unidad') or '').strip()
        if unidad_raw and unidad_raw.upper() != 'POR ASIGNAR':
            unidad = unidad_raw
        else:
            unidad = 'Sin Unidad' if (chofer and chofer != 'POR ASIGNAR') else 'POR ASIGNAR'
        cliente = str(vdata.get('cliente') or '').strip()
        origen = str(vdata.get('origen') or vdata.get('ubicacion') or 'POR DEFINIR').strip()
        destino = str(vdata.get('destino') or vdata.get('ubicacion') or origen or 'POR DEFINIR').strip()
        carga = str(vdata.get('tipo_carga') or vdata.get('carga') or vdata.get('detalle_trabajo') or '').strip()
        remito = str(vdata.get('remito') or vdata.get('nro_remito') or '').strip()
        cpe = str(vdata.get('cpe') or 'PENDIENTE').strip()
        valor_servicio = self._to_float(vdata.get('valor_servicio', 0))

        if vdata.get('km_totales'):
            km_or_hs = f"{vdata['km_totales']} km"
        elif vdata.get('horas_trabajo'):
            km_or_hs = f"{vdata['horas_trabajo']} hs"
        elif vdata.get('km_recorridos'):
            km_or_hs = str(vdata.get('km_recorridos'))
        elif vdata.get('km_hs'):
            km_or_hs = str(vdata.get('km_hs'))
        else:
            km_or_hs = 'ASIGNADO'

        actividad = str(vdata.get('actividad') or tipo_op).strip()
        obs = str(vdata.get('observaciones') or '').strip()
        km_numeric = None
        km_digits = re.findall(r'[\d\.]+', km_or_hs.replace(',', '.'))
        if km_digits:
            try:
                km_numeric = float(km_digits[0])
            except Exception:
                km_numeric = None

        def _tx(conn):
            viaje_id = self._db().next_id_in_tx(conn, 'viajes', prefix, 'id_viaje')
            conn.execute(text("""
                INSERT INTO viajes (
                    id_viaje, fecha_salida, chofer, unidad, origen, destino,
                    cliente, actividad, carga, nro_remito, cpe,
                    km_inicial, km_recorridos, km_hs_texto, adelanto, adicionales_json, valor_servicio,
                    estado_facturacion, observaciones, created_at, updated_at
                ) VALUES (
                    :vid, CAST(:fecha AS date), :chofer, :unidad, :origen, :destino,
                    :cliente, :actividad, :carga, :remito, :cpe,
                    0, :km, :km_txt, 0, '[]'::jsonb, :valor,
                    'Pendiente', :obs, NOW(), NOW()
                )
            """), {
                'vid': viaje_id, 'fecha': fecha_salida, 'chofer': chofer, 'unidad': unidad,
                'origen': origen, 'destino': destino, 'cliente': cliente, 'actividad': actividad,
                'carga': carga, 'remito': remito, 'cpe': cpe, 'km': km_numeric, 'km_txt': km_or_hs,
                'valor': valor_servicio, 'obs': obs
            })
            return {"status": "success", "id": viaje_id, "message": f"Viaje {viaje_id} creado exitosamente."}

        return self._run_tx("add_viaje", _tx)

    def update_viaje(self, v_id, vdata):
        vid_clean = str(v_id or '').strip()
        chofer = str(vdata.get('chofer', '')).strip()
        unidad = str(vdata.get('unidad', '')).strip()
        if not unidad and chofer and chofer != 'POR ASIGNAR':
            unidad = 'Sin Unidad'
        origen = str(vdata.get('origen') or vdata.get('ubicacion') or '').strip()
        destino = str(vdata.get('destino') or vdata.get('ubicacion') or '').strip()
        cliente = str(vdata.get('cliente', '')).strip()
        carga = str(vdata.get('tipo_carga') or vdata.get('carga') or vdata.get('detalle_trabajo') or '').strip()
        km = str(vdata.get('km_totales', '')).strip()
        hs = str(vdata.get('horas_trabajo', '')).strip()

        km_txt = None
        if km and km != '0':
            km_txt = f"{km} km" if not km.endswith('km') else km
        elif hs and hs != '0':
            km_txt = f"{hs} hs" if not hs.endswith('hs') else hs
        elif chofer and chofer != 'POR ASIGNAR':
            km_txt = 'COMPLETADO'

        km_num = None
        if km and km != '0':
            m_km = re.findall(r'[\d\.]+', km.replace(',', '.'))
            if m_km:
                try:
                    km_num = float(m_km[0])
                except Exception:
                    km_num = None

        ton_val = None
        if vdata.get('toneladas') is not None and str(vdata.get('toneladas')).strip() != '':
            ton_val = self._to_float(vdata.get('toneladas'))

        f_sal = self._clean_date(vdata.get('fecha_salida') or vdata.get('fecha'))

        def _tx(conn):
            res = conn.execute(text("""
                UPDATE viajes SET
                    chofer = COALESCE(NULLIF(:chofer, ''), chofer),
                    unidad = COALESCE(NULLIF(:unidad, ''), unidad),
                    origen = COALESCE(NULLIF(:origen, ''), origen),
                    destino = COALESCE(NULLIF(:destino, ''), destino),
                    cliente = COALESCE(NULLIF(:cliente, ''), cliente),
                    carga = COALESCE(NULLIF(:carga, ''), carga),
                    fecha_salida = COALESCE(:fecha_salida, fecha_salida),
                    nro_remito = COALESCE(NULLIF(:remito, ''), nro_remito),
                    cpe = COALESCE(NULLIF(:cpe, ''), cpe),
                    toneladas = COALESCE(:toneladas, toneladas),
                    km_recorridos = COALESCE(:km, km_recorridos),
                    km_hs_texto = COALESCE(NULLIF(:km_txt, ''), km_hs_texto),
                    observaciones = COALESCE(NULLIF(:obs, ''), observaciones),
                    updated_at = NOW()
                WHERE id_viaje = :vid
            """), {
                'vid': vid_clean,
                'chofer': chofer or None,
                'unidad': unidad or None,
                'origen': origen or None,
                'destino': destino or None,
                'cliente': cliente or None,
                'carga': carga or None,
                'fecha_salida': f_sal,
                'remito': str(vdata.get('remito') or '').strip() or None,
                'cpe': str(vdata.get('cpe') or '').strip() or None,
                'toneladas': ton_val,
                'km': km_num,
                'km_txt': km_txt,
                'obs': str(vdata.get('observaciones') or '').strip() or None
            })
            if res.rowcount == 0:
                return {"status": "error", "message": f"Registro {vid_clean} no encontrado."}
            return {"status": "success", "id": vid_clean}

        return self._run_tx("update_viaje", _tx)

    def get_viaje_by_id(self, v_id):
        """Retrieves single trip/service row dictionary by ID (100% Supabase)."""
        headers, rows = self.get_sheet_data('VIAJES')
        for r in rows:
            if str(r.get('ID viaje', '')).strip() == str(v_id).strip():
                return r
        return None

    def finalizar_viaje(self, v_id):
        """Marks operational trip/service as FINALIZADO and pushes to INGRESOS atomically in Supabase."""
        v_id_clean = str(v_id or '').strip()
        summary = self.get_viaje_facturacion_summary(v_id_clean)
        if not summary:
            return {"status": "error", "message": f"Registro {v_id_clean} no encontrado."}

        def _tx(conn):
            v_res = conn.execute(
                text("SELECT * FROM viajes WHERE id_viaje = :vid FOR UPDATE"),
                {'vid': v_id_clean}
            ).mappings().fetchone()
            if not v_res:
                return {"status": "error", "message": f"Registro {v_id_clean} no encontrado."}

            neto = float(summary.get('subtotal_neto', 0))
            iva_pct = float(summary.get('iva_pct', 21.0))
            iva_amt = neto * (iva_pct / 100.0)
            total = neto + iva_amt
            cliente = summary.get('cliente') or v_res.get('cliente') or 'Cliente'
            cuit_val = str(summary.get('cuit') or '').strip() or None
            tot_adelantos = float(summary.get('tot_adelantos', 0))
            saldo_pendiente = max(0.0, total - tot_adelantos)

            ingreso_id = str(v_res.get('id_ingreso_factura') or '').strip()
            if ingreso_id.startswith('ING-'):
                chk = conn.execute(text("SELECT observaciones FROM ingresos WHERE id_ingreso = :iid"), {'iid': ingreso_id}).fetchone()
                if not chk:
                    ingreso_id = ''
                else:
                    chk_obs = str(chk[0] or '')
                    if f"Operación origen: {v_id_clean}" not in chk_obs and "Operación origen: VIA-" in chk_obs:
                        ingreso_id = ''

            if not ingreso_id.startswith('ING-'):
                existing_ing = conn.execute(text("""
                    SELECT id_ingreso FROM ingresos
                    WHERE observaciones LIKE :obs_pattern
                    ORDER BY id_ingreso DESC LIMIT 1
                """), {'obs_pattern': f'%Operación origen: {v_id_clean}%'}).fetchone()
                if existing_ing:
                    ingreso_id = existing_ing[0]

            if not ingreso_id or not ingreso_id.startswith('ING-'):
                ingreso_id = self._db().next_id_in_tx(conn, 'ingresos', 'ING', 'id_ingreso')

            obs_ingreso = f"Operación origen: {v_id_clean}"
            if tot_adelantos > 0:
                obs_ingreso += f" | Señas/Adelantos cobrados previamente: ${tot_adelantos:,.2f}"
            if summary.get('adicionales'):
                extra_descs = [f"{a.get('concepto')} (${float(a.get('monto', 0)):,.2f})" for a in summary['adicionales']]
                obs_ingreso += f" | Incluye Extras: {'; '.join(extra_descs)}"

            cur_km_txt = str(v_res.get('km_hs_texto') or v_res.get('km_recorridos') or 'COMPLETADO').replace('(FINALIZADO)', '').strip()
            final_km_txt = f"{cur_km_txt} (FINALIZADO)".strip()

            conn.execute(text("""
                UPDATE viajes SET
                    estado_facturacion = 'En Facturación',
                    id_ingreso_factura = :ing_id,
                    km_hs_texto = :km_txt,
                    updated_at = NOW()
                WHERE id_viaje = :vid
            """), {'ing_id': ingreso_id, 'km_txt': final_km_txt, 'vid': v_id_clean})

            conn.execute(text("""
                INSERT INTO ingresos (
                    id_ingreso, fecha_emision, tipo_comprobante, punto_venta,
                    nro_factura_arca, cliente, cuit_cuil, actividad, chofer, unidad,
                    neto, iva_pct, iva, total, estado_cobro, importe_cobrado,
                    saldo, observaciones, created_at, updated_at
                ) VALUES (
                    :id_ingreso, CAST(:fecha_emision AS date), :tipo_comprobante, :punto_venta,
                    :nro_factura_arca, :cliente, :cuit_cuil, :actividad, :chofer, :unidad,
                    :neto, :iva_pct, :iva, :total, :estado_cobro, :importe_cobrado,
                    :saldo, :observaciones, NOW(), NOW()
                )
                ON CONFLICT (id_ingreso) DO UPDATE SET
                    cliente = EXCLUDED.cliente,
                    cuit_cuil = EXCLUDED.cuit_cuil,
                    actividad = EXCLUDED.actividad,
                    chofer = EXCLUDED.chofer,
                    unidad = EXCLUDED.unidad,
                    neto = EXCLUDED.neto,
                    iva_pct = EXCLUDED.iva_pct,
                    iva = EXCLUDED.iva,
                    total = EXCLUDED.total,
                    saldo = GREATEST(0.0, EXCLUDED.total - COALESCE(ingresos.importe_cobrado, 0.0) - :tot_adel),
                    observaciones = EXCLUDED.observaciones,
                    updated_at = NOW()
            """), {
                'id_ingreso': ingreso_id,
                'fecha_emision': datetime.now().strftime('%Y-%m-%d'),
                'tipo_comprobante': 'Factura A',
                'punto_venta': '0001',
                'nro_factura_arca': 'PENDIENTE DE FACTURA',
                'cliente': cliente,
                'cuit_cuil': cuit_val,
                'actividad': str(v_res.get('actividad') or 'Viaje').strip(),
                'chofer': str(v_res.get('chofer') or '').strip(),
                'unidad': str(v_res.get('unidad') or '').strip(),
                'neto': neto,
                'iva_pct': iva_pct,
                'iva': iva_amt,
                'total': total,
                'estado_cobro': 'PENDIENTE DE FACTURA',
                'importe_cobrado': 0.0,
                'saldo': saldo_pendiente,
                'tot_adel': tot_adelantos,
                'observaciones': obs_ingreso
            })

            return {"status": "success", "id": v_id_clean, "ingreso_id": ingreso_id}

        return self._run_tx("finalizar_viaje", _tx)

    def _normalize_invoice_items(self, raw_items, fallback_actividad='Facturación Directa', fallback_neto=0.0):
        """Normalizes line items for Direct Invoices and Invoice Editing (supports Viaje, Servicio, General)."""
        if isinstance(raw_items, str):
            try:
                raw_items = json.loads(raw_items)
            except Exception:
                raw_items = []
        if not isinstance(raw_items, list):
            raw_items = []

        normalized = []
        for idx, it in enumerate(raw_items):
            if not isinstance(it, dict):
                continue
            raw_tipo = str(it.get('tipo') or 'General').strip()
            t_low = raw_tipo.lower()
            if t_low == 'viaje':
                tipo_norm = 'Viaje'
            elif t_low == 'servicio':
                tipo_norm = 'Servicio'
            else:
                tipo_norm = 'General'

            actividad = str(it.get('actividad') or '').strip()
            descripcion = str(it.get('descripcion') or it.get('detalle') or it.get('detalle_trabajo') or '').strip()
            if not actividad and descripcion:
                actividad = descripcion
            if not descripcion and actividad:
                descripcion = actividad

            neto_item = round(self._to_float(it.get('neto') if it.get('neto') is not None else it.get('importe')), 2)
            gen_op_raw = it.get('generar_operacion')
            gen_op = bool(gen_op_raw) if gen_op_raw is not None else (tipo_norm in ('Viaje', 'Servicio'))

            entry = {
                'tipo': tipo_norm,
                'actividad': actividad,
                'descripcion': descripcion,
                'neto': neto_item,
                'generar_operacion': gen_op,
                'subtipo_granel': str(it.get('subtipo_granel') or '').strip(),
                'toneladas': str(it.get('toneladas') or '').strip(),
                'km': str(it.get('km') or it.get('km_hs') or '').strip(),
                'horas': str(it.get('horas') or '').strip(),
                'origen': str(it.get('origen') or '').strip(),
                'destino': str(it.get('destino') or '').strip(),
                'ubicacion': str(it.get('ubicacion') or '').strip(),
                'detalle_trabajo': str(it.get('detalle_trabajo') or '').strip(),
                'chofer': str(it.get('chofer') or '').strip(),
                'unidad': str(it.get('unidad') or '').strip(),
                'remito': str(it.get('remito') or it.get('nro_remito') or '').strip(),
                'cpe': str(it.get('cpe') or '').strip(),
                'id_viaje': str(it.get('id_viaje') or '').strip(),
            }
            normalized.append(entry)

        if not normalized and fallback_neto and float(fallback_neto) > 0:
            act_txt = str(fallback_actividad or 'Facturación Directa').strip()
            normalized = [{
                'tipo': 'General',
                'actividad': act_txt,
                'descripcion': act_txt,
                'neto': round(float(fallback_neto), 2),
                'generar_operacion': False,
                'subtipo_granel': '', 'toneladas': '', 'km': '', 'horas': '',
                'origen': '', 'destino': '', 'ubicacion': '', 'detalle_trabajo': '',
                'chofer': '', 'unidad': '', 'remito': '', 'cpe': '', 'id_viaje': ''
            }]

        return normalized

    @staticmethod
    def _build_actividad_summary(items, fallback='Facturación Directa'):
        if not items:
            return str(fallback or 'Facturación Directa').strip()
        if len(items) == 1:
            it = items[0]
            return (it.get('descripcion') or it.get('actividad') or fallback or 'Facturación Directa').strip()
        parts = []
        for it in items:
            lbl = (it.get('descripcion') or it.get('actividad') or '').strip()
            if lbl:
                parts.append(lbl[:60])
        joined = " / ".join(parts)
        summary = f"Multi-Actividad ({len(items)} ítems): {joined}" if joined else f"Multi-Actividad ({len(items)} ítems)"
        return summary[:400]

    def _invoice_has_payments_in_tx(self, conn, i_id_clean, row):
        """Returns (has_payments: bool, reason: str) checking ALL cobro/imputación/cheque/compensación sources."""
        imp_cob = round(self._to_float(row.get('importe_cobrado')), 2)
        if imp_cob > 0.01:
            return True, f"Tiene importe cobrado registrado (${imp_cob:,.2f})."

        m_comp = round(self._to_float(row.get('monto_compensado')), 2)
        if m_comp > 0.01:
            return True, f"Tiene compensación de cuenta corriente registrada (${m_comp:,.2f})."

        st = str(row.get('estado_cobro') or '').strip().upper()
        if 'COBRADO' in st or 'PARCIAL' in st:
            return True, f"Estado de cobro actual: {row.get('estado_cobro')}."

        id_ac = str(row.get('id_acuerdo') or '').strip().upper()
        if id_ac.startswith('REC-'):
            return True, f"Tiene recibo de cobro asociado ({id_ac})."

        chq_cnt = conn.execute(
            text("SELECT COUNT(*) FROM cheques WHERE id_ingreso_origen = :iid"),
            {'iid': i_id_clean}
        ).scalar() or 0
        if chq_cnt > 0:
            return True, "Tiene cheques de cobro asociados."

        cc_cnt = conn.execute(
            text("""
                SELECT COUNT(*) FROM cuentas_corrientes
                WHERE referencia_id = :iid
                  AND (
                      COALESCE(haber, 0) > 0.01
                      OR LOWER(COALESCE(tipo_comprobante, '')) LIKE '%pago%'
                      OR LOWER(COALESCE(tipo_comprobante, '')) LIKE '%cobro%'
                      OR LOWER(COALESCE(tipo_comprobante, '')) LIKE '%saldo a favor%'
                      OR LOWER(COALESCE(tipo_comprobante, '')) LIKE '%compensaci%'
                  )
            """),
            {'iid': i_id_clean}
        ).scalar() or 0
        if cc_cnt > 0:
            return True, "Tiene cobros o imputaciones registradas en Cuenta Corriente."

        comp_cnt = conn.execute(
            text("SELECT COUNT(*) FROM compensaciones_cc WHERE id_ingreso = :iid AND COALESCE(estado, 'Activa') = 'Activa'"),
            {'iid': i_id_clean}
        ).scalar() or 0
        if comp_cnt > 0:
            return True, "Tiene compensaciones activas registradas."

        return False, ""

    def add_ingreso_factura(self, idata):
        """Creates a new ARCA invoice / income atomically in Supabase (supporting multi-item activities and creating linked Viajes & Servicios)."""
        nro = str(idata.get('nro_factura', '')).strip().upper()
        tipo = str(idata.get('tipo_comprobante', '')).strip() or 'Factura A'
        cliente = str(idata.get('cliente', '')).strip()
        fecha_emision = sanitize_date_str(idata.get('fecha_emision'))
        obs_input = str(idata.get('observaciones', '')).strip()
        chofer_top = str(idata.get('chofer', '')).strip()
        unidad_top = str(idata.get('unidad', '')).strip()
        crear_viaje = bool(idata.get('crear_viaje', False))

        if not cliente:
            return {"status": "error", "message": "El cliente es obligatorio."}
        if not fecha_emision:
            return {"status": "error", "message": "La fecha de emisión es obligatoria."}

        is_no_fiscal = (nro == 'COMPROBANTE-INTERNO' or 'No Fiscal' in tipo or 'Sin Factura' in tipo)
        if not is_no_fiscal and not nro:
            return {"status": "error", "message": "El número de factura es obligatorio para comprobantes fiscales."}

        has_items_payload = isinstance(idata.get('items'), list) and len(idata.get('items')) > 0
        if has_items_payload:
            items = self._normalize_invoice_items(idata.get('items'))
            if not items:
                return {"status": "error", "message": "Debe cargar al menos un renglón de actividad o concepto."}
            for idx, it in enumerate(items, start=1):
                if not (it.get('descripcion') or it.get('actividad')):
                    return {"status": "error", "message": f"El renglón #{idx} debe tener descripción o actividad."}
                if self._to_float(it.get('neto')) <= 0:
                    return {"status": "error", "message": f"El importe del renglón #{idx} debe ser mayor a $0."}
            neto_val = round(sum(self._to_float(it.get('neto')) for it in items), 2)
            actividad = self._build_actividad_summary(items, fallback=idata.get('actividad') or 'Facturación Directa')
        else:
            actividad = str(idata.get('actividad', '')).strip() or 'Facturación Directa'
            neto_val = round(self._to_float(idata.get('neto')), 2)
            items = self._normalize_invoice_items([], fallback_actividad=actividad, fallback_neto=neto_val)
            if crear_viaje and items:
                explicit_tipo = str(idata.get('tipo_operacion') or '').strip()
                if explicit_tipo in ('Viaje', 'Servicio'):
                    items[0]['tipo'] = explicit_tipo
                else:
                    # Only classify as Servicio if explicitly not a transport ARCA code
                    act_low = actividad.lower()
                    is_transport_code = any(k in act_low for k in ('492229', '492290', '521010', 'transporte', 'flete', 'cereal', 'granel'))
                    items[0]['tipo'] = 'Servicio' if (('servicio' in act_low or 'alquiler' in act_low or 'mecanica' in act_low or 'mecánica' in act_low) and not is_transport_code) else 'Viaje'
                items[0]['generar_operacion'] = True
                items[0]['chofer'] = chofer_top
                items[0]['unidad'] = unidad_top
                items[0]['origen'] = str(idata.get('origen', '')).strip()
                items[0]['destino'] = str(idata.get('destino', '')).strip()
                items[0]['remito'] = str(idata.get('remito', '')).strip()
                items[0]['cpe'] = str(idata.get('cpe', '')).strip()
                items[0]['km'] = str(idata.get('km_hs', '')).strip()
                if idata.get('carga'):
                    items[0]['descripcion'] = str(idata.get('carga')).strip()

        if neto_val <= 0:
            return {"status": "error", "message": "El importe neto de la factura debe ser mayor a $0."}

        raw_iva_pct = idata.get('iva_pct')
        has_explicit_iva_pct = raw_iva_pct is not None and str(raw_iva_pct).strip() != ''
        pct_val = float(raw_iva_pct) if has_explicit_iva_pct else 21.0
        explicit_zero_iva = (
            bool(idata.get('sin_iva_explicito'))
            if 'sin_iva_explicito' in idata
            else (has_explicit_iva_pct and pct_val == 0.0)
        )
        if explicit_zero_iva and pct_val == 0.0:
            iva_amt = 0.0
            total_val = round(neto_val, 2)
        elif not has_items_payload and idata.get('total') and float(idata['total']) > 0:
            total_val = round(float(idata['total']), 2)
            iva_amt = round(total_val - neto_val, 2)
        else:
            iva_amt = round(neto_val * (pct_val / 100.0), 2)
            total_val = round(neto_val + iva_amt, 2)

        punto_venta = '0001'
        if '-' in nro and nro != 'COMPROBANTE-INTERNO':
            pv_part = nro.split('-')[0].strip()
            if pv_part:
                punto_venta = pv_part.zfill(4)

        ya_cobrado = bool(idata.get('ya_cobrado', False)) or str(idata.get('estado_cobro', '')).upper() in ['COBRADO', 'YA COBRADA']

        def _tx(conn):
            ingreso_id = self._db().next_id_in_tx(conn, 'ingresos', 'ING', 'id_ingreso')

            cuit = str(idata.get('cuit_cuil', '')).strip() or None
            if not cuit and cliente:
                res_c = conn.execute(
                    text("SELECT cuit_cuil FROM clientes WHERE LOWER(TRIM(razon_social)) = LOWER(TRIM(:cli)) LIMIT 1"),
                    {'cli': cliente}
                ).fetchone()
                if res_c and res_c[0]:
                    cuit = res_c[0]

            nro_eff = nro
            if ya_cobrado:
                est_cobro = 'COBRADO'
                imp_cobrado = total_val
                saldo_val = 0.0
                fecha_cobro = sanitize_date_str(idata.get('fecha_cobro')) if idata.get('fecha_cobro') else fecha_emision
                medio_cuenta = str(idata.get('medio_cobro', '')).strip() or 'Banco Córdoba'
                impacta_tesoreria = bool(idata.get('impacta_tesoreria', False))
                medio_cobro = medio_cuenta if impacta_tesoreria else f"Cobro Histórico (Pre-saldo) - {medio_cuenta}"
                recibo_id = self._db().next_id_in_tx(conn, 'ingresos', 'REC', 'id_acuerdo')
            else:
                if is_no_fiscal:
                    est_cobro = 'PENDIENTE MEDIO DE PAGO'
                    nro_eff = 'COMPROBANTE-INTERNO'
                else:
                    est_cobro = 'Pendiente de Cobro' if (nro_eff and 'PENDIENTE' not in nro_eff) else 'PENDIENTE DE FACTURA'
                imp_cobrado = 0.0
                saldo_val = total_val
                fecha_cobro = None
                medio_cobro = None
                recibo_id = None

            obs_final = obs_input or 'Factura creada directamente'
            created_viaje_ids = []
            choferes_usados = []
            unidades_usadas = []

            # Determine which items should generate operational VIA-/SRV- rows
            any_item_flagged = any(it.get('generar_operacion') for it in items)
            should_generate_ops = crear_viaje or (has_items_payload and any_item_flagged)

            if should_generate_ops:
                for it in items:
                    item_gen = bool(it.get('generar_operacion')) if has_items_payload else crear_viaje
                    if not item_gen:
                        continue
                    item_tipo = it.get('tipo') if it.get('tipo') in ('Viaje', 'Servicio') else 'Viaje'
                    prefix_v = "SRV" if item_tipo == 'Servicio' else "VIA"
                    vid = self._db().next_id_in_tx(conn, 'viajes', prefix_v, 'id_viaje')
                    it['id_viaje'] = vid
                    created_viaje_ids.append(vid)

                    chofer_item = (it.get('chofer') or chofer_top or '').strip()
                    chofer_v = chofer_item or 'POR ASIGNAR'
                    unidad_raw = (it.get('unidad') or unidad_top or '').strip()
                    if unidad_raw and unidad_raw.upper() not in ('POR ASIGNAR', 'SIN UNIDAD'):
                        unidad_v = unidad_raw
                    else:
                        unidad_v = 'Sin Unidad' if (chofer_v and chofer_v != 'POR ASIGNAR') else 'POR ASIGNAR'

                    if chofer_v != 'POR ASIGNAR' and chofer_v not in choferes_usados:
                        choferes_usados.append(chofer_v)
                    if unidad_v not in ('POR ASIGNAR', '') and unidad_v not in unidades_usadas:
                        unidades_usadas.append(unidad_v)

                    act_item = it.get('actividad') or it.get('descripcion') or actividad
                    if item_tipo == 'Servicio':
                        ubic = it.get('ubicacion') or it.get('origen') or 'En Obra / Taller'
                        origen_v = ubic
                        destino_v = it.get('destino') or ubic
                        det_trab = it.get('detalle_trabajo') or it.get('descripcion') or act_item
                        carga_v = det_trab
                        horas_raw = str(it.get('horas') or it.get('km') or '').replace('(FINALIZADO)', '').strip()
                        km_txt_v = f"{horas_raw} hs (FINALIZADO)" if (horas_raw and 'hs' not in horas_raw.lower() and 'h' not in horas_raw.lower()) else (f"{horas_raw} (FINALIZADO)" if horas_raw else 'COMPLETADO (FINALIZADO)')
                        km_num = None
                        if horas_raw:
                            m_num = re.findall(r'[\d\.]+', horas_raw.replace(',', '.'))
                            if m_num:
                                try:
                                    km_num = float(m_num[0])
                                except Exception:
                                    km_num = None
                        ton_num = None
                    else:
                        origen_v = it.get('origen') or 'POR DEFINIR'
                        destino_v = it.get('destino') or 'POR DEFINIR'
                        subtipo = it.get('subtipo_granel') or ''
                        desc_item = it.get('descripcion') or act_item
                        if subtipo and subtipo.lower() not in desc_item.lower():
                            carga_v = f"{subtipo} - {desc_item}"
                        else:
                            carga_v = desc_item
                        km_raw = str(it.get('km') or '').replace('(FINALIZADO)', '').strip()
                        km_txt_v = f"{km_raw} (FINALIZADO)" if km_raw else 'COMPLETADO (FINALIZADO)'
                        km_num = None
                        if km_raw:
                            m_num = re.findall(r'[\d\.]+', km_raw.replace(',', '.'))
                            if m_num:
                                try:
                                    km_num = float(m_num[0])
                                except Exception:
                                    km_num = None
                        ton_raw = str(it.get('toneladas') or '').strip()
                        ton_num = None
                        if ton_raw:
                            try:
                                ton_num = float(ton_raw.replace(',', '.'))
                            except Exception:
                                ton_num = None

                    valor_item = round(self._to_float(it.get('neto')), 2)
                    conn.execute(text("""
                        INSERT INTO viajes (
                            id_viaje, fecha_salida, chofer, unidad, origen, destino,
                            cliente, actividad, carga, nro_remito, cpe,
                            km_inicial, km_recorridos, km_hs_texto, toneladas,
                            adelanto, adicionales_json, valor_servicio,
                            estado_facturacion, id_ingreso_factura, observaciones,
                            created_at, updated_at
                        ) VALUES (
                            :vid, CAST(:fecha AS date), :chofer, :unidad, :origen, :destino,
                            :cliente, :actividad, :carga, :remito, :cpe,
                            0, :km, :km_txt, :ton,
                            0, '[]'::jsonb, :valor,
                            'Facturado', :ing_id, :obs_v,
                            NOW(), NOW()
                        )
                    """), {
                        'vid': vid, 'fecha': fecha_emision, 'chofer': chofer_v, 'unidad': unidad_v,
                        'origen': origen_v, 'destino': destino_v, 'cliente': cliente, 'actividad': act_item,
                        'carga': carga_v, 'remito': it.get('remito') or '',
                        'cpe': it.get('cpe') or 'COMPLETADO',
                        'km': km_num, 'km_txt': km_txt_v, 'ton': ton_num,
                        'valor': valor_item, 'ing_id': ingreso_id,
                        'obs_v': f"Factura vinculada: {nro_eff} ({ingreso_id})"
                    })

            if created_viaje_ids:
                obs_final = f"Operación origen: {', '.join(created_viaje_ids)} | {obs_final}".strip(' |')

            chofer_ing = " / ".join(choferes_usados) if choferes_usados else (chofer_top or '')
            if unidades_usadas:
                unidad_ing = " / ".join(unidades_usadas)
            else:
                unidad_ing = unidad_top if (unidad_top and unidad_top.upper() != 'POR ASIGNAR') else ('Sin Unidad' if chofer_ing else '')

            items_json_str = json.dumps(items, ensure_ascii=False)

            conn.execute(text("""
                INSERT INTO ingresos (
                    id_ingreso, fecha_emision, tipo_comprobante, punto_venta,
                    nro_factura_arca, cliente, cuit_cuil, actividad, chofer, unidad,
                    neto, iva_pct, iva, total, estado_cobro, importe_cobrado,
                    saldo, fecha_cobro, medio_cobro, id_acuerdo, observaciones,
                    items_json, monto_compensado,
                    created_at, updated_at
                ) VALUES (
                    :iid, CAST(:fecha AS date), :tipo, :punto_venta,
                    :nro, :cliente, :cuit, :actividad, :chofer, :unidad,
                    :neto, :iva_pct, :iva, :total, :est_cobro, :imp_cobrado,
                    :saldo, CAST(NULLIF(:f_cobro, '') AS date), :medio, :recibo, :obs,
                    CAST(:items_json AS jsonb), 0,
                    NOW(), NOW()
                )
            """), {
                'iid': ingreso_id, 'fecha': fecha_emision, 'tipo': tipo, 'punto_venta': punto_venta,
                'nro': nro_eff, 'cliente': cliente, 'cuit': cuit, 'actividad': actividad,
                'chofer': chofer_ing, 'unidad': unidad_ing, 'neto': neto_val, 'iva_pct': pct_val,
                'iva': iva_amt, 'total': total_val, 'est_cobro': est_cobro, 'imp_cobrado': imp_cobrado,
                'saldo': saldo_val, 'f_cobro': fecha_cobro or '', 'medio': medio_cobro or '',
                'recibo': recibo_id or '', 'obs': obs_final, 'items_json': items_json_str
            })

            return {
                "status": "success",
                "id": ingreso_id,
                "viaje_id": created_viaje_ids[0] if created_viaje_ids else None,
                "viaje_ids": created_viaje_ids,
                "items": items,
                "neto": neto_val,
                "iva_pct": pct_val,
                "iva": iva_amt,
                "total": total_val,
                "saldo": saldo_val,
                "message": f"Factura {nro_eff} ({ingreso_id}) guardada exitosamente."
            }

        return self._run_tx("add_ingreso_factura", _tx)

    def update_ingreso_factura(self, i_id, idata):
        """Updates an unpaid invoice atomically in Supabase. Strictly blocks editing if any cobro/imputación exists."""
        i_id_clean = str(i_id or '').strip()
        if not i_id_clean:
            return {"status": "error", "message": "ID de factura requerido."}

        def _tx(conn):
            curr = conn.execute(
                text("SELECT * FROM ingresos WHERE id_ingreso = :iid FOR UPDATE"),
                {'iid': i_id_clean}
            ).mappings().fetchone()
            if not curr:
                return {"status": "error", "message": f"Factura {i_id_clean} no encontrada."}

            has_pay, pay_reason = self._invoice_has_payments_in_tx(conn, i_id_clean, curr)
            if has_pay:
                return {
                    "status": "error",
                    "error_code": "INVOICE_HAS_PAYMENTS",
                    "message": f"No se puede editar la factura {i_id_clean} porque ya registra cobros o imputaciones ({pay_reason}). La edición queda bloqueada desde el primer cobro."
                }

            cliente_eff = str(idata.get('cliente') if idata.get('cliente') is not None else (curr.get('cliente') or '')).strip()
            if not cliente_eff:
                return {"status": "error", "message": "El cliente es obligatorio."}

            tipo_eff = str(idata.get('tipo_comprobante') if idata.get('tipo_comprobante') is not None else (curr.get('tipo_comprobante') or 'Factura A')).strip()
            raw_nro = idata.get('nro_factura') if 'nro_factura' in idata else curr.get('nro_factura_arca')
            nro_eff = str(raw_nro or '').strip().upper()
            is_no_fiscal = (nro_eff == 'COMPROBANTE-INTERNO' or 'No Fiscal' in tipo_eff or 'Sin Factura' in tipo_eff)
            if is_no_fiscal:
                nro_eff = 'COMPROBANTE-INTERNO'
            elif not nro_eff:
                return {"status": "error", "message": "El número de factura ARCA es obligatorio."}

            fecha_in = idata.get('fecha_emision')
            fecha_eff = sanitize_date_str(fecha_in) if fecha_in else (str(curr.get('fecha_emision') or '')[:10])
            if not fecha_eff:
                return {"status": "error", "message": "La fecha de emisión es obligatoria."}

            punto_venta_eff = curr.get('punto_venta') or '0001'
            if '-' in nro_eff and nro_eff != 'COMPROBANTE-INTERNO':
                pv_part = nro_eff.split('-')[0].strip()
                if pv_part:
                    punto_venta_eff = pv_part.zfill(4)

            cuit_eff = curr.get('cuit_cuil')
            if cliente_eff.lower() != str(curr.get('cliente') or '').strip().lower() or not cuit_eff:
                res_c = conn.execute(
                    text("SELECT cuit_cuil FROM clientes WHERE LOWER(TRIM(razon_social)) = LOWER(TRIM(:cli)) LIMIT 1"),
                    {'cli': cliente_eff}
                ).fetchone()
                if res_c and res_c[0]:
                    cuit_eff = res_c[0]

            # Line items & Neto
            has_items_payload = isinstance(idata.get('items'), list) and len(idata.get('items')) > 0
            existing_items = curr.get('items_json')
            if isinstance(existing_items, str):
                try:
                    existing_items = json.loads(existing_items)
                except Exception:
                    existing_items = []
            if not isinstance(existing_items, list):
                existing_items = []

            if has_items_payload:
                items = self._normalize_invoice_items(idata.get('items'))
                for idx, it in enumerate(items, start=1):
                    if not (it.get('descripcion') or it.get('actividad')):
                        return {"status": "error", "message": f"El renglón #{idx} debe tener descripción o actividad."}
                    if self._to_float(it.get('neto')) <= 0:
                        return {"status": "error", "message": f"El importe del renglón #{idx} debe ser mayor a $0."}
                neto_val = round(sum(self._to_float(it.get('neto')) for it in items), 2)
                actividad_eff = self._build_actividad_summary(items, fallback=curr.get('actividad') or 'Facturación Directa')
            else:
                if 'neto' in idata and idata.get('neto') is not None and str(idata.get('neto')).strip() != '':
                    neto_val = round(self._to_float(idata.get('neto')), 2)
                else:
                    neto_val = round(self._to_float(curr.get('neto')), 2)
                actividad_eff = str(idata.get('actividad')).strip() if (idata.get('actividad') is not None and str(idata.get('actividad')).strip()) else (curr.get('actividad') or 'Facturación Directa')
                items = existing_items
                if len(items) == 1:
                    items = [dict(items[0], actividad=actividad_eff, descripcion=actividad_eff, neto=neto_val)]

            if neto_val <= 0:
                return {"status": "error", "message": "El importe neto debe ser mayor a $0."}

            # Explicit 0% IVA handling
            raw_iva_pct = idata.get('iva_pct')
            has_explicit_iva_pct = raw_iva_pct is not None and str(raw_iva_pct).strip() != ''
            if has_explicit_iva_pct:
                pct_val = float(raw_iva_pct)
            else:
                curr_pct = curr.get('iva_pct')
                pct_val = float(curr_pct) if curr_pct is not None else 21.0

            explicit_zero_iva = (
                bool(idata.get('sin_iva_explicito'))
                if 'sin_iva_explicito' in idata
                else (pct_val == 0.0)
            )
            if explicit_zero_iva and pct_val == 0.0:
                iva_amt = 0.0
                total_val = round(neto_val, 2)
            else:
                iva_amt = round(neto_val * (pct_val / 100.0), 2)
                total_val = round(neto_val + iva_amt, 2)

            # Preserve PENDIENTE MEDIO DE PAGO if already sent to Ingresos without cobros
            prev_st = str(curr.get('estado_cobro') or '').strip().upper()
            if is_no_fiscal:
                est_cobro = 'PENDIENTE MEDIO DE PAGO'
            elif prev_st == 'PENDIENTE MEDIO DE PAGO':
                est_cobro = 'PENDIENTE MEDIO DE PAGO'
            else:
                est_cobro = 'Pendiente de Cobro' if (nro_eff and 'PENDIENTE' not in nro_eff) else 'PENDIENTE DE FACTURA'

            # Recalculate pending balance accounting for any pre-billing viaje adelanto
            obs_eff = str(idata.get('observaciones')).strip() if ('observaciones' in idata and idata.get('observaciones') is not None) else (curr.get('observaciones') or '')
            saldo_val = round(total_val, 2)
            if obs_eff:
                m_ad = re.search(r'Adelanto:\s*\$?([\d,\.]+)', obs_eff)
                if m_ad:
                    ad_val = self._to_float(m_ad.group(1))
                    if ad_val > 0:
                        saldo_val = round(max(0.0, total_val - ad_val), 2)

            items_json_str = json.dumps(items, ensure_ascii=False)

            conn.execute(text("""
                UPDATE ingresos SET
                    nro_factura_arca = :nro,
                    punto_venta = :pv,
                    tipo_comprobante = :tipo,
                    cliente = :cliente,
                    cuit_cuil = :cuit,
                    actividad = :actividad,
                    fecha_emision = CAST(:fecha AS date),
                    neto = :neto,
                    iva_pct = :iva_pct,
                    iva = :iva,
                    total = :total,
                    saldo = :saldo,
                    estado_cobro = :est_cobro,
                    observaciones = :obs,
                    items_json = CAST(:items_json AS jsonb),
                    updated_at = NOW()
                WHERE id_ingreso = :iid
            """), {
                'iid': i_id_clean,
                'nro': nro_eff,
                'pv': punto_venta_eff,
                'tipo': tipo_eff,
                'cliente': cliente_eff,
                'cuit': cuit_eff,
                'actividad': actividad_eff,
                'fecha': fecha_eff,
                'neto': neto_val,
                'iva_pct': pct_val,
                'iva': iva_amt,
                'total': total_val,
                'saldo': saldo_val,
                'est_cobro': est_cobro,
                'obs': obs_eff,
                'items_json': items_json_str
            })

            # Keep linked viajes factura reference synchronized
            conn.execute(text("""
                UPDATE viajes SET
                    observaciones = CASE
                        WHEN COALESCE(observaciones, '') LIKE 'Factura vinculada:%'
                        THEN :new_obs
                        ELSE observaciones
                    END,
                    updated_at = NOW()
                WHERE id_ingreso_factura = :iid
            """), {'iid': i_id_clean, 'new_obs': f"Factura vinculada: {nro_eff} ({i_id_clean})"})

            return {
                "status": "success",
                "id": i_id_clean,
                "nro_factura": nro_eff,
                "neto": neto_val,
                "iva_pct": pct_val,
                "iva": iva_amt,
                "total": total_val,
                "saldo": saldo_val,
                "estado_cobro": est_cobro,
                "message": f"Factura {nro_eff} ({i_id_clean}) actualizada correctamente."
            }

        return self._run_tx("update_ingreso_factura", _tx)

    def pasar_a_ingresos(self, i_id):
        """Transfers a billed operation from Facturación to Ingresos (state: PENDIENTE MEDIO DE PAGO) in Supabase."""
        i_id_clean = str(i_id or '').strip()

        def _tx(conn):
            res = conn.execute(text("""
                UPDATE ingresos SET
                    estado_cobro = 'PENDIENTE MEDIO DE PAGO',
                    updated_at = NOW()
                WHERE id_ingreso = :iid
            """), {'iid': i_id_clean})
            if res.rowcount == 0:
                return {"status": "error", "message": f"Factura {i_id_clean} no encontrada."}
            return {"status": "success", "id": i_id_clean}

        return self._run_tx("pasar_a_ingresos", _tx)

    @staticmethod
    def _to_float(v, default=0.0):
        if v is None:
            return default
        if isinstance(v, (int, float)):
            return float(v)
        s = str(v).strip().replace('$', '').replace(' ', '')
        if not s:
            return default
        if ',' in s and '.' in s:
            if s.rfind('.') > s.rfind(','):
                s = s.replace(',', '')
            else:
                s = s.replace('.', '').replace(',', '.')
        elif ',' in s:
            s = s.replace(',', '.')
        try:
            return float(s)
        except Exception:
            return default

    @staticmethod
    def _clean_int(val):
        if val is None:
            return None
        s = re.sub(r'\D', '', str(val))
        return int(s) if s else None

    @staticmethod
    def _clean_date(val):
        if not val:
            return None
        s = str(val).strip()
        if not s or s.lower() in ['none', 'null', '-']:
            return None
        try:
            if '-' in s and len(s.split('-')[0]) == 4:
                return s[:10]
            if '/' in s:
                p = s.split('/')
                if len(p) == 3 and len(p[2][:4]) == 4:
                    return f"{p[2][:4]}-{int(p[1]):02d}-{int(p[0]):02d}"
            if '-' in s:
                p = s.split('-')
                if len(p) == 3 and len(p[2][:4]) == 4:
                    return f"{p[2][:4]}-{int(p[1]):02d}-{int(p[0]):02d}"
            return s[:10]
        except Exception:
            return None

    @staticmethod
    def _is_adelanto_entry(r):
        if isinstance(r, dict):
            tipo = str(r.get('Tipo comprobante') or r.get('Tipo') or '').strip().lower()
            conc = str(r.get('Concepto') or r.get('Detalle') or '').strip().lower()
        else:
            tipo = str(getattr(r, 'tipo', '') or '').strip().lower()
            conc = str(getattr(r, 'concepto', '') or '').strip().lower()
        if any(w in tipo for w in ['adelanto', 'seña', 'sena', 'entrega', 'pago a cuenta', 'cobro cc', 'vuelto', 'reintegro']):
            return True
        if any(w in conc for w in ['seña', 'sena', 'adelanto', 'entrega', 'pago a cuenta', 'vuelto', 'reintegro']):
            return True
        return False

    @staticmethod
    def _strip_recibo_prefix(medio_str):
        """Removes leading '[Recibo REC-...]' tag from a payment breakdown string."""
        s = str(medio_str or '').strip()
        return re.sub(r'^\[Recibo\s+REC-[^\]]+\]\s*', '', s, flags=re.IGNORECASE).strip()

    def _extract_recibo_ref(self, row):
        """
        Extracts (recibo_id, has_batch_tag, medio_str) from an ingresos row.
        Supports both Supabase snake_case keys and Spanish Excel headers, plus
        all historical REC- formats (sequential, timestamp, microsecond, row-based).
        """
        id_ac = str(self._get_row_prop(row, ['ID acuerdo', 'id_acuerdo', 'ID recibo', 'Recibo']) or '').strip()
        medio_str = str(self._get_row_prop(row, ['Medios de pago aplicados', 'Medio cobro', 'Medio de cobro', 'Medio de pago', 'Medio', 'Forma de pago']) or '').strip()
        rec_from_col = id_ac if id_ac.upper().startswith('REC-') else ''
        m_tag = re.search(r'\[Recibo\s+(REC-[^\]]+)\]', medio_str, re.IGNORECASE)
        rec_from_medio = m_tag.group(1).strip() if m_tag else ''
        has_batch_tag = bool(rec_from_medio)
        recibo_id = rec_from_medio or rec_from_col
        return recibo_id, has_batch_tag, medio_str

    def _split_chained_medio_parts(self, medio_str):
        """
        Splits a payment string into independent top-level payment events when a
        subsequent partial payment was concatenated with ' + ' (e.g. 'Efectivo: $20k - Caja + [Recibo REC-000002] ...').
        """
        s = str(medio_str or '').strip()
        if not s:
            return []
        if ' + ' not in s:
            return [s]
        raw_chunks = s.split(' + ')
        merged = [raw_chunks[0].strip()]
        for chunk in raw_chunks[1:]:
            c = chunk.strip()
            if not c:
                continue
            if (':' in c) or re.match(r'^\[Recibo\s+REC-', c, re.IGNORECASE) or (' - ' in c):
                merged.append(c)
            else:
                merged[-1] = f"{merged[-1]} + {c}"
        return [m for m in merged if m]

    def _parse_medio_segments(self, medio_str, fallback_total=0.0):
        """
        Parses a single payment breakdown (with or without '|') into structured segments.
        Explicit amounts are separated cleanly from account labels so names with digits (e.g. 'AL2')
        never corrupt parsed numbers.
        """
        clean_s = self._strip_recibo_prefix(medio_str)
        if not clean_s:
            return []

        raw_parts = [p.strip() for p in clean_s.split('|') if p.strip()] if '|' in clean_s else [clean_s]
        segments = []
        for part in raw_parts:
            part_clean = self._strip_recibo_prefix(part)
            match = re.match(r'^(.*?):\s*\$?\s*([\d\.,]+)(?:\s*-\s*(.*))?$', part_clean)
            if match:
                label = match.group(1).strip()
                amt_val = self._to_float(match.group(2).strip())
                account = (match.group(3) or '').strip()
                has_explicit_amt = True
            else:
                if ' - ' in part_clean:
                    p_parts = part_clean.split(' - ', 1)
                    label = p_parts[0].strip()
                    account = p_parts[1].strip()
                else:
                    label = part_clean
                    account = ''
                amt_val = float(fallback_total or 0.0) if len(raw_parts) == 1 else 0.0
                has_explicit_amt = False

            lbl_l = label.lower()
            part_l = part_clean.lower()
            segments.append({
                'label': label,
                'amount': amt_val,
                'has_explicit_amount': has_explicit_amt,
                'account': account,
                'raw': part_clean,
                'is_excedente': 'excedente' in lbl_l,
                'is_saldo_favor': ('saldo a favor' in lbl_l) or ('saldo a favor' in part_l and 'excedente' not in lbl_l),
                'is_retencion': any(k in lbl_l for k in ['retenci', 'retencion', 'retención', 'ganancias', 'iibb', 'suss']),
                'is_cheque': any(k in lbl_l for k in ['cheque', 'echeq', 'e-cheq', 'chq']),
            })
        return segments

    def _extract_imputado_for_recibo(self, row_item, recibo_id):
        """
        Extracts the exact amount imputed to `row_item` by a specific `recibo_id` (e.g. REC-000001),
        even after subsequent partial payments increased the row's cumulative `importe_cobrado`.
        """
        rec_clean = str(recibo_id or '').strip()
        obs = str(self._get_row_prop(row_item, ['Observaciones', 'observaciones']) or '').strip()
        if rec_clean and obs:
            pat = re.compile(
                rf'\[(?:Cobranza\s+M[uú]ltiple|Cobro)\s+{re.escape(rec_clean)}:\s*Imputado\s*\$?\s*([\d\.,]+)',
                re.IGNORECASE
            )
            matches = pat.findall(obs)
            if matches:
                return round(sum(self._to_float(m) for m in matches), 2)

        medio_str = str(self._get_row_prop(row_item, ['Medios de pago aplicados', 'Medio cobro', 'Medio de cobro', 'Medio de pago', 'Medio', 'Forma de pago']) or '').strip()
        if rec_clean and medio_str:
            parts = self._split_chained_medio_parts(medio_str)
            if len(parts) > 1:
                tag_pat = re.compile(rf'^\[Recibo\s+{re.escape(rec_clean)}\]', re.IGNORECASE)
                rec_parts = [p for p in parts if tag_pat.search(p)]
                if rec_parts:
                    seg_sum = 0.0
                    for rp in rec_parts:
                        for seg in self._parse_medio_segments(rp, fallback_total=0.0):
                            if not seg['is_excedente'] and seg['amount'] > 0:
                                seg_sum += seg['amount']
                    if seg_sum > 0:
                        return round(seg_sum, 2)

        return round(self._to_float(self._get_row_prop(row_item, ['Importe cobrado', 'importe_cobrado'])), 2)

    def _extract_fecha_for_recibo(self, row_item, recibo_id):
        """Extracts payment date recorded for a specific recibo_id in observaciones, if available."""
        rec_clean = str(recibo_id or '').strip()
        obs = str(self._get_row_prop(row_item, ['Observaciones', 'observaciones']) or '').strip()
        if rec_clean and obs:
            m = re.search(
                rf'\[(?:Cobranza\s+M[uú]ltiple|Cobro)\s+{re.escape(rec_clean)}:[^\]]*Fecha:\s*(\d{{4}}-\d{{2}}-\d{{2}})',
                obs,
                re.IGNORECASE
            )
            if m:
                return m.group(1)
        return str(self._get_row_prop(row_item, ['Fecha cobro', 'fecha_cobro', 'Fecha emisión', 'fecha_emision']) or datetime.now().strftime('%Y-%m-%d'))

    def _get_entrega_cc_ids(self, rows):
        """Returns upper-cased verifiable CC-... references that exist as 'Entrega CC' rows in ingresos."""
        cc_ids = set()
        for r in (rows or []):
            tipo_c = str(self._get_row_prop(r, ['Tipo comprobante', 'tipo_comprobante', 'Tipo']) or '').strip()
            if tipo_c == 'Entrega CC':
                ref = str(self._get_row_prop(r, ['ID acuerdo', 'id_acuerdo', 'N° factura ARCA', 'nro_factura_arca']) or '').strip().upper()
                if ref.startswith('CC-'):
                    cc_ids.add(ref)
        return cc_ids

    def _extract_cc_imputado_from_row(self, row, verifiable_cc_ids):
        """
        Extracts the verifiable amount on a non-'Entrega CC' invoice row that came from
        one or more 'Entrega CC' rows present in `verifiable_cc_ids`.
        Never guesses by client/date/amount; relies strictly on CC-... references
        ([Pago CC CC-...], [Imputación CC CC-...], or legacy id_acuerdo='CC-...').
        """
        if not verifiable_cc_ids:
            return 0.0, set()
        tipo_c = str(self._get_row_prop(row, ['Tipo comprobante', 'tipo_comprobante', 'Tipo']) or '').strip()
        if tipo_c == 'Entrega CC':
            return 0.0, set()

        m_cob = self._to_float(self._get_row_prop(row, ['Importe cobrado', 'importe_cobrado']))
        st = str(self._get_row_prop(row, ['Estado cobro', 'estado_cobro', 'Estado']) or '').upper()
        if m_cob <= 0 and 'COBRADO' in st:
            m_cob = self._to_float(self._get_row_prop(row, ['Total', 'total', 'Importe total']))
        if m_cob <= 0:
            return 0.0, set()

        medio_str = str(self._get_row_prop(row, ['Medio de cobro', 'Medio cobro', 'medio_cobro']) or '').strip()
        obs_str = str(self._get_row_prop(row, ['Observaciones', 'observaciones']) or '').strip()
        acuerdo_ref = str(self._get_row_prop(row, ['ID acuerdo', 'id_acuerdo']) or '').strip().upper()

        by_cc = {}
        for part in self._split_chained_medio_parts(medio_str):
            m_tag = re.match(r'^\[Pago CC\s+(CC-[^\]]+)\](.*)$', part, re.IGNORECASE)
            if m_tag:
                cc_ref = m_tag.group(1).strip().upper()
                if cc_ref in verifiable_cc_ids:
                    m_amt = re.search(r':\s*\$?\s*([\d\.,]+)', m_tag.group(2))
                    if m_amt:
                        by_cc[cc_ref] = self._to_float(m_amt.group(1))
                    else:
                        by_cc[cc_ref] = by_cc.get(cc_ref, 0.0)

        for m_obs in re.finditer(r'\[Imputaci[óo]n CC\s+(CC-[^:\]]+):\s*\$?\s*([\d\.,]+)', obs_str, re.IGNORECASE):
            cc_ref = m_obs.group(1).strip().upper()
            if cc_ref in verifiable_cc_ids and cc_ref not in by_cc:
                by_cc[cc_ref] = self._to_float(m_obs.group(2))

        if by_cc:
            total_cc = round(min(m_cob, sum(v for v in by_cc.values() if v > 0)), 2)
            return total_cc, set(by_cc.keys())

        # Legacy rows written before [Pago CC CC-...] tagging: id_acuerdo directly stores CC-...
        if acuerdo_ref in verifiable_cc_ids:
            rec_parts = [
                m_p.group(1).strip()
                for p in self._split_chained_medio_parts(medio_str)
                for m_p in [re.match(r'^\[Recibo\s+(REC-[^\]]+)\]', p, re.IGNORECASE)]
                if m_p
            ]
            if not rec_parts:
                return round(m_cob, 2), {acuerdo_ref}
            rec_sum = sum(self._extract_imputado_for_recibo(row, rid) for rid in rec_parts)
            return round(max(0.0, m_cob - rec_sum), 2), {acuerdo_ref}

        return 0.0, set()

    def _get_viaje_adelantos_map(self, rows):
        """
        Maps verifiable operation IDs (VIA-... / SRV-...) to the total collected amount
        already recorded on 'Adelanto / Seña' rows in `ingresos`.
        Uses strictly explicit VIA-/SRV- references in observaciones (never client/date/amount matching).
        """
        adelantos_by_viaje = {}
        for r in (rows or []):
            tipo_c = str(self._get_row_prop(r, ['Tipo comprobante', 'tipo_comprobante', 'Tipo']) or '').strip()
            if tipo_c == 'Entrega CC' or not self._is_adelanto_entry(r):
                continue
            obs = str(self._get_row_prop(r, ['Observaciones', 'observaciones']) or '').strip()
            m_via = re.search(r'\b((?:VIA|SRV)-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)\b', obs, re.IGNORECASE)
            if not m_via:
                continue
            via_id = m_via.group(1).strip().upper()
            m_cob = self._to_float(self._get_row_prop(r, ['Importe cobrado', 'importe_cobrado']))
            st = str(self._get_row_prop(r, ['Estado cobro', 'estado_cobro', 'Estado']) or '').upper()
            if m_cob <= 0 and 'COBRADO' in st:
                m_cob = self._to_float(self._get_row_prop(r, ['Total', 'total', 'Importe total']))
            if m_cob > 0:
                adelantos_by_viaje[via_id] = round(adelantos_by_viaje.get(via_id, 0.0) + m_cob, 2)
        return adelantos_by_viaje

    def _build_ingreso_to_viaje_map(self, viajes_rows):
        """Maps verifiable invoice IDs (`id_ingreso_factura`) to their parent Viaje ID (`id_viaje`)."""
        ing_to_via = {}
        for v in (viajes_rows or []):
            vid = str(self._get_row_prop(v, ['ID viaje', 'id_viaje', 'ID']) or '').strip().upper()
            iid = str(self._get_row_prop(v, ['ID ingreso/factura', 'id_ingreso_factura']) or '').strip().upper()
            if vid and iid and iid.startswith('ING-'):
                ing_to_via[iid] = vid
        return ing_to_via

    def _extract_viaje_id_from_ingreso(self, row, ingreso_to_viaje=None):
        """
        Returns the verifiable VIA-... / SRV-... operation ID linked to a non-adelanto invoice row
        via explicit 'Operación origen: <ID>' in observaciones or via `viajes.id_ingreso_factura`.
        """
        obs_str = str(self._get_row_prop(row, ['Observaciones', 'observaciones']) or '').strip()
        m_orig = re.search(r'Operaci[óo]n\s+origen:\s*((?:VIA|SRV)-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)', obs_str, re.IGNORECASE)
        if m_orig:
            return m_orig.group(1).strip().upper()
        if ingreso_to_viaje:
            iid = str(self._get_row_prop(row, ['ID ingreso', 'id_ingreso', 'ID']) or '').strip().upper()
            if iid and iid in ingreso_to_viaje:
                return ingreso_to_viaje[iid]
        return ''

    def _extract_tagged_cobro_events(self, row, parse_dt=None):
        """
        Extracts verifiable per-receipt cobro tags `[Cobro REC-...: Imputado $X | Fecha: YYYY-MM-DD]`
        and `[Cobranza Múltiple REC-...: Imputado $X | Fecha: YYYY-MM-DD]` from observaciones.
        """
        obs_str = str(self._get_row_prop(row, ['Observaciones', 'observaciones']) or '').strip()
        events = []
        if not obs_str:
            return events
        for m_ev in re.finditer(
            r'\[(?:Cobranza\s+M[uú]ltiple|Cobro)\s+(REC-[^:\]]+):\s*Imputado\s*\$?\s*([\d\.,]+)(?:\s*\|\s*Fecha:\s*(\d{4}-\d{2}-\d{2}))?[^\]]*\]',
            obs_str,
            re.IGNORECASE
        ):
            ev_amt = self._to_float(m_ev.group(2))
            ev_dt = parse_dt(m_ev.group(3)) if (parse_dt and m_ev.group(3)) else (m_ev.group(3) or None)
            if ev_amt > 0:
                events.append((ev_dt, round(ev_amt, 2)))
        return events

    def _extract_viaje_adelanto_overlap(self, row, viaje_adelantos_map, ingreso_to_viaje=None, cc_imp=0.0, tag_events=None):
        """
        Computes the verifiable portion of `Importe cobrado` on an invoice row that represents
        prior Viaje señas/adelantos already counted on 'Adelanto / Seña' rows in `viaje_adelantos_map`.
        Preserves Cobranza Múltiple rows (where `importe_cobrado` did not include the seña) and
        supports both modern tagged rows and legacy untagged rows without guessing by client/date/amount.
        """
        if not viaje_adelantos_map:
            return 0.0
        tipo_c = str(self._get_row_prop(row, ['Tipo comprobante', 'tipo_comprobante', 'Tipo']) or '').strip()
        if tipo_c == 'Entrega CC' or self._is_adelanto_entry(row):
            return 0.0

        m_cob = self._to_float(self._get_row_prop(row, ['Importe cobrado', 'importe_cobrado']))
        st = str(self._get_row_prop(row, ['Estado cobro', 'estado_cobro', 'Estado']) or '').upper()
        if m_cob <= 0 and 'COBRADO' in st:
            m_cob = self._to_float(self._get_row_prop(row, ['Total', 'total', 'Importe total']))
        non_cc_cob = max(0.0, round(m_cob - float(cc_imp or 0.0), 2))
        if non_cc_cob <= 0:
            return 0.0

        via_id = self._extract_viaje_id_from_ingreso(row, ingreso_to_viaje=ingreso_to_viaje)
        if not via_id or via_id not in viaje_adelantos_map:
            return 0.0
        viaje_adv_total = float(viaje_adelantos_map[via_id] or 0.0)
        if viaje_adv_total <= 0:
            return 0.0

        ev_list = tag_events if tag_events is not None else self._extract_tagged_cobro_events(row)
        if ev_list:
            tag_sum = round(sum(amt for _, amt in ev_list), 2)
            excess_above_direct = max(0.0, round(non_cc_cob - tag_sum, 2))
            return round(min(viaje_adv_total, excess_above_direct), 2)

        # Legacy rows without [Cobro ...] / [Cobranza Múltiple ...] tags:
        medio_str = str(self._get_row_prop(row, ['Medio de cobro', 'Medio cobro', 'medio_cobro']) or '').strip()
        non_cc_parts = [
            p for p in self._split_chained_medio_parts(medio_str)
            if not re.match(r'^\[Pago CC\s+CC-[^\]]+\]', p, re.IGNORECASE)
        ]
        explicit_sum = 0.0
        all_explicit = bool(non_cc_parts)
        for p in non_cc_parts:
            segs = self._parse_medio_segments(p, fallback_total=0.0)
            if not segs:
                all_explicit = False
                continue
            for seg in segs:
                if seg['is_excedente']:
                    continue
                if seg['has_explicit_amount'] and seg['amount'] > 0:
                    explicit_sum += seg['amount']
                else:
                    all_explicit = False
        if all_explicit and explicit_sum > 0:
            excess_above_medio = max(0.0, round(non_cc_cob - explicit_sum, 2))
            return round(min(viaje_adv_total, excess_above_medio), 2)

        return round(min(viaje_adv_total, non_cc_cob), 2)

    def _extract_effective_cobro_events(self, row, entrega_cc_ids, viaje_adelantos_map, ingreso_to_viaje, parse_dt):
        """
        Returns a list of `(dt_event, amount)` tuples representing real, non-duplicated
        cash inflows from `row`, dated by actual collection date (`Fecha cobro` / per-receipt tag).
        """
        m_cob = self._to_float(self._get_row_prop(row, ['Importe cobrado', 'importe_cobrado']))
        if m_cob <= 0:
            return []

        dt_cobro_fallback = parse_dt(
            self._get_row_prop(row, ['Fecha cobro', 'Fecha cobro / depósito', 'fecha_cobro', 'Fecha emisión', 'Fecha emisió­n', 'fecha_emision', 'Fecha'])
        )
        tipo_c = str(self._get_row_prop(row, ['Tipo comprobante', 'tipo_comprobante', 'Tipo']) or '').strip()
        if tipo_c == 'Entrega CC' or self._is_adelanto_entry(row):
            return [(dt_cobro_fallback, round(m_cob, 2))]

        cc_imp, _ = self._extract_cc_imputado_from_row(row, entrega_cc_ids)
        tag_events = self._extract_tagged_cobro_events(row, parse_dt=parse_dt)
        viaje_overlap = self._extract_viaje_adelanto_overlap(
            row, viaje_adelantos_map, ingreso_to_viaje=ingreso_to_viaje, cc_imp=cc_imp, tag_events=tag_events
        )
        effective_total = max(0.0, round(m_cob - cc_imp - viaje_overlap, 2))
        if effective_total <= 0.005:
            return []

        if tag_events:
            tag_sum = round(sum(amt for _, amt in tag_events), 2)
            if abs(tag_sum - effective_total) <= 0.02:
                return [(ev_dt or dt_cobro_fallback, amt) for ev_dt, amt in tag_events]
            if tag_sum < effective_total:
                out = [(ev_dt or dt_cobro_fallback, amt) for ev_dt, amt in tag_events]
                rem = round(effective_total - tag_sum, 2)
                if rem > 0.005:
                    out.append((dt_cobro_fallback, rem))
                return out
            # Cap proportionally/sequentially if tagged sum slightly exceeds effective_total
            out = []
            remaining = effective_total
            for ev_dt, amt in tag_events:
                if remaining <= 0.005:
                    break
                take = round(min(remaining, amt), 2)
                out.append((ev_dt or dt_cobro_fallback, take))
                remaining = round(remaining - take, 2)
            return out

        return [(dt_cobro_fallback, effective_total)]

    def enrich_ingresos_effective_cobrado(self, ingresos_rows, viajes_rows=None):
        """
        Annotates each INGRESOS row with `'Cobrado efectivo'` reusing the exact verifiable
        effective-collections logic (`_extract_effective_cobro_events`) used by Inicio/Dashboard.
        Preserves stored per-invoice fields (`Importe cobrado`, `Total`, `Saldo`, receipts) intact.
        Returns `(enriched_rows, total_cobrado_efectivo)`.
        """
        rows_list = ingresos_rows or []
        if not rows_list:
            return rows_list, 0.0
        if viajes_rows is None:
            _, viajes_rows = self.get_sheet_data('VIAJES')

        entrega_cc_ids = self._get_entrega_cc_ids(rows_list)
        viaje_adelantos_map = self._get_viaje_adelantos_map(rows_list)
        ingreso_to_viaje = self._build_ingreso_to_viaje_map(viajes_rows)

        def _parse_iso_date(val):
            if not val or val == '-':
                return ''
            if isinstance(val, datetime):
                return val.strftime('%Y-%m-%d')
            s = str(val).strip().split('T')[0].split(' ')[0]
            try:
                if '-' in s:
                    p = s.split('-')
                    if len(p) == 3:
                        if len(p[0]) == 4:
                            return f"{int(p[0]):04d}-{int(p[1]):02d}-{int(p[2]):02d}"
                        if len(p[2]) == 4:
                            return f"{int(p[2]):04d}-{int(p[1]):02d}-{int(p[0]):02d}"
                elif '/' in s:
                    p = s.split('/')
                    if len(p) == 3:
                        if len(p[0]) == 4:
                            return f"{int(p[0]):04d}-{int(p[1]):02d}-{int(p[2]):02d}"
                        if len(p[2]) == 4:
                            return f"{int(p[2]):04d}-{int(p[1]):02d}-{int(p[0]):02d}"
            except Exception:
                pass
            return ''

        total_efectivo = 0.0
        for r in rows_list:
            events = self._extract_effective_cobro_events(
                r, entrega_cc_ids, viaje_adelantos_map, ingreso_to_viaje, _parse_iso_date
            )
            eff = round(sum(amt for _, amt in events), 2)
            r['Cobrado efectivo'] = eff
            r['Cobros efectivos detalle'] = [
                {'fecha': str(ev_dt or ''), 'monto': round(float(amt), 2)}
                for ev_dt, amt in events
            ]
            st = str(self._get_row_prop(r, ['Estado cobro', 'estado_cobro', 'Estado']) or '').strip().upper()
            imp_cob_raw = self._to_float(self._get_row_prop(r, ['Importe cobrado', 'importe_cobrado']))
            m_comp_raw = self._to_float(self._get_row_prop(r, ['Monto compensado', 'monto_compensado']))
            id_ac_raw = str(self._get_row_prop(r, ['ID acuerdo', 'id_acuerdo']) or '').strip().upper()
            r['tiene_cobros'] = bool(
                eff > 0.01 or imp_cob_raw > 0.01 or m_comp_raw > 0.01
                or 'COBRADO' in st or 'PARCIAL' in st
                or id_ac_raw.startswith('REC-')
            )
            if st == 'COBRADO' or 'PARCIAL' in st:
                total_efectivo += eff

        return rows_list, round(total_efectivo, 2)

    def _group_ingresos_by_recibo(self, rows, cc_rows=None, chq_rows=None, all_ingresos_rows=None, viajes_rows=None):
        """
        Groups ingresos rows sharing a Cobranza Múltiple reference (REC-...) so the shared
        payment breakdown is counted once per receipt while preserving individual cobros,
        independent payments on the same date/amount with different REC- IDs, and chained
        partial payments (each tagged part grouped under its own REC-... ID).
        Also deduplicates verifiable CC-... imputations whose cash inflow is already
        represented by an 'Entrega CC' row in ingresos, and verifiable Viaje seña overlaps.
        """
        entries = []
        ambiguous_recibos = []
        rec_order = []
        rec_buckets = {}
        ref_rows = all_ingresos_rows if all_ingresos_rows is not None else rows
        entrega_cc_ids = self._get_entrega_cc_ids(ref_rows)
        viaje_adelantos_map = self._get_viaje_adelantos_map(ref_rows)
        ingreso_to_viaje = self._build_ingreso_to_viaje_map(viajes_rows)

        def _row_monto(r):
            m_cob = self._to_float(self._get_row_prop(r, ['Importe cobrado', 'importe_cobrado']))
            m_comp = self._to_float(self._get_row_prop(r, ['Monto compensado', 'monto_compensado']))
            st = str(self._get_row_prop(r, ['Estado cobro', 'estado_cobro', 'Estado']) or '').upper()
            if m_cob <= 0.005:
                if m_comp > 0.005:
                    # Factura cancelada por compensación C/C (sin cobro monetario): nunca inventar entrada de caja
                    return 0.0
                if 'COBRADO' in st:
                    return max(0.0, round(self._to_float(self._get_row_prop(r, ['Total', 'total', 'Importe total'])) - m_comp, 2))
            return m_cob

        def _row_id(r):
            return str(self._get_row_prop(r, ['ID ingreso', 'id_ingreso', 'ID']) or '').strip()

        def _add_to_bucket(bucket_rec_id, item_dict):
            if bucket_rec_id not in rec_buckets:
                rec_order.append(bucket_rec_id)
                rec_buckets[bucket_rec_id] = []
            rec_buckets[bucket_rec_id].append(item_dict)

        for r in (rows or []):
            tipo_c = str(self._get_row_prop(r, ['Tipo comprobante', 'tipo_comprobante', 'Tipo']) or '').strip()
            rec_id_row, has_batch_tag_row, medio_str = self._extract_recibo_ref(r)
            monto_r = _row_monto(r)
            iid = _row_id(r)
            st = str(self._get_row_prop(r, ['Estado cobro', 'estado_cobro', 'Estado']) or '').upper()
            cli = str(self._get_row_prop(r, ['Cliente', 'cliente', 'Nombre']) or '').strip()
            obs = str(self._get_row_prop(r, ['Observaciones', 'observaciones']) or '').strip()

            # 'Entrega CC' is the single canonical cash-inflow row for CC-... payments
            if tipo_c == 'Entrega CC':
                entries.append({
                    'recibo_id': '',
                    'is_batch': False,
                    'monto': monto_r,
                    'medio': medio_str,
                    'cliente': cli,
                    'estado': st,
                    'observaciones': obs,
                    'rows': [r],
                    'ingreso_ids': [iid] if iid else [],
                })
                continue

            acuerdo_ref = str(self._get_row_prop(r, ['ID acuerdo', 'id_acuerdo']) or '').strip().upper()
            cc_imputed_amt, matched_cc_ids = self._extract_cc_imputado_from_row(r, entrega_cc_ids)
            viaje_overlap_amt = self._extract_viaje_adelanto_overlap(
                r, viaje_adelantos_map, ingreso_to_viaje=ingreso_to_viaje, cc_imp=cc_imputed_amt
            )
            if viaje_overlap_amt > 0:
                monto_r = max(0.0, round(monto_r - viaje_overlap_amt, 2))

            chained_parts = self._split_chained_medio_parts(medio_str)
            tagged_parts = []
            untagged_parts = []
            skipped_cc_parts = 0
            for p in chained_parts:
                m_cc = re.match(r'^\[Pago CC\s+(CC-[^\]]+)\]', p, re.IGNORECASE)
                if m_cc and m_cc.group(1).strip().upper() in entrega_cc_ids:
                    skipped_cc_parts += 1
                    continue
                m_p = re.match(r'^\[Recibo\s+(REC-[^\]]+)\]\s*(.*)$', p, re.IGNORECASE)
                if m_p:
                    tagged_parts.append((m_p.group(1).strip(), p))
                else:
                    untagged_parts.append(p)

            # Legacy CC imputation (no [Pago CC ...] tag, id_acuerdo matches an existing 'Entrega CC' row):
            # skip untagged parts (already counted on 'Entrega CC') while preserving any verifiable [Recibo REC-...] parts.
            is_legacy_cc_row = (skipped_cc_parts == 0 and acuerdo_ref in entrega_cc_ids)
            if is_legacy_cc_row:
                untagged_parts = []

            if skipped_cc_parts > 0 or is_legacy_cc_row:
                if not tagged_parts and not untagged_parts:
                    continue
                rem_monto = max(0.0, round(monto_r - cc_imputed_amt, 2))
                if tagged_parts:
                    for part_rec_id, part_str in tagged_parts:
                        part_monto = self._extract_imputado_for_recibo(r, part_rec_id) if len(chained_parts) > 1 else rem_monto
                        if part_monto <= 0 and len(tagged_parts) == 1 and not untagged_parts:
                            part_monto = rem_monto
                        _add_to_bucket(part_rec_id, {
                            'row': r,
                            'iid': iid,
                            'monto': part_monto,
                            'medio': part_str,
                            'has_batch_tag': True,
                            'cliente': cli,
                            'estado': st,
                            'observaciones': obs,
                        })
                for up in untagged_parts:
                    if rem_monto > 0.001:
                        entries.append({
                            'recibo_id': '',
                            'is_batch': False,
                            'monto': rem_monto,
                            'medio': up,
                            'cliente': cli,
                            'estado': st,
                            'observaciones': obs,
                            'rows': [r],
                            'ingreso_ids': [iid] if iid else [],
                        })
                continue

            if tagged_parts:
                # Bucket each tagged payment event under its OWN REC-... ID so chained partial payments
                # (e.g. REC-000001 Cobranza Múltiple + REC-000002 Cobrar Saldo) stay cleanly separated!
                for part_rec_id, part_str in tagged_parts:
                    part_monto = self._extract_imputado_for_recibo(r, part_rec_id) if len(chained_parts) > 1 else monto_r
                    _add_to_bucket(part_rec_id, {
                        'row': r,
                        'iid': iid,
                        'monto': part_monto,
                        'medio': part_str,
                        'has_batch_tag': True,
                        'cliente': cli,
                        'estado': st,
                        'observaciones': obs,
                    })
                for up in untagged_parts:
                    entries.append({
                        'recibo_id': '',
                        'is_batch': False,
                        'monto': monto_r,
                        'medio': up,
                        'cliente': cli,
                        'estado': st,
                        'observaciones': obs,
                        'rows': [r],
                        'ingreso_ids': [iid] if iid else [],
                    })
                continue

            if not rec_id_row:
                entries.append({
                    'recibo_id': '',
                    'is_batch': False,
                    'monto': monto_r,
                    'medio': medio_str,
                    'cliente': cli,
                    'estado': st,
                    'observaciones': obs,
                    'rows': [r],
                    'ingreso_ids': [iid] if iid else [],
                })
                continue

            _add_to_bucket(rec_id_row, {
                'row': r,
                'iid': iid,
                'monto': monto_r,
                'medio': medio_str,
                'has_batch_tag': has_batch_tag_row,
                'cliente': cli,
                'estado': st,
                'observaciones': obs,
            })

        def _extract_batch_and_extras(item, target_rec_id):
            """Splits chained ' + ' parts into (batch_part_for_rec, extra_parts_list)."""
            parts = self._split_chained_medio_parts(item['medio'])
            if not parts:
                return '', []
            tag_pat = re.compile(rf'^\[Recibo\s+{re.escape(target_rec_id)}\]\s*', re.IGNORECASE)
            batch_parts = []
            extras = []
            for p in parts:
                if tag_pat.search(p):
                    batch_parts.append(tag_pat.sub('', p).strip())
                else:
                    extras.append(p)
            if batch_parts:
                return batch_parts[-1], extras
            return self._strip_recibo_prefix(item['medio']), []

        for rec_id in rec_order:
            group = rec_buckets[rec_id]
            if len(group) == 1:
                it = group[0]
                entries.append({
                    'recibo_id': rec_id,
                    'is_batch': it['has_batch_tag'],
                    'monto': it['monto'],
                    'medio': it['medio'],
                    'cliente': it['cliente'],
                    'estado': it['estado'],
                    'observaciones': it['observaciones'],
                    'rows': [it['row']],
                    'ingreso_ids': [it['iid']] if it['iid'] else [],
                })
                continue

            # Multiple rows share the same REC-...
            batch_tagged_count = sum(1 for it in group if it['has_batch_tag'])
            extracted = []
            for it in group:
                b_part, extra_parts = _extract_batch_and_extras(it, rec_id)
                extracted.append((it, b_part, extra_parts))

            non_empty_bases = []
            for _, b_part, _ in extracted:
                if b_part and b_part not in non_empty_bases:
                    non_empty_bases.append(b_part)

            total_group_monto = sum(it['monto'] for it in group)
            group_iids = [it['iid'] for it in group if it['iid']]
            group_obs = " | ".join(it['observaciones'] for it in group if it['observaciones'])

            # Case 1: Consistent breakdown across all rows (including verifiable chained extras via ' + ')
            if len(non_empty_bases) <= 1:
                canonical_base = non_empty_bases[0] if non_empty_bases else ''
                entries.append({
                    'recibo_id': rec_id,
                    'is_batch': True,
                    'monto': total_group_monto,
                    'medio': f"[Recibo {rec_id}] {canonical_base}" if canonical_base else '',
                    'cliente': group[0]['cliente'],
                    'estado': group[0]['estado'],
                    'observaciones': group_obs,
                    'rows': [it['row'] for it in group],
                    'ingreso_ids': group_iids,
                })
                # Emit any verifiable extra partial payment parts chained via ' + ' on individual rows
                for it, _, extra_parts in extracted:
                    for ep in extra_parts:
                        entries.append({
                            'recibo_id': '',
                            'is_batch': False,
                            'monto': it['monto'],
                            'medio': ep,
                            'cliente': it['cliente'],
                            'estado': it['estado'],
                            'observaciones': it['observaciones'],
                            'rows': [it['row']],
                            'ingreso_ids': [it['iid']] if it['iid'] else [],
                        })
                continue

            # Case 2: Contradictory breakdowns on the same REC-...
            # Subcase 2a: Not batch-tagged (e.g. legacy Excel REC- ID collision between single cobros)
            if batch_tagged_count < 2:
                info = {
                    'recibo_id': rec_id,
                    'tipo': 'colision_recibo_cobros_individuales',
                    'ingresos': group_iids,
                    'medios_distintos': non_empty_bases,
                    'resolucion': 'procesados_individualmente',
                }
                ambiguous_recibos.append(info)
                print(f"[Cobranza Ambigua] Colisión de {rec_id} entre cobros sin marca de lote ({group_iids}); se procesan individualmente.")
                for it in group:
                    entries.append({
                        'recibo_id': rec_id,
                        'is_batch': False,
                        'monto': it['monto'],
                        'medio': it['medio'],
                        'cliente': it['cliente'],
                        'estado': it['estado'],
                        'observaciones': it['observaciones'],
                        'rows': [it['row']],
                        'ingreso_ids': [it['iid']] if it['iid'] else [],
                    })
                continue

            # Subcase 2b: Multiple rows carry [Recibo REC-...] with contradictory breakdowns.
            # Never silently pick row 0 — check verifiable sources (imputations + CC excedente + linked cheques).
            if cc_rows is None:
                try:
                    _, cc_rows = self.get_sheet_data('CUENTAS_CORRIENTES')
                except Exception:
                    cc_rows = []
            if chq_rows is None:
                try:
                    _, chq_rows = self.get_sheet_data('CHEQUES')
                except Exception:
                    chq_rows = []

            excedente_cc = 0.0
            for ccr in (cc_rows or []):
                ref_cc = str(self._get_row_prop(ccr, ['Referencia ID', 'referencia_id', 'Referencia']) or '').strip()
                t_cc = str(self._get_row_prop(ccr, ['Tipo comprobante', 'tipo_comprobante', 'Tipo']) or '').strip().lower()
                if ref_cc == rec_id and 'saldo a favor' in t_cc and 'aplicaci' not in t_cc:
                    excedente_cc += self._to_float(self._get_row_prop(ccr, ['Haber', 'haber']))

            linked_chq_sum = 0.0
            has_linked_chq = False
            for chqr in (chq_rows or []):
                obs_chq = str(self._get_row_prop(chqr, ['Observaciones', 'observaciones']) or '')
                if rec_id in obs_chq:
                    has_linked_chq = True
                    linked_chq_sum += self._to_float(self._get_row_prop(chqr, ['Monto', 'monto']))

            expected_total = round(total_group_monto + excedente_cc, 2)

            # Detectar contradicción entre cuentas de destino (bancos/cajas/billeteras) en desgloses no-cheque.
            # Coincidir con expected_total no demuestra a qué cuenta ingresó el dinero cuando hay cuentas distintas.
            def _dest_account_sig(cand_str):
                segs_c = self._parse_medio_segments(cand_str, fallback_total=0.0)
                accs = []
                for s in segs_c:
                    if s['is_excedente'] or s['is_saldo_favor'] or s['is_retencion'] or s['is_cheque']:
                        continue
                    lbl_n = re.sub(r'\s+', ' ', str(s.get('label') or '').strip().lower())
                    acc_n = re.sub(r'\s+', ' ', str(s.get('account') or '').strip().lower())
                    accs.append((lbl_n, acc_n))
                return tuple(sorted(set(accs)))

            distinct_account_sigs = set(_dest_account_sig(c) for c in non_empty_bases)
            has_conflicting_accounts = len(distinct_account_sigs) > 1

            verified_candidates = []
            if not has_conflicting_accounts:
                for cand in non_empty_bases:
                    segs = self._parse_medio_segments(cand, fallback_total=0.0)
                    if not segs or not all(s['has_explicit_amount'] for s in segs):
                        continue
                    cand_total = round(sum(s['amount'] for s in segs if not s['is_excedente']), 2)
                    cand_chq = round(sum(s['amount'] for s in segs if s['is_cheque']), 2)
                    total_ok = abs(cand_total - expected_total) <= 0.15
                    chq_ok = (not has_linked_chq) or (abs(cand_chq - linked_chq_sum) <= 0.15)
                    if total_ok and chq_ok:
                        verified_candidates.append(cand)

            if len(verified_candidates) == 1:
                chosen = verified_candidates[0]
                info = {
                    'recibo_id': rec_id,
                    'tipo': 'desglose_contradictorio',
                    'ingresos': group_iids,
                    'medios_distintos': non_empty_bases,
                    'resolucion': 'resuelto_por_fuente_verificable',
                    'desglose_verificado': chosen,
                    'total_esperado': expected_total,
                }
                ambiguous_recibos.append(info)
                print(f"[Cobranza Ambigua] {rec_id} tenía desgloses contradictorios ({group_iids}); resuelto por fuente verificable (total esperado ${expected_total:,.2f}).")
                entries.append({
                    'recibo_id': rec_id,
                    'is_batch': True,
                    'monto': total_group_monto,
                    'medio': f"[Recibo {rec_id}] {chosen}",
                    'cliente': group[0]['cliente'],
                    'estado': group[0]['estado'],
                    'observaciones': group_obs,
                    'rows': [it['row'] for it in group],
                    'ingreso_ids': group_iids,
                    'ambiguous': True,
                    'ambiguous_info': info,
                })
            else:
                info = {
                    'recibo_id': rec_id,
                    'tipo': 'desglose_contradictorio',
                    'motivo': 'cuentas_destino_contradictorias' if has_conflicting_accounts else 'sin_fuente_verificable',
                    'ingresos': group_iids,
                    'medios_distintos': non_empty_bases,
                    'resolucion': 'ambiguo_sin_resolucion_automatica',
                    'total_esperado': expected_total,
                }
                ambiguous_recibos.append(info)
                print(f"[Cobranza Ambigua] {rec_id} tiene desgloses contradictorios sin resolución verificable ({group_iids}): {non_empty_bases}")
                # Do NOT silently pick any row; omit from automatic attribution until manually resolved.

        return entries, ambiguous_recibos

    def _extract_transfer_tramos(self, cdata, fallback_account_keys=('cuenta_banco', 'cuenta_destino')):
        """Extracts one or more transfer segments (`transferencias` list or single `monto_transferencia`)."""
        tramos = []
        raw_list = cdata.get('transferencias')
        if isinstance(raw_list, list) and len(raw_list) > 0:
            for item in raw_list:
                if not isinstance(item, dict):
                    continue
                m = self._to_float(item.get('monto'))
                if m > 0.001:
                    cta = ''
                    for k in ('cuenta', 'cuenta_banco', 'cuenta_destino', 'cuenta_tesoreria'):
                        v = str(item.get(k) or '').strip()
                        if v:
                            cta = v
                            break
                    tramos.append({'monto': m, 'cuenta': cta})
            return tramos

        m_transf = self._to_float(cdata.get('monto_transferencia'))
        if m_transf > 0.001:
            cta = ''
            for k in fallback_account_keys:
                v = str(cdata.get(k) or '').strip()
                if v:
                    cta = v
                    break
            tramos.append({'monto': m_transf, 'cuenta': cta})
        return tramos

    def _validate_transfer_tramos_in_tx(self, conn, tramos):
        """
        Validates that every transfer segment with amount > $0 explicitly specifies a valid
        Tesorería account for bank/electronic transfers (tipo Banco or Billetera).
        Returns (is_valid: bool, validated_tramos: list, error_msg: str | None).
        """
        active_tramos = [t for t in (tramos or []) if float(t.get('monto') or 0.0) > 0.001]
        if not active_tramos:
            return True, [], None

        rows = conn.execute(
            text("SELECT id_cuenta, nombre_cuenta, tipo FROM tesoreria_cuentas ORDER BY nombre_cuenta")
        ).fetchall()

        accounts_by_key = {}
        for r in rows:
            cid = str(r[0] or '').strip()
            nom = str(r[1] or '').strip()
            tipo = str(r[2] or '').strip()
            if not nom:
                continue
            acc_info = {'id_cuenta': cid, 'nombre_cuenta': nom, 'tipo': tipo}
            accounts_by_key[nom.lower()] = acc_info
            if cid:
                accounts_by_key[cid.lower()] = acc_info

        valid_transfer_types = {'banco', 'billetera'}
        validated = []
        multi = len(active_tramos) > 1

        for idx, tramo in enumerate(active_tramos, start=1):
            monto = float(tramo.get('monto') or 0.0)
            raw_cta = str(tramo.get('cuenta') or '').strip()
            cta_l = raw_cta.lower()
            prefix = f"en el tramo de transferencia #{idx}" if multi else "para la transferencia"

            if not raw_cta or cta_l in ('seleccioná una cuenta', 'selecciona una cuenta', '-- seleccionar --', 'seleccionar cuenta'):
                return False, [], f"Debés seleccionar una cuenta de Tesorería válida {prefix}."

            acc_match = accounts_by_key.get(cta_l)
            if not acc_match:
                return False, [], f"La cuenta de Tesorería '{raw_cta}' indicada {prefix} no existe o no está habilitada."

            tipo_l = acc_match['tipo'].lower()
            if tipo_l not in valid_transfer_types:
                return False, [], (
                    f"La cuenta '{acc_match['nombre_cuenta']}' ({acc_match['tipo']}) no es válida para transferencias. "
                    f"Elegí una cuenta bancaria o billetera habilitada {prefix}."
                )

            validated.append({
                'monto': monto,
                'cuenta': acc_match['nombre_cuenta'],
                'id_cuenta': acc_match['id_cuenta'],
                'tipo': acc_match['tipo'],
            })

        return True, validated, None

    def registrar_cobro_ingreso(self, i_id, cdata):
        """Registers payment for an invoice in INGRESOS atomically in Supabase."""
        i_id_clean = str(i_id or '').strip()
        fecha_cobro = sanitize_date_str(cdata.get('fecha_cobro'))

        transfer_tramos = self._extract_transfer_tramos(
            cdata, fallback_account_keys=('cuenta_banco', 'cuenta_destino', 'cuenta_tesoreria')
        )
        m_transf = sum(t['monto'] for t in transfer_tramos)
        m_echeq = self._to_float(cdata.get('monto_echeq'))
        m_cheque = self._to_float(cdata.get('monto_cheque'))
        m_efectivo = self._to_float(cdata.get('monto_efectivo'))
        m_tarjeta = self._to_float(cdata.get('monto_tarjeta'))
        m_ret_ganancias = self._to_float(cdata.get('monto_ret_ganancias'))
        m_ret_iva = self._to_float(cdata.get('monto_ret_iva'))
        m_ret_legacy = self._to_float(cdata.get('monto_retenciones'))
        if m_ret_ganancias == 0 and m_ret_iva == 0 and m_ret_legacy > 0:
            m_ret_ganancias = m_ret_legacy
        m_retenciones = m_ret_ganancias + m_ret_iva
        m_saldo_favor = self._to_float(cdata.get('monto_saldo_favor'))

        cheques_raw = cdata.get('cheques')
        processed_cheques_input = []
        if isinstance(cheques_raw, list) and len(cheques_raw) > 0:
            for ch in cheques_raw:
                m = self._to_float(ch.get('monto'))
                if m > 0:
                    t = str(ch.get('tipo') or 'Cheque Físico').strip()
                    t = 'E-Cheq' if ('e-cheq' in t.lower() or 'echeq' in t.lower()) else 'Cheque Físico'
                    processed_cheques_input.append({
                        'tipo': t, 'monto': m,
                        'nro': str(ch.get('nro') or ch.get('nro_cheque') or '').strip(),
                        'banco': str(ch.get('banco') or ch.get('banco_cheque') or 'A completar').strip(),
                        'fecha_venc': sanitize_date_str(ch.get('fecha_venc') or ch.get('vencimiento') or fecha_cobro)
                    })
        else:
            if m_cheque > 0:
                processed_cheques_input.append({
                    'tipo': 'Cheque Físico', 'monto': m_cheque,
                    'nro': str(cdata.get('nro_cheque') or '').strip(),
                    'banco': str(cdata.get('banco_cheque') or cdata.get('banco') or 'A completar').strip(),
                    'fecha_venc': sanitize_date_str(cdata.get('fecha_venc_cheque') or cdata.get('vencimiento') or fecha_cobro)
                })
            if m_echeq > 0:
                processed_cheques_input.append({
                    'tipo': 'E-Cheq', 'monto': m_echeq,
                    'nro': str(cdata.get('nro_echeq') or cdata.get('nro_cheque') or '').strip(),
                    'banco': str(cdata.get('banco_echeq') or cdata.get('banco') or 'A completar').strip(),
                    'fecha_venc': sanitize_date_str(cdata.get('fecha_venc_echeq') or cdata.get('vencimiento') or fecha_cobro)
                })

        total_cheques = sum(ch['monto'] for ch in processed_cheques_input)
        total_dinero_nuevo = m_transf + m_efectivo + m_tarjeta + total_cheques + m_retenciones
        total_cobrado_ingresado = total_dinero_nuevo + m_saldo_favor

        cuenta_dest = str(cdata.get('cuenta_destino') or cdata.get('cuenta_tesoreria') or '').strip()
        cuenta_efectivo = str(cdata.get('cuenta_efectivo') or '').strip()
        cuenta_tarjeta = str(cdata.get('cuenta_tarjeta') or '').strip()
        legacy_medio_cobro = str(cdata.get('medio_cobro') or '').strip()

        def _tx(conn):
            s_row = conn.execute(
                text("SELECT cliente, cuit_cuil, total, importe_cobrado, COALESCE(monto_compensado, 0) AS monto_compensado, estado_cobro, medio_cobro, observaciones, id_acuerdo FROM ingresos WHERE id_ingreso = :iid FOR UPDATE"),
                {'iid': i_id_clean}
            ).mappings().fetchone()
            if not s_row:
                return {"status": "error", "message": f"Factura / Ingreso {i_id_clean} no encontrado."}

            total_factura = float(s_row.get('total') or 0.0)
            tramos_to_validate = list(transfer_tramos)
            if not tramos_to_validate and total_cobrado_ingresado <= 0:
                legacy_amt = self._to_float(cdata.get('importe_cobrado'), total_factura)
                if legacy_amt > 0.001 and (not legacy_medio_cobro or 'transfer' in legacy_medio_cobro.lower()):
                    tramos_to_validate = [{'monto': legacy_amt, 'cuenta': cuenta_dest}]

            ok_trf, validated_tramos, trf_err = self._validate_transfer_tramos_in_tx(conn, tramos_to_validate)
            if not ok_trf:
                return {"status": "error", "message": trf_err}

            # Resolve optional cash/card account safely without leaking bank account onto Efectivo
            cta_ef_final = cuenta_efectivo
            cta_tarj_final = cuenta_tarjeta
            if cuenta_dest and not validated_tramos:
                if m_efectivo > 0 and not cta_ef_final:
                    cta_ef_final = cuenta_dest
                if m_tarjeta > 0 and not cta_tarj_final:
                    cta_tarj_final = cuenta_dest
            elif cuenta_dest and validated_tramos and m_tarjeta > 0 and not cta_tarj_final:
                cta_tarj_final = cuenta_dest

            medios_list = []
            if m_saldo_favor > 0:
                medios_list.append(f"Saldo a Favor C/C: ${m_saldo_favor:,.2f}")
            for tr in validated_tramos:
                if total_cobrado_ingresado > 0:
                    medios_list.append(f"Transferencia: ${tr['monto']:,.2f} - {tr['cuenta']}")
            if m_efectivo > 0:
                ef_suffix = f" - {cta_ef_final}" if cta_ef_final else ""
                medios_list.append(f"Efectivo: ${m_efectivo:,.2f}{ef_suffix}")
            if m_tarjeta > 0:
                tarj_suffix = f" - {cta_tarj_final}" if cta_tarj_final else ""
                medios_list.append(f"Tarjeta: ${m_tarjeta:,.2f}{tarj_suffix}")
            if m_ret_ganancias > 0:
                medios_list.append(f"Retención Ganancias: ${m_ret_ganancias:,.2f}")
            if m_ret_iva > 0:
                medios_list.append(f"Retención IVA: ${m_ret_iva:,.2f}")
            for ch in processed_cheques_input:
                detalles = []
                if ch['nro']: detalles.append(f"N° {ch['nro']}")
                if ch['banco'] and ch['banco'] != 'A completar': detalles.append(ch['banco'])
                det_str = f" ({', '.join(detalles)})" if detalles else ""
                medios_list.append(f"{ch['tipo']}{det_str}: ${ch['monto']:,.2f}")

            if medios_list:
                medio_str = " | ".join(medios_list)
            else:
                base_medio = legacy_medio_cobro or 'Transferencia'
                if validated_tramos:
                    tr_cta = validated_tramos[0]['cuenta']
                    medio_str = f"{base_medio} - {tr_cta}" if tr_cta.lower() not in base_medio.lower() else base_medio
                elif cuenta_dest and 'cheque' not in base_medio.lower():
                    medio_str = f"{base_medio} - {cuenta_dest}" if cuenta_dest.lower() not in base_medio.lower() else base_medio
                else:
                    medio_str = base_medio

            cliente_actual = str(s_row.get('cliente') or '').strip()
            cuit_actual = str(s_row.get('cuit_cuil') or '').strip()
            prev_cobrado = float(s_row.get('importe_cobrado') or 0.0)
            prev_estado = str(s_row.get('estado_cobro') or '').strip()
            prev_medio = str(s_row.get('medio_cobro') or '').strip()
            obs_current = str(s_row.get('observaciones') or '').strip()
            existing_rec = str(s_row.get('id_acuerdo') or '').strip()

            cliente_final = str(cdata.get('cliente') or cliente_actual).strip()
            cuit_final = str(cdata.get('cuit') or cuit_actual).strip()

            tot_adelantos = 0.0
            if 'Señas/Adelantos cobrados previamente:' in obs_current:
                match = re.search(r'Señas\/Adelantos cobrados previamente:\s*\$?([\d\.,]+)', obs_current)
                if match:
                    tot_adelantos = self._to_float(match.group(1))
            if tot_adelantos <= 0:
                via_ref = ''
                m_orig = re.search(r'Operaci[óo]n origen:\s*([A-Za-z0-9\-]+)', obs_current, re.IGNORECASE)
                if m_orig:
                    via_ref = m_orig.group(1).strip()
                else:
                    v_link = conn.execute(
                        text("SELECT id_viaje FROM viajes WHERE id_ingreso_factura = :iid LIMIT 1"),
                        {'iid': i_id_clean}
                    ).fetchone()
                    if v_link and v_link[0]:
                        via_ref = str(v_link[0]).strip()
                if via_ref:
                    adv_sum = conn.execute(text("""
                        SELECT COALESCE(SUM(total), 0) FROM ingresos
                        WHERE observaciones ILIKE :pat
                          AND (tipo_comprobante ILIKE '%Adelanto%' OR tipo_comprobante ILIKE '%Seña%')
                    """), {'pat': f'%{via_ref}%'}).scalar()
                    tot_adelantos = float(adv_sum or 0.0)

            prev_compensado = round(float(s_row.get('monto_compensado') or 0.0), 2)
            max_cash_cov = round(max(0.0, total_factura - prev_compensado), 2)

            used_prev_sum = False
            if ('parcial' in prev_estado.lower() or prev_cobrado > 0.005) and total_cobrado_ingresado > 0:
                if prev_cobrado + total_dinero_nuevo <= max_cash_cov + 0.01:
                    importe_final = round(prev_cobrado + total_dinero_nuevo, 2)
                    used_prev_sum = True
                else:
                    importe_final = round(total_dinero_nuevo, 2)
            else:
                importe_final = total_dinero_nuevo if total_cobrado_ingresado > 0 else self._to_float(cdata.get('importe_cobrado'), max_cash_cov)

            # Avoid adding tot_adelantos a second time if prev_cobrado already includes it from a prior Cobrar Saldo event
            has_prev_cobro_tag = bool(re.search(r'\[Cobro\s+REC-', obs_current, re.IGNORECASE))
            adelantos_to_add = 0.0 if (used_prev_sum and has_prev_cobro_tag) else tot_adelantos

            total_cobrado_acumulado = round(importe_final + m_saldo_favor + adelantos_to_add, 2)
            if total_factura > 0 and total_cobrado_acumulado > max_cash_cov:
                total_cobrado_acumulado = max_cash_cov
            saldo = round(max(0.0, total_factura - total_cobrado_acumulado - prev_compensado), 2)

            # Cada evento de cobro genera un REC-... propio para preservar recibos anteriores intactos
            recibo_id = self._db().next_id_in_tx(conn, 'ingresos', 'REC', 'id_acuerdo')
            tagged_medio = f"[Recibo {recibo_id}] {medio_str}"

            if prev_medio and ('parcial' in prev_estado.lower() or prev_cobrado > 0.005):
                prev_medio_tagged = prev_medio
                if existing_rec and existing_rec.startswith('REC-') and not re.search(r'\[Recibo\s+REC-', prev_medio_tagged, re.IGNORECASE):
                    prev_medio_tagged = f"[Recibo {existing_rec}] {prev_medio_tagged}"
                combined_medio = f"{prev_medio_tagged} + {tagged_medio}"
            else:
                combined_medio = tagged_medio

            monto_este_cobro = round(
                min(total_cobrado_ingresado, max(0.0, total_factura - prev_cobrado - prev_compensado))
                if (total_cobrado_ingresado > 0 and total_factura > 0)
                else (total_cobrado_ingresado if total_cobrado_ingresado > 0 else max(0.0, total_cobrado_acumulado - prev_cobrado - adelantos_to_add)),
                2
            )

            nuevo_estado = 'COBRADO' if saldo <= 0.01 else 'Cobrado Parcial'
            new_obs = obs_current
            cobro_imp_note = f"[Cobro {recibo_id}: Imputado ${monto_este_cobro:,.2f} | Fecha: {fecha_cobro}]"
            if cobro_imp_note not in new_obs:
                new_obs = f"{new_obs} | {cobro_imp_note}".strip(' |')
            if cdata.get('observaciones'):
                cobro_note = f"Cobro: {cdata['observaciones']}".strip()
                if cobro_note not in new_obs:
                    new_obs = f"{new_obs} | {cobro_note}".strip(' |')

            conn.execute(text("""
                UPDATE ingresos SET
                    importe_cobrado = :imp_cobrado,
                    fecha_cobro = CAST(:fecha_cobro AS date),
                    medio_cobro = :medio_cobro,
                    saldo = :saldo,
                    estado_cobro = :estado_cobro,
                    id_acuerdo = :recibo_id,
                    observaciones = :observaciones,
                    updated_at = NOW()
                WHERE id_ingreso = :iid
            """), {
                'iid': i_id_clean, 'imp_cobrado': total_cobrado_acumulado, 'fecha_cobro': fecha_cobro,
                'medio_cobro': combined_medio, 'saldo': saldo, 'estado_cobro': nuevo_estado,
                'recibo_id': recibo_id, 'observaciones': new_obs
            })

            if m_saldo_favor > 0 and cliente_final:
                cc_mov_id = self._db().next_id_in_tx(conn, 'cuentas_corrientes', 'CC', 'id_movimiento')
                conn.execute(text("""
                    INSERT INTO cuentas_corrientes (
                        id_movimiento, fecha, fecha_vencimiento, cliente, cuit,
                        tipo_comprobante, referencia_id, concepto, debe, haber,
                        observaciones, created_at
                    ) VALUES (
                        :cc_id, CAST(:fecha AS date), CAST(:fecha AS date), :cliente, :cuit,
                        'Aplicación Saldo a Favor', :iid, :concepto, :monto, 0.0,
                        :obs, NOW()
                    )
                """), {
                    'cc_id': cc_mov_id, 'fecha': fecha_cobro, 'cliente': cliente_final,
                    'cuit': cuit_final or None, 'iid': i_id_clean,
                    'concepto': f"Imputación de Saldo a Favor a Cobro de Factura {i_id_clean}",
                    'monto': m_saldo_favor,
                    'obs': f"Cancelación de saldo de Factura {i_id_clean} aplicando Saldo a Favor de C/C"
                })

            created_chq_ids = []
            for ch in processed_cheques_input:
                cuit_chq = cdata.get('cuit_emisor_cheque') or cuit_final or None
                if ch['nro'] and ch['banco']:
                    chk_dup = conn.execute(text("""
                        SELECT id_cheque FROM cheques
                        WHERE id_ingreso_origen = :iid AND nro_cheque = :nro AND banco = :banco AND monto = :monto
                        LIMIT 1
                    """), {'iid': i_id_clean, 'nro': ch['nro'], 'banco': ch['banco'], 'monto': ch['monto']}).fetchone()
                    if chk_dup:
                        continue

                cid = self._db().next_id_in_tx(conn, 'cheques', 'CHQ', 'id_cheque')
                conn.execute(text("""
                    INSERT INTO cheques (
                        id_cheque, fecha_ingreso, tipo, monto, cliente_emisor,
                        cuit_emisor, banco, nro_cheque, fecha_cobro,
                        endosado_tenedor, estado, id_ingreso_origen, observaciones,
                        created_at, updated_at
                    ) VALUES (
                        :cid, CAST(:fecha AS date), :tipo, :monto, :cliente,
                        :cuit, :banco, :nro, CAST(NULLIF(:venc, '') AS date),
                        'ECONCATIVO S.A.S.', 'Disponible', :iid, :obs,
                        NOW(), NOW()
                    )
                """), {
                    'cid': cid, 'fecha': fecha_cobro, 'tipo': ch['tipo'], 'monto': ch['monto'],
                    'cliente': cliente_final, 'cuit': cuit_chq, 'banco': ch['banco'], 'nro': ch['nro'],
                    'venc': ch['fecha_venc'], 'iid': i_id_clean,
                    'obs': f"Cobro de Ingreso {i_id_clean} - {cliente_final}"
                })
                created_chq_ids.append(cid)

            return {
                "status": "success",
                "id": i_id_clean,
                "recibo_id": recibo_id,
                "estado": nuevo_estado,
                "cobrado": importe_final,
                "cheques_ids": created_chq_ids
            }

        return self._run_tx("registrar_cobro_ingreso", _tx)

    def get_clientes_con_facturas_pendientes(self):
        """Returns list of clients with unpaid or partially paid invoices (100% Supabase)."""
        clientes = []
        with self._read_conn() as conn:
            rows = conn.execute(text("""
                SELECT TRIM(cliente) as cliente,
                       COUNT(*) as cant_facturas,
                       SUM(GREATEST(0, COALESCE(saldo, total - COALESCE(importe_cobrado, 0) - COALESCE(monto_compensado, 0)))) as total_deuda
                FROM ingresos
                WHERE (estado_cobro IS NULL OR UPPER(TRIM(estado_cobro)) NOT IN ('COBRADO', 'ANULADO'))
                  AND GREATEST(0, COALESCE(saldo, total - COALESCE(importe_cobrado, 0) - COALESCE(monto_compensado, 0))) > 0.01
                  AND cliente IS NOT NULL AND TRIM(cliente) != ''
                  AND (tipo_comprobante IS NULL OR (
                      LOWER(tipo_comprobante) NOT LIKE '%vuelto%'
                      AND LOWER(tipo_comprobante) NOT LIKE '%adelanto%'
                      AND LOWER(tipo_comprobante) NOT LIKE '%seña%'
                  ))
                GROUP BY TRIM(cliente)
                ORDER BY TRIM(cliente) ASC
            """)).mappings().fetchall()
            for r in rows:
                clientes.append({
                    'cliente': r['cliente'],
                    'cant_facturas': int(r['cant_facturas'] or 0),
                    'total_deuda': float(r['total_deuda'] or 0.0)
                })
        return clientes

    def get_facturas_pendientes_cliente(self, cliente_name):
        """Returns all open/pending invoices for a given client (100% Supabase)."""
        cli_clean = str(cliente_name or '').strip()
        if not cli_clean:
            return []
        facturas = []
        with self._read_conn() as conn:
            rows = conn.execute(text("""
                SELECT id_ingreso, fecha_emision, tipo_comprobante, nro_factura_arca,
                       cliente, cuit_cuil, actividad, total, importe_cobrado,
                       COALESCE(monto_compensado, 0) AS monto_compensado, saldo, estado_cobro, observaciones
                FROM ingresos
                WHERE LOWER(TRIM(cliente)) = LOWER(TRIM(:cli))
                  AND (estado_cobro IS NULL OR UPPER(TRIM(estado_cobro)) NOT IN ('COBRADO', 'ANULADO'))
                  AND GREATEST(0, COALESCE(saldo, total - COALESCE(importe_cobrado, 0) - COALESCE(monto_compensado, 0))) > 0.01
                  AND (tipo_comprobante IS NULL OR (
                      LOWER(tipo_comprobante) NOT LIKE '%vuelto%'
                      AND LOWER(tipo_comprobante) NOT LIKE '%adelanto%'
                      AND LOWER(tipo_comprobante) NOT LIKE '%seña%'
                  ))
                ORDER BY fecha_emision ASC, id_ingreso ASC
            """), {'cli': cli_clean}).mappings().fetchall()
            for r in rows:
                tot = round(float(r['total'] or 0.0), 2)
                cob = round(float(r['importe_cobrado'] or 0.0), 2)
                comp = round(float(r['monto_compensado'] or 0.0), 2)
                calc_sal = round(max(0.0, tot - cob - comp), 2)
                s = round(min(calc_sal, max(0.0, float(r['saldo']))), 2) if r['saldo'] is not None else calc_sal
                if s <= 0.01:
                    continue
                facturas.append({
                    'id_ingreso': r['id_ingreso'],
                    'fecha_emision': str(r['fecha_emision'] or '-'),
                    'tipo_comprobante': r['tipo_comprobante'] or 'Factura',
                    'nro_factura_arca': r['nro_factura_arca'] or r['id_ingreso'],
                    'cliente': r['cliente'],
                    'cuit': r['cuit_cuil'] or '',
                    'actividad': r['actividad'] or '',
                    'total': tot,
                    'importe_cobrado': cob,
                    'monto_compensado': comp,
                    'saldo': s,
                    'estado_cobro': r['estado_cobro'] or 'Pendiente de Cobro',
                    'observaciones': r['observaciones'] or ''
                })
        return facturas

    def registrar_cobranza_multiple(self, cdata):
        """
        Registers payment covering multiple invoices for a client in a single unified Receipt (REC-XXXXXX).
        - Generates one unique REC-XXXXXX.
        - Inserts each physical or e-cheq into the 'cheques' table once with status 'Disponible'.
        - Updates each invoice's importe_cobrado, saldo, estado_cobro, fecha_cobro, id_acuerdo, and medio_cobro.
        - Keeps Tesorería and Cartera de Cheques 100% in balance without duplicates.
        """
        cliente_name = str(cdata.get('cliente') or '').strip()
        facturas_input = cdata.get('facturas') or []
        if not cliente_name:
            return {"status": "error", "message": "Debe especificar el cliente de la cobranza."}
        if not facturas_input or not isinstance(facturas_input, list):
            return {"status": "error", "message": "Debe seleccionar al menos una factura para cancelar."}

        fecha_cobro = cdata.get('fecha_cobro') or datetime.now().strftime('%Y-%m-%d')
        transfer_tramos = self._extract_transfer_tramos(
            cdata, fallback_account_keys=('cuenta_banco', 'cuenta_destino')
        )
        m_transf = sum(t['monto'] for t in transfer_tramos)
        m_efectivo = self._to_float(cdata.get('monto_efectivo'))
        m_tarjeta = self._to_float(cdata.get('monto_tarjeta'))
        m_ret_ganancias = self._to_float(cdata.get('monto_ret_ganancias'))
        m_ret_iva = self._to_float(cdata.get('monto_ret_iva'))
        m_ret_iibb = self._to_float(cdata.get('monto_ret_iibb') or cdata.get('monto_retenciones'))
        m_retenciones = m_ret_ganancias + m_ret_iva + m_ret_iibb

        # Process cheques list
        cheques_raw = cdata.get('cheques') or []
        processed_cheques = []
        for ch in cheques_raw:
            m = self._to_float(ch.get('monto'))
            if m > 0:
                t = str(ch.get('tipo') or 'Cheque Físico').strip()
                t = 'E-Cheq' if ('echeq' in t.lower() or 'e-cheq' in t.lower()) else 'Cheque Físico'
                processed_cheques.append({
                    'tipo': t,
                    'monto': m,
                    'nro': str(ch.get('nro') or ch.get('nro_cheque') or '').strip(),
                    'banco': str(ch.get('banco') or ch.get('banco_cheque') or '').strip(),
                    'fecha_venc': str(ch.get('fecha_venc') or ch.get('fecha_cobro') or fecha_cobro).strip()
                })

        m_saldo_favor = self._to_float(cdata.get('monto_saldo_favor'))
        total_cheques = sum(ch['monto'] for ch in processed_cheques)
        total_medios_pagados = m_transf + m_efectivo + m_tarjeta + total_cheques + m_retenciones + m_saldo_favor

        # Calculate total applied to invoices
        total_imputado_facturas = 0.0
        imputaciones_validas = []
        for f in facturas_input:
            iid = str(f.get('id_ingreso') or '').strip()
            m_imp = self._to_float(f.get('monto_imputar'))
            if iid and m_imp > 0.001:
                imputaciones_validas.append({'id_ingreso': iid, 'monto_imputar': m_imp})
                total_imputado_facturas += m_imp

        if not imputaciones_validas:
            return {"status": "error", "message": "El importe a imputar en las facturas debe ser mayor a 0."}

        # Validate sufficient payment (or excess for credit)
        if total_medios_pagados < (total_imputado_facturas - 0.15):
            faltante = total_imputado_facturas - total_medios_pagados
            return {
                "status": "error",
                "message": f"El total de los medios de pago (${total_medios_pagados:,.2f}) es insuficiente para cubrir las facturas imputadas (${total_imputado_facturas:,.2f}). Faltan cubrir ${faltante:,.2f}."
            }

        excedente_saldo_favor = max(0.0, round(total_medios_pagados - total_imputado_facturas, 2))

        cuenta_efectivo = str(cdata.get('cuenta_efectivo') or '').strip()
        cuenta_tarjeta = str(cdata.get('cuenta_tarjeta') or '').strip()

        def _next_seq_from_values(vals, prefix):
            max_num = 0
            p_tag = f"{prefix}-"
            for v in vals:
                s = str(v or '').strip()
                if s.upper().startswith(p_tag):
                    last_part = s.split('-')[-1]
                    if last_part.isdigit():
                        num = int(last_part)
                        if num > max_num:
                            max_num = num
            return max_num + 1

        user_obs = str(cdata.get('observaciones') or '').strip()
        fecha_cobro_clean = sanitize_date_str(fecha_cobro)

        def _tx(conn):
            ok_trf, validated_tramos, trf_err = self._validate_transfer_tramos_in_tx(conn, transfer_tramos)
            if not ok_trf:
                return {"status": "error", "message": trf_err}

            # Build readable combined payment string using canonical validated transfer accounts
            medios_list = []
            for tr in validated_tramos:
                medios_list.append(f"Transferencia: ${tr['monto']:,.2f} - {tr['cuenta']}")
            if m_efectivo > 0:
                cta_ef_txt = f" - {cuenta_efectivo}" if cuenta_efectivo else ""
                medios_list.append(f"Efectivo: ${m_efectivo:,.2f}{cta_ef_txt}")
            if m_tarjeta > 0:
                cta_tarj_txt = f" - {cuenta_tarjeta}" if cuenta_tarjeta else ""
                medios_list.append(f"Tarjeta / Billetera: ${m_tarjeta:,.2f}{cta_tarj_txt}")
            if m_ret_ganancias > 0:
                medios_list.append(f"Retención Ganancias: ${m_ret_ganancias:,.2f}")
            if m_ret_iva > 0:
                medios_list.append(f"Retención IVA: ${m_ret_iva:,.2f}")
            if m_ret_iibb > 0:
                medios_list.append(f"Retención IIBB: ${m_ret_iibb:,.2f}")
            if m_saldo_favor > 0:
                medios_list.append(f"Saldo a Favor C/C: ${m_saldo_favor:,.2f}")
            for ch in processed_cheques:
                detalles = []
                if ch['nro']: detalles.append(f"N° {ch['nro']}")
                if ch['banco']: detalles.append(ch['banco'])
                det_str = f" ({', '.join(detalles)})" if detalles else ""
                medios_list.append(f"{ch['tipo']}{det_str}: ${ch['monto']:,.2f}")
            if excedente_saldo_favor > 0.05:
                medios_list.append(f"Excedente acreditado en C/C: ${excedente_saldo_favor:,.2f}")

            desglose_medios_str = " | ".join(medios_list)

            target_rows = {}
            for imp in imputaciones_validas:
                iid = imp['id_ingreso']
                row_curr = conn.execute(
                    text("SELECT total, importe_cobrado, saldo, observaciones, medio_cobro, COALESCE(monto_compensado, 0) FROM ingresos WHERE id_ingreso = :iid FOR UPDATE"),
                    {'iid': iid}
                ).fetchone()
                if not row_curr:
                    return {"status": "error", "message": f"Factura {iid} no encontrada en ingresos."}
                target_rows[iid] = row_curr

            recibo_id = self._db().next_id_in_tx(conn, 'ingresos', 'REC', 'id_acuerdo')

            created_chq_ids = []
            first_iid = imputaciones_validas[0]['id_ingreso']
            for ch in processed_cheques:
                cid = self._db().next_id_in_tx(conn, 'cheques', 'CHQ', 'id_cheque')
                created_chq_ids.append(cid)
                conn.execute(text("""
                    INSERT INTO cheques (
                        id_cheque, fecha_ingreso, tipo, monto, cliente_emisor,
                        cuit_emisor, banco, nro_cheque, fecha_cobro, endosado_tenedor,
                        estado, id_ingreso_origen, observaciones, created_at, updated_at
                    ) VALUES (
                        :cid, CAST(:fecha AS date), :tipo, :monto, :cliente,
                        :cuit, :banco, :nro, CAST(:f_cobro AS date), 'ECONCATIVO S.A.S.',
                        'Disponible', :iid, :obs, NOW(), NOW()
                    )
                """), {
                    'cid': cid, 'fecha': fecha_cobro_clean, 'tipo': ch['tipo'], 'monto': ch['monto'],
                    'cliente': cliente_name, 'cuit': cdata.get('cuit') or None, 'banco': ch['banco'],
                    'nro': ch['nro'], 'f_cobro': sanitize_date_str(ch['fecha_venc']), 'iid': first_iid,
                    'obs': f"Cobranza Múltiple {recibo_id} ({len(imputaciones_validas)} facturas) - {cliente_name}"
                })

            batch_medio_tag = f"[Recibo {recibo_id}] {desglose_medios_str}"
            for imp in imputaciones_validas:
                iid = imp['id_ingreso']
                m_imp = imp['monto_imputar']
                row_curr = target_rows[iid]
                curr_tot = float(row_curr[0] or 0.0)
                curr_cob = float(row_curr[1] or 0.0)
                curr_obs = str(row_curr[3] or '')
                prev_medio = str(row_curr[4] or '').strip()

                # Respect verifiable Viaje señas/adelantos when computing remaining saldo
                tot_adelantos_cm = 0.0
                if not re.search(r'\[Cobro\s+REC-', curr_obs, re.IGNORECASE):
                    if 'Señas/Adelantos cobrados previamente:' in curr_obs:
                        m_ad_cm = re.search(r'Señas\/Adelantos cobrados previamente:\s*\$?([\d\.,]+)', curr_obs)
                        if m_ad_cm:
                            tot_adelantos_cm = self._to_float(m_ad_cm.group(1))
                    if tot_adelantos_cm <= 0:
                        via_ref_cm = ''
                        m_orig_cm = re.search(r'Operaci[óo]n origen:\s*([A-Za-z0-9\-]+)', curr_obs, re.IGNORECASE)
                        if m_orig_cm:
                            via_ref_cm = m_orig_cm.group(1).strip()
                        else:
                            v_link_cm = conn.execute(
                                text("SELECT id_viaje FROM viajes WHERE id_ingreso_factura = :iid LIMIT 1"),
                                {'iid': iid}
                            ).fetchone()
                            if v_link_cm and v_link_cm[0]:
                                via_ref_cm = str(v_link_cm[0]).strip()
                        if via_ref_cm:
                            adv_sum_cm = conn.execute(text("""
                                SELECT COALESCE(SUM(total), 0) FROM ingresos
                                WHERE observaciones ILIKE :pat
                                  AND (tipo_comprobante ILIKE '%Adelanto%' OR tipo_comprobante ILIKE '%Seña%')
                            """), {'pat': f'%{via_ref_cm}%'}).scalar()
                            tot_adelantos_cm = float(adv_sum_cm or 0.0)

                curr_comp_cm = float(row_curr[5] or 0.0) if len(row_curr) > 5 else 0.0
                pend_real_cm = round(max(0.0, curr_tot - curr_cob - tot_adelantos_cm - curr_comp_cm), 2)
                if m_imp > pend_real_cm + 0.01:
                    return {
                        "status": "error",
                        "message": f"El importe imputado a la factura {iid} (${m_imp:,.2f}) supera su saldo pendiente actual (${pend_real_cm:,.2f})."
                    }
                new_cob = round(curr_cob + m_imp, 2)
                new_saldo = round(max(0.0, curr_tot - new_cob - tot_adelantos_cm - curr_comp_cm), 2)
                new_est = 'COBRADO' if new_saldo <= 0.01 else 'Cobrado Parcial'
                if curr_cob > 0.01 and prev_medio and batch_medio_tag not in prev_medio:
                    new_medio_row = f"{prev_medio} + {batch_medio_tag}"
                else:
                    new_medio_row = batch_medio_tag
                note_extra = f" | [Cobranza Múltiple {recibo_id}: Imputado ${m_imp:,.2f} | Fecha: {fecha_cobro_clean}]"
                if user_obs:
                    note_extra += f" Obs: {user_obs}"
                new_obs_row = f"{curr_obs}{note_extra}".strip(' |')

                conn.execute(text("""
                    UPDATE ingresos SET
                        importe_cobrado = :cob,
                        saldo = :saldo,
                        estado_cobro = :estado,
                        fecha_cobro = CAST(:f_cobro AS date),
                        medio_cobro = :medio,
                        id_acuerdo = :rec_id,
                        observaciones = :obs,
                        updated_at = NOW()
                    WHERE id_ingreso = :iid
                """), {
                    'iid': iid, 'cob': new_cob, 'saldo': new_saldo, 'estado': new_est,
                    'f_cobro': fecha_cobro_clean, 'medio': new_medio_row,
                    'rec_id': recibo_id, 'obs': new_obs_row
                })

            if m_saldo_favor > 0.01:
                cc_sf_id = self._db().next_id_in_tx(conn, 'cuentas_corrientes', 'CC', 'id_movimiento')
                conn.execute(text("""
                    INSERT INTO cuentas_corrientes (
                        id_movimiento, fecha, fecha_vencimiento, cliente, cuit,
                        tipo_comprobante, referencia_id, concepto, debe, haber,
                        observaciones, created_at
                    ) VALUES (
                        :cc_id, CAST(:fecha AS date), CAST(:fecha AS date), :cliente, :cuit,
                        'Aplicación Saldo a Favor', :ref_id, :concepto, :monto, 0.0,
                        :obs, NOW()
                    )
                """), {
                    'cc_id': cc_sf_id, 'fecha': fecha_cobro_clean, 'cliente': cliente_name,
                    'cuit': cdata.get('cuit') or None, 'ref_id': recibo_id,
                    'concepto': f"Imputación de Saldo a Favor a Cobranza Múltiple {recibo_id}",
                    'monto': m_saldo_favor,
                    'obs': f"Cancelación de facturas aplicando Saldo a Favor preexistente en C/C vía Recibo {recibo_id}"
                })

            if excedente_saldo_favor > 0.05:
                cc_exc_id = self._db().next_id_in_tx(conn, 'cuentas_corrientes', 'CC', 'id_movimiento')
                conn.execute(text("""
                    INSERT INTO cuentas_corrientes (
                        id_movimiento, fecha, fecha_vencimiento, cliente, cuit,
                        tipo_comprobante, referencia_id, concepto, debe, haber,
                        observaciones, created_at
                    ) VALUES (
                        :cc_id, CAST(:fecha AS date), CAST(:fecha AS date), :cliente, :cuit,
                        'Saldo a Favor', :ref_id, :concepto, 0.0, :monto,
                        :obs, NOW()
                    )
                """), {
                    'cc_id': cc_exc_id, 'fecha': fecha_cobro_clean, 'cliente': cliente_name,
                    'cuit': cdata.get('cuit') or None, 'ref_id': recibo_id,
                    'concepto': f"Excedente Cobranza Múltiple {recibo_id} ({len(imputaciones_validas)} facturas canceladas)",
                    'monto': excedente_saldo_favor,
                    'obs': f"Pago en exceso al saldo de facturas. Excedente acreditado en C/C a favor del cliente vía Recibo {recibo_id}."
                })

            return {
                "status": "success",
                "id": recibo_id,
                "recibo_id": recibo_id,
                "facturas_count": len(imputaciones_validas),
                "total_cobrado": total_imputado_facturas,
                "excedente_saldo_favor": excedente_saldo_favor,
                "saldo_favor_aplicado": m_saldo_favor,
                "cheques_ids": created_chq_ids,
                "cliente": cliente_name
            }

        return self._run_tx("registrar_cobranza_multiple", _tx)

    def delete_ingreso_factura(self, i_id, delete_viaje_cascade=False):
        """Deletes an invoice / income (ING-XXXXXX) atomically in Supabase and reverses linked movements."""
        i_id_clean = str(i_id or '').strip()
        if not i_id_clean:
            return {"status": "error", "message": "ID de factura no válido."}

        def _tx(conn):
            row = conn.execute(
                text("SELECT * FROM ingresos WHERE id_ingreso = :iid FOR UPDATE"),
                {'iid': i_id_clean}
            ).mappings().fetchone()
            if not row:
                return {"status": "error", "message": f"Factura / Ingreso {i_id_clean} no encontrado."}

            obs_text = str(row.get('observaciones') or '')
            rec_id_linked = str(row.get('id_acuerdo') or '').strip()

            chq_rows = conn.execute(
                text("SELECT id_cheque, estado, monto, nro_cheque FROM cheques WHERE id_ingreso_origen = :iid"),
                {'iid': i_id_clean}
            ).mappings().fetchall()
            for cm in chq_rows:
                st = str(cm.get('estado') or '').strip().lower()
                if st not in ('disponible', 'en cartera'):
                    return {
                        "status": "error",
                        "message": f"No se puede eliminar la factura: el cheque {cm.get('id_cheque')} (N° {cm.get('nro_cheque')}) ya no está disponible (Estado: {cm.get('estado')}). Debe revertir o anular ese uso primero."
                    }

            comp_cnt = conn.execute(
                text("SELECT COUNT(*) FROM compensaciones_cc WHERE id_ingreso = :iid AND COALESCE(estado, 'Activa') = 'Activa'"),
                {'iid': i_id_clean}
            ).scalar() or 0
            if comp_cnt > 0:
                return {
                    "status": "error",
                    "message": "No se puede eliminar la factura porque tiene compensaciones de cuenta corriente activas asociadas."
                }

            v_rows = conn.execute(
                text("SELECT id_viaje FROM viajes WHERE id_ingreso_factura = :iid"),
                {'iid': i_id_clean}
            ).fetchall()
            assoc_viaje_ids = [str(r[0]).strip() for r in v_rows if r and r[0]]
            if not assoc_viaje_ids and obs_text:
                assoc_viaje_ids = list(dict.fromkeys(re.findall(r'\b(?:VIA|SRV)-\d+\b', obs_text)))

            assoc_presupuesto_ids = []
            for vid in assoc_viaje_ids:
                p_row = conn.execute(
                    text("SELECT id_presupuesto FROM presupuestos WHERE id_viaje_asociado = :vid LIMIT 1"),
                    {'vid': vid}
                ).fetchone()
                if p_row and p_row[0]:
                    assoc_presupuesto_ids.append(str(p_row[0]).strip())

            conn.execute(text("DELETE FROM cheques WHERE id_ingreso_origen = :iid"), {'iid': i_id_clean})
            conn.execute(text("DELETE FROM cuentas_corrientes WHERE referencia_id = :iid"), {'iid': i_id_clean})

            if assoc_viaje_ids:
                if delete_viaje_cascade:
                    for vid in assoc_viaje_ids:
                        conn.execute(text("DELETE FROM viajes WHERE id_viaje = :vid"), {'vid': vid})
                    for pid in assoc_presupuesto_ids:
                        conn.execute(text("DELETE FROM presupuestos WHERE id_presupuesto = :pid"), {'pid': pid})
                else:
                    for vid in assoc_viaje_ids:
                        conn.execute(text("""
                            UPDATE viajes SET
                                estado_facturacion = 'Pendiente',
                                id_ingreso_factura = NULL,
                                km_hs_texto = REGEXP_REPLACE(COALESCE(km_hs_texto, ''), '\\s*\\(FINALIZADO\\)', '', 'i'),
                                updated_at = NOW()
                            WHERE id_viaje = :vid
                        """), {'vid': vid})

            conn.execute(text("DELETE FROM ingresos WHERE id_ingreso = :iid"), {'iid': i_id_clean})

            # If this invoice was the last one referencing a REC-XXXXXX in CC, clean up orphan CC rows for that REC
            if rec_id_linked.startswith('REC-'):
                rem_sibs = conn.execute(
                    text("SELECT count(*) FROM ingresos WHERE id_acuerdo = :rid"),
                    {'rid': rec_id_linked}
                ).scalar() or 0
                if rem_sibs == 0:
                    conn.execute(text("DELETE FROM cuentas_corrientes WHERE referencia_id = :rid"), {'rid': rec_id_linked})

            msg = f"Factura {i_id_clean} eliminada correctamente. Movimientos y cheques asociados revertidos."
            if assoc_viaje_ids:
                joined_vids = ", ".join(assoc_viaje_ids)
                if delete_viaje_cascade:
                    msg += f" Se eliminaron también las operaciones vinculadas ({joined_vids})."
                else:
                    msg += f" Las operaciones vinculadas ({joined_vids}) volvieron a estado 'Pendiente de Facturar'."

            return {"status": "success", "id": i_id_clean, "message": msg}

        return self._run_tx("delete_ingreso_factura", _tx)

    def _build_recibo_data_from_rows(self, rows_list, target_clean, fallback_rec_id=None):
        """Builds a unified receipt payload (used by both Supabase and Excel paths) without duplicate keys."""
        if not rows_list:
            return None

        r0 = rows_list[0]
        rec_from_r0, _, _ = self._extract_recibo_ref(r0)
        if target_clean.upper().startswith('REC-'):
            recibo_id = target_clean
        elif rec_from_r0:
            recibo_id = rec_from_r0
        elif fallback_rec_id:
            recibo_id = fallback_rec_id
        else:
            recibo_id = f"REC-{self._get_row_prop(r0, ['ID ingreso', 'id_ingreso']) or target_clean}"

        facturas_detalle = []
        total_acum = 0.0
        neto_acum = 0.0
        cobrado_acum = 0.0
        for row_item in rows_list:
            tot_i = self._to_float(self._get_row_prop(row_item, ['Total', 'total']))
            neto_i = self._to_float(self._get_row_prop(row_item, ['Neto', 'neto']))
            cob_i = self._extract_imputado_for_recibo(row_item, recibo_id)
            saldo_i = self._to_float(self._get_row_prop(row_item, ['Saldo', 'saldo']))
            iid_i = self._get_row_prop(row_item, ['ID ingreso', 'id_ingreso'])
            nro_i = self._get_row_prop(row_item, ['Nº factura ARCA', 'N° factura ARCA', 'nro_factura_arca']) or iid_i
            tipo_i = self._get_row_prop(row_item, ['Tipo comprobante', 'tipo_comprobante']) or 'Factura A'
            fem_i = str(self._get_row_prop(row_item, ['Fecha emisión', 'Fecha emision', 'fecha_emision']) or '-')
            total_acum += tot_i
            neto_acum += neto_i
            cobrado_acum += cob_i
            facturas_detalle.append({
                'id_ingreso': iid_i,
                'nro_factura': nro_i,
                'tipo_comprobante': tipo_i,
                'fecha_emision': fem_i,
                'total': round(tot_i, 2),
                'importe_cobrado': round(cob_i, 2),
                'saldo': round(saldo_i, 2),
            })

        is_mult = len(rows_list) > 1
        grouped_entries, ambiguous_list = self._group_ingresos_by_recibo(rows_list)
        matching_amb = [a for a in ambiguous_list if a.get('recibo_id') == recibo_id]
        ambiguous_info = matching_amb[0] if matching_amb else (ambiguous_list[0] if ambiguous_list and not any(e.get('recibo_id') == recibo_id for e in grouped_entries) else None)
        is_unresolved_ambiguity = bool(
            ambiguous_info and ambiguous_info.get('resolucion') == 'ambiguo_sin_resolucion_automatica'
        )

        medios_dict = {}
        excedente_amt = 0.0
        canonical_medio = ''

        if not is_unresolved_ambiguity:
            # Always isolate the exact entry/segment matching this recibo_id (both multi-invoice and single-invoice!)
            matching_entries = [e for e in grouped_entries if e.get('recibo_id') == recibo_id] or grouped_entries
            chosen_entry = matching_entries[0] if matching_entries else None
            if chosen_entry:
                canonical_medio = str(chosen_entry.get('medio') or '').strip()
                chained_parts = self._split_chained_medio_parts(canonical_medio)
                if len(chained_parts) > 1:
                    tag_pat = re.compile(rf'^\[Recibo\s+{re.escape(recibo_id)}\]', re.IGNORECASE)
                    rec_parts = [p for p in chained_parts if tag_pat.search(p)]
                    if rec_parts:
                        chained_parts = rec_parts

                for ch_part in chained_parts:
                    fallback_amt = cobrado_acum if len(chained_parts) == 1 else 0.0
                    segs = self._parse_medio_segments(ch_part, fallback_total=fallback_amt)
                    for seg in segs:
                        if seg['is_excedente']:
                            excedente_amt += seg['amount']
                            continue
                        if seg['amount'] <= 0:
                            continue
                        lbl = seg['label']
                        acc = seg['account']
                        if acc and acc.lower() not in lbl.lower():
                            disp_key = f"{lbl} ({acc})"
                        else:
                            disp_key = lbl
                        medios_dict[disp_key] = round(medios_dict.get(disp_key, 0.0) + seg['amount'], 2)

        obs_raw = str(self._get_row_prop(r0, ['Observaciones', 'observaciones']) or '').strip()
        # Filtrar etiquetas internas de otros recibos encadenados para que el PDF solo muestre referencias de ESTE recibo
        if obs_raw and recibo_id:
            obs_segments = [s.strip() for s in obs_raw.split('|') if s.strip()]
            filtered_obs_segments = []
            for seg in obs_segments:
                m_other = re.search(r'\[(?:Cobranza\s+M[uú]ltiple|Cobro)\s+(REC-[^\]:\s]+):', seg, re.IGNORECASE)
                if m_other and m_other.group(1).strip().upper() != recibo_id.upper():
                    continue
                filtered_obs_segments.append(seg)
            obs_base = " | ".join(filtered_obs_segments)
        else:
            obs_base = obs_raw
        # Parse retenciones from observaciones if not already present in medios_dict
        if obs_base and not is_unresolved_ambiguity:
            medios_lower_dump = str(medios_dict).lower()
            if 'ganancia' not in medios_lower_dump:
                m_gan = re.search(r'RETENCI[OÓ]N\s+GANANCIAS?[:\$]?\s*\$?([\d\.,]+)', obs_base, re.IGNORECASE)
                if m_gan:
                    v_g = self._to_float(m_gan.group(1).strip())
                    if v_g > 0:
                        medios_dict['Retención Ganancias'] = v_g
            if 'iva' not in str(medios_dict).lower():
                m_iva = re.search(r'RETENCI[OÓ]N\s+IVA[:\$]?\s*\$?([\d\.,]+)', obs_base, re.IGNORECASE)
                if m_iva:
                    v_i = self._to_float(m_iva.group(1).strip())
                    if v_i > 0:
                        medios_dict['Retención IVA'] = v_i
            if 'retenci' not in str(medios_dict).lower():
                m_ret = re.search(r'RETENCI[OÓ]N\s*([A-Za-z\s]+)?[:\$]?\s*\$?([\d\.,]+)', obs_base, re.IGNORECASE)
                if m_ret:
                    concept_raw = m_ret.group(1).strip() if m_ret.group(1) else 'Fiscal'
                    amt_val = self._to_float(m_ret.group(2).strip())
                    if amt_val > 0:
                        medios_dict[f"Retención {concept_raw.title()}"] = amt_val

        obs_final = obs_base
        if excedente_amt > 0.05 and 'excedente' not in obs_final.lower():
            exc_note = f"Excedente acreditado en C/C: ${excedente_amt:,.2f}"
            obs_final = f"{obs_final} | {exc_note}".strip(' |')
        if is_unresolved_ambiguity:
            warn_note = f"[ADVERTENCIA: Desglose ambiguo/contradictorio en {recibo_id}; verificar manualmente]"
            obs_final = f"{obs_final} | {warn_note}".strip(' |')

        nro_factura_str = f"Múltiples ({len(rows_list)} Facturas)" if is_mult else (facturas_detalle[0]['nro_factura'] or '-')
        tipo_comp_str = "Cobranza Múltiple" if is_mult else facturas_detalle[0]['tipo_comprobante']
        total_final = round(total_acum, 2)
        if medios_dict:
            cobrado_final = round(sum(v for v in medios_dict.values() if v > 0), 2)
        else:
            cobrado_final = round(cobrado_acum, 2)

        return {
            'recibo_id': recibo_id,
            'tipo_comprobante': tipo_comp_str,
            'nro_factura': nro_factura_str,
            'facturas_detalle': facturas_detalle,
            'ingreso_id': facturas_detalle[0]['id_ingreso'],
            'fecha_cobro': self._extract_fecha_for_recibo(r0, recibo_id),
            'fecha_emision': facturas_detalle[0]['fecha_emision'],
            'cliente': self._get_row_prop(r0, ['Cliente', 'cliente']) or 'Cliente',
            'cuit': self._get_row_prop(r0, ['CUIT/CUIL', 'CUIT', 'cuit_cuil']) or '-',
            'actividad': self._get_row_prop(r0, ['Actividad', 'actividad']) or 'Servicio Operativo',
            'chofer': self._get_row_prop(r0, ['Chofer', 'chofer']) or '-',
            'unidad': self._get_row_prop(r0, ['Unidad', 'unidad']) or '-',
            'neto': round(neto_acum if is_mult else self._to_float(self._get_row_prop(r0, ['Neto', 'neto'])), 2),
            'iva_pct': self._to_float(self._get_row_prop(r0, ['IVA %', 'iva_pct']), 21),
            'total': total_final,
            'importe_cobrado': cobrado_final,
            'medio_cobro': self._strip_recibo_prefix(canonical_medio) if canonical_medio else '',
            'medios_pago_dict': medios_dict,
            'excedente_saldo_favor': round(excedente_amt, 2),
            'observaciones': obs_final,
            'ambiguous': bool(ambiguous_info),
            'ambiguous_info': ambiguous_info,
        }

    def get_recibo_data(self, target_id):
        """Fetches all operational, billing, and payment method details for generating the PDF receipt (100% Supabase)."""
        target_clean = str(target_id or '').strip()
        if not target_clean:
            return None

        resolved_target = target_clean
        with self._read_conn() as conn:
            if target_clean.upper().startswith('REC-'):
                all_rows = conn.execute(text("""
                    SELECT * FROM ingresos
                    WHERE id_acuerdo = :tid
                       OR medio_cobro ILIKE :rec_pat
                       OR observaciones ILIKE :obs_pat
                    ORDER BY id_ingreso ASC
                """), {
                    'tid': target_clean,
                    'rec_pat': f"%[Recibo {target_clean}]%",
                    'obs_pat': f"% {target_clean}:%"
                }).mappings().fetchall()
                rows_list = [dict(row) for row in all_rows]
            else:
                first_rows = conn.execute(text("""
                    SELECT * FROM ingresos
                    WHERE id_ingreso = :tid OR id_acuerdo = :tid
                    ORDER BY id_ingreso ASC
                """), {'tid': target_clean}).mappings().fetchall()
                rows_list = [dict(row) for row in first_rows]
                if len(rows_list) == 1:
                    # Prefer the latest receipt (id_acuerdo) when opening from an invoice ID
                    id_ac = str(rows_list[0].get('id_acuerdo') or '').strip()
                    rec_id_tag, has_tag, _ = self._extract_recibo_ref(rows_list[0])
                    chosen_rec = id_ac if id_ac.upper().startswith('REC-') else (rec_id_tag if has_tag else '')
                    if chosen_rec:
                        resolved_target = chosen_rec
                        sib_rows = conn.execute(text("""
                            SELECT * FROM ingresos
                            WHERE id_acuerdo = :rid
                               OR medio_cobro ILIKE :rec_pat
                               OR observaciones ILIKE :obs_pat
                            ORDER BY id_ingreso ASC
                        """), {
                            'rid': chosen_rec,
                            'rec_pat': f"%[Recibo {chosen_rec}]%",
                            'obs_pat': f"% {chosen_rec}:%"
                        }).mappings().fetchall()
                        if sib_rows:
                            rows_list = [dict(row) for row in sib_rows]

        if not rows_list:
            return None
        return self._build_recibo_data_from_rows(rows_list, resolved_target)

    # MASTER ENTITIES ADDERS & VALIDATION (100% SUPABASE)
    def validate_cliente(self, cdata, exclude_id=None):
        """
        Valida que los datos del cliente cumplan con los requisitos de negocio (100% Supabase):
        - Razón Social obligatoria y no duplicada.
        - CUIT/CUIL obligatorio, con formato válido y no repetido.
        - Correo Electrónico con formato válido y único (si se informó).
        """
        c_id = str(exclude_id or '').strip()
        c_nombre = str(cdata.get('nombre') or cdata.get('razon_social') or '').strip()
        c_cuit = str(cdata.get('cuit') or '').strip()
        c_email = str(cdata.get('email') or cdata.get('correo') or '').strip().lower()

        if not c_nombre:
            return {"valid": False, "field": "nombre", "message": "La Razón Social o Nombre Completo es obligatorio."}
        if not c_cuit:
            return {"valid": False, "field": "cuit", "message": "El CUIT / CUIL es obligatorio."}
        if c_email and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", c_email):
            return {"valid": False, "field": "email", "message": f"El correo electrónico '{c_email}' no tiene un formato válido."}

        cuit_digits = re.sub(r'\D', '', c_cuit)
        existing_clients = []
        with self._read_conn() as conn:
            rows = conn.execute(text("SELECT id_cliente, razon_social, cuit_cuil, correo, estado FROM clientes")).fetchall()
            for r in rows:
                existing_clients.append({
                    'id': str(r[0] or '').strip(),
                    'nombre': str(r[1] or '').strip(),
                    'cuit': str(r[2] or '').strip(),
                    'email': str(r[3] or '').strip().lower(),
                    'estado': str(r[4] or '').strip().lower()
                })

        for ec in existing_clients:
            if c_id and ec['id'] == c_id:
                continue
            if ec['estado'] == 'eliminado':
                continue
            ec_nombre = ec['nombre'] or ec['id']
            ec_cuit = ec['cuit']
            if ec_cuit and c_cuit:
                ec_cuit_digits = re.sub(r'\D', '', ec_cuit)
                if (len(cuit_digits) >= 8 and len(ec_cuit_digits) >= 8 and cuit_digits == ec_cuit_digits) or (c_cuit.lower() == ec_cuit.lower()):
                    return {
                        "valid": False,
                        "field": "cuit",
                        "message": f"Ya existe un cliente registrado con el CUIT/CUIL '{c_cuit}' ({ec_nombre}, ID: {ec['id']})."
                    }
            if ec['email'] and c_email and c_email == ec['email']:
                return {
                    "valid": False,
                    "field": "email",
                    "message": f"Ya existe un cliente registrado con el correo electrónico '{c_email}' ({ec_nombre}, ID: {ec['id']})."
                }
            if ec['nombre'] and c_nombre.lower() == ec['nombre'].lower():
                return {
                    "valid": False,
                    "field": "nombre",
                    "message": f"Ya existe un cliente registrado con el nombre o razón social '{c_nombre}' (ID: {ec['id']})."
                }

        return {"valid": True}

    def add_cliente(self, cdata):
        validation = self.validate_cliente(cdata, exclude_id=None)
        if not validation['valid']:
            return {"status": "error", "message": validation['message'], "field": validation.get('field')}

        c_nombre = str(cdata.get('nombre') or cdata.get('razon_social', '')).strip()
        c_cuit = str(cdata.get('cuit', '')).strip()
        c_tipo = str(cdata.get('tipo', 'Empresa') or 'Empresa').strip()
        c_iva = str(cdata.get('condicion_iva', 'Responsable Inscripto') or 'Responsable Inscripto').strip()
        c_tel = str(cdata.get('telefono', '')).strip()
        c_email = str(cdata.get('email') or cdata.get('correo', '')).strip()
        c_dom = str(cdata.get('domicilio', '')).strip()
        c_obs = str(cdata.get('observaciones', '')).strip()

        def _tx(conn):
            new_id = self._db().next_id_in_tx(conn, 'clientes', 'CLI', 'id_cliente')
            conn.execute(text("""
                INSERT INTO clientes (id_cliente, razon_social, cuit_cuil, tipo_cliente, condicion_iva, telefono, correo, domicilio, estado, observaciones, updated_at)
                VALUES (:id, :nom, :cuit, :tipo, :iva, :tel, :correo, :dom, 'Activo', :obs, NOW())
            """), {
                'id': new_id, 'nom': c_nombre, 'cuit': c_cuit, 'tipo': c_tipo,
                'iva': c_iva, 'tel': c_tel, 'correo': c_email, 'dom': c_dom, 'obs': c_obs
            })
            return {"status": "success", "id": new_id, "nombre": c_nombre, "cuit": c_cuit, "email": c_email}

        return self._run_tx("add_cliente", _tx)

    def update_cliente(self, c_id, cdata):
        validation = self.validate_cliente(cdata, exclude_id=c_id)
        if not validation['valid']:
            return {"status": "error", "message": validation['message'], "field": validation.get('field')}

        nom_val = cdata.get('nombre') if 'nombre' in cdata else cdata.get('razon_social')
        cuit_val = cdata.get('cuit')
        tipo_val = cdata.get('tipo')
        iva_val = cdata.get('condicion_iva') if 'condicion_iva' in cdata else cdata.get('iva')
        tel_val = cdata.get('telefono')
        mail_val = cdata.get('email') if 'email' in cdata else cdata.get('correo')
        dom_val = cdata.get('domicilio')
        est_val = cdata.get('estado')
        obs_val = cdata.get('observaciones')

        def _tx(conn):
            update_fields = []
            params = {'cid': str(c_id).strip()}
            if nom_val is not None:
                update_fields.append("razon_social = :nom")
                params['nom'] = str(nom_val).strip()
            if cuit_val is not None:
                update_fields.append("cuit_cuil = :cuit")
                params['cuit'] = str(cuit_val).strip()
            if tipo_val is not None:
                update_fields.append("tipo_cliente = :tipo")
                params['tipo'] = str(tipo_val).strip()
            if iva_val is not None:
                update_fields.append("condicion_iva = :iva")
                params['iva'] = str(iva_val).strip()
            if tel_val is not None:
                update_fields.append("telefono = :tel")
                params['tel'] = str(tel_val).strip()
            if mail_val is not None:
                update_fields.append("correo = :correo")
                params['correo'] = str(mail_val).strip()
            if dom_val is not None:
                update_fields.append("domicilio = :dom")
                params['dom'] = str(dom_val).strip()
            if est_val is not None:
                update_fields.append("estado = :estado")
                params['estado'] = str(est_val).strip()
            if obs_val is not None:
                update_fields.append("observaciones = :obs")
                params['obs'] = str(obs_val).strip()

            if update_fields:
                update_fields.append("updated_at = NOW()")
                sql = f"UPDATE clientes SET {', '.join(update_fields)} WHERE id_cliente = :cid RETURNING razon_social"
                row = conn.execute(text(sql), params).fetchone()
                if not row:
                    return {"status": "error", "message": f"Cliente {c_id} no encontrado."}
                final_nom = row[0]
            else:
                row = conn.execute(text("SELECT razon_social FROM clientes WHERE id_cliente = :cid"), {'cid': str(c_id).strip()}).fetchone()
                if not row:
                    return {"status": "error", "message": f"Cliente {c_id} no encontrado."}
                final_nom = row[0]
            return {"status": "success", "id": str(c_id).strip(), "nombre": final_nom}

        return self._run_tx("update_cliente", _tx)

    def check_cliente_dependencies(self, c_id, client_name="", cuit=""):
        """Verifica en Supabase si el cliente posee registros activos en VIAJES, INGRESOS, PRESUPUESTOS o CUENTAS_CORRIENTES."""
        c_id = str(c_id or '').strip()
        client_name = str(client_name or '').strip().lower()
        cuit = str(cuit or '').strip()

        with self._read_conn() as conn:
            v = conn.execute(text("""
                SELECT count(*) FROM viajes
                WHERE LOWER(TRIM(cliente)) = :cname OR TRIM(cliente) = :cid
            """), {'cname': client_name, 'cid': c_id}).scalar() or 0
            i = conn.execute(text("""
                SELECT count(*) FROM ingresos
                WHERE LOWER(TRIM(cliente)) = :cname OR TRIM(cliente) = :cid OR (:cuit <> '' AND cuit_cuil = :cuit)
            """), {'cname': client_name, 'cid': c_id, 'cuit': cuit}).scalar() or 0
            p = conn.execute(text("""
                SELECT count(*) FROM presupuestos
                WHERE LOWER(TRIM(cliente)) = :cname OR TRIM(cliente) = :cid
            """), {'cname': client_name, 'cid': c_id}).scalar() or 0
            cc = conn.execute(text("""
                SELECT count(*) FROM cuentas_corrientes
                WHERE LOWER(TRIM(cliente)) = :cname OR TRIM(cliente) = :cid
            """), {'cname': client_name, 'cid': c_id}).scalar() or 0

        return {
            'viajes': int(v),
            'ingresos': int(i),
            'presupuestos': int(p),
            'cuentas_corrientes': int(cc),
            'total': int(v + i + p + cc)
        }

    def delete_cliente(self, c_id):
        cid_clean = str(c_id or '').strip()
        with self._read_conn() as conn:
            row = conn.execute(
                text("SELECT razon_social, cuit_cuil FROM clientes WHERE id_cliente = :cid"),
                {'cid': cid_clean}
            ).fetchone()
        if not row:
            return {"status": "error", "message": f"Cliente {cid_clean} no encontrado."}

        c_name = str(row[0] or '').strip()
        c_cuit = str(row[1] or '').strip()
        deps = self.check_cliente_dependencies(cid_clean, c_name, c_cuit)
        if deps['total'] > 0:
            details = []
            if deps['viajes']: details.append(f"{deps['viajes']} viaje(s)")
            if deps['ingresos']: details.append(f"{deps['ingresos']} factura(s)/ingreso(s)")
            if deps['presupuestos']: details.append(f"{deps['presupuestos']} presupuesto(s)")
            if deps['cuentas_corrientes']: details.append(f"{deps['cuentas_corrientes']} movimiento(s) de cuenta corriente")
            nombre_display = c_name if c_name else cid_clean
            return {
                "status": "error",
                "message": f"No se puede eliminar el cliente '{nombre_display}' ({cid_clean}) porque tiene operaciones asociadas: {', '.join(details)}. Elimine o reasigne sus comprobantes para preservar la integridad contable."
            }

        def _tx(conn):
            conn.execute(text("DELETE FROM clientes WHERE id_cliente = :cid"), {'cid': cid_clean})
            return {"status": "success", "id": cid_clean}

        return self._run_tx("delete_cliente", _tx)

    def add_unidad(self, udata):
        u_tipo = str(udata.get('tipo', 'Camión')).strip()
        u_desc = str(udata.get('descripcion', '')).strip()
        u_pat = str(udata.get('patente') or udata.get('dominio_patente', '')).strip()
        u_marca = str(udata.get('marca', '')).strip()
        u_modelo = str(udata.get('modelo', '')).strip()
        u_anio = self._clean_int(udata.get('anio'))
        u_seg = self._clean_date(udata.get('seguro_vence'))
        u_rto = self._clean_date(udata.get('rto_vence') or udata.get('rto_itv_vence'))
        u_obs = str(udata.get('observaciones', '')).strip()

        def _tx(conn):
            new_id = self._db().next_id_in_tx(conn, 'unidades', 'UNI', 'id_unidad')
            conn.execute(text("""
                INSERT INTO unidades (
                    id_unidad, tipo, descripcion, dominio_patente, marca, modelo,
                    anio, estado, seguro_vence, rto_itv_vence, observaciones, updated_at
                ) VALUES (
                    :id, :tipo, :desc, :pat, :marca, :modelo,
                    :anio, 'Activo', :seg, :rto, :obs, NOW()
                )
            """), {
                'id': new_id, 'tipo': u_tipo, 'desc': u_desc, 'pat': u_pat or None,
                'marca': u_marca, 'modelo': u_modelo, 'anio': u_anio,
                'seg': u_seg, 'rto': u_rto, 'obs': u_obs
            })
            return {"status": "success", "id": new_id, "patente": u_pat}

        return self._run_tx("add_unidad", _tx)

    def update_unidad(self, u_id, udata):
        uid_clean = str(u_id or '').strip()

        def _tx(conn):
            update_fields = []
            params = {'uid': uid_clean}
            if 'tipo' in udata:
                update_fields.append("tipo = :tipo")
                params['tipo'] = str(udata['tipo']).strip()
            if 'descripcion' in udata:
                update_fields.append("descripcion = :desc")
                params['desc'] = str(udata['descripcion']).strip()
            if 'patente' in udata or 'dominio_patente' in udata:
                update_fields.append("dominio_patente = :pat")
                params['pat'] = str(udata.get('patente') or udata.get('dominio_patente', '')).strip() or None
            if 'marca' in udata:
                update_fields.append("marca = :marca")
                params['marca'] = str(udata['marca']).strip()
            if 'modelo' in udata:
                update_fields.append("modelo = :modelo")
                params['modelo'] = str(udata['modelo']).strip()
            if 'anio' in udata:
                update_fields.append("anio = :anio")
                params['anio'] = self._clean_int(udata['anio'])
            if 'seguro_vence' in udata:
                update_fields.append("seguro_vence = :seg")
                params['seg'] = self._clean_date(udata['seguro_vence'])
            if 'rto_vence' in udata or 'rto_itv_vence' in udata:
                update_fields.append("rto_itv_vence = :rto")
                params['rto'] = self._clean_date(udata.get('rto_vence') or udata.get('rto_itv_vence'))
            if 'estado' in udata:
                update_fields.append("estado = :estado")
                params['estado'] = str(udata['estado']).strip()
            if 'observaciones' in udata:
                update_fields.append("observaciones = :obs")
                params['obs'] = str(udata['observaciones']).strip()

            if update_fields:
                update_fields.append("updated_at = NOW()")
                sql = f"UPDATE unidades SET {', '.join(update_fields)} WHERE id_unidad = :uid"
                res = conn.execute(text(sql), params)
                if res.rowcount == 0:
                    return {"status": "error", "message": f"Unidad {uid_clean} no encontrada."}
            return {"status": "success", "id": uid_clean, "patente": udata.get('patente') or udata.get('dominio_patente')}

        return self._run_tx("update_unidad", _tx)

    def check_unidad_dependencies(self, u_id, patente=""):
        u_id = str(u_id or '').strip()
        patente = str(patente or '').strip().lower()
        with self._read_conn() as conn:
            pat_pattern = f"%{patente}%" if (patente and len(patente) >= 3) else "__NO_PAT__"
            v = conn.execute(text("""
                SELECT count(*) FROM viajes
                WHERE LOWER(COALESCE(unidad, '')) LIKE :pat OR TRIM(COALESCE(unidad, '')) = :uid
            """), {'pat': pat_pattern, 'uid': u_id}).scalar() or 0
            o = conn.execute(text("""
                SELECT count(*) FROM ordenes_compra
                WHERE LOWER(COALESCE(unidad, '')) LIKE :pat OR TRIM(COALESCE(unidad, '')) = :uid
            """), {'pat': pat_pattern, 'uid': u_id}).scalar() or 0
        return {'viajes': int(v), 'ordenes': int(o), 'total': int(v + o)}

    def delete_unidad(self, u_id):
        uid_clean = str(u_id or '').strip()
        with self._read_conn() as conn:
            row = conn.execute(
                text("SELECT dominio_patente FROM unidades WHERE id_unidad = :uid"),
                {'uid': uid_clean}
            ).fetchone()
        if not row:
            return {"status": "error", "message": f"Unidad {uid_clean} no encontrada."}

        patente = str(row[0] or '').strip()
        deps = self.check_unidad_dependencies(uid_clean, patente)
        if deps['total'] > 0:
            details = []
            if deps['viajes']: details.append(f"{deps['viajes']} viaje(s)")
            if deps['ordenes']: details.append(f"{deps['ordenes']} orden(es) de compra")
            return {
                "status": "error",
                "message": f"No se puede eliminar la unidad '{patente or uid_clean}' porque está asignada a: {', '.join(details)}. Elimine o reasigne sus registros primero."
            }

        def _tx(conn):
            conn.execute(text("DELETE FROM unidades WHERE id_unidad = :uid"), {'uid': uid_clean})
            return {"status": "success", "id": uid_clean}

        return self._run_tx("delete_unidad", _tx)

    def add_empleado(self, edata):
        licencias = edata.get('licencias', [])
        if licencias and isinstance(licencias, list):
            tipo_lic = ", ".join(l.get('tipo', '') for l in licencias if l.get('tipo'))
            if len(licencias) > 1:
                lic_vence = json.dumps(licencias, ensure_ascii=False)
            elif len(licencias) == 1:
                lic_vence = licencias[0].get('vencimiento', '')
            else:
                lic_vence = ''
        else:
            tipo_lic = edata.get('tipo_licencia', 'LINTI')
            lic_vence = edata.get('licencia_vence', '')

        raw_dni = str(edata.get('dni', '')).strip()
        clean_dni = re.sub(r'\D', '', raw_dni)[:8] if raw_dni else ''
        raw_cbu = str(edata.get('cbu', '')).strip()
        clean_cbu = re.sub(r'\D', '', raw_cbu)[:22] if raw_cbu else ''
        alias_cbu = str(edata.get('alias_cbu', '')).strip()
        sueldo_val = self._to_float(edata.get('sueldo_fijo', 0))
        com_pct_val = max(0.0, min(100.0, self._to_float(edata.get('comision_pct', 0))))

        def _tx(conn):
            new_id = self._db().next_id_in_tx(conn, 'empleados', 'EMP', 'id_empleado')
            conn.execute(text("""
                INSERT INTO empleados (
                    id_empleado, apellido_nombre, dni, cuil, fecha_nacimiento,
                    estado_civil, domicilio_real_actual, barrio_zona, localidad,
                    telefono, email, contacto_emergencia, vinculo_parentesco,
                    domicilio_contacto, localidad_contacto, telefono_contacto,
                    banco, titular_cuenta, cbu, alias_cbu,
                    fecha_inicio, fecha_ingreso, puesto, jornada, modalidad_trabajo,
                    remuneracion, sueldo_fijo, sueldo_basico, comision_pct, modalidad_pago,
                    seguro_art, tipo_licencia, licencia_vence,
                    talle_remera, talle_campera, talle_pantalon, calzado,
                    estado, observaciones, updated_at
                ) VALUES (
                    :id, :nom, :dni, :cuil, :fnac,
                    :eciv, :dom, :barr, :loc,
                    :tel, :email, :em_nom, :em_vin,
                    :em_dom, :em_loc, :em_tel,
                    :banco, :titular, :cbu, :alias,
                    :finicio, :finicio, :puesto, :jornada, :mod_trab,
                    :remu, :sueldo, :sueldo, :com_pct, :mod_pago,
                    :art, :tipo_lic, :lic_vence,
                    :tremera, :tcampera, :tpantalon, :calzado,
                    :estado, :obs, NOW()
                )
            """), {
                'id': new_id,
                'nom': edata.get('nombre', ''),
                'dni': clean_dni,
                'cuil': edata.get('cuil', ''),
                'fnac': self._clean_date(edata.get('fecha_nacimiento')),
                'eciv': edata.get('estado_civil', 'Soltero'),
                'dom': edata.get('domicilio', ''),
                'barr': edata.get('barrio', ''),
                'loc': edata.get('localidad', ''),
                'tel': edata.get('telefono', ''),
                'email': edata.get('email', ''),
                'em_nom': edata.get('emergencia_nombre', ''),
                'em_vin': edata.get('emergencia_vinculo', ''),
                'em_dom': edata.get('emergencia_domicilio', ''),
                'em_loc': edata.get('emergencia_localidad', ''),
                'em_tel': edata.get('emergencia_telefono', ''),
                'banco': edata.get('banco', ''),
                'titular': edata.get('titular_cuenta', ''),
                'cbu': clean_cbu,
                'alias': alias_cbu,
                'finicio': self._clean_date(edata.get('fecha_inicio')),
                'puesto': edata.get('puesto', 'Chofer'),
                'jornada': edata.get('jornada', 'Completa'),
                'mod_trab': edata.get('modalidad_trabajo', ''),
                'remu': str(edata.get('remuneracion', '') or '').strip(),
                'sueldo': sueldo_val,
                'com_pct': com_pct_val,
                'mod_pago': edata.get('modalidad_pago', 'Transferencia'),
                'art': edata.get('seguro_art', ''),
                'tipo_lic': tipo_lic,
                'lic_vence': lic_vence,
                'tremera': edata.get('talle_remera', 'M'),
                'tcampera': edata.get('talle_campera', 'M'),
                'tpantalon': str(edata.get('talle_pantalon', '42')).strip(),
                'calzado': str(edata.get('calzado', '40')).strip(),
                'estado': str(edata.get('estado') or 'Activo').strip(),
                'obs': edata.get('observaciones', '')
            })
            return {"status": "success", "id": new_id, "nombre": edata.get('nombre')}

        return self._run_tx("add_empleado", _tx)

    def update_empleado(self, e_id, edata):
        edata = dict(edata or {})
        licencias = edata.get('licencias', [])
        tipo_lic = None
        lic_vence = None
        if licencias and isinstance(licencias, list):
            tipo_lic = ", ".join(l.get('tipo', '') for l in licencias if l.get('tipo'))
            if len(licencias) > 1:
                lic_vence = json.dumps(licencias, ensure_ascii=False)
            elif len(licencias) == 1:
                lic_vence = licencias[0].get('vencimiento', '')
            else:
                lic_vence = ''
            edata['tipo_licencia'] = tipo_lic
            edata['licencia_vence'] = lic_vence

        if 'dni' in edata:
            raw_dni = str(edata['dni']).strip()
            edata['dni'] = re.sub(r'\D', '', raw_dni)[:8] if raw_dni else ''
        if 'cbu' in edata:
            raw_cbu = str(edata['cbu']).strip()
            edata['cbu'] = re.sub(r'\D', '', raw_cbu)[:22] if raw_cbu else ''
        if 'alias_cbu' in edata:
            edata['alias_cbu'] = str(edata['alias_cbu']).strip()
        if 'talle_pantalon' in edata:
            edata['talle_pantalon'] = str(edata['talle_pantalon']).strip()
        if 'calzado' in edata:
            edata['calzado'] = str(edata['calzado']).strip()

        eid_clean = str(e_id or '').strip()

        def _tx(conn):
            res = conn.execute(text("""
                UPDATE empleados SET
                    apellido_nombre = COALESCE(:nom, apellido_nombre),
                    dni = COALESCE(:dni, dni),
                    cuil = COALESCE(:cuil, cuil),
                    fecha_nacimiento = COALESCE(:fnac, fecha_nacimiento),
                    estado_civil = COALESCE(:eciv, estado_civil),
                    domicilio_real_actual = COALESCE(:dom, domicilio_real_actual),
                    barrio_zona = COALESCE(:barr, barrio_zona),
                    localidad = COALESCE(:loc, localidad),
                    telefono = COALESCE(:tel, telefono),
                    email = COALESCE(:email, email),
                    contacto_emergencia = COALESCE(:em_nom, contacto_emergencia),
                    vinculo_parentesco = COALESCE(:em_vin, vinculo_parentesco),
                    domicilio_contacto = COALESCE(:em_dom, domicilio_contacto),
                    localidad_contacto = COALESCE(:em_loc, localidad_contacto),
                    telefono_contacto = COALESCE(:em_tel, telefono_contacto),
                    banco = COALESCE(:banco, banco),
                    titular_cuenta = COALESCE(:titular, titular_cuenta),
                    cbu = COALESCE(:cbu, cbu),
                    alias_cbu = COALESCE(:alias, alias_cbu),
                    fecha_inicio = COALESCE(:finicio, fecha_inicio),
                    fecha_ingreso = COALESCE(:finicio, fecha_ingreso),
                    puesto = COALESCE(:puesto, puesto),
                    jornada = COALESCE(:jornada, jornada),
                    modalidad_trabajo = COALESCE(:mod_trab, modalidad_trabajo),
                    remuneracion = COALESCE(:remu, remuneracion),
                    sueldo_fijo = COALESCE(:sueldo, sueldo_fijo),
                    sueldo_basico = COALESCE(:sueldo, sueldo_basico),
                    comision_pct = COALESCE(:com_pct, comision_pct),
                    modalidad_pago = COALESCE(:mod_pago, modalidad_pago),
                    seguro_art = COALESCE(:art, seguro_art),
                    tipo_licencia = COALESCE(:tipo_lic, tipo_licencia),
                    licencia_vence = COALESCE(:lic_vence, licencia_vence),
                    talle_remera = COALESCE(:tremera, talle_remera),
                    talle_campera = COALESCE(:tcampera, talle_campera),
                    talle_pantalon = COALESCE(:tpantalon, talle_pantalon),
                    calzado = COALESCE(:calzado, calzado),
                    estado = COALESCE(:estado, estado),
                    observaciones = COALESCE(:obs, observaciones),
                    updated_at = NOW()
                WHERE id_empleado = :id
            """), {
                'id': eid_clean,
                'nom': edata.get('nombre'),
                'dni': edata.get('dni'),
                'cuil': edata.get('cuil'),
                'fnac': self._clean_date(edata.get('fecha_nacimiento')) if 'fecha_nacimiento' in edata else None,
                'eciv': edata.get('estado_civil'),
                'dom': edata.get('domicilio'),
                'barr': edata.get('barrio'),
                'loc': edata.get('localidad'),
                'tel': edata.get('telefono'),
                'email': edata.get('email'),
                'em_nom': edata.get('emergencia_nombre'),
                'em_vin': edata.get('emergencia_vinculo'),
                'em_dom': edata.get('emergencia_domicilio'),
                'em_loc': edata.get('emergencia_localidad'),
                'em_tel': edata.get('emergencia_telefono'),
                'banco': edata.get('banco'),
                'titular': edata.get('titular_cuenta'),
                'cbu': edata.get('cbu'),
                'alias': edata.get('alias_cbu'),
                'finicio': self._clean_date(edata.get('fecha_inicio')) if 'fecha_inicio' in edata else None,
                'puesto': edata.get('puesto'),
                'jornada': edata.get('jornada'),
                'mod_trab': edata.get('modalidad_trabajo'),
                'remu': str(edata['remuneracion']).strip() if 'remuneracion' in edata else None,
                'sueldo': self._to_float(edata['sueldo_fijo']) if 'sueldo_fijo' in edata else None,
                'com_pct': max(0.0, min(100.0, self._to_float(edata['comision_pct']))) if 'comision_pct' in edata else None,
                'mod_pago': edata.get('modalidad_pago'),
                'art': edata.get('seguro_art'),
                'tipo_lic': edata.get('tipo_licencia', tipo_lic if 'licencias' in edata else None),
                'lic_vence': edata.get('licencia_vence', lic_vence if 'licencias' in edata else None),
                'tremera': edata.get('talle_remera'),
                'tcampera': edata.get('talle_campera'),
                'tpantalon': str(edata.get('talle_pantalon', '42')).strip() if 'talle_pantalon' in edata else None,
                'calzado': str(edata.get('calzado', '40')).strip() if 'calzado' in edata else None,
                'estado': str(edata.get('estado')).strip() if edata.get('estado') else None,
                'obs': edata.get('observaciones')
            })
            if res.rowcount == 0:
                return {"status": "error", "message": f"Empleado {eid_clean} no encontrado."}
            return {"status": "success", "id": eid_clean}

        return self._run_tx("update_empleado", _tx)

    def _get_row_prop(self, row, possible_keys):
        if not row: return ''
        def _clean_k(s):
            return str(s).lower().replace(' ', '').replace('_', '').replace('ó', 'o').replace('í', 'i').replace('é', 'e').replace('á', 'a').replace('ú', 'u').replace('ñ', 'n').replace('%', '').replace('º', '').replace('°', '')
        for k in possible_keys:
            if k in row and row[k] is not None and str(row[k]).strip() != '':
                return str(row[k]).strip()
            k_c = _clean_k(k)
            for rk in row.keys():
                if _clean_k(rk) == k_c:
                    if row[rk] is not None and str(row[rk]).strip() != '':
                        return str(row[rk]).strip()
        return ''

    def get_available_cheques(self):
        """Returns list of third-party cheques currently in cartera (Estado in 'Disponible'/'En Cartera') from Supabase."""
        from sqlalchemy import text
        with self._read_conn() as conn:
            res = conn.execute(text("""
                SELECT id_cheque, nro_cheque, monto, banco, cliente_emisor, fecha_cobro, tipo
                FROM cheques
                WHERE LOWER(TRIM(COALESCE(estado, ''))) IN ('disponible', 'en cartera')
                  AND LOWER(COALESCE(tipo, '')) NOT LIKE '%propio%'
                ORDER BY id_cheque DESC
            """)).fetchall()
            disponibles = []
            for r in res:
                m = dict(r._mapping)
                cid = m.get('id_cheque') or ''
                nro = m.get('nro_cheque') or ''
                monto = self._to_float(m.get('monto') or 0)
                banco = m.get('banco') or ''
                emisor = m.get('cliente_emisor') or ''
                venc = str(m.get('fecha_cobro') or '')
                disponibles.append({
                    'id': cid,
                    'nro_cheque': nro,
                    'monto': monto,
                    'banco': banco,
                    'emisor': emisor,
                    'vencimiento': venc,
                    'label': f"Cheque N° {nro if nro else cid} - {banco} (${monto:,.2f})"
                })
            return disponibles

    def add_novedad_personal(self, payload):
        """Registers an advance (Deducción) or expense reimbursement (Reintegro) atomically in Supabase."""
        empleado = payload.get('empleado')
        if not empleado:
            return {"status": "error", "message": "Empleado es requerido."}

        monto = self._to_float(payload.get('monto'))
        if monto <= 0:
            return {"status": "error", "message": "El monto debe ser mayor a 0."}

        tipo = payload.get('tipo', 'Deducción')
        is_deduccion = 'deduc' in str(tipo).lower() or 'adelant' in str(tipo).lower()
        concepto = payload.get('concepto') or ('Adelanto de Sueldo / Viáticos' if is_deduccion else 'Reintegro de Gastos')
        fecha = sanitize_date_str(payload.get('fecha'))
        medio_pago = payload.get('medio_pago', 'Transferencia Bancaria')
        cuenta_origen = str(payload.get('cuenta_origen') or '').strip()
        cheque_id = str(payload.get('cheque_id') or '').strip()
        observaciones = payload.get('observaciones', '')
        emp_id_init = str(payload.get('empleado_id') or '').strip()
        emp_cuit_init = str(payload.get('cuit') or '').strip()

        if cheque_id:
            medio_egreso = f"Cheque de Terceros ({cheque_id})"
        elif cuenta_origen:
            mp_l = str(medio_pago).lower()
            co_l = cuenta_origen.lower()
            if 'transferencia' in mp_l and not co_l.startswith('transferencia'):
                medio_egreso = f"Transferencia - {cuenta_origen}"
            elif ('efectivo' in mp_l or 'caja' in mp_l) and not (co_l.startswith('efectivo') or co_l.startswith('caja')):
                medio_egreso = f"Efectivo - {cuenta_origen}"
            else:
                medio_egreso = cuenta_origen
        else:
            medio_egreso = medio_pago

        if is_deduccion and 'excedente' not in str(medio_pago).lower() and not cheque_id:
            is_valid, disp_amt, acc_name_match, err_msg = self.validate_treasury_disponibilidad(medio_egreso, monto)
            if not is_valid:
                return {"status": "error", "message": err_msg}

        def _tx(conn):
            emp_id = emp_id_init
            emp_cuit = emp_cuit_init
            nro_cheque = ''
            egr_id = None
            medio_final = medio_egreso

            nov_id = self._db().next_id_in_tx(conn, 'novedades_personal', 'NOV', 'id_novedad')

            if not emp_id or not emp_cuit:
                emp_res = conn.execute(
                    text("SELECT id_empleado, cuil, dni FROM empleados WHERE LOWER(apellido_nombre) = LOWER(:emp) LIMIT 1"),
                    {'emp': str(empleado).strip()}
                ).first()
                if emp_res:
                    if not emp_id: emp_id = str(emp_res[0] or '').strip()
                    if not emp_cuit: emp_cuit = str(emp_res[1] or emp_res[2] or '').strip()

            if ('cheque' in str(medio_pago).lower()) and cheque_id:
                chq_res = conn.execute(text("SELECT nro_cheque, banco FROM cheques WHERE id_cheque = :cid"), {'cid': cheque_id}).first()
                if chq_res:
                    nro_cheque = str(chq_res[0] or '').strip()
                    banco_cheque = str(chq_res[1] or '').strip()
                    medio_final = f"Cheque N° {nro_cheque} ({banco_cheque})" if nro_cheque else f"Cheque {cheque_id}"

            if is_deduccion and 'excedente' not in str(medio_pago).lower():
                egr_id = self._db().next_id_in_tx(conn, 'egresos', 'EGR', 'id_egreso')
                desc_egreso = f"Adelanto de Sueldo: {concepto} ({medio_final})"
                obs_egreso = f"[NOVEDAD: {nov_id}] {concepto} | Empleado: {empleado}"
                conn.execute(text("""
                    INSERT INTO egresos (
                        id_egreso, fecha_comprobante, fecha_vencimiento, categoria, subcategoria,
                        proveedor, cuit, tipo_comprobante, nro_comprobante, unidad,
                        empleado, descripcion, neto, iva, total,
                        estado_pago, importe_pagado, fecha_pago, medio_pago, saldo,
                        observaciones, created_at, updated_at
                    ) VALUES (
                        :id_egreso, CAST(:fecha AS date), CAST(:fecha AS date), 'Adelanto de Sueldo', 'Personal',
                        :prov, :cuit, 'Recibo de Adelanto', :nov_id, '',
                        :emp, :desc, :monto, 0, :monto,
                        'Pagado', :monto, CAST(:fecha AS date), :medio, 0,
                        :obs, NOW(), NOW()
                    )
                """), {
                    'id_egreso': egr_id, 'fecha': fecha, 'prov': empleado, 'cuit': emp_cuit,
                    'nov_id': nov_id, 'emp': emp_id or empleado, 'desc': desc_egreso,
                    'monto': monto, 'medio': medio_final, 'obs': obs_egreso
                })

            if ('cheque' in str(medio_pago).lower()) and cheque_id:
                conn.execute(text("""
                    UPDATE cheques SET
                        estado = 'Entregado Personal',
                        endosado_tenedor = :emp,
                        destino_usado_en = :destino,
                        fecha_uso = CAST(:fecha AS date),
                        id_egreso = :eid,
                        observaciones = CONCAT(COALESCE(observaciones, ''), ' | Novedad ', :nid),
                        updated_at = NOW()
                    WHERE id_cheque = :cid
                """), {
                    'emp': empleado, 'destino': f"Adelanto/Viático Chofer: {empleado}",
                    'fecha': fecha, 'eid': egr_id, 'nid': nov_id, 'cid': cheque_id
                })

            conn.execute(text("""
                INSERT INTO novedades_personal (
                    id_novedad, fecha, id_empleado, empleado, tipo, concepto,
                    monto, medio_pago, id_cheque, nro_cheque, id_liquidacion,
                    estado, observaciones, created_at
                ) VALUES (
                    :nid, CAST(:fecha AS date), :eid, :emp, :tipo, :concepto,
                    :monto, :medio, :cid, :nro_chq, NULL,
                    'Pendiente', :obs, NOW()
                )
            """), {
                'nid': nov_id, 'fecha': fecha, 'eid': emp_id or None, 'emp': empleado,
                'tipo': tipo, 'concepto': concepto, 'monto': monto, 'medio': medio_final,
                'cid': cheque_id or None, 'nro_chq': nro_cheque or None, 'obs': observaciones
            })

            return {
                "status": "success",
                "id": nov_id,
                "id_egreso": egr_id,
                "tipo": tipo,
                "monto": monto,
                "empleado": empleado,
                "medio_pago": medio_final
            }

        return self._run_tx("add_novedad_personal", _tx)

    def delete_novedad_personal(self, nov_id):
        """Deletes a pending novelty atomically in Supabase, reverting linked Egreso and Cheque."""
        nov_id = str(nov_id or '').strip()
        if not nov_id:
            return {"status": "error", "message": "ID de novedad es requerido."}

        def _tx(conn):
            nov = conn.execute(
                text("SELECT id_novedad, estado, id_cheque, id_liquidacion FROM novedades_personal WHERE id_novedad = :nid FOR UPDATE"),
                {'nid': nov_id}
            ).first()
            if not nov:
                return {"status": "error", "message": f"Novedad {nov_id} no encontrada."}

            st = str(nov[1] or '').strip().lower()
            cid = str(nov[2] or '').strip()
            lid = str(nov[3] or '').strip()
            if st == 'liquidado' or lid:
                return {"status": "error", "message": f"La novedad {nov_id} ya fue liquidada (Liquidación {lid}). No se puede eliminar directamente. Debe anular primero la liquidación histórica correspondiente."}

            if cid:
                conn.execute(text("""
                    UPDATE cheques SET
                        estado = 'Disponible',
                        endosado_tenedor = NULL,
                        destino_usado_en = NULL,
                        fecha_uso = NULL,
                        id_egreso = NULL,
                        updated_at = NOW()
                    WHERE id_cheque = :cid
                """), {'cid': cid})

            conn.execute(text("""
                DELETE FROM egresos
                WHERE observaciones LIKE :pat OR nro_comprobante = :nid
            """), {'pat': f"%[NOVEDAD: {nov_id}]%", 'nid': nov_id})

            conn.execute(text("DELETE FROM novedades_personal WHERE id_novedad = :nid"), {'nid': nov_id})
            return {"status": "success", "id": nov_id, "message": f"Novedad {nov_id} eliminada correctamente."}

        return self._run_tx("delete_novedad_personal", _tx)

    def get_novedades_personal(self, quincena='todas', empleado_nombre=None, estado=None, mes=None, anio=None, fecha_desde=None, fecha_hasta=None):
        """Returns novelties filtered by quincena, employee, status, month, year or date range (100% Supabase)."""
        _, rows = self.get_sheet_data('NOVEDADES_PERSONAL')
        novedades = []
        
        emp_norm = str(empleado_nombre or '').strip().lower() if empleado_nombre else None
        est_norm = str(estado or '').strip().lower() if estado else None
        target_month = int(mes) if mes else None
        target_year = int(anio) if anio else None
        if fecha_desde:
            try:
                p_d = str(fecha_desde).split('-')
                if len(p_d) >= 2:
                    if not target_year: target_year = int(p_d[0])
                    if not target_month: target_month = int(p_d[1])
            except: pass

        for r in rows:
            nid = self._get_row_prop(r, ['ID novedad', 'ID', 'id_novedad', 'id'])
            if not nid or not str(nid).startswith('NOV-'):
                continue
                
            emp_r = self._get_row_prop(r, ['Empleado', 'Nombre', 'empleado'])
            if emp_norm and str(emp_r or '').strip().lower() != emp_norm:
                continue
                
            st_r = str(self._get_row_prop(r, ['Estado', 'estado']) or 'Pendiente').strip()
            if est_norm and st_r.lower() != est_norm:
                continue
                
            fecha = self._get_row_prop(r, ['Fecha', 'fecha'])
            
            if fecha:
                try:
                    f_iso = str(fecha).split('T')[0].split(' ')[0]
                    if fecha_desde and f_iso < str(fecha_desde).strip():
                        continue
                    if fecha_hasta and f_iso > str(fecha_hasta).strip():
                        continue

                    parts = f_iso.split('-')
                    if len(parts) >= 3:
                        y = int(parts[0])
                        m = int(parts[1])
                        d = int(parts[2])

                        if not fecha_desde and not fecha_hasta:
                            if target_year and y != target_year:
                                continue
                            if target_month and m != target_month:
                                continue

                        if quincena in ['q1', '1', '1a_quincena', 'quincena1'] and d > 15:
                            continue
                        elif quincena in ['q2', '2', '2a_quincena', 'quincena2'] and d <= 15:
                            continue
                except Exception:
                    pass
            elif target_month or target_year or fecha_desde or fecha_hasta or quincena != 'todas':
                continue
                
            tipo = self._get_row_prop(r, ['Tipo', 'tipo']) or 'Deducción'
            monto = self._to_float(self._get_row_prop(r, ['Monto', 'Importe', 'monto']))
            
            novedades.append({
                'id': nid,
                'fecha': fecha,
                'id_empleado': self._get_row_prop(r, ['ID empleado', 'id_empleado']),
                'empleado': emp_r,
                'tipo': tipo,
                'concepto': self._get_row_prop(r, ['Concepto', 'concepto']),
                'monto': monto,
                'medio_pago': self._get_row_prop(r, ['Medio pago', 'Medio de pago', 'medio_pago']),
                'id_cheque': self._get_row_prop(r, ['ID cheque', 'Cheque ID', 'Cheque', 'id_cheque']),
                'cheque_id': self._get_row_prop(r, ['ID cheque', 'Cheque ID', 'Cheque', 'id_cheque', 'cheque_id']),
                'nro_cheque': self._get_row_prop(r, ['N° cheque', 'Nro cheque', 'Nro Cheque', 'nro_cheque']),
                'id_liquidacion': self._get_row_prop(r, ['ID liquidación', 'ID Liquidación', 'id_liquidacion', 'ID liquidacion']),
                'estado': st_r,
                'observaciones': self._get_row_prop(r, ['Observaciones', 'observaciones'])
            })
            
        return sorted(novedades, key=lambda x: str(x.get('fecha') or ''))

    @staticmethod
    def _resolve_sueldo_period(quincena='todas', mes=None, anio=None, fecha_desde=None, fecha_hasta=None):
        """Resolves canonical period key, inclusive date range (YYYY-MM-DD), and display label."""
        import calendar
        now = datetime.now()
        q_raw = str(quincena or 'todas').strip().lower()
        f_d = sanitize_date_str(fecha_desde) if fecha_desde else ''
        f_h = sanitize_date_str(fecha_hasta) if fecha_hasta else ''

        y = int(anio) if (anio and str(anio).isdigit()) else None
        m = int(mes) if (mes and str(mes).isdigit()) else None
        if f_d and len(f_d) >= 7:
            try:
                p = f_d.split('-')
                if not y: y = int(p[0])
                if not m: m = int(p[1])
            except Exception:
                pass
        if not y: y = now.year
        if not m: m = now.month
        last_day = calendar.monthrange(y, m)[1]

        if q_raw in ('q1', '1', '1a_quincena', 'quincena1'):
            q_norm = 'q1'
            d_eff = f_d or f"{y:04d}-{m:02d}-01"
            h_eff = f_h or f"{y:04d}-{m:02d}-15"
            clave = f"{y:04d}-{m:02d}:q1"
            label = f"1ª Quincena {m:02d}/{y:04d} (Días 1 al 15)"
        elif q_raw in ('q2', '2', '2a_quincena', 'quincena2'):
            q_norm = 'q2'
            d_eff = f_d or f"{y:04d}-{m:02d}-16"
            h_eff = f_h or f"{y:04d}-{m:02d}-{last_day:02d}"
            clave = f"{y:04d}-{m:02d}:q2"
            label = f"2ª Quincena {m:02d}/{y:04d} (Días 16 al {last_day})"
        elif q_raw == 'custom' and f_d and f_h:
            q_norm = 'custom'
            d_eff = f_d
            h_eff = f_h
            clave = f"custom:{f_d}..{f_h}"
            label = f"Período {f_d} al {f_h}"
        else:
            q_norm = 'mensual'
            d_eff = f_d or f"{y:04d}-{m:02d}-01"
            h_eff = f_h or f"{y:04d}-{m:02d}-{last_day:02d}"
            clave = f"{y:04d}-{m:02d}:mensual"
            label = f"Mes Completo {m:02d}/{y:04d}"

        return {
            'q_norm': q_norm,
            'year': y,
            'month': m,
            'fecha_desde': d_eff,
            'fecha_hasta': h_eff,
            'periodo_clave': clave,
            'periodo_label': label
        }

    @staticmethod
    def _infer_existing_liq_bounds(row):
        """Infers (fecha_desde, fecha_hasta, tipo_liquidacion, periodo_clave, viaje_ids) for an existing liquidaciones row."""
        import calendar
        desglose = row.get('desglose_json')
        if isinstance(desglose, str):
            try:
                desglose = json.loads(desglose)
            except Exception:
                desglose = {}
        if not isinstance(desglose, dict):
            desglose = {}

        tipo = str(row.get('tipo_liquidacion') or desglose.get('tipo_liquidacion') or '').strip().lower()
        if tipo not in ('fijo', 'comisiones', 'ambos'):
            sb = float(row.get('sueldo_fijo_base') or 0)
            sc = float(row.get('total_comisiones') or 0)
            if sb > 0 and sc <= 0 and not desglose.get('viajes'):
                tipo = 'ambos'
            else:
                tipo = 'ambos'

        f_d = str(row.get('fecha_desde') or '')[:10]
        f_h = str(row.get('fecha_hasta') or '')[:10]
        p_clave = str(row.get('periodo_clave') or '').strip()
        p_txt = str(row.get('periodo_quincena') or '').strip()
        f_conf = str(row.get('fecha_confirmacion') or '')[:10]

        if not (f_d and f_h):
            # Try parsing YYYY-MM from periodo_clave or MM/YYYY from periodo_quincena or YYYY-MM from fecha_confirmacion
            y, m = None, None
            m_cl = re.match(r'^(\d{4})-(\d{2}):(q1|q2|mensual)$', p_clave)
            if m_cl:
                y, m = int(m_cl.group(1)), int(m_cl.group(2))
            else:
                m_lbl = re.search(r'(\d{2})/(\d{4})', p_txt)
                if m_lbl:
                    m, y = int(m_lbl.group(1)), int(m_lbl.group(2))
                elif f_conf and len(f_conf) >= 7:
                    try:
                        y, m = int(f_conf[:4]), int(f_conf[5:7])
                    except Exception:
                        pass
            if y and m:
                last_day = calendar.monthrange(y, m)[1]
                pl = p_txt.lower()
                if ':q1' in p_clave or '1ª' in pl or '1a' in pl or '1 al 15' in pl:
                    f_d, f_h = f"{y:04d}-{m:02d}-01", f"{y:04d}-{m:02d}-15"
                    if not p_clave: p_clave = f"{y:04d}-{m:02d}:q1"
                elif ':q2' in p_clave or '2ª' in pl or '2a' in pl or '16 al' in pl:
                    f_d, f_h = f"{y:04d}-{m:02d}-16", f"{y:04d}-{m:02d}-{last_day:02d}"
                    if not p_clave: p_clave = f"{y:04d}-{m:02d}:q2"
                else:
                    f_d, f_h = f"{y:04d}-{m:02d}-01", f"{y:04d}-{m:02d}-{last_day:02d}"
                    if not p_clave: p_clave = f"{y:04d}-{m:02d}:mensual"

        v_ids = set()
        viajes_list = desglose.get('viajes') if isinstance(desglose.get('viajes'), list) else []
        for v in viajes_list:
            if isinstance(v, dict) and v.get('id'):
                v_ids.add(str(v['id']).strip())

        return {
            'id_liquidacion': str(row.get('id_liquidacion') or '').strip(),
            'periodo_quincena': p_txt,
            'periodo_clave': p_clave,
            'fecha_desde': f_d,
            'fecha_hasta': f_h,
            'tipo_liquidacion': tipo,
            'viaje_ids': v_ids
        }

    def _analyze_emp_period_locks(self, existing_rows, f_desde, f_hasta, periodo_clave):
        """
        Analyzes overlapping confirmed settlements for one employee against [f_desde, f_hasta].
        Returns concept-level locks (fijo vs comisiones) and already-liquidated commission trips/subranges.
        """
        fijo_liq_ids = []
        com_full_liq_ids = []
        com_partial_liq_ids = []
        viajes_ya_liq = {}
        com_ranges_liq = []

        for r in (existing_rows or []):
            info = self._infer_existing_liq_bounds(r)
            hd = info['fecha_desde']
            hh = info['fecha_hasta']
            hc = info['periodo_clave']
            lid = info['id_liquidacion']
            tipo = info['tipo_liquidacion']

            same_key = bool(hc and periodo_clave and hc == periodo_clave)
            dates_overlap = bool(hd and hh and f_desde and f_hasta and (hd <= f_hasta and f_desde <= hh))
            if not (same_key or dates_overlap):
                continue

            if tipo in ('fijo', 'ambos'):
                fijo_liq_ids.append(lid)

            if tipo in ('comisiones', 'ambos'):
                covers_full = same_key or (hd and hh and f_desde and f_hasta and hd <= f_desde and hh >= f_hasta)
                if covers_full:
                    com_full_liq_ids.append(lid)
                else:
                    com_partial_liq_ids.append(lid)
                if hd and hh:
                    com_ranges_liq.append((hd, hh, lid))
                for vid in info['viaje_ids']:
                    viajes_ya_liq[vid] = lid

        return {
            'fijo_liquidado': len(fijo_liq_ids) > 0,
            'fijo_liq_ids': fijo_liq_ids,
            'comisiones_bloqueado_total': len(com_full_liq_ids) > 0,
            'comisiones_full_liq_ids': com_full_liq_ids,
            'comisiones_partial_liq_ids': com_partial_liq_ids,
            'viajes_ya_liquidados': viajes_ya_liq,
            'comisiones_rangos_liquidados': com_ranges_liq
        }

    def get_liquidaciones_personal(self, quincena='todas', mes=None, anio=None, fecha_desde=None, fecha_hasta=None):
        _, empleados_data = self.get_sheet_data('EMPLEADOS')
        _, viajes_data = self.get_sheet_data('VIAJES')
        _, ingresos_data = self.get_sheet_data('INGRESOS')

        pinfo = self._resolve_sueldo_period(quincena=quincena, mes=mes, anio=anio, fecha_desde=fecha_desde, fecha_hasta=fecha_hasta)
        q_norm = pinfo['q_norm']
        target_year = pinfo['year']
        target_month = pinfo['month']
        eff_desde = pinfo['fecha_desde']
        eff_hasta = pinfo['fecha_hasta']
        periodo_clave = pinfo['periodo_clave']
        periodo_label = pinfo['periodo_label']

        # Fetch all existing confirmed liquidaciones once to compute per-concept & overlap locks
        existing_liqs_by_emp = {}
        with self._read_conn() as conn:
            liq_rows = conn.execute(text("""
                SELECT id_liquidacion, id_empleado, periodo_quincena, fecha_confirmacion,
                       sueldo_fijo_base, total_comisiones, tipo_liquidacion, periodo_clave,
                       fecha_desde, fecha_hasta, desglose_json
                FROM liquidaciones
            """)).mappings().fetchall()
            for lr in liq_rows:
                e_k = str(lr.get('id_empleado') or '').strip().lower()
                existing_liqs_by_emp.setdefault(e_k, []).append(dict(lr))

        # Index viajes linked to each invoice so multi-viaje invoices (Item 4) NEVER apply full invoice net to each viaje
        viajes_count_by_ing = {}
        viaje_linked_ing_ids = set()
        for v in (viajes_data or []):
            ing_fk = str(self._get_row_prop(v, ['ID ingreso/factura', 'id_ingreso_factura']) or '').strip()
            if ing_fk:
                viajes_count_by_ing[ing_fk] = viajes_count_by_ing.get(ing_fk, 0) + 1
                viaje_linked_ing_ids.add(ing_fk)

        ingresos_by_id = {}
        ingresos_by_viaje = {}
        standalone_ingresos = []

        for ing in (ingresos_data or []):
            tipo_comp = str(self._get_row_prop(ing, ['Tipo comprobante', 'Tipo']) or '').strip()
            if tipo_comp in ['Adelanto / Seña', 'Entrega CC', 'Vuelto Proveedor'] or 'entrega' in tipo_comp.lower() or 'seña' in tipo_comp.lower() or 'adelanto' in tipo_comp.lower():
                continue

            ing_id = str(self._get_row_prop(ing, ['ID ingreso', 'ID']) or '').strip()
            if ing_id:
                ingresos_by_id[ing_id] = ing

            obs = str(self._get_row_prop(ing, ['Observaciones']) or '')
            assoc_viajes = []
            if 'Operación origen:' in obs:
                raw_part = obs.split('Operación origen:')[1].split('|')[0]
                assoc_viajes = re.findall(r'\b(?:VIA|SRV)-\d+\b', raw_part)
            elif 'VIA-' in obs or 'SRV-' in obs:
                assoc_viajes = re.findall(r'\b(?:VIA|SRV)-\d+\b', obs)

            if assoc_viajes:
                for av in assoc_viajes:
                    ingresos_by_viaje[av] = ing
            elif ing_id not in viaje_linked_ing_ids:
                standalone_ingresos.append(ing)

        liquidaciones = []

        for emp in empleados_data:
            eid = self._get_row_prop(emp, ['ID empleado', 'ID', 'id_empleado'])
            nombre = self._get_row_prop(emp, ['Apellido y nombre', 'Empleado', 'Nombre', 'apellido_nombre'])
            if not eid or not nombre or 'completar' in nombre.lower():
                continue

            estado_emp = str(self._get_row_prop(emp, ['Estado', 'estado']) or '').strip().lower()
            if estado_emp in ['baja', 'inactivo', 'inactiva', 'eliminado', '0']:
                continue

            puesto = self._get_row_prop(emp, ['Cargo / Puesto', 'Puesto']) or 'Chofer'
            sueldo_fijo_mensual = self._to_float(self._get_row_prop(emp, ['Sueldo fijo', 'Sueldo']))
            comision_pct = self._to_float(self._get_row_prop(emp, ['Porcentaje comisión (%)', 'Porcentaje comision', 'Comisión %', 'comision_pct']))

            if q_norm in ('q1', 'q2'):
                sueldo_fijo_base = round(sueldo_fijo_mensual / 2.0, 2)
            else:
                sueldo_fijo_base = round(sueldo_fijo_mensual, 2)

            locks = self._analyze_emp_period_locks(
                existing_liqs_by_emp.get(str(eid).strip().lower(), []),
                eff_desde, eff_hasta, periodo_clave
            )

            viajes_asignados = []
            viajes_pendientes = []
            viajes_ya_liq_list = []
            total_facturado_viajes = 0.0
            total_comisiones_pendientes = 0.0
            total_comisiones_ya_liq = 0.0

            nombre_tokens = [t.lower() for t in nombre.split() if len(t) > 2]

            def _in_period(fecha_str):
                if not fecha_str:
                    return False
                f_iso = str(fecha_str).split('T')[0].split(' ')[0].strip()
                if eff_desde and f_iso < eff_desde:
                    return False
                if eff_hasta and f_iso > eff_hasta:
                    return False
                return True

            def _trip_already_liquidated(trip_id, fecha_str):
                if trip_id in locks['viajes_ya_liquidados']:
                    return True, locks['viajes_ya_liquidados'][trip_id]
                f_iso = str(fecha_str or '').split('T')[0].split(' ')[0].strip()
                for hd, hh, lid in locks['comisiones_rangos_liquidados']:
                    if f_iso and hd <= f_iso <= hh:
                        return True, lid
                return False, ''

            # 1. Process operational VIAJES assigned to this driver
            for v in viajes_data:
                chofer_v = self._get_row_prop(v, ['Chofer'])
                if not chofer_v or chofer_v.startswith('POR ASIGNAR'):
                    continue

                chofer_v_lower = chofer_v.lower()
                is_match = any(t in chofer_v_lower for t in nombre_tokens) if nombre_tokens else (chofer_v_lower == nombre.lower())
                if not is_match:
                    continue

                fecha = self._get_row_prop(v, ['Fecha salida', 'Fecha'])
                if not _in_period(fecha):
                    continue

                v_id = str(self._get_row_prop(v, ['ID viaje', 'ID']) or '').strip()
                cliente = self._get_row_prop(v, ['Cliente'])
                actividad = self._get_row_prop(v, ['Actividad']) or 'Servicio de Flete'
                ing_fk = str(self._get_row_prop(v, ['ID ingreso/factura', 'id_ingreso_factura']) or '').strip()
                linked_ing = ingresos_by_id.get(ing_fk) if ing_fk else ingresos_by_viaje.get(v_id)

                val_srv = self._to_float(self._get_row_prop(v, ['Valor servicio']))
                ext_val = self._to_float(self._get_row_prop(v, ['extras_monto']))
                if linked_ing:
                    nro_factura = self._get_row_prop(linked_ing, ['N° factura ARCA', 'Factura']) or 'Facturado'
                    ing_id_lnk = str(self._get_row_prop(linked_ing, ['ID ingreso', 'ID']) or '').strip()
                    # If multiple viajes share 1 invoice (Item 4), ALWAYS use this viaje's own valor_servicio
                    if viajes_count_by_ing.get(ing_id_lnk, 0) > 1 and val_srv > 0:
                        monto_neto = val_srv + ext_val
                    else:
                        monto_neto = self._to_float(self._get_row_prop(linked_ing, ['Neto']))
                        if monto_neto <= 0:
                            monto_neto = self._to_float(self._get_row_prop(linked_ing, ['Total']))
                else:
                    nro_factura = "Pendiente Facturación"
                    monto_neto = val_srv + ext_val

                act_lower = (actividad + " " + str(self._get_row_prop(v, ['Carga']) or '')).lower()
                is_non_granel = any(k in act_lower for k in ['grúa', 'grua', 'municipal', 'bodoque', 'basura', 'excavacion', 'excavación', 'alquiler'])
                is_granel = any(k in act_lower for k in ['granel', '492229', 'flete', 'transporte', 'viaje', 'cereal', 'grano', 'maiz', 'maíz', 'soja', 'trigo', 'sorgo', 'piedra', 'arena', 'carga'])
                aplica_comision = is_granel and (not is_non_granel) and (comision_pct > 0) and (not v_id.startswith('SRV-'))

                if aplica_comision:
                    comision_ganada = round(monto_neto * (comision_pct / 100.0), 2)
                    motivo = f"Aplica Comisión Transporte Granel ({comision_pct}%)"
                else:
                    comision_ganada = 0.0
                    motivo = "No aplica comisión (Servicio, Grúa, Municipal, Bodoque, Basura o no Granel)"

                ya_liq, prev_lid = _trip_already_liquidated(v_id, fecha)
                entry = {
                    "id": v_id,
                    "nro_factura": nro_factura,
                    "fecha": fecha,
                    "cliente": cliente,
                    "actividad": actividad,
                    "monto_neto": round(monto_neto, 2),
                    "comision_pct": comision_pct if aplica_comision else 0.0,
                    "comision_ganada": comision_ganada,
                    "aplica_comision": aplica_comision,
                    "ya_liquidado": ya_liq,
                    "id_liquidacion_previa": prev_lid,
                    "motivo": f"Ya liquidado en {prev_lid}" if ya_liq else motivo
                }
                viajes_asignados.append(entry)
                if ya_liq:
                    viajes_ya_liq_list.append(entry)
                    total_comisiones_ya_liq = round(total_comisiones_ya_liq + comision_ganada, 2)
                else:
                    viajes_pendientes.append(entry)
                    total_facturado_viajes = round(total_facturado_viajes + monto_neto, 2)
                    total_comisiones_pendientes = round(total_comisiones_pendientes + comision_ganada, 2)

            # 2. Process standalone INGRESOS (direct invoices not linked to VIA-/SRV-)
            for ing in standalone_ingresos:
                chofer_ing = self._get_row_prop(ing, ['Chofer'])
                if not chofer_ing:
                    continue
                chofer_ing_lower = chofer_ing.lower()
                is_match = any(t in chofer_ing_lower for t in nombre_tokens) if nombre_tokens else (chofer_ing_lower == nombre.lower())
                if not is_match:
                    continue

                fecha = self._get_row_prop(ing, ['Fecha emisión', 'Fecha cobro', 'Fecha'])
                if not _in_period(fecha):
                    continue

                ing_id = str(self._get_row_prop(ing, ['ID ingreso', 'ID']) or '').strip()
                if any(item['id'] == ing_id for item in viajes_asignados):
                    continue

                nro_factura = self._get_row_prop(ing, ['N° factura ARCA', 'Factura']) or 'Pendiente ARCA'
                cliente = self._get_row_prop(ing, ['Cliente'])
                actividad = self._get_row_prop(ing, ['Actividad']) or 'Servicio de Flete'
                neto = self._to_float(self._get_row_prop(ing, ['Neto']))
                if neto <= 0:
                    neto = self._to_float(self._get_row_prop(ing, ['Total']))

                act_lower = (actividad + " " + str(self._get_row_prop(ing, ['Carga', 'Detalle/Concepto', 'Subtipo']) or '')).lower()
                is_non_granel = any(k in act_lower for k in ['grúa', 'grua', 'municipal', 'bodoque', 'basura', 'excavacion', 'excavación', 'alquiler'])
                is_granel = any(k in act_lower for k in ['granel', '492229', 'flete', 'transporte', 'viaje', 'cereal', 'grano', 'maiz', 'maíz', 'soja', 'trigo', 'sorgo', 'piedra', 'arena', 'carga'])
                aplica_comision = is_granel and (not is_non_granel) and (comision_pct > 0)

                if aplica_comision:
                    comision_ganada = round(neto * (comision_pct / 100.0), 2)
                    motivo = f"Aplica Comisión Transporte Granel ({comision_pct}%)"
                else:
                    comision_ganada = 0.0
                    motivo = "No aplica comisión (Grúa, Municipal, Bodoque, Basura o no Granel)"

                ya_liq, prev_lid = _trip_already_liquidated(ing_id, fecha)
                entry = {
                    "id": ing_id,
                    "nro_factura": nro_factura,
                    "fecha": fecha,
                    "cliente": cliente,
                    "actividad": actividad,
                    "monto_neto": round(neto, 2),
                    "comision_pct": comision_pct if aplica_comision else 0.0,
                    "comision_ganada": comision_ganada,
                    "aplica_comision": aplica_comision,
                    "ya_liquidado": ya_liq,
                    "id_liquidacion_previa": prev_lid,
                    "motivo": f"Ya liquidado en {prev_lid}" if ya_liq else motivo
                }
                viajes_asignados.append(entry)
                if ya_liq:
                    viajes_ya_liq_list.append(entry)
                    total_comisiones_ya_liq = round(total_comisiones_ya_liq + comision_ganada, 2)
                else:
                    viajes_pendientes.append(entry)
                    total_facturado_viajes = round(total_facturado_viajes + neto, 2)
                    total_comisiones_pendientes = round(total_comisiones_pendientes + comision_ganada, 2)

            # Only include PENDING novedades so already-settled novedades are never double-applied!
            novedades_emp = self.get_novedades_personal(
                quincena=quincena,
                empleado_nombre=nombre,
                estado='Pendiente',
                mes=target_month,
                anio=target_year,
                fecha_desde=eff_desde,
                fecha_hasta=eff_hasta
            )
            tot_reintegros = sum(float(n['monto']) for n in novedades_emp if 'reintegr' in str(n.get('tipo', '')).lower())
            tot_deducciones = sum(float(n['monto']) for n in novedades_emp if 'deduc' in str(n.get('tipo', '')).lower() or 'adelant' in str(n.get('tipo', '')).lower())

            fijo_liq = locks['fijo_liquidado']
            com_bloqueado_total = locks['comisiones_bloqueado_total']
            has_partial_com_overlap = len(locks['comisiones_partial_liq_ids']) > 0
            com_liq = com_bloqueado_total or (has_partial_com_overlap and total_comisiones_pendientes <= 0.01)

            fijo_pendiente = 0.0 if fijo_liq else sueldo_fijo_base
            com_pendiente = 0.0 if com_liq else total_comisiones_pendientes
            sueldo_final_pendiente = max(0.0, (fijo_pendiente + com_pendiente + tot_reintegros) - tot_deducciones)

            liquidaciones.append({
                "id_empleado": eid,
                "nombre": nombre,
                "puesto": puesto,
                "dni": self._get_row_prop(emp, ['DNI']),
                "cuil": self._get_row_prop(emp, ['CUIL']),
                "banco": self._get_row_prop(emp, ['Entidad bancaria', 'Banco']),
                "cbu": self._get_row_prop(emp, ['CBU']),
                "alias_cbu": self._get_row_prop(emp, ['Alias CBU', 'Alias']),
                "sueldo_fijo_mensual": sueldo_fijo_mensual,
                "sueldo_fijo_base": sueldo_fijo_base,
                "sueldo_fijo_pendiente": round(fijo_pendiente, 2),
                "comision_pct": comision_pct,
                "quincena": quincena,
                "periodo_clave": periodo_clave,
                "fecha_desde": eff_desde,
                "fecha_hasta": eff_hasta,
                "periodo_label": periodo_label,
                "cant_viajes": len(viajes_pendientes),
                "cant_viajes_total": len(viajes_asignados),
                "cant_viajes_ya_liquidados": len(viajes_ya_liq_list),
                "total_facturado": round(total_facturado_viajes, 2),
                "total_comisiones": round(com_pendiente, 2),
                "total_comisiones_ya_liquidadas": round(total_comisiones_ya_liq, 2),
                "tot_reintegros": round(tot_reintegros, 2),
                "tot_deducciones": round(tot_deducciones, 2),
                "novedades": novedades_emp,
                "novedades_emp": novedades_emp,
                "sueldo_final": round(sueldo_final_pendiente, 2),
                "desglose_viajes": viajes_pendientes,
                "desglose_viajes_todos": viajes_asignados,
                "fijo_liquidado": fijo_liq,
                "fijo_liq_ids": locks['fijo_liq_ids'],
                "comisiones_liquidado": com_liq,
                "comisiones_liq_ids": locks['comisiones_full_liq_ids'] + locks['comisiones_partial_liq_ids'],
                "comisiones_parcial_superpuesto": has_partial_com_overlap and not com_bloqueado_total,
                "ambos_liquidados": bool(fijo_liq and com_liq)
            })

        return liquidaciones

    def check_empleado_dependencies(self, e_id, nombre=""):
        e_id = str(e_id or '').strip()
        nombre = str(nombre or '').strip().lower()
        with self._read_conn() as conn:
            v = conn.execute(text("""
                SELECT count(*) FROM viajes
                WHERE LOWER(TRIM(COALESCE(chofer, ''))) = :nom OR TRIM(COALESCE(chofer, '')) = :eid
            """), {'nom': nombre, 'eid': e_id}).scalar() or 0
            l = conn.execute(text("""
                SELECT count(*) FROM liquidaciones
                WHERE id_empleado = :eid OR LOWER(TRIM(COALESCE(empleado, ''))) = :nom
            """), {'eid': e_id, 'nom': nombre}).scalar() or 0
            n = conn.execute(text("""
                SELECT count(*) FROM novedades_personal
                WHERE id_empleado = :eid OR LOWER(TRIM(COALESCE(empleado, ''))) = :nom
            """), {'eid': e_id, 'nom': nombre}).scalar() or 0
        return {'viajes': int(v), 'liquidaciones': int(l), 'novedades': int(n), 'total': int(v + l + n)}

    def delete_empleado(self, e_id):
        e_id_clean = str(e_id or '').strip()

        def _tx(conn):
            row = conn.execute(
                text("DELETE FROM empleados WHERE id_empleado = :eid RETURNING apellido_nombre"),
                {'eid': e_id_clean}
            ).fetchone()
            if not row:
                return {"status": "error", "message": f"Empleado {e_id_clean} no encontrado."}
            return {"status": "success", "id": e_id_clean, "nombre": str(row[0] or '').strip()}

        return self._run_tx("delete_empleado", _tx)

    def validate_proveedor(self, pdata, exclude_id=None):
        p_cuit = str(pdata.get('cuit', '')).strip()
        cuit_digits = re.sub(r'\D', '', p_cuit)
        p_id = str(exclude_id or pdata.get('id') or pdata.get('id_proveedor') or '').strip()

        existing_provs = []
        with self._read_conn() as conn:
            rows = conn.execute(
                text("SELECT id_proveedor, razon_social, cuit, estado FROM proveedores WHERE estado IS NULL OR LOWER(TRIM(estado)) != 'eliminado'")
            ).fetchall()
            for r in rows:
                existing_provs.append({
                    'id': str(r[0] or '').strip(),
                    'razon_social': str(r[1] or '').strip(),
                    'cuit': str(r[2] or '').strip(),
                    'estado': str(r[3] or '').strip().lower()
                })

        if cuit_digits:
            for ep in existing_provs:
                if p_id and ep['id'] == p_id:
                    continue
                if ep['estado'] == 'eliminado':
                    continue
                ep_cuit = ep['cuit']
                if ep_cuit:
                    ep_cuit_digits = re.sub(r'\D', '', ep_cuit)
                    if len(cuit_digits) == 11 and len(ep_cuit_digits) == 11 and cuit_digits == ep_cuit_digits:
                        ep_nombre = ep['razon_social'] or ep['id']
                        return {
                            "valid": False,
                            "field": "cuit",
                            "message": f"Ya existe un proveedor registrado con el CUIT/CUIL '{p_cuit}' ({ep_nombre}, ID: {ep['id']})."
                        }

        return {"valid": True}

    def add_proveedor(self, pdata):
        validation = self.validate_proveedor(pdata, exclude_id=None)
        if not validation['valid']:
            return {"status": "error", "message": validation['message'], "field": validation.get('field')}

        p_razon = str(pdata.get('razon_social', '')).strip()
        p_com = str(pdata.get('nombre_comercial', '')).strip()
        p_cuit = str(pdata.get('cuit', '')).strip()
        p_rubro = str(pdata.get('rubro', 'Combustible')).strip()
        p_iva = str(pdata.get('condicion_iva', '')).strip()
        p_tel = str(pdata.get('telefono', '')).strip()
        p_correo = str(pdata.get('correo', '')).strip()
        p_cond = str(pdata.get('condicion_pago', 'Cuenta corriente')).strip()
        p_saldo = self._to_float(pdata.get('saldo_inicial', 0))
        p_fsaldo = self._clean_date(pdata.get('fecha_saldo_inicial'))
        p_obs = str(pdata.get('observaciones', '')).strip()
        p_cbu = str(pdata.get('cbu_alias', pdata.get('cbu', ''))).strip()

        def _tx(conn):
            new_id = self._db().next_id_in_tx(conn, 'proveedores', 'PROV', 'id_proveedor')
            conn.execute(text("""
                INSERT INTO proveedores (
                    id_proveedor, razon_social, nombre_comercial, cuit, rubro, condicion_iva,
                    telefono, correo, condicion_pago, saldo_inicial, fecha_saldo_inicial,
                    estado, observaciones, cbu_alias, updated_at
                ) VALUES (
                    :id, :razon, :com, :cuit, :rubro, :iva,
                    :tel, :correo, :cond, :saldo, :fsaldo,
                    'Activo', :obs, :cbu, NOW()
                )
            """), {
                'id': new_id, 'razon': p_razon, 'com': p_com, 'cuit': p_cuit,
                'rubro': p_rubro, 'iva': p_iva, 'tel': p_tel, 'correo': p_correo,
                'cond': p_cond, 'saldo': p_saldo, 'fsaldo': p_fsaldo, 'obs': p_obs, 'cbu': p_cbu
            })
            return {"status": "success", "id": new_id, "nombre": p_razon}

        return self._run_tx("add_proveedor", _tx)

    def update_proveedor(self, p_id, pdata):
        validation = self.validate_proveedor(pdata, exclude_id=p_id)
        if not validation['valid']:
            return {"status": "error", "message": validation['message'], "field": validation.get('field')}

        pid_clean = str(p_id or '').strip()

        def _tx(conn):
            update_fields = []
            params = {'pid': pid_clean}
            if 'razon_social' in pdata:
                update_fields.append("razon_social = :razon")
                params['razon'] = str(pdata['razon_social']).strip()
            if 'nombre_comercial' in pdata:
                update_fields.append("nombre_comercial = :com")
                params['com'] = str(pdata['nombre_comercial']).strip()
            if 'cuit' in pdata:
                update_fields.append("cuit = :cuit")
                params['cuit'] = str(pdata['cuit']).strip()
            if 'rubro' in pdata:
                update_fields.append("rubro = :rubro")
                params['rubro'] = str(pdata['rubro']).strip()
            if 'condicion_iva' in pdata:
                update_fields.append("condicion_iva = :iva")
                params['iva'] = str(pdata['condicion_iva']).strip()
            if 'telefono' in pdata:
                update_fields.append("telefono = :tel")
                params['tel'] = str(pdata['telefono']).strip()
            if 'correo' in pdata:
                update_fields.append("correo = :correo")
                params['correo'] = str(pdata['correo']).strip()
            if 'condicion_pago' in pdata:
                update_fields.append("condicion_pago = :cond")
                params['cond'] = str(pdata['condicion_pago']).strip()
            if 'saldo_inicial' in pdata:
                update_fields.append("saldo_inicial = :saldo")
                params['saldo'] = self._to_float(pdata['saldo_inicial'])
            if 'fecha_saldo_inicial' in pdata:
                update_fields.append("fecha_saldo_inicial = :fsaldo")
                params['fsaldo'] = self._clean_date(pdata['fecha_saldo_inicial'])
            if 'observaciones' in pdata:
                update_fields.append("observaciones = :obs")
                params['obs'] = str(pdata['observaciones']).strip()
            if 'cbu_alias' in pdata or 'cbu' in pdata:
                update_fields.append("cbu_alias = :cbu")
                params['cbu'] = str(pdata.get('cbu_alias', pdata.get('cbu', ''))).strip()

            if update_fields:
                update_fields.append("updated_at = NOW()")
                sql = f"UPDATE proveedores SET {', '.join(update_fields)} WHERE id_proveedor = :pid"
                res = conn.execute(text(sql), params)
                if res.rowcount == 0:
                    return {"status": "error", "message": f"Proveedor {pid_clean} no encontrado."}
            return {"status": "success", "id": pid_clean}

        return self._run_tx("update_proveedor", _tx)

    def check_proveedor_dependencies(self, p_id, razon_social="", cuit=""):
        razon_social = str(razon_social or '').strip().lower()
        cuit = str(cuit or '').strip()
        with self._read_conn() as conn:
            o = conn.execute(text("""
                SELECT count(*) FROM ordenes_compra
                WHERE LOWER(TRIM(COALESCE(proveedor, ''))) = :nom OR (:cuit <> '' AND cuit_proveedor = :cuit)
            """), {'nom': razon_social, 'cuit': cuit}).scalar() or 0
            e = conn.execute(text("""
                SELECT count(*) FROM egresos
                WHERE LOWER(TRIM(COALESCE(proveedor, ''))) = :nom OR (:cuit <> '' AND cuit = :cuit)
            """), {'nom': razon_social, 'cuit': cuit}).scalar() or 0
        return {'ordenes': int(o), 'egresos': int(e), 'total': int(o + e)}

    def delete_proveedor(self, p_id):
        pid_clean = str(p_id or '').strip()
        with self._read_conn() as conn:
            row = conn.execute(
                text("SELECT razon_social, cuit FROM proveedores WHERE id_proveedor = :pid"),
                {'pid': pid_clean}
            ).fetchone()
        if not row:
            return {"status": "error", "message": f"Proveedor {pid_clean} no encontrado."}

        p_name = str(row[0] or '').strip()
        p_cuit = str(row[1] or '').strip()
        deps = self.check_proveedor_dependencies(pid_clean, p_name, p_cuit)
        if deps['total'] > 0:
            details = []
            if deps['ordenes']: details.append(f"{deps['ordenes']} orden(es) de compra")
            if deps['egresos']: details.append(f"{deps['egresos']} egreso(s)/gasto(s)")
            return {
                "status": "error",
                "message": f"No se puede eliminar al proveedor '{p_name or pid_clean}' porque posee: {', '.join(details)}. Elimine o reasigne sus comprobantes primero."
            }

        def _tx(conn):
            conn.execute(text("DELETE FROM proveedores WHERE id_proveedor = :pid"), {'pid': pid_clean})
            return {"status": "success", "id": pid_clean}

        return self._run_tx("delete_proveedor", _tx)

    def get_dashboard_data(self, anio=None):
        _, ingresos_raw = self.get_sheet_data('INGRESOS')
        _, egresos_raw = self.get_sheet_data('EGRESOS')
        _, viajes_raw = self.get_sheet_data('VIAJES')
        _, remu_raw = self.get_sheet_data('REMUNERACIONES')
        _, cheques_raw = self.get_sheet_data('CHEQUES')
        
        target_year = None
        if anio and str(anio).lower() not in ['todos', 'todas', 'all', '']:
            try:
                target_year = int(anio)
            except:
                target_year = None

        def parse_dt(f_str):
            if not f_str or f_str == '-':
                return None
            f_clean = str(f_str).strip()
            try:
                if '-' in f_clean:
                    parts = f_clean.split('-')
                    if len(parts) == 3:
                        if len(parts[0]) == 4:
                            return datetime(int(parts[0]), int(parts[1]), int(parts[2]))
                        elif len(parts[2]) == 4:
                            return datetime(int(parts[2]), int(parts[1]), int(parts[0]))
                elif '/' in f_clean:
                    parts = f_clean.split('/')
                    if len(parts) == 3:
                        if len(parts[0]) == 4:
                            return datetime(int(parts[0]), int(parts[1]), int(parts[2]))
                        elif len(parts[2]) == 4:
                            return datetime(int(parts[2]), int(parts[1]), int(parts[0]))
            except:
                pass
            return None

        # Filter dataset by year if specified
        ingresos = []
        for r in ingresos_raw:
            dt = parse_dt(self._get_row_prop(r, ['Fecha emisión', 'Fecha emisió­n', 'Fecha cobro', 'Fecha']))
            if target_year and dt and dt.year != target_year:
                continue
            r['_dt'] = dt
            ingresos.append(r)

        egresos = []
        for r in egresos_raw:
            dt = parse_dt(self._get_row_prop(r, ['Fecha comprobante', 'Fecha pago', 'Fecha']))
            if target_year and dt and dt.year != target_year:
                continue
            r['_dt'] = dt
            egresos.append(r)

        viajes = []
        for r in viajes_raw:
            dt = parse_dt(self._get_row_prop(r, ['Fecha salida', 'Fecha']))
            if target_year and dt and dt.year != target_year:
                continue
            r['_dt'] = dt
            viajes.append(r)

        remu = []
        for r in remu_raw:
            dt = parse_dt(self._get_row_prop(r, ['Fecha', 'Fecha emisión']))
            if target_year and dt and dt.year != target_year:
                continue
            r['_dt'] = dt
            remu.append(r)

        facturas_reales = [r for r in ingresos if not self._is_adelanto_entry(r)]

        facturado_neto = sum(self._to_float(r.get('Neto', 0)) for r in facturas_reales)
        iva_facturado = 0.0
        for r in facturas_reales:
            v_iva = self._to_float(r.get('IVA', 0))
            if v_iva > 0:
                iva_facturado += v_iva
            elif r.get('Total') and r.get('Neto'):
                tot = self._to_float(r.get('Total', 0))
                net = self._to_float(r.get('Neto', 0))
                if tot > net:
                    iva_facturado += (tot - net)
        facturado_bruto = facturado_neto + iva_facturado

        entrega_cc_ids = self._get_entrega_cc_ids(ingresos_raw)
        viaje_adelantos_map = self._get_viaje_adelantos_map(ingresos_raw)
        ingreso_to_viaje = self._build_ingreso_to_viaje_map(viajes_raw)

        months = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
        monthly_data = {m: {"facturado": 0.0, "facturado_neto": 0.0, "iva": 0.0, "cobrado": 0.0, "egresos": 0.0, "caja": 0.0, "viajes": 0} for m in months}

        cobrado = 0.0
        for r in ingresos_raw:
            ev_list = self._extract_effective_cobro_events(
                r, entrega_cc_ids, viaje_adelantos_map, ingreso_to_viaje, parse_dt
            )
            for ev_dt, ev_amt in ev_list:
                if target_year and ev_dt and ev_dt.year != target_year:
                    continue
                cobrado += ev_amt
                if ev_dt and 1 <= ev_dt.month <= 12:
                    m_name = months[ev_dt.month - 1]
                    monthly_data[m_name]["cobrado"] += ev_amt

        egresos_pagados = sum(max(0.0, self._to_float(r.get('Importe pagado', 0))) for r in egresos)
        remuneracion_generada = sum(self._to_float(r.get('Importe remuneración', 0)) for r in remu)

        def _row_saldo_pendiente(r):
            if str(r.get('Estado cobro', '')).strip().lower() in ('cobrado', 'anulado'):
                return 0.0
            tot = self._to_float(r.get('Total', 0))
            imp = self._to_float(r.get('Importe cobrado', 0))
            comp = self._to_float(self._get_row_prop(r, ['Monto compensado', 'monto_compensado']))
            base_sal = max(0.0, tot - imp - comp)
            sal_raw = r.get('Saldo')
            if sal_raw not in (None, '', '-'):
                sal_val = self._to_float(sal_raw, -1.0)
                if sal_val >= 0:
                    base_sal = min(base_sal, sal_val)
            if imp <= 0.005 and comp <= 0.005 and not self._is_adelanto_entry(r):
                via_id = self._extract_viaje_id_from_ingreso(r, ingreso_to_viaje=ingreso_to_viaje)
                if via_id and via_id in viaje_adelantos_map:
                    base_sal = min(base_sal, max(0.0, tot - viaje_adelantos_map[via_id]))
            return max(0.0, round(base_sal, 2))

        saldo_por_cobrar = sum(_row_saldo_pendiente(r) for r in ingresos)
        if saldo_por_cobrar < 0:
            saldo_por_cobrar = 0.0

        resultado_caja = cobrado - egresos_pagados

        for r in ingresos:
            dt = r.get('_dt')
            is_ad = self._is_adelanto_entry(r)
            neto = self._to_float(r.get('Neto', 0)) if not is_ad else 0.0
            iva = self._to_float(r.get('IVA', 0)) if not is_ad else 0.0
            if not is_ad and iva <= 0 and r.get('Total'):
                iva = self._to_float(r.get('Total', 0)) - neto
            if iva < 0: iva = 0.0

            if dt and 1 <= dt.month <= 12:
                m_name = months[dt.month - 1]
                monthly_data[m_name]["facturado"] += neto
                monthly_data[m_name]["facturado_neto"] += neto
                monthly_data[m_name]["iva"] += iva

        for r in egresos:
            dt = r.get('_dt')
            pagado = max(0.0, self._to_float(r.get('Importe pagado', 0)))
            if dt and 1 <= dt.month <= 12:
                m_name = months[dt.month - 1]
                monthly_data[m_name]["egresos"] += pagado

        for r in viajes:
            dt = r.get('_dt')
            if dt and 1 <= dt.month <= 12:
                m_name = months[dt.month - 1]
                monthly_data[m_name]["viajes"] += 1

        for m in months:
            monthly_data[m]["caja"] = monthly_data[m]["cobrado"] - monthly_data[m]["egresos"]

        egresos_validos = [
            r for r in egresos
            if str(r.get('Estado pago', '') or '').strip().lower() not in ('anulado', 'anulada', 'revertido', 'rechazado')
            and str(r.get('Categoría', '') or '').strip().lower() != 'entrega a cuenta c/c'
        ]
        egresos_cat = {}
        for r in egresos_validos:
            cat = str(r.get('Categoría', 'Otros')).strip() or 'Otros'
            tot = max(0.0, self._to_float(r.get('Total', 0)))
            egresos_cat[cat] = egresos_cat.get(cat, 0.0) + tot

        def parse_money_val(val):
            if not val:
                return 0.0
            v_str = str(val).strip()
            v_clean = re.sub(r'[^\d.,]', '', v_str)
            if not v_clean:
                return 0.0
            if '.' in v_clean and ',' in v_clean:
                if v_clean.find('.') < v_clean.find(','):
                    v_clean = v_clean.replace('.', '').replace(',', '.')
                else:
                    v_clean = v_clean.replace(',', '')
            elif ',' in v_clean:
                parts = v_clean.split(',')
                if len(parts) == 2 and len(parts[1]) == 2:
                    v_clean = v_clean.replace(',', '.')
                else:
                    v_clean = v_clean.replace(',', '')
            try:
                return float(v_clean)
            except:
                return 0.0

        # Breakdown by payment method for COBRADO items (grouped by REC-... so Cobranza Múltiple is counted once)
        medios_pago = {
            "Transferencia": 0.0,
            "E-Cheq": 0.0,
            "Cheque Físico": 0.0,
            "Efectivo": 0.0,
            "Tarjeta / Otros": 0.0
        }
        ingresos_cobrado_rows = []
        for r in ingresos_raw:
            if str(r.get('Estado cobro', '')).strip().upper() != 'COBRADO':
                continue
            dt_cob = parse_dt(self._get_row_prop(r, ['Fecha cobro', 'Fecha cobro / depósito', 'Fecha emisión', 'Fecha emisió­n', 'Fecha']))
            if target_year and dt_cob and dt_cob.year != target_year:
                continue
            ingresos_cobrado_rows.append(r)
        grouped_cobrado_entries, dash_ambiguous = self._group_ingresos_by_recibo(
            ingresos_cobrado_rows, all_ingresos_rows=ingresos_raw, viajes_rows=viajes_raw
        )
        for entry in grouped_cobrado_entries:
            medio_str = str(entry.get('medio') or '').strip()
            if not medio_str:
                continue
            chained_parts = self._split_chained_medio_parts(medio_str)
            for ch_part in chained_parts:
                fallback_amt = float(entry.get('monto') or 0.0) if len(chained_parts) == 1 else 0.0
                segs = self._parse_medio_segments(ch_part, fallback_total=fallback_amt)
                for seg in segs:
                    if seg['is_excedente'] or seg['is_saldo_favor'] or seg['is_retencion']:
                        continue
                    v_num = seg['amount'] if seg['amount'] > 0 else 0.0
                    if v_num <= 0:
                        continue
                    k_clean = seg['label'].lower()
                    if 'transf' in k_clean:
                        medios_pago["Transferencia"] += v_num
                    elif 'e-cheq' in k_clean or 'echeq' in k_clean:
                        medios_pago["E-Cheq"] += v_num
                    elif 'cheque' in k_clean:
                        medios_pago["Cheque Físico"] += v_num
                    elif 'efectivo' in k_clean:
                        medios_pago["Efectivo"] += v_num
                    else:
                        medios_pago["Tarjeta / Otros"] += v_num

        # Clean empty payment keys
        medios_pago = {k: round(v, 2) for k, v in medios_pago.items() if v > 0}
        if not medios_pago:
            medios_pago = {"Transferencia": round(cobrado, 2)}

        # Breakdown by Activity / Service Type
        actividades = {
            "Transporte & Viajes": 0,
            "Servicios de Maquinaria": 0
        }
        for r in viajes:
            act_str = (str(r.get('Actividad', '')) + " " + str(r.get('ID viaje', ''))).lower()
            if 'srv' in act_str or 'servicio' in act_str or 'maquinaria' in act_str or 'grúa' in act_str or 'excav' in act_str:
                actividades["Servicios de Maquinaria"] += 1
            else:
                actividades["Transporte & Viajes"] += 1

        # 1. Top Clientes por Facturación ($)
        client_totals = {}
        for r in facturas_reales:
            cli = str(self._get_row_prop(r, ['Razón social / Nombre', 'Cliente', 'Nombre']) or '').strip()
            neto = self._to_float(r.get('Neto', 0)) or self._to_float(r.get('Total', 0))
            if cli and neto > 0:
                client_totals[cli] = client_totals.get(cli, 0.0) + neto
        sorted_clients = sorted(client_totals.items(), key=lambda x: x[1], reverse=True)[:6]
        top_clientes = {k: round(v, 2) for k, v in sorted_clients}

        # 2. Consumo y Gasto de Combustible por Unidad (desde Supabase)
        combustible_por_unidad = self.get_combustible_por_unidad(anio=anio)
        consumo_unidades = {
            item['unidad']: item['total_litros']
            for item in (combustible_por_unidad.get('unidades') or [])
            if item.get('total_litros', 0) > 0
        }

        # 3. Estado y Distribución de Cartera de Cheques ($) — 100% Supabase
        chq_status = {
            "Disponibles": 0.0,
            "Entregados / Endosados": 0.0,
            "En Re-presentación / Rechazados": 0.0,
            "Cobrados / Regularizados": 0.0
        }
        for r in cheques_raw:
            dt = parse_dt(self._get_row_prop(r, ['Fecha ingreso', 'Fecha cobro', 'Fecha']))
            if target_year and dt and dt.year != target_year:
                continue
            st = str(r.get('Estado', 'Disponible')).strip().lower()
            monto = self._to_float(r.get('Monto', 0))
            if 'disponible' in st or 'en cartera' in st:
                chq_status["Disponibles"] += monto
            elif 'entregado' in st or 'usado' in st:
                chq_status["Entregados / Endosados"] += monto
            elif 'rechazad' in st or 're-presentaci' in st or 'incobrable' in st:
                chq_status["En Re-presentación / Rechazados"] += monto
            elif 'cobrado' in st or 'regularizado' in st or 'debitado' in st:
                chq_status["Cobrados / Regularizados"] += monto
        estado_cheques = {k: round(v, 2) for k, v in chq_status.items() if v > 0}

        total_gastos_comprados = sum(self._to_float(r.get('Total', 0)) for r in egresos_validos)
        saldo_favor_compensado = max(0.0, total_gastos_comprados - egresos_pagados)

        # Compensaciones C/C no monetarias y Gastos Devengados (separados estrictamente de Caja)
        # Criterio contable de devengado (sin duplicar OC <-> Egreso):
        # - Todos los `egresos` válidos (pagados, parciales o pendientes; excluyendo anulados y Entrega a Cuenta C/C).
        # - Más la porción aún no cubierta por `egresos` de las `ordenes_compra` efectivamente devengadas
        #   (importe confirmado > 0, no anuladas, y con factura proveedor, estado Recibida/Facturada/Pagado/Parcial,
        #   o pagos/compensaciones activas). Las OC sin monto o solo solicitadas/pendientes sin factura/pago/comp.
        #   se informan por separado como `ordenes_no_devengadas` y NO se suman al devengado.
        total_compensado_periodo = 0.0
        compensaciones_activas_count = 0
        gastos_devengados_oc_uncovered = 0.0
        gastos_devengados_pendientes = round(
            sum(max(0.0, self._to_float(r.get('Saldo', 0))) for r in egresos_validos
                if str(r.get('Estado pago', '') or '').strip().lower() in ('pendiente', 'pagado parcial')),
            2
        )
        ordenes_no_devengadas_total = 0.0
        ordenes_no_devengadas_count = 0
        for m in months:
            monthly_data[m]["compensado"] = 0.0
        try:
            with self._read_conn() as conn:
                comp_dash_rows = conn.execute(text("""
                    SELECT id_compensacion, fecha, monto, tipo_deuda_proveedor, id_deuda_proveedor,
                           COALESCE(estado, 'Activa') AS estado, fecha_anulacion
                    FROM compensaciones_cc
                """)).mappings().fetchall()
                active_comp_oc_ids = set()
                for cr in comp_dash_rows:
                    c_amt = round(self._to_float(cr.get('monto')), 2)
                    if c_amt <= 0:
                        continue
                    est_c = str(cr.get('estado') or 'Activa').strip().lower()
                    if est_c == 'activa' and str(cr.get('tipo_deuda_proveedor') or '').upper() == 'ORDEN_COMPRA' and cr.get('id_deuda_proveedor'):
                        active_comp_oc_ids.add(str(cr.get('id_deuda_proveedor')).strip().upper())
                    c_dt = parse_dt(cr.get('fecha'))
                    if not target_year or (c_dt and c_dt.year == target_year):
                        total_compensado_periodo = round(total_compensado_periodo + c_amt, 2)
                        compensaciones_activas_count += 1
                        if c_dt and 1 <= c_dt.month <= 12:
                            monthly_data[months[c_dt.month - 1]]["compensado"] = round(
                                monthly_data[months[c_dt.month - 1]]["compensado"] + c_amt, 2
                            )
                    if est_c == 'anulada' and cr.get('fecha_anulacion'):
                        a_dt = parse_dt(cr.get('fecha_anulacion'))
                        if not target_year or (a_dt and a_dt.year == target_year):
                            total_compensado_periodo = round(total_compensado_periodo - c_amt, 2)
                            compensaciones_activas_count = max(0, compensaciones_activas_count - 1)
                            if a_dt and 1 <= a_dt.month <= 12:
                                monthly_data[months[a_dt.month - 1]]["compensado"] = round(
                                    monthly_data[months[a_dt.month - 1]]["compensado"] - c_amt, 2
                                )

                # Mapear cobertura de egresos válidos por OC (evita doble conteo OC <-> Egreso)
                egr_by_oc_join = {}
                for er_oc in conn.execute(text("""
                    SELECT eo.id_orden, COALESCE(SUM(eo.monto_aplicado), 0) AS cov
                    FROM egreso_ordenes_compra eo
                    JOIN egresos e ON e.id_egreso = eo.id_egreso
                    WHERE LOWER(TRIM(COALESCE(e.estado_pago, ''))) NOT IN ('anulado', 'anulada', 'revertido', 'rechazado')
                    GROUP BY eo.id_orden
                """)).fetchall():
                    if er_oc[0]:
                        egr_by_oc_join[str(er_oc[0]).strip().upper()] = round(float(er_oc[1] or 0.0), 2)

                egr_valid_totals = {}
                for er_t in conn.execute(text("""
                    SELECT id_egreso, COALESCE(total, 0) AS tot
                    FROM egresos
                    WHERE LOWER(TRIM(COALESCE(estado_pago, ''))) NOT IN ('anulado', 'anulada', 'revertido', 'rechazado')
                """)).fetchall():
                    if er_t[0]:
                        egr_valid_totals[str(er_t[0]).strip().upper()] = round(float(er_t[1] or 0.0), 2)

                oc_dash_rows = conn.execute(text("""
                    SELECT id_orden, fecha, tipo_insumo, total, COALESCE(importe_pagado, 0) AS importe_pagado,
                           saldo, COALESCE(importe_pendiente, FALSE) AS importe_pendiente,
                           nro_factura_proveedor, estado, id_egreso
                    FROM ordenes_compra
                """)).mappings().fetchall()
                for oc in oc_dash_rows:
                    est_oc = str(oc.get('estado') or 'Pendiente').strip().lower()
                    if est_oc in ('anulado', 'anulada', 'cancelado', 'cancelada'):
                        continue
                    oc_dt = parse_dt(oc.get('fecha'))
                    if target_year and oc_dt and oc_dt.year != target_year:
                        continue
                    oid_u = str(oc.get('id_orden') or '').strip().upper()
                    oc_tot = round(self._to_float(oc.get('total')), 2)
                    oc_pag = round(self._to_float(oc.get('importe_pagado')), 2)
                    oc_imp_pend = bool(oc.get('importe_pendiente')) or oc_tot <= 0.01
                    has_fact_prov = bool(str(oc.get('nro_factura_proveedor') or '').strip())
                    linked_cov = egr_by_oc_join.get(oid_u, 0.0)
                    if linked_cov <= 0.01 and oc.get('id_egreso'):
                        linked_cov = min(oc_tot, egr_valid_totals.get(str(oc.get('id_egreso')).strip().upper(), 0.0))
                    has_active_comp = oid_u in active_comp_oc_ids

                    is_devengada = (
                        not oc_imp_pend
                        and oc_tot > 0.01
                        and (
                            has_fact_prov
                            or est_oc in ('recibida', 'facturada', 'pagado', 'pagada', 'pagado parcial')
                            or oc_pag > 0.01
                            or linked_cov > 0.01
                            or has_active_comp
                        )
                    )
                    if not is_devengada:
                        ordenes_no_devengadas_count += 1
                        if not oc_imp_pend and oc_tot > 0.01:
                            ordenes_no_devengadas_total = round(ordenes_no_devengadas_total + oc_tot, 2)
                        continue

                    uncovered = round(max(0.0, oc_tot - linked_cov), 2)
                    if uncovered > 0.01:
                        gastos_devengados_oc_uncovered = round(gastos_devengados_oc_uncovered + uncovered, 2)
                        cat_oc = str(oc.get('tipo_insumo') or 'Otros').strip() or 'Otros'
                        egresos_cat[cat_oc] = round(egresos_cat.get(cat_oc, 0.0) + uncovered, 2)

                    sal_oc_calc = round(max(0.0, oc_tot - oc_pag), 2)
                    sal_oc_col = oc.get('saldo')
                    sal_oc_eff = round(min(sal_oc_calc, max(0.0, self._to_float(sal_oc_col))), 2) if sal_oc_col is not None else sal_oc_calc
                    if est_oc not in ('pagado', 'pagada') and sal_oc_eff > 0.01:
                        gastos_devengados_pendientes = round(gastos_devengados_pendientes + sal_oc_eff, 2)
        except Exception as _dev_err:
            print(f"[get_dashboard_data devengado calc error] {_dev_err}")

        gastos_devengados_total = round(total_gastos_comprados + gastos_devengados_oc_uncovered, 2)

        # Retenciones fiscales acumuladas (Ganancias vs IVA), agrupadas por REC-... para no duplicar lotes
        ret_ganancias = 0.0
        ret_iva = 0.0
        ingresos_for_ret = []
        for r in ingresos:
            if target_year:
                dt = r.get('_dt')
                if dt and dt.year != target_year:
                    continue
            ingresos_for_ret.append(r)

        grouped_ret_entries, ret_ambiguous = self._group_ingresos_by_recibo(ingresos_for_ret)
        seen_amb_ids = {a.get('recibo_id') for a in dash_ambiguous}
        for a in ret_ambiguous:
            if a.get('recibo_id') not in seen_amb_ids:
                dash_ambiguous.append(a)
                seen_amb_ids.add(a.get('recibo_id'))

        for entry in grouped_ret_entries:
            medio_str = str(entry.get('medio') or '')
            obs_str = str(entry.get('observaciones') or '')
            combined_txt = f"{medio_str} | {obs_str}"

            m_gan = re.search(r'Retenci[oó]n\s+Ganancias?[:\s]*\$?\s*([\d\.,]+)', combined_txt, re.IGNORECASE)
            if m_gan:
                ret_ganancias += parse_money_val(m_gan.group(1))

            m_iva = re.search(r'Retenci[oó]n\s+IVA[:\s]*\$?\s*([\d\.,]+)', combined_txt, re.IGNORECASE)
            if m_iva:
                ret_iva += parse_money_val(m_iva.group(1))

            if not m_gan and not m_iva:
                m_gen = re.search(r'Retenci[oó]n\s*(?:Fiscal|Impositiva)?[:\s]*\$?\s*([\d\.,]+)', combined_txt, re.IGNORECASE)
                if m_gen:
                    ret_ganancias += parse_money_val(m_gen.group(1))

        retenciones_fiscales = {
            "Retención Ganancias": round(ret_ganancias, 2),
            "Retención IVA": round(ret_iva, 2)
        }

        return {
            "kpis": {
                "facturado_neto": round(facturado_neto, 2),
                "iva_facturado": round(iva_facturado, 2),
                "facturado_bruto": round(facturado_bruto, 2),
                "cobrado": round(cobrado, 2),
                "egresos_pagados": round(egresos_pagados, 2),
                "total_gastos_comprados": round(total_gastos_comprados, 2),
                "gastos_devengados_total": round(gastos_devengados_total, 2),
                "gastos_devengados_pendientes": round(gastos_devengados_pendientes, 2),
                "ordenes_no_devengadas_total": round(ordenes_no_devengadas_total, 2),
                "ordenes_no_devengadas_count": int(ordenes_no_devengadas_count),
                "total_compensado": round(total_compensado_periodo, 2),
                "compensaciones_activas_count": int(compensaciones_activas_count),
                "saldo_favor_compensado": round(saldo_favor_compensado, 2),
                "resultado_caja": round(resultado_caja, 2),
                "saldo_por_cobrar": round(saldo_por_cobrar, 2),
                "remuneracion_generada": round(remuneracion_generada, 2),
                "facturas_count": len(facturas_reales),
                "total_facturas": len(facturas_reales),
                "total_viajes": len(viajes)
            },
            "monthly": monthly_data,
            "egresos_por_categoria": egresos_cat,
            "medios_pago": medios_pago,
            "actividades": actividades,
            "top_clientes": top_clientes,
            "consumo_unidades": consumo_unidades,
            "combustible_por_unidad": combustible_por_unidad,
            "estado_cheques": estado_cheques,
            "retenciones_fiscales": retenciones_fiscales,
            "ambiguous_recibos": dash_ambiguous
        }

    def get_combustible_por_unidad(self, fecha_desde=None, fecha_hasta=None, anio=None):
        """
        Calcula gastos de combustible (importe $ y litros) por unidad consultando
        directamente la tabla `egresos` en Supabase sobre la fecha efectiva del gasto
        (`fecha_comprobante`, nunca `created_at` ni `updated_at`), con rango inclusivo.
        """
        from sqlalchemy import text

        f_desde_raw = str(fecha_desde or '').strip()
        f_hasta_raw = str(fecha_hasta or '').strip()
        dt_desde = None
        dt_hasta = None

        if f_desde_raw:
            try:
                dt_desde = datetime.strptime(f_desde_raw[:10], '%Y-%m-%d').date()
            except ValueError:
                return {
                    "status": "error",
                    "http_status": 400,
                    "message": "El formato de 'Fecha desde' no es válido (se espera AAAA-MM-DD)."
                }

        if f_hasta_raw:
            try:
                dt_hasta = datetime.strptime(f_hasta_raw[:10], '%Y-%m-%d').date()
            except ValueError:
                return {
                    "status": "error",
                    "http_status": 400,
                    "message": "El formato de 'Fecha hasta' no es válido (se espera AAAA-MM-DD)."
                }

        if dt_desde and dt_hasta and dt_desde > dt_hasta:
            return {
                "status": "error",
                "http_status": 400,
                "message": "La fecha desde no puede ser posterior a la fecha hasta."
            }

        target_year = None
        if not dt_desde and not dt_hasta:
            if anio and str(anio).strip().lower() not in ('todos', 'todas', 'all', ''):
                try:
                    target_year = int(anio)
                except (ValueError, TypeError):
                    target_year = None

        where_egr = [
            "(LOWER(TRIM(COALESCE(categoria, ''))) LIKE '%combustible%' OR COALESCE(cantidad_litros, 0) > 0)",
            "LOWER(TRIM(COALESCE(estado_pago, ''))) NOT IN ('anulado', 'anulada', 'revertido', 'rechazado')",
            "LOWER(TRIM(COALESCE(categoria, ''))) NOT IN ('entrega a cuenta c/c')"
        ]
        where_oc = [
            "COALESCE(oc.importe_pendiente, FALSE) = FALSE",
            "COALESCE(oc.total, 0) > 0",
            "(LOWER(TRIM(COALESCE(oc.tipo_insumo, ''))) LIKE '%combustible%' OR COALESCE(oc.cantidad_litros, 0) > 0)",
            "LOWER(TRIM(COALESCE(oc.estado, ''))) NOT IN ('anulado', 'anulada', 'cancelado', 'cancelada')",
            """(
                TRIM(COALESCE(oc.nro_factura_proveedor, '')) <> ''
                OR LOWER(TRIM(COALESCE(oc.estado, ''))) IN ('recibida', 'facturada', 'pagado', 'pagada', 'pagado parcial')
                OR COALESCE(oc.importe_pagado, 0) > 0.01
                OR EXISTS (
                    SELECT 1 FROM compensaciones_cc c
                    WHERE c.tipo_deuda_proveedor = 'ORDEN_COMPRA'
                      AND c.id_deuda_proveedor = oc.id_orden
                      AND COALESCE(c.estado, 'Activa') = 'Activa'
                )
            )"""
        ]
        params = {}
        if dt_desde:
            where_egr.append("fecha_comprobante >= CAST(:fecha_desde AS date)")
            where_oc.append("oc.fecha >= CAST(:fecha_desde AS date)")
            params['fecha_desde'] = dt_desde.isoformat()
        if dt_hasta:
            where_egr.append("fecha_comprobante <= CAST(:fecha_hasta AS date)")
            where_oc.append("oc.fecha <= CAST(:fecha_hasta AS date)")
            params['fecha_hasta'] = dt_hasta.isoformat()
        if target_year is not None:
            where_egr.append("EXTRACT(YEAR FROM fecha_comprobante)::int = :anio")
            where_oc.append("EXTRACT(YEAR FROM oc.fecha)::int = :anio")
            params['anio'] = target_year

        sql = f"""
            WITH fuel_sources AS (
                SELECT
                    CASE
                        WHEN TRIM(COALESCE(unidad, '')) IN ('', '-') THEN 'Sin unidad asignada'
                        ELSE TRIM(unidad)
                    END AS unidad_label,
                    CASE WHEN COALESCE(total, 0) > 0 THEN total ELSE 0 END AS importe_eff,
                    CASE WHEN COALESCE(cantidad_litros, 0) > 0 THEN cantidad_litros ELSE 0 END AS litros_eff
                FROM egresos
                WHERE {' AND '.join(where_egr)}

                UNION ALL

                SELECT
                    CASE
                        WHEN TRIM(COALESCE(oc.unidad, '')) IN ('', '-') THEN 'Sin unidad asignada'
                        ELSE TRIM(oc.unidad)
                    END AS unidad_label,
                    GREATEST(0, COALESCE(oc.total, 0) - COALESCE(cov.covered_total, 0)) AS importe_eff,
                    CASE
                        WHEN COALESCE(cov.covered_total, 0) <= 0.01 THEN COALESCE(oc.cantidad_litros, 0)
                        WHEN COALESCE(cov.covered_litros, 0) > 0 THEN GREATEST(0, COALESCE(oc.cantidad_litros, 0) - cov.covered_litros)
                        WHEN COALESCE(oc.total, 0) > 0 THEN ROUND(COALESCE(oc.cantidad_litros, 0) * GREATEST(0, COALESCE(oc.total, 0) - COALESCE(cov.covered_total, 0)) / COALESCE(oc.total, 1), 1)
                        ELSE 0
                    END AS litros_eff
                FROM ordenes_compra oc
                LEFT JOIN LATERAL (
                    SELECT
                        COALESCE((
                            SELECT SUM(eo.monto_aplicado)
                            FROM egreso_ordenes_compra eo
                            JOIN egresos e ON e.id_egreso = eo.id_egreso
                            WHERE eo.id_orden = oc.id_orden
                              AND LOWER(TRIM(COALESCE(e.estado_pago, ''))) NOT IN ('anulado', 'anulada', 'revertido', 'rechazado')
                        ), (
                            SELECT e2.total
                            FROM egresos e2
                            WHERE e2.id_egreso = oc.id_egreso
                              AND LOWER(TRIM(COALESCE(e2.estado_pago, ''))) NOT IN ('anulado', 'anulada', 'revertido', 'rechazado')
                            LIMIT 1
                        ), 0) AS covered_total,
                        COALESCE((
                            SELECT SUM(COALESCE(e.cantidad_litros, 0))
                            FROM egreso_ordenes_compra eo
                            JOIN egresos e ON e.id_egreso = eo.id_egreso
                            WHERE eo.id_orden = oc.id_orden
                              AND LOWER(TRIM(COALESCE(e.estado_pago, ''))) NOT IN ('anulado', 'anulada', 'revertido', 'rechazado')
                        ), (
                            SELECT COALESCE(e2.cantidad_litros, 0)
                            FROM egresos e2
                            WHERE e2.id_egreso = oc.id_egreso
                              AND LOWER(TRIM(COALESCE(e2.estado_pago, ''))) NOT IN ('anulado', 'anulada', 'revertido', 'rechazado')
                            LIMIT 1
                        ), 0) AS covered_litros
                ) cov ON TRUE
                WHERE {' AND '.join(where_oc)}
                  AND GREATEST(0, COALESCE(oc.total, 0) - COALESCE(cov.covered_total, 0)) > 0.01
            )
            SELECT
                unidad_label,
                COUNT(*) AS cantidad_registros,
                COALESCE(SUM(importe_eff), 0) AS total_importe,
                COALESCE(SUM(litros_eff), 0) AS total_litros
            FROM fuel_sources
            GROUP BY unidad_label
            HAVING COALESCE(SUM(importe_eff), 0) > 0 OR COALESCE(SUM(litros_eff), 0) > 0
            ORDER BY total_importe DESC, total_litros DESC, unidad_label ASC
        """

        unidades = []
        total_importe = 0.0
        total_litros = 0.0
        total_registros = 0

        with self._read_conn() as conn:
            rows = conn.execute(text(sql), params).fetchall()
            for r in rows:
                imp = round(float(r[2] or 0.0), 2)
                lit = round(float(r[3] or 0.0), 1)
                cnt = int(r[1] or 0)
                unidades.append({
                    "unidad": str(r[0]),
                    "total_importe": imp,
                    "total_litros": lit,
                    "cantidad_registros": cnt
                })
                total_importe += imp
                total_litros += lit
                total_registros += cnt

        modo = 'rango' if (dt_desde or dt_hasta) else ('anio' if target_year is not None else 'todos')

        return {
            "status": "success",
            "unidades": unidades,
            "total_importe": round(total_importe, 2),
            "total_litros": round(total_litros, 1),
            "cantidad_registros": total_registros,
            "fecha_desde": dt_desde.isoformat() if dt_desde else None,
            "fecha_hasta": dt_hasta.isoformat() if dt_hasta else None,
            "anio": target_year,
            "modo": modo
        }

    def get_sheet_data(self, sheet_name):
        return self._db().get_sheet_data(sheet_name)

    def _format_unidad_label(self, pat, marca, modelo, anio, tipo=None, desc=None, uid=None):
        import re
        pat = str(pat or '').strip()
        marca = str(marca or '').strip()
        modelo = str(modelo or '').strip()
        anio = str(anio or '').strip()
        tipo = str(tipo or '').strip()
        desc = str(desc or '').strip()
        uid = str(uid or '').strip()
        
        parts = []
        if marca:
            parts.append(marca)
        if modelo:
            if re.match(r'^\d{4}$', modelo):
                if not anio:
                    anio = modelo
                elif anio != modelo:
                    parts.append(modelo)
            else:
                if modelo.lower() != marca.lower():
                    parts.append(modelo)
        if anio:
            parts.append(f"({anio})")
        if desc and not parts:
            parts.append(desc)
            
        extra = " ".join(parts).strip()
        if pat:
            return f"{pat} - {extra}" if extra else pat
        else:
            prefix = f"[{tipo}] " if tipo else "[Maquinaria] "
            body = extra or desc or uid or "Sin Patente"
            return f"{prefix}{body}"

    def get_master_lists(self):
        if self.supabase_service and self.supabase_service.is_connected():
            from sqlalchemy import text
            try:
                with self.supabase_service.engine.connect() as conn:
                    # Todos los empleados activos
                    emp = [r[0] for r in conn.execute(text("""
                        SELECT apellido_nombre FROM empleados 
                        WHERE estado IS NULL 
                           OR (LOWER(TRIM(estado)) NOT LIKE '%baja%' 
                               AND LOWER(TRIM(estado)) NOT LIKE '%inactivo%' 
                               AND LOWER(TRIM(estado)) NOT LIKE '%desvinculado%' 
                               AND LOWER(TRIM(estado)) NOT LIKE '%eliminado%')
                        ORDER BY apellido_nombre
                    """)).fetchall() if r[0]]
                    
                    # Unidades con marca, modelo y año (incluyendo maquinarias sin patente)
                    uni_records = conn.execute(text("""
                        SELECT id_unidad, tipo, descripcion, dominio_patente, marca, modelo, anio 
                        FROM unidades 
                        WHERE estado IS NULL OR LOWER(TRIM(estado)) IN ('activo', '') 
                        ORDER BY COALESCE(NULLIF(dominio_patente, ''), tipo), marca
                    """)).fetchall()
                    uni = []
                    unidades_dict = {}
                    for r in uni_records:
                        uid = str(r[0] or '').strip()
                        tipo = str(r[1] or '').strip()
                        desc = str(r[2] or '').strip()
                        pat = str(r[3] or '').strip() if r[3] else ''
                        marca = str(r[4] or '').strip()
                        modelo = str(r[5] or '').strip()
                        anio = str(r[6] or '').strip()
                        label = self._format_unidad_label(pat, marca, modelo, anio, tipo=tipo, desc=desc, uid=uid)
                        val = pat if pat else label
                        item_obj = {
                            "id": uid,
                            "value": val,
                            "label": label,
                            "patente": pat,
                            "tipo": tipo,
                            "descripcion": desc,
                            "marca": marca,
                            "modelo": modelo,
                            "anio": anio
                        }
                        uni.append(item_obj)
                        if pat:
                            unidades_dict[pat] = item_obj
                        if val:
                            unidades_dict[val] = item_obj
                        if uid:
                            unidades_dict[uid] = item_obj

                    cli = [r[0] for r in conn.execute(text("SELECT razon_social FROM clientes WHERE estado IS NULL OR LOWER(TRIM(estado)) IN ('activo', '') ORDER BY razon_social")).fetchall() if r[0]]
                    prov = [r[0] for r in conn.execute(text("SELECT razon_social FROM proveedores WHERE estado IS NULL OR LOWER(TRIM(estado)) IN ('activo', '') ORDER BY razon_social")).fetchall() if r[0]]
                    act = [r[0] for r in conn.execute(text("SELECT actividad FROM actividades ORDER BY actividad")).fetchall() if r[0]]
                    
                    # Categorías estrictamente reales de la base de datos (Egresos + Órdenes de Compra + Creadas en BD)
                    try:
                        cat_records = conn.execute(text("""
                            SELECT DISTINCT TRIM(valor) FROM configuracion 
                            WHERE categoria IN ('categoria_egreso', 'categoria_egreso_custom') 
                              AND (activo IS NULL OR activo = TRUE) 
                              AND valor IS NOT NULL AND TRIM(valor) != ''
                            UNION
                            SELECT DISTINCT TRIM(categoria) FROM egresos 
                            WHERE categoria IS NOT NULL AND TRIM(categoria) != ''
                            UNION
                            SELECT DISTINCT TRIM(tipo_insumo) FROM ordenes_compra 
                            WHERE tipo_insumo IS NOT NULL AND TRIM(tipo_insumo) != ''
                        """)).fetchall()
                        categorias = sorted(list(dict.fromkeys([r[0].strip() for r in cat_records if r[0] and str(r[0]).strip()])))
                    except Exception as cat_err:
                        print(f"[get_master_lists cat fetch warning] {cat_err}")
                        categorias = []

                    # Cuentas de Tesorería
                    cuentas_list = []
                    cuentas_dict = {}
                    try:
                        c_recs = conn.execute(text("""
                            SELECT id_cuenta, nombre_cuenta, tipo, saldo_real_cotejado 
                            FROM tesoreria_cuentas 
                            ORDER BY nombre_cuenta
                        """)).fetchall()
                        for cr in c_recs:
                            c_id, c_nom, c_tipo, c_saldo = cr[0], cr[1], cr[2], cr[3]
                            if c_nom:
                                c_nom = str(c_nom).strip()
                                cuentas_list.append({
                                    'id': c_id,
                                    'nombre': c_nom,
                                    'tipo': str(c_tipo or 'Banco').strip(),
                                    'saldo': float(c_saldo or 0.0)
                                })
                                cuentas_dict[c_nom] = {
                                    'id': c_id,
                                    'tipo': str(c_tipo or 'Banco').strip(),
                                    'saldo': float(c_saldo or 0.0)
                                }
                    except Exception as tc_err:
                        print(f"[get_master_lists tesoreria fetch warning] {tc_err}")

                    # Años para filtros
                    current_year = datetime.now().year
                    years_set = {current_year, 2026}
                    try:
                        y_recs = conn.execute(text("""
                            SELECT DISTINCT EXTRACT(YEAR FROM fecha_salida)::int FROM viajes WHERE fecha_salida IS NOT NULL
                            UNION
                            SELECT DISTINCT EXTRACT(YEAR FROM fecha_emision)::int FROM ingresos WHERE fecha_emision IS NOT NULL
                            UNION
                            SELECT DISTINCT EXTRACT(YEAR FROM fecha_comprobante)::int FROM egresos WHERE fecha_comprobante IS NOT NULL
                            UNION
                            SELECT DISTINCT EXTRACT(YEAR FROM fecha)::int FROM presupuestos WHERE fecha IS NOT NULL
                        """)).fetchall()
                        for yr in y_recs:
                            if yr[0] and 2000 <= int(yr[0]) <= 2100:
                                years_set.add(int(yr[0]))
                    except Exception:
                        pass
                    anios = sorted(list(years_set), reverse=True)

                    clientes_dict = {}
                    cli_records = conn.execute(text("SELECT razon_social, cuit_cuil, correo, id_cliente FROM clientes WHERE estado IS NULL OR LOWER(TRIM(estado)) IN ('activo', '')")).fetchall()
                    for c_r in cli_records:
                        if c_r[0]:
                            clientes_dict[c_r[0]] = {
                                'cuit': c_r[1] or '',
                                'email': c_r[2] or '',
                                'id': c_r[3] or ''
                            }

                    proveedores_dict = {}
                    prov_records = conn.execute(text("SELECT razon_social, cuit, id_proveedor, nombre_comercial FROM proveedores WHERE estado IS NULL OR LOWER(TRIM(estado)) != 'eliminado'")).fetchall()
                    for p_r in prov_records:
                        if p_r[0]:
                            proveedores_dict[p_r[0]] = {
                                'cuit': p_r[1] or '',
                                'id': p_r[2] or '',
                                'nombre_comercial': p_r[3] or ''
                            }

                    return {
                        "empleados": emp,
                        "unidades": uni,
                        "unidades_dict": unidades_dict,
                        "clientes": cli,
                        "clientes_dict": clientes_dict,
                        "proveedores": prov,
                        "proveedores_dict": proveedores_dict,
                        "actividades": act or ['Servicio de Flete', 'Transporte de Granos', 'Cargas Generales', 'Movimiento de Suelo'],
                        "categorias": categorias,
                        "cuentas_tesoreria": cuentas_list,
                        "cuentas_tesoreria_dict": cuentas_dict,
                        "anios": anios
                    }
            except Exception as e:
                if is_connection_error(e):
                    raise DatabaseUnavailableError(f"Sin conexión al cargar listas maestras: {e}") from e
                raise
        raise DatabaseUnavailableError("Sin conexión con Supabase/PostgreSQL al cargar listas maestras.")

    def add_categoria(self, cat_name):
        cat_clean = str(cat_name or '').strip()
        if not cat_clean:
            return {"status": "error", "message": "Nombre de categoría requerido."}

        def _tx(conn):
            existing = conn.execute(text("""
                SELECT valor FROM configuracion
                WHERE categoria IN ('categoria_egreso', 'categoria_egreso_custom') AND LOWER(TRIM(valor)) = LOWER(:cat)
            """), {'cat': cat_clean}).fetchone()
            if not existing:
                conn.execute(text("""
                    INSERT INTO configuracion (categoria, clave, valor, orden, activo, created_at)
                    VALUES ('categoria_egreso', :cat, :cat, 99, True, NOW())
                """), {'cat': cat_clean})
            return {"status": "success", "categoria": cat_clean}

        return self._run_tx("add_categoria", _tx)

    def _calcular_fecha_siguiente_quincena(self, periodo_str, fecha_ref=None):
        """Calculates the start date of the subsequent quincena period."""
        from datetime import datetime
        ref_dt = datetime.now()
        if fecha_ref:
            try:
                if isinstance(fecha_ref, str):
                    parts = fecha_ref.split('-')
                    if len(parts) >= 3:
                        ref_dt = datetime(int(parts[0]), int(parts[1]), int(parts[2]))
            except Exception:
                pass

        p_lower = str(periodo_str or '').lower()
        y = ref_dt.year
        m = ref_dt.month

        import re
        m_match = re.search(r'(\d{4})', p_lower)
        if m_match:
            try:
                y = int(m_match.group(1))
            except:
                pass

        is_q1 = any(x in p_lower for x in ['1ª', '1a', '1era', '1ra', '1º', 'q1', 'quincena 1', 'primera', '1 al 15', 'días 1 al 15', 'dias 1 al 15']) or ('1' in p_lower and 'quincena' in p_lower and '2' not in p_lower)
        if is_q1:
            return f"{y}-{m:02d}-16"
        else:
            next_m = m + 1
            next_y = y
            if next_m > 12:
                next_m = 1
                next_y += 1
            return f"{next_y}-{next_m:02d}-01"

    def confirmar_liquidacion(self, payload):
        """
        Confirms and archives salary settlement atomically in Supabase, supporting:
        - `tipo_liquidacion`: 'fijo' | 'comisiones' | 'ambos'
        - `incluir_novedades`: bool (default True for 'fijo'/'ambos', False for 'comisiones')
        - Server-side blocking per (employee, period, concept) INCLUDING overlapping periods
          (e.g., monthly commission closing never double-pays commissions already settled in Q1/Q2).
        """
        quincena = payload.get('quincena', 'q1')
        mes_in = payload.get('mes')
        anio_in = payload.get('anio')
        f_desde_in = payload.get('fecha_desde')
        f_hasta_in = payload.get('fecha_hasta')
        tipo_top = str(payload.get('tipo_liquidacion') or 'ambos').strip().lower()
        if tipo_top not in ('fijo', 'comisiones', 'ambos'):
            return {"status": "error", "message": "Tipo de liquidación inválido (use 'fijo', 'comisiones' o 'ambos')."}

        items = payload.get('items', [])
        if not items:
            if payload.get('item'):
                single_item = dict(payload['item'])
                if payload.get('pagos'):
                    single_item['pagos'] = payload['pagos']
                if 'tipo_liquidacion' in payload:
                    single_item['tipo_liquidacion'] = tipo_top
                if 'incluir_novedades' in payload:
                    single_item['incluir_novedades'] = bool(payload['incluir_novedades'])
                if f_desde_in and not single_item.get('fecha_desde'):
                    single_item['fecha_desde'] = f_desde_in
                if f_hasta_in and not single_item.get('fecha_hasta'):
                    single_item['fecha_hasta'] = f_hasta_in
                items = [single_item]
            elif payload.get('id_empleado'):
                single_item = dict(payload)
                items = [single_item]
            else:
                items = self.get_liquidaciones_personal(
                    quincena=quincena, mes=mes_in, anio=anio_in, fecha_desde=f_desde_in, fecha_hasta=f_hasta_in
                )

        if not items:
            return {"status": "error", "message": "No hay datos de sueldo para confirmar."}

        today_date = datetime.now().strftime('%Y-%m-%d')

        def _tx(conn):
            saved_count = 0
            total_sum = 0.0
            adelantos_generados = []
            created_ids = []

            for item in items:
                eid = str(item.get('id_empleado', '')).strip()
                if not eid:
                    return {"status": "error", "message": "ID de empleado requerido."}

                # Serialize concurrent settlements for this employee
                conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:lk))"), {'lk': f"sueldo_emp:{eid.lower()}"})

                tipo_liq = str(item.get('tipo_liquidacion') or tipo_top or 'ambos').strip().lower()
                if tipo_liq not in ('fijo', 'comisiones', 'ambos'):
                    tipo_liq = 'ambos'

                q_item = item.get('quincena') or quincena
                pinfo = self._resolve_sueldo_period(
                    quincena=q_item,
                    mes=item.get('mes') or mes_in,
                    anio=item.get('anio') or anio_in,
                    fecha_desde=item.get('fecha_desde') or f_desde_in,
                    fecha_hasta=item.get('fecha_hasta') or f_hasta_in
                )
                eff_desde = pinfo['fecha_desde']
                eff_hasta = pinfo['fecha_hasta']
                periodo_clave = item.get('periodo_clave') or pinfo['periodo_clave']
                periodo_lbl = str(item.get('periodo_label') or pinfo['periodo_label']).strip()

                # Query live existing liquidaciones for this employee inside TX
                existing_rows = [
                    dict(r) for r in conn.execute(text("""
                        SELECT id_liquidacion, id_empleado, periodo_quincena, fecha_confirmacion,
                               sueldo_fijo_base, total_comisiones, tipo_liquidacion, periodo_clave,
                               fecha_desde, fecha_hasta, desglose_json
                        FROM liquidaciones
                        WHERE LOWER(TRIM(id_empleado)) = LOWER(TRIM(:eid))
                    """), {'eid': eid}).mappings().fetchall()
                ]
                locks = self._analyze_emp_period_locks(existing_rows, eff_desde, eff_hasta, periodo_clave)

                # Recompute authoritative server-side preview for this employee/period
                fresh_list = self.get_liquidaciones_personal(
                    quincena=q_item, mes=pinfo['month'], anio=pinfo['year'],
                    fecha_desde=eff_desde, fecha_hasta=eff_hasta
                )
                fresh = next((x for x in fresh_list if str(x.get('id_empleado') or '').strip().lower() == eid.lower()), None)
                nombre = (fresh.get('nombre') if fresh else None) or item.get('nombre') or item.get('nombre_empleado') or 'Empleado'

                # Strict server-side concept & overlap blocking
                if tipo_liq in ('fijo', 'ambos') and locks['fijo_liquidado']:
                    return {
                        "status": "error",
                        "message": f"El sueldo fijo de {nombre} ({eid}) ya fue liquidado para un período coincidente o superpuesto ({', '.join(locks['fijo_liq_ids'])}). No se puede duplicar."
                    }

                if tipo_liq in ('comisiones', 'ambos') and locks['comisiones_bloqueado_total']:
                    return {
                        "status": "error",
                        "message": f"Las comisiones de {nombre} ({eid}) ya fueron liquidadas para el período '{periodo_lbl}' ({', '.join(locks['comisiones_full_liq_ids'])}). No se puede duplicar."
                    }

                # Filter commission trips strictly excluding already-liquidated sub-periods / trips
                raw_viajes = fresh.get('desglose_viajes', []) if fresh else (item.get('desglose_viajes') or [])
                elig_viajes = []
                for v in raw_viajes:
                    vid_s = str(v.get('id') or '').strip()
                    f_v = str(v.get('fecha') or '')[:10]
                    if vid_s in locks['viajes_ya_liquidados']:
                        continue
                    if any(hd <= f_v <= hh for hd, hh, _ in locks['comisiones_rangos_liquidados'] if f_v):
                        continue
                    elig_viajes.append(v)

                s_base_eff = round(float(fresh.get('sueldo_fijo_base', 0.0) if fresh else item.get('sueldo_fijo_base', 0.0)), 2) if tipo_liq in ('fijo', 'ambos') else 0.0
                s_com_eff = round(sum(float(v.get('comision_ganada', 0.0)) for v in elig_viajes), 2) if tipo_liq in ('comisiones', 'ambos') else 0.0

                if tipo_liq == 'comisiones':
                    if locks['comisiones_partial_liq_ids'] and s_com_eff <= 0.01:
                        return {
                            "status": "error",
                            "message": f"Todas las comisiones de {nombre} en '{periodo_lbl}' ya fueron liquidadas en períodos superpuestos ({', '.join(locks['comisiones_partial_liq_ids'])})."
                        }
                    if s_com_eff <= 0.01 and not bool(item.get('incluir_novedades', False)):
                        return {
                            "status": "error",
                            "message": f"No hay comisiones pendientes para liquidar a {nombre} en '{periodo_lbl}'."
                        }

                # Novedades handling (default True for fijo/ambos, False for comisiones)
                incluir_nov = bool(item.get('incluir_novedades')) if ('incluir_novedades' in item) else (tipo_liq in ('fijo', 'ambos'))
                novs_aplicadas = []
                tot_reint_eff = 0.0
                tot_ded_eff = 0.0
                if incluir_nov:
                    nov_candidates = fresh.get('novedades', []) if fresh else (item.get('novedades') or [])
                    cand_ids = [str(n['id']).strip() for n in nov_candidates if n.get('id')]
                    if cand_ids:
                        db_novs = conn.execute(text("""
                            SELECT id_novedad, tipo, concepto, monto FROM novedades_personal
                            WHERE id_novedad = ANY(:nids) AND LOWER(TRIM(COALESCE(estado, 'Pendiente'))) = 'pendiente'
                            FOR UPDATE
                        """), {'nids': cand_ids}).mappings().fetchall()
                        for dn in db_novs:
                            m_n = round(self._to_float(dn.get('monto')), 2)
                            t_n = str(dn.get('tipo') or '').lower()
                            if 'reintegr' in t_n:
                                tot_reint_eff = round(tot_reint_eff + m_n, 2)
                            elif 'deduc' in t_n or 'adelant' in t_n:
                                tot_ded_eff = round(tot_ded_eff + m_n, 2)
                            novs_aplicadas.append({'id': dn.get('id_novedad'), 'tipo': dn.get('tipo'), 'concepto': dn.get('concepto'), 'monto': m_n})

                s_final = round(max(0.0, (s_base_eff + s_com_eff + tot_reint_eff) - tot_ded_eff), 2)
                if s_final <= 0.01 and s_base_eff <= 0.01 and s_com_eff <= 0.01:
                    return {"status": "error", "message": f"El importe neto a liquidar para {nombre} es $0.00."}

                total_sum = round(total_sum + s_final, 2)
                cuil = (fresh.get('cuil') if fresh else None) or item.get('cuil', '') or item.get('dni', '')
                puesto = (fresh.get('puesto') if fresh else None) or item.get('puesto', '')
                dni = (fresh.get('dni') if fresh else None) or item.get('dni', '')
                banco = (fresh.get('banco') if fresh else None) or item.get('banco', '')
                cbu = (fresh.get('cbu') if fresh else None) or item.get('cbu', '')
                alias_cbu = (fresh.get('alias_cbu') if fresh else None) or item.get('alias_cbu', '')
                com_pct = float((fresh.get('comision_pct') if fresh else item.get('comision_pct', 0)) or 0) if tipo_liq in ('comisiones', 'ambos') else 0.0
                viajes_to_save = elig_viajes if tipo_liq in ('comisiones', 'ambos') else []

                pagos_list = item.get('pagos') or []
                if not pagos_list:
                    chq_id_legacy = item.get('cheque_id')
                    cuenta_legacy = str(item.get('cuenta_tesoreria') or item.get('medio_pago') or 'Transferencia Bancaria').strip()
                    if not chq_id_legacy and cuenta_legacy.startswith('Cheque:'):
                        chq_id_legacy = cuenta_legacy.replace('Cheque:', '').strip()
                    pagos_list = [{
                        'metodo': 'Cheque de Terceros' if chq_id_legacy else 'Transferencia Bancaria',
                        'cuenta_tesoreria': cuenta_legacy,
                        'cheque_id': chq_id_legacy,
                        'monto': s_final
                    }]

                total_pagado = round(sum(float(p.get('monto', 0)) for p in pagos_list), 2)
                if total_pagado < s_final - 0.01:
                    return {
                        "status": "error",
                        "message": f"El monto asignado en medios de pago (${total_pagado:,.2f}) es menor al neto a liquidar (${s_final:,.2f})."
                    }
                excedente = max(0.0, round(total_pagado - s_final, 2))

                tipo_tag_lbl = {'fijo': 'Solo Sueldo Fijo', 'comisiones': 'Solo Comisiones', 'ambos': 'Fijo y Comisiones'}.get(tipo_liq, 'Fijo y Comisiones')
                desglose_obj = {
                    "tipo_liquidacion": tipo_liq,
                    "tipo_label": tipo_tag_lbl,
                    "incluir_novedades": incluir_nov,
                    "novedades": novs_aplicadas,
                    "tot_reintegros": tot_reint_eff,
                    "tot_deducciones": tot_ded_eff,
                    "viajes": viajes_to_save,
                    "pagos": pagos_list,
                    "total_pagado": total_pagado,
                    "excedente": excedente
                }
                desglose_json = json.dumps(desglose_obj, ensure_ascii=False)

                active_liq_id = self._db().next_id_in_tx(conn, 'liquidaciones', 'LIQ', 'id_liquidacion')
                saved_count += 1
                created_ids.append(active_liq_id)

                conn.execute(text("""
                    INSERT INTO liquidaciones (
                        id_liquidacion, fecha_confirmacion, periodo_quincena, id_empleado, empleado,
                        puesto, dni, cuil, entidad_bancaria, cbu, alias_cbu,
                        sueldo_fijo_base, comision_pct, cant_viajes, total_comisiones, sueldo_final,
                        estado, desglose_json, tipo_liquidacion, periodo_clave, fecha_desde, fecha_hasta,
                        created_at
                    ) VALUES (
                        :id_liquidacion, CAST(:fecha AS date), :periodo, :eid, :nombre,
                        :puesto, :dni, :cuil, :banco, :cbu, :alias_cbu,
                        :s_base, :comision_pct, :cant_viajes, :s_com, :s_final,
                        'CONFIRMADO', CAST(:desglose_json AS jsonb), :tipo_liq, :p_clave,
                        CAST(:f_desde AS date), CAST(:f_hasta AS date), NOW()
                    )
                """), {
                    'id_liquidacion': active_liq_id, 'fecha': today_date, 'periodo': periodo_lbl,
                    'eid': eid, 'nombre': nombre, 'puesto': puesto,
                    'dni': dni, 'cuil': cuil, 'banco': banco,
                    'cbu': cbu, 'alias_cbu': alias_cbu,
                    's_base': s_base_eff, 'comision_pct': com_pct,
                    'cant_viajes': len(viajes_to_save), 's_com': s_com_eff,
                    's_final': s_final, 'desglose_json': desglose_json,
                    'tipo_liq': tipo_liq, 'p_clave': periodo_clave,
                    'f_desde': eff_desde, 'f_hasta': eff_hasta
                })

                for p_idx, p in enumerate(pagos_list):
                    p_monto = round(float(p.get('monto', 0)), 2)
                    if p_monto <= 0:
                        continue
                    p_chq = p.get('cheque_id')
                    p_cuenta = str(p.get('cuenta_tesoreria') or p.get('metodo') or 'Transferencia Bancaria').strip()
                    egr_id = self._db().next_id_in_tx(conn, 'egresos', 'EGR', 'id_egreso')

                    if p_chq:
                        chq_row = conn.execute(text("SELECT nro_cheque, banco, tipo, estado FROM cheques WHERE id_cheque = :cid FOR UPDATE"), {'cid': p_chq}).first()
                        if not chq_row:
                            return {"status": "error", "message": f"Cheque {p_chq} no encontrado."}
                        if str(chq_row[3] or '').strip().lower() not in ('disponible', 'en cartera'):
                            return {"status": "error", "message": f"El cheque {p_chq} ya fue utilizado."}
                        nro_chq = str(chq_row[0] or '')
                        banco_chq = str(chq_row[1] or 'Banco')
                        tipo_chq = str(chq_row[2] or '').lower()
                        if 'propio' in tipo_chq or str(p_chq).startswith('CHQP-'):
                            p_cuenta = f"Cheque Propio - {banco_chq} N° {nro_chq}"
                        else:
                            p_cuenta = f"Cheque N° {nro_chq} ({banco_chq})"

                        conn.execute(text("""
                            UPDATE cheques SET
                                estado = 'Usado',
                                endosado_tenedor = :nombre,
                                destino_usado_en = :nombre,
                                fecha_uso = CAST(:fecha AS date),
                                id_egreso = :egr_id,
                                observaciones = CONCAT(COALESCE(observaciones, ''), ' | Liquidación ', :lid),
                                updated_at = NOW()
                            WHERE id_cheque = :cid
                        """), {
                            'nombre': nombre, 'fecha': today_date,
                            'egr_id': egr_id, 'lid': active_liq_id, 'cid': p_chq
                        })

                    obs_tag = f"[SUELDO {tipo_tag_lbl}: {eid}:{periodo_clave}] {periodo_lbl} - {p_cuenta}".strip()
                    desc_egreso = f"Sueldos ({tipo_tag_lbl}) {periodo_lbl} - Pago {p_idx + 1} ({p_cuenta})"
                    conn.execute(text("""
                        INSERT INTO egresos (
                            id_egreso, fecha_comprobante, categoria, subcategoria, proveedor, cuit,
                            tipo_comprobante, empleado, descripcion, neto, iva, total,
                            estado_pago, importe_pagado, fecha_pago, medio_pago, saldo,
                            id_liquidacion, observaciones, created_at, updated_at
                        ) VALUES (
                            :id_egreso, CAST(:fecha AS date), 'Liquidación de Sueldos', 'Personal', :nombre, :cuil,
                            'Liquidación Sueldos', :eid, :descripcion, :monto, 0, :monto,
                            'Pagado', :monto, CAST(:fecha AS date), :cuenta_tes, 0,
                            :id_liquidacion, :obs_tag, NOW(), NOW()
                        )
                    """), {
                        'id_egreso': egr_id, 'fecha': today_date, 'nombre': nombre, 'cuil': cuil,
                        'eid': eid, 'descripcion': desc_egreso, 'monto': p_monto,
                        'cuenta_tes': p_cuenta, 'id_liquidacion': active_liq_id, 'obs_tag': obs_tag
                    })

                nov_ids = [n['id'] for n in novs_aplicadas if n.get('id')]
                if nov_ids:
                    conn.execute(text("""
                        UPDATE novedades_personal SET
                            id_liquidacion = :lid,
                            estado = 'Liquidado'
                        WHERE id_novedad = ANY(:nov_ids)
                    """), {'lid': active_liq_id, 'nov_ids': nov_ids})

                if tipo_liq in ('comisiones', 'ambos'):
                    conn.execute(text("""
                        UPDATE remuneraciones SET
                            id_liquidacion = :lid,
                            estado = 'Liquidado',
                            fecha_pago = CAST(:fecha AS date)
                        WHERE LOWER(empleado) = LOWER(:nombre)
                          AND (estado IS NULL OR estado = '' OR estado = 'Pendiente')
                    """), {'lid': active_liq_id, 'fecha': today_date, 'nombre': nombre})

                if excedente > 0:
                    next_q_date = self._calcular_fecha_siguiente_quincena(periodo_lbl, today_date)
                    nov_exc_id = self._db().next_id_in_tx(conn, 'novedades_personal', 'NOV', 'id_novedad')
                    conn.execute(text("""
                        INSERT INTO novedades_personal (
                            id_novedad, fecha, id_empleado, empleado, tipo, concepto,
                            monto, medio_pago, id_cheque, nro_cheque, id_liquidacion,
                            estado, observaciones, created_at
                        ) VALUES (
                            :nid, CAST(:fecha AS date), :eid, :emp, 'Deducción', :concepto,
                            :monto, 'Excedente Liquidación', NULL, NULL, NULL,
                            'Pendiente', :obs, NOW()
                        )
                    """), {
                        'nid': nov_exc_id, 'fecha': next_q_date, 'eid': eid or None, 'emp': nombre,
                        'concepto': f"Adelanto por excedente de pago (Sueldo {active_liq_id})",
                        'monto': excedente,
                        'obs': f"Generado automáticamente por sobrepago de ${excedente:,.2f} en liquidación {active_liq_id} ({periodo_lbl})."
                    })
                    adelantos_generados.append({
                        'empleado': nombre, 'monto': excedente,
                        'fecha': next_q_date, 'novedad_id': nov_exc_id
                    })

                item['_active_liq_id'] = active_liq_id
                item['_total_pagado'] = total_pagado
                item['_excedente'] = excedente
                item['_s_final'] = s_final
                item['_tipo_label'] = tipo_tag_lbl
                item['_s_base_eff'] = s_base_eff
                item['_s_com_eff'] = s_com_eff

            if len(items) == 1:
                emp_nom = items[0].get('nombre', 'Empleado')
                liq_id = items[0].get('_active_liq_id', '')
                tot_p = items[0].get('_total_pagado', items[0].get('_s_final', 0))
                s_fin = items[0].get('_s_final', 0)
                t_lbl = items[0].get('_tipo_label', '')
                exc = items[0].get('_excedente', 0)
                if exc > 0 and adelantos_generados:
                    next_dt = adelantos_generados[0]['fecha']
                    msg = f"¡Sueldo {liq_id} ({t_lbl}) confirmado para {emp_nom}! Excedente de ${exc:,.2f} registrado como adelanto para {next_dt}."
                else:
                    msg = f"¡Sueldo {liq_id} ({t_lbl}) confirmado para {emp_nom} por ${s_fin:,.2f}!"
            else:
                msg = f"Se procesaron {saved_count} registros de sueldos exitosamente."

            return {
                "status": "success",
                "id": created_ids[0] if created_ids else "",
                "ids": created_ids,
                "message": msg,
                "count": saved_count,
                "total": total_sum,
                "sueldo_fijo_base": items[0].get('_s_base_eff', 0.0) if len(items) == 1 else None,
                "total_comisiones": items[0].get('_s_com_eff', 0.0) if len(items) == 1 else None,
                "sueldo_final": items[0].get('_s_final', 0.0) if len(items) == 1 else total_sum,
                "adelantos_generados": adelantos_generados
            }

        return self._run_tx("confirmar_liquidacion", _tx)

    def delete_liquidacion_historica(self, liq_id):
        """Deletes a historical liquidation entry atomically in Supabase, reverting linked egresos, cheques, novelties, and surplus advances."""
        lid_clean = str(liq_id or '').strip()

        def _tx(conn):
            res = conn.execute(text("DELETE FROM liquidaciones WHERE id_liquidacion = :lid"), {'lid': lid_clean})
            if res.rowcount == 0:
                return {"status": "error", "message": f"Liquidación {lid_clean} no encontrada."}

            conn.execute(text("DELETE FROM egresos WHERE id_liquidacion = :lid"), {'lid': lid_clean})

            conn.execute(text("""
                UPDATE cheques SET
                    estado = 'Disponible',
                    endosado_tenedor = NULL,
                    destino_usado_en = NULL,
                    fecha_uso = NULL,
                    id_egreso = NULL,
                    observaciones = REPLACE(COALESCE(observaciones, ''), CONCAT(' | Liquidación ', :lid), ''),
                    updated_at = NOW()
                WHERE observaciones LIKE :pat
            """), {'lid': lid_clean, 'pat': f"%{lid_clean}%"})

            conn.execute(text("""
                UPDATE novedades_personal SET
                    id_liquidacion = NULL,
                    estado = 'Pendiente'
                WHERE id_liquidacion = :lid
            """), {'lid': lid_clean})

            conn.execute(text("""
                DELETE FROM novedades_personal
                WHERE (concepto LIKE :pat OR observaciones LIKE :pat)
                  AND (LOWER(COALESCE(concepto, '')) LIKE '%excedente%' OR LOWER(COALESCE(observaciones, '')) LIKE '%excedente%')
            """), {'pat': f"%{lid_clean}%"})

            conn.execute(text("""
                UPDATE remuneraciones SET
                    id_liquidacion = NULL,
                    estado = 'Pendiente',
                    fecha_pago = NULL
                WHERE id_liquidacion = :lid
            """), {'lid': lid_clean})

            return {"status": "success", "id": lid_clean}

        return self._run_tx("delete_liquidacion_historica", _tx)

    def get_historial_liquidaciones(self, mes=None, anio=None, fecha_desde=None, fecha_hasta=None):
        """Returns confirmed liquidation history from Supabase (fixing JSONB dict parsing)."""
        headers, data = self.get_sheet_data('LIQUIDACIONES')

        rows = []
        seen_keys = set()
        target_month = int(mes) if mes else None
        target_year = int(anio) if anio else None

        for r in reversed(data):
            lid = self._get_row_prop(r, ['ID liquidación', 'ID'])
            eid = self._get_row_prop(r, ['ID empleado'])
            periodo = self._get_row_prop(r, ['Período quincena', 'Período', 'Quincena'])

            if not lid or 'ejemplo' in lid.lower():
                continue

            f_conf = self._get_row_prop(r, ['Fecha confirmación', 'Fecha'])
            f_conf_iso = str(f_conf).split('T')[0].split(' ')[0] if f_conf else ''
            r_fdesde = str(r.get('Fecha desde') or r.get('fecha_desde') or '')[:10]
            r_fhasta = str(r.get('Fecha hasta') or r.get('fecha_hasta') or '')[:10]
            ref_start = r_fdesde or f_conf_iso
            ref_end = r_fhasta or f_conf_iso

            if target_month or target_year:
                matched_my = False
                for cand_iso in (r_fdesde, r_fhasta, f_conf_iso):
                    if not cand_iso:
                        continue
                    try:
                        parts = cand_iso.split('-')
                        if len(parts) >= 3:
                            y = int(parts[0])
                            m = int(parts[1])
                            if (not target_year or y == target_year) and (not target_month or m == target_month):
                                matched_my = True
                                break
                    except Exception:
                        pass
                if not matched_my:
                    continue
            elif fecha_desde or fecha_hasta:
                fd_req = str(fecha_desde or '').strip()
                fh_req = str(fecha_hasta or '').strip()
                if not ref_start and not ref_end:
                    continue
                # Match if the settlement's period overlaps [fd_req, fh_req] OR fecha_confirmacion falls inside [fd_req, fh_req]
                period_overlaps = True
                if fd_req and ref_end and ref_end < fd_req:
                    period_overlaps = False
                if fh_req and ref_start and ref_start > fh_req:
                    period_overlaps = False
                conf_in_range = bool(f_conf_iso)
                if fd_req and f_conf_iso and f_conf_iso < fd_req:
                    conf_in_range = False
                if fh_req and f_conf_iso and f_conf_iso > fh_req:
                    conf_in_range = False
                if not period_overlaps and not conf_in_range:
                    continue

            if lid in seen_keys:
                continue
            seen_keys.add(lid)

            desglose_raw = r.get('desglose_json') if r.get('desglose_json') is not None else r.get('Desglose JSON')
            desglose_obj = None
            if isinstance(desglose_raw, (dict, list)):
                desglose_obj = desglose_raw
            elif isinstance(desglose_raw, str) and desglose_raw.strip():
                try:
                    desglose_obj = json.loads(desglose_raw)
                except Exception:
                    desglose_obj = []

            if isinstance(desglose_obj, dict):
                desglose_list = desglose_obj.get('viajes', []) if isinstance(desglose_obj.get('viajes'), list) else []
                desglose_pagos = desglose_obj.get('pagos', []) if isinstance(desglose_obj.get('pagos'), list) else []
                novs_hist = desglose_obj.get('novedades', []) if isinstance(desglose_obj.get('novedades'), list) else []
                tot_reint_hist = float(desglose_obj.get('tot_reintegros') or 0.0)
                tot_ded_hist = float(desglose_obj.get('tot_deducciones') or 0.0)
            elif isinstance(desglose_obj, list):
                desglose_list = desglose_obj
                desglose_pagos = []
                novs_hist = []
                tot_reint_hist = 0.0
                tot_ded_hist = 0.0
            else:
                desglose_list = []
                desglose_pagos = []
                novs_hist = []
                tot_reint_hist = 0.0
                tot_ded_hist = 0.0

            tipo_liq_val = str(
                r.get('tipo_liquidacion') or r.get('Tipo liquidación')
                or (desglose_obj.get('tipo_liquidacion') if isinstance(desglose_obj, dict) else '')
                or 'ambos'
            ).strip().lower()
            tipo_lbl_map = {'fijo': 'Solo Sueldo Fijo', 'comisiones': 'Solo Comisiones', 'ambos': 'Fijo y Comisiones'}

            rows.append({
                "id_liquidacion": lid,
                "fecha_confirmacion": self._get_row_prop(r, ['Fecha confirmación', 'Fecha']),
                "periodo_label": periodo,
                "periodo_clave": r.get('periodo_clave') or r.get('Período clave') or '',
                "fecha_desde": r.get('fecha_desde') or r.get('Fecha desde') or '',
                "fecha_hasta": r.get('fecha_hasta') or r.get('Fecha hasta') or '',
                "tipo_liquidacion": tipo_liq_val,
                "tipo_label": tipo_lbl_map.get(tipo_liq_val, 'Fijo y Comisiones'),
                "tot_reintegros": tot_reint_hist,
                "tot_deducciones": tot_ded_hist,
                "novedades": novs_hist,
                "id_empleado": eid,
                "nombre": self._get_row_prop(r, ['Empleado', 'Nombre']),
                "puesto": self._get_row_prop(r, ['Puesto']),
                "dni": self._get_row_prop(r, ['DNI']),
                "cuil": self._get_row_prop(r, ['CUIL']),
                "banco": self._get_row_prop(r, ['Entidad bancaria', 'Banco']),
                "cbu": self._get_row_prop(r, ['CBU']),
                "alias_cbu": self._get_row_prop(r, ['Alias CBU', 'Alias']),
                "sueldo_fijo_base": self._to_float(self._get_row_prop(r, ['Sueldo fijo base'])),
                "comision_pct": self._to_float(self._get_row_prop(r, ['Comisión pct'])),
                "cant_viajes": int(self._to_float(self._get_row_prop(r, ['Cant viajes']))),
                "total_comisiones": self._to_float(self._get_row_prop(r, ['Total comisiones'])),
                "sueldo_final": self._to_float(self._get_row_prop(r, ['Sueldo final'])),
                "estado": self._get_row_prop(r, ['Estado']) or 'CONFIRMADO',
                "desglose_viajes": desglose_list,
                "desglose_pagos": desglose_pagos
            })

        return sorted(rows, key=lambda x: x.get('id_liquidacion', ''), reverse=True)

    # ÓRDENES DE COMPRA MODULE
    def get_ordenes_compra(self):
        _, data = self.get_sheet_data('ORDENES_COMPRA')

        comp_by_oc = {}
        try:
            with self._read_conn() as conn:
                c_rows = conn.execute(text("""
                    SELECT id_deuda_proveedor, COALESCE(SUM(monto), 0) AS comp_sum
                    FROM compensaciones_cc
                    WHERE tipo_deuda_proveedor = 'ORDEN_COMPRA'
                      AND COALESCE(estado, 'Activa') = 'Activa'
                    GROUP BY id_deuda_proveedor
                """)).fetchall()
                for r_c in c_rows:
                    if r_c[0]:
                        comp_by_oc[str(r_c[0]).strip().upper()] = round(float(r_c[1] or 0.0), 2)
        except Exception:
            pass

        rows = []
        for r in data:
            oid = self._get_row_prop(r, ['ID orden', 'ID'])
            if not oid:
                continue

            detalle_val = self._get_row_prop(r, ['Detalle', 'Cantidad', 'Descripción'])
            litros_val = self._to_float(self._get_row_prop(r, ['Cantidad/Litros', 'Cantidad', 'Litros']))
            if litros_val <= 0 and detalle_val:
                m = re.search(r'(\d+(?:[\.,]\d+)?)\s*(?:litros|litro|lts|lt|l\b)', str(detalle_val), re.IGNORECASE)
                if m:
                    try:
                        litros_val = float(m.group(1).replace(',', '.'))
                    except Exception:
                        pass

            iva_raw = self._get_row_prop(r, ['IVA %'])
            iva_val = self._to_float(iva_raw) if iva_raw not in (None, '') else 21.0
            tot_val = round(self._to_float(self._get_row_prop(r, ['Total'])), 2)
            neto_val = round(self._to_float(self._get_row_prop(r, ['Neto', 'Precio unitario'])), 2)
            est_val = self._get_row_prop(r, ['Estado']) or 'Pendiente'
            imp_pend_raw = r.get('Importe pendiente') if 'Importe pendiente' in r else r.get('importe_pendiente')
            imp_pend_val = (str(imp_pend_raw).strip().lower() in ('true', '1', 't', 'si', 'sí')) if isinstance(imp_pend_raw, str) else bool(imp_pend_raw)
            if not imp_pend_val and tot_val <= 0 and neto_val <= 0:
                imp_pend_val = True
            pag_val = round(self._to_float(self._get_row_prop(r, ['Importe pagado', 'importe_pagado'])), 2)
            if est_val.strip().lower() == 'pagado' and pag_val <= 0 and tot_val > 0:
                pag_val = tot_val
            sal_raw = r.get('Saldo') if 'Saldo' in r else r.get('saldo')
            if imp_pend_val:
                sal_val = 0.0
            elif sal_raw not in (None, ''):
                sal_val = round(self._to_float(sal_raw), 2)
                if sal_val <= 0 and est_val.strip().lower() != 'pagado' and tot_val > pag_val:
                    sal_val = round(max(0.0, tot_val - pag_val), 2)
            else:
                sal_val = 0.0 if est_val.strip().lower() == 'pagado' else round(max(0.0, tot_val - pag_val), 2)
            nro_fact_prov = str(self._get_row_prop(r, ['Nº factura proveedor', 'N° factura proveedor', 'nro_factura_proveedor']) or '').strip()
            comp_oc_val = comp_by_oc.get(str(oid).strip().upper(), 0.0)
            pag_monetario_val = round(max(0.0, pag_val - comp_oc_val), 2)

            rows.append({
                "ID orden": oid,
                "Fecha": self._get_row_prop(r, ['Fecha']),
                "ID proveedor": str(self._get_row_prop(r, ['ID proveedor', 'id_proveedor']) or '').strip(),
                "id_proveedor": str(self._get_row_prop(r, ['ID proveedor', 'id_proveedor']) or '').strip(),
                "Proveedor": self._get_row_prop(r, ['Proveedor']),
                "CUIT proveedor": self._get_row_prop(r, ['CUIT proveedor', 'CUIT', 'Solicitante']),
                "Tipo insumo": self._get_row_prop(r, ['Tipo insumo', 'Rubro', 'Destino/Unidad']),
                "Unidad": self._get_row_prop(r, ['Unidad', 'Descripción', 'Destino']),
                "Empleado autorizado": str(self._get_row_prop(r, ['Empleado autorizado', 'empleado_autorizado']) or '').strip(),
                "empleado_autorizado": str(self._get_row_prop(r, ['Empleado autorizado', 'empleado_autorizado']) or '').strip(),
                "Detalle": detalle_val,
                "Neto": neto_val,
                "IVA %": iva_val,
                "Total": tot_val,
                "Importe pagado": pag_val,
                "importe_pagado": pag_val,
                "Importe pagado monetario": pag_monetario_val,
                "importe_pagado_monetario": pag_monetario_val,
                "Monto compensado": comp_oc_val,
                "monto_compensado": comp_oc_val,
                "Saldo": sal_val,
                "saldo": sal_val,
                "Importe pendiente": imp_pend_val,
                "importe_pendiente": imp_pend_val,
                "Nº factura proveedor": nro_fact_prov,
                "nro_factura_proveedor": nro_fact_prov,
                "Forma pago": self._get_row_prop(r, ['Forma pago', 'Condición pago']),
                "Estado": est_val,
                "Fecha pago": self._get_row_prop(r, ['Fecha pago', 'Fecha requerida']),
                "ID egreso": self._get_row_prop(r, ['ID egreso', 'Enlace PDF']),
                "Observaciones": self._get_row_prop(r, ['Observaciones']),
                "Cantidad/Litros": litros_val,
                "ID cheque": self._get_row_prop(r, ['ID cheque', 'id_cheque', 'cheque_id']),
                "N° cheque": self._get_row_prop(r, ['N° cheque', 'Nº cheque', 'Número cheque', 'Nro cheque', 'nro_cheque']),
                "_row_idx": r.get('_row_idx')
            })
        return sorted(rows, key=lambda x: str(x.get('ID orden', '')), reverse=True)

    def _resolve_proveedor_id_in_tx(self, conn, prov_name='', cuit='', explicit_id=''):
        """Resolves canonical (id_proveedor, cuit) inside a write transaction without guessing on ambiguous names."""
        from sqlalchemy import text
        exp_id = str(explicit_id or '').strip()
        if exp_id:
            r = conn.execute(
                text("SELECT id_proveedor, cuit FROM proveedores WHERE id_proveedor = :pid LIMIT 1"),
                {'pid': exp_id}
            ).mappings().fetchone()
            if r:
                return str(r['id_proveedor']).strip(), str(r.get('cuit') or cuit or '').strip()

        cuit_digits = re.sub(r'\D', '', str(cuit or ''))
        if len(cuit_digits) == 11:
            rows_c = conn.execute(text(r"""
                SELECT id_proveedor, cuit FROM proveedores
                WHERE regexp_replace(COALESCE(cuit, ''), '\D', '', 'g') = :cd
            """), {'cd': cuit_digits}).mappings().fetchall()
            if len(rows_c) == 1:
                return str(rows_c[0]['id_proveedor']).strip(), str(rows_c[0].get('cuit') or cuit or '').strip()

        p_clean = str(prov_name or '').strip().lower()
        if p_clean:
            rows_n = conn.execute(text("""
                SELECT id_proveedor, cuit FROM proveedores
                WHERE LOWER(TRIM(COALESCE(razon_social, ''))) = :pn
            """), {'pn': p_clean}).mappings().fetchall()
            if len(rows_n) == 1:
                return str(rows_n[0]['id_proveedor']).strip(), str(rows_n[0].get('cuit') or cuit or '').strip()
        return None, str(cuit or '').strip()

    def add_orden_compra(self, odata):
        from sqlalchemy import text
        importe_pendiente = bool(odata.get('importe_pendiente', False))
        neto = abs(self._to_float(odata.get('neto', 0)))
        iva_pct = abs(self._to_float(odata.get('iva_pct', 21)))
        total = abs(self._to_float(odata.get('total', 0)))
        if importe_pendiente or (neto <= 0 and total <= 0):
            importe_pendiente = True
            neto = 0.0
            total = 0.0
        elif total <= 0 and neto > 0:
            total = round(neto + (neto * (iva_pct / 100.0)), 2)
        else:
            total = round(total, 2)

        litros = abs(self._to_float(odata.get('litros', 0)))
        detalle = odata.get('detalle', '')
        if litros <= 0 and detalle:
            m = re.search(r'(\d+(?:[\.,]\d+)?)\s*(?:litros|litro|lts|lt|l\b)', str(detalle), re.IGNORECASE)
            if m:
                try:
                    litros = float(m.group(1).replace(',', '.'))
                except Exception:
                    pass

        cheque_id = str(odata.get('cheque_id', '') or odata.get('ID cheque', '') or '').strip()
        nro_cheque = str(odata.get('nro_cheque', '') or odata.get('N° cheque', '') or '').strip()
        nro_fact_prov = str(odata.get('nro_factura_proveedor', '') or '').strip()
        fecha_val = str(odata.get('fecha') or datetime.now().strftime('%Y-%m-%d')).strip()
        prov_val = str(odata.get('proveedor', '') or '').strip()
        if not prov_val:
            return {"status": "error", "message": "El proveedor es obligatorio."}
        cuit_val = odata.get('cuit', '')
        tipo_ins_val = odata.get('tipo_insumo', 'Combustible')
        unidad_val = odata.get('unidad', 'General')
        emp_autorizado_val = str(odata.get('empleado_autorizado') or '').strip()
        forma_pago_val = odata.get('forma_pago', 'Cuenta Corriente 30 días')
        estado_val = 'Pendiente'
        obs_val = odata.get('observaciones', '')
        saldo_val = 0.0 if importe_pendiente else round(total, 2)

        def _tx(conn):
            new_id = self._db().next_id_in_tx(conn, 'ordenes_compra', 'ORD', 'id_orden')
            id_prov_resolved, cuit_resolved = self._resolve_proveedor_id_in_tx(
                conn, prov_val, cuit_val, explicit_id=odata.get('id_proveedor')
            )
            nro_chq_local = nro_cheque
            if cheque_id and not nro_chq_local:
                row_chq = conn.execute(
                    text("SELECT nro_cheque FROM cheques WHERE id_cheque = :cid"),
                    {'cid': cheque_id}
                ).fetchone()
                if row_chq and row_chq[0]:
                    nro_chq_local = str(row_chq[0])

            conn.execute(text("""
                INSERT INTO ordenes_compra (
                    id_orden, fecha, id_proveedor, proveedor, cuit_proveedor, tipo_insumo, unidad, empleado_autorizado, detalle,
                    neto, iva_pct, total, forma_pago, estado, fecha_pago, id_egreso,
                    observaciones, cantidad_litros, id_cheque, nro_cheque,
                    importe_pagado, saldo, importe_pendiente, nro_factura_proveedor,
                    created_at, updated_at
                ) VALUES (
                    :id_orden, CAST(NULLIF(:fecha, '') AS date), :id_proveedor, :proveedor, :cuit, :tipo_insumo, :unidad, NULLIF(:emp_aut, ''), :detalle,
                    :neto, :iva_pct, :total, :forma_pago, :estado, NULL, NULL,
                    :observaciones, :cantidad_litros, :id_cheque, :nro_cheque,
                    0, :saldo, :imp_pend, :nro_fact_prov,
                    NOW(), NOW()
                )
            """), {
                'id_orden': new_id,
                'fecha': fecha_val,
                'id_proveedor': id_prov_resolved,
                'proveedor': prov_val,
                'cuit': cuit_resolved or cuit_val,
                'tipo_insumo': tipo_ins_val,
                'unidad': unidad_val,
                'emp_aut': emp_autorizado_val,
                'detalle': detalle,
                'neto': neto,
                'iva_pct': iva_pct,
                'total': total,
                'forma_pago': forma_pago_val,
                'estado': estado_val,
                'observaciones': obs_val,
                'cantidad_litros': litros,
                'id_cheque': cheque_id or None,
                'nro_cheque': nro_chq_local or None,
                'saldo': saldo_val,
                'imp_pend': importe_pendiente,
                'nro_fact_prov': nro_fact_prov or None
            })
            return {
                "status": "success",
                "id": new_id,
                "total": total,
                "saldo": saldo_val,
                "importe_pendiente": importe_pendiente
            }

        return self._run_tx('add_orden_compra', _tx)

    def update_orden_compra(self, oid, odata):
        from sqlalchemy import text
        oid_clean = str(oid).strip()
        has_imp_pend_flag = 'importe_pendiente' in odata
        req_imp_pend = bool(odata.get('importe_pendiente', False))
        neto_in = abs(self._to_float(odata.get('neto', 0)))
        iva_pct = abs(self._to_float(odata.get('iva_pct', 21)))
        total_in = abs(self._to_float(odata.get('total', 0)))
        if total_in <= 0 and neto_in > 0:
            total_in = round(neto_in + (neto_in * (iva_pct / 100.0)), 2)
        else:
            total_in = round(total_in, 2)

        litros = abs(self._to_float(odata.get('litros', 0)))
        detalle = odata.get('detalle', '')
        if litros <= 0 and detalle:
            m = re.search(r'(\d+(?:[\.,]\d+)?)\s*(?:litros|litro|lts|lt|l\b)', str(detalle), re.IGNORECASE)
            if m:
                try:
                    litros = float(m.group(1).replace(',', '.'))
                except Exception:
                    pass

        cheque_id = str(odata.get('cheque_id', '') or odata.get('ID cheque', '') or '').strip()
        nro_cheque = str(odata.get('nro_cheque', '') or odata.get('N° cheque', '') or '').strip()
        has_nro_fact = 'nro_factura_proveedor' in odata
        nro_fact_prov = str(odata.get('nro_factura_proveedor', '') or '').strip()
        has_emp_aut = 'empleado_autorizado' in odata
        emp_aut_val = str(odata.get('empleado_autorizado', '') or '').strip()

        def _tx(conn):
            curr = conn.execute(
                text("SELECT * FROM ordenes_compra WHERE id_orden = :oid FOR UPDATE"),
                {'oid': oid_clean}
            ).mappings().fetchone()
            if not curr:
                return {"status": "error", "message": f"Orden de Compra {oid_clean} no encontrada."}

            curr_pagado = round(self._to_float(curr.get('importe_pagado')), 2)
            curr_estado = str(curr.get('estado') or 'Pendiente').strip()
            curr_total = round(self._to_float(curr.get('total')), 2)
            curr_neto = round(self._to_float(curr.get('neto')), 2)
            curr_pend = bool(curr.get('importe_pendiente')) or (curr_total <= 0 and curr_neto <= 0)

            if req_imp_pend and curr_pagado > 0.01:
                return {"status": "error", "message": "No se puede marcar como sin importe una orden que ya tiene pagos registrados."}

            if req_imp_pend:
                new_neto = 0.0
                new_total = 0.0
                new_imp_pend = True
            elif neto_in > 0 or total_in > 0:
                new_neto = neto_in if neto_in > 0 else round(total_in / (1.0 + iva_pct / 100.0), 2)
                new_total = total_in
                new_imp_pend = False
            else:
                new_neto = curr_neto
                new_total = curr_total
                new_imp_pend = curr_pend if not has_imp_pend_flag else req_imp_pend

            if curr_estado.lower() == 'pagado' and abs(new_total - curr_total) > 0.01:
                return {"status": "error", "message": "No se puede modificar el importe de una orden de compra ya pagada."}
            if not new_imp_pend and curr_pagado > 0.01 and new_total + 0.01 < curr_pagado:
                return {"status": "error", "message": f"El nuevo total (${new_total:,.2f}) no puede ser menor a lo ya pagado (${curr_pagado:,.2f})."}

            new_saldo = 0.0 if new_imp_pend else round(max(0.0, new_total - curr_pagado), 2)
            if new_imp_pend:
                new_estado = 'Pendiente'
            elif curr_pagado > 0.01:
                new_estado = 'Pagado' if new_saldo <= 0.01 else 'Pagado Parcial'
            else:
                new_estado = str(odata.get('estado') or curr_estado or 'Pendiente').strip()

            nro_chq_local = nro_cheque
            if cheque_id and not nro_chq_local:
                row_chq = conn.execute(
                    text("SELECT nro_cheque FROM cheques WHERE id_cheque = :cid"),
                    {'cid': cheque_id}
                ).fetchone()
                if row_chq and row_chq[0]:
                    nro_chq_local = str(row_chq[0])

            prov_upd_name = str(odata.get('proveedor') or curr.get('proveedor') or '').strip()
            cuit_upd_in = str(odata.get('cuit') or curr.get('cuit_proveedor') or '').strip()
            id_prov_upd, cuit_upd_res = self._resolve_proveedor_id_in_tx(
                conn, prov_upd_name, cuit_upd_in,
                explicit_id=(odata.get('id_proveedor') or (curr.get('id_proveedor') if prov_upd_name.lower() == str(curr.get('proveedor') or '').strip().lower() else ''))
            )

            conn.execute(text("""
                UPDATE ordenes_compra SET
                    fecha = COALESCE(CAST(NULLIF(:fecha, '') AS date), fecha),
                    id_proveedor = COALESCE(NULLIF(:id_proveedor, ''), id_proveedor),
                    proveedor = COALESCE(NULLIF(:proveedor, ''), proveedor),
                    cuit_proveedor = COALESCE(NULLIF(:cuit, ''), cuit_proveedor),
                    tipo_insumo = COALESCE(NULLIF(:tipo_insumo, ''), tipo_insumo),
                    unidad = COALESCE(NULLIF(:unidad, ''), unidad),
                    empleado_autorizado = CASE WHEN :has_emp_aut THEN NULLIF(:emp_aut, '') ELSE empleado_autorizado END,
                    detalle = COALESCE(NULLIF(:detalle, ''), detalle),
                    neto = :neto,
                    iva_pct = :iva_pct,
                    total = :total,
                    saldo = :saldo,
                    importe_pendiente = :imp_pend,
                    forma_pago = COALESCE(NULLIF(:forma_pago, ''), forma_pago),
                    estado = :estado,
                    observaciones = COALESCE(NULLIF(:observaciones, ''), observaciones),
                    cantidad_litros = CASE WHEN :litros > 0 THEN :litros ELSE cantidad_litros END,
                    id_cheque = COALESCE(NULLIF(:id_cheque, ''), id_cheque),
                    nro_cheque = COALESCE(NULLIF(:nro_cheque, ''), nro_cheque),
                    nro_factura_proveedor = CASE WHEN :has_nro_fact THEN NULLIF(:nro_fact_prov, '') ELSE nro_factura_proveedor END,
                    updated_at = NOW()
                WHERE id_orden = :oid
            """), {
                'oid': oid_clean,
                'fecha': str(odata.get('fecha') or '').strip() or '',
                'id_proveedor': id_prov_upd or '',
                'proveedor': str(odata.get('proveedor') or '').strip() or '',
                'cuit': str(odata.get('cuit') or cuit_upd_res or '').strip() or '',
                'tipo_insumo': str(odata.get('tipo_insumo') or '').strip() or '',
                'unidad': str(odata.get('unidad') or '').strip() or '',
                'detalle': str(detalle or '').strip() or '',
                'neto': new_neto,
                'iva_pct': iva_pct,
                'total': new_total,
                'saldo': new_saldo,
                'imp_pend': new_imp_pend,
                'forma_pago': str(odata.get('forma_pago') or '').strip() or '',
                'estado': new_estado,
                'observaciones': str(odata.get('observaciones') or '').strip() or '',
                'litros': litros,
                'id_cheque': cheque_id,
                'nro_cheque': nro_chq_local,
                'has_nro_fact': has_nro_fact,
                'nro_fact_prov': nro_fact_prov,
                'has_emp_aut': has_emp_aut,
                'emp_aut': emp_aut_val
            })
            return {
                "status": "success",
                "id": oid_clean,
                "total": new_total,
                "saldo": new_saldo,
                "importe_pendiente": new_imp_pend,
                "estado": new_estado,
                "nro_factura_proveedor": nro_fact_prov if has_nro_fact else curr.get('nro_factura_proveedor')
            }

        return self._run_tx('update_orden_compra', _tx)

    def get_ordenes_pendientes_proveedor(self, proveedor_nombre):
        """Returns pending Purchase Orders (confirmed amount, saldo > 0) for a specific supplier."""
        from sqlalchemy import text
        prov_clean = str(proveedor_nombre or '').strip()
        if not prov_clean:
            return []
        with self._read_conn() as conn:
            rows = conn.execute(text("""
                SELECT id_orden, fecha, id_proveedor, proveedor, cuit_proveedor, tipo_insumo, unidad, empleado_autorizado, detalle,
                       neto, iva_pct, total, importe_pagado, saldo, importe_pendiente,
                       nro_factura_proveedor, cantidad_litros, estado, observaciones
                FROM ordenes_compra
                WHERE LOWER(TRIM(proveedor)) = LOWER(TRIM(:prov))
                  AND COALESCE(importe_pendiente, FALSE) = FALSE
                  AND COALESCE(total, 0) > 0
                  AND LOWER(TRIM(COALESCE(estado, ''))) <> 'pagado'
                ORDER BY fecha ASC, id_orden ASC
            """), {'prov': prov_clean}).mappings().fetchall()
        out = []
        for r in rows:
            tot = round(self._to_float(r.get('total')), 2)
            pag = round(self._to_float(r.get('importe_pagado')), 2)
            sal_col = r.get('saldo')
            sal = round(self._to_float(sal_col), 2) if (sal_col is not None and self._to_float(sal_col) > 0) else round(max(0.0, tot - pag), 2)
            if sal <= 0.01:
                continue
            out.append({
                'id_orden': r.get('id_orden'),
                'fecha': str(r.get('fecha') or '')[:10],
                'id_proveedor': r.get('id_proveedor') or '',
                'proveedor': r.get('proveedor') or '',
                'cuit_proveedor': r.get('cuit_proveedor') or '',
                'tipo_insumo': r.get('tipo_insumo') or '',
                'unidad': r.get('unidad') or '',
                'empleado_autorizado': r.get('empleado_autorizado') or '',
                'detalle': r.get('detalle') or '',
                'neto': round(self._to_float(r.get('neto')), 2),
                'iva_pct': round(self._to_float(r.get('iva_pct')), 2),
                'total': tot,
                'importe_pagado': pag,
                'saldo': sal,
                'nro_factura_proveedor': r.get('nro_factura_proveedor') or '',
                'cantidad_litros': round(self._to_float(r.get('cantidad_litros')), 2),
                'estado': r.get('estado') or 'Pendiente',
                'observaciones': r.get('observaciones') or ''
            })
        return out

    def confirmar_pago_orden_compra(self, oid, pdata=None):
        """Marks a Purchase Order as Pagado atomically in Supabase, creating EGRESOS and optional Vuelto."""
        from sqlalchemy import text
        if pdata is None:
            pdata = {}
        oid_clean = str(oid).strip()
        today_date = datetime.now().strftime('%Y-%m-%d')

        # 1. Read PO from Supabase to validate existence, amount confirmed & treasury funds
        with self._read_conn() as conn:
            ord_row = conn.execute(
                text("SELECT * FROM ordenes_compra WHERE id_orden = :oid"),
                {'oid': oid_clean}
            ).mappings().first()
            if not ord_row:
                return {"status": "error", "message": f"Orden de Compra {oid} no encontrada."}
            ord_dict = dict(ord_row)

        total_orden = round(self._to_float(ord_dict.get('total') or 0.0), 2)
        imp_pend_flag = bool(ord_dict.get('importe_pendiente'))
        if imp_pend_flag or total_orden <= 0.01:
            return {
                "status": "error",
                "message": f"La Orden de Compra {oid_clean} tiene importe pendiente. Completá el monto al recibir la factura del proveedor antes de registrarla para pago."
            }

        curr_pagado = round(self._to_float(ord_dict.get('importe_pagado') or 0.0), 2)
        saldo_pendiente = round(max(0.0, total_orden - curr_pagado), 2)
        if str(ord_dict.get('estado') or '').strip().lower() == 'pagado' or saldo_pendiente <= 0.01:
            return {"status": "error", "message": f"La Orden de Compra {oid_clean} ya se encuentra pagada."}

        proveedor = str(ord_dict.get('proveedor') or 'Proveedor')
        cuit = str(ord_dict.get('cuit_proveedor') or '')
        tipo_insumo = str(ord_dict.get('tipo_insumo') or 'Insumos Generales')
        unidad = str(ord_dict.get('unidad') or '')
        detalle = str(ord_dict.get('detalle') or '')
        forma_pago = str(pdata.get('forma_pago') or ord_dict.get('forma_pago') or 'Cuenta Corriente 30 días')
        neto_orden = self._to_float(ord_dict.get('neto') or 0.0)
        litros = self._to_float(ord_dict.get('cantidad_litros') or 0.0)
        cheque_id = str(pdata.get('cheque_id') or ord_dict.get('id_cheque') or '').strip()
        nro_cheque = str(pdata.get('nro_cheque') or ord_dict.get('nro_cheque') or '').strip()
        nro_comprobante_prov = str(pdata.get('nro_comprobante') or ord_dict.get('nro_factura_proveedor') or '').strip()
        egreso_id_existing = str(ord_dict.get('id_egreso') or '').strip()
        obs = str(ord_dict.get('observaciones') or '')

        cuenta_origen = str(pdata.get('cuenta_origen') or pdata.get('cuenta_tesoreria') or '').strip()
        cuenta_a_validar = cuenta_origen if cuenta_origen else forma_pago

        # Treasury funds availability validation (skip when paying via cheque or CC)
        if saldo_pendiente > 0 and not cheque_id and not any(k in cuenta_a_validar.lower() for k in ['cuenta corriente', '30 días', 'cheque']):
            is_valid, disp_amt, acc_name, err_msg = self.validate_treasury_disponibilidad(cuenta_a_validar, saldo_pendiente)
            if not is_valid:
                return {"status": "error", "message": err_msg}

        vuelto_opcion = pdata.get('vuelto_opcion', 'saldo_favor')
        vuelto_monto = self._to_float(pdata.get('vuelto_monto', 0))
        vuelto_cuenta = pdata.get('vuelto_cuenta', 'Caja Chica Efectivo')

        if litros <= 0 and detalle:
            m = re.search(r'(\d+(?:[\.,]\d+)?)\s*(?:litros|litro|lts|lt|l\b)', str(detalle), re.IGNORECASE)
            if m:
                try:
                    litros = float(m.group(1).replace(',', '.'))
                except Exception:
                    pass

        def _tx(conn):
            ord_lock = conn.execute(
                text("SELECT total, importe_pagado, estado, importe_pendiente FROM ordenes_compra WHERE id_orden = :oid FOR UPDATE"),
                {'oid': oid_clean}
            ).mappings().fetchone()
            if not ord_lock:
                return {"status": "error", "message": f"Orden de Compra {oid_clean} no encontrada."}
            if bool(ord_lock.get('importe_pendiente')) or self._to_float(ord_lock.get('total')) <= 0.01:
                return {"status": "error", "message": f"La Orden de Compra {oid_clean} todavía no tiene monto confirmado."}
            pag_lock = round(self._to_float(ord_lock.get('importe_pagado')), 2)
            sal_lock = round(max(0.0, self._to_float(ord_lock.get('total')) - pag_lock), 2)
            if str(ord_lock.get('estado') or '').strip().lower() == 'pagado' or sal_lock <= 0.01:
                return {"status": "error", "message": f"La Orden de Compra {oid_clean} ya fue pagada."}

            monto_cheque = 0.0
            nro_chq_local = nro_cheque
            if cheque_id:
                chq_row = conn.execute(
                    text("SELECT monto, nro_cheque, estado FROM cheques WHERE id_cheque = :cid FOR UPDATE"),
                    {'cid': cheque_id}
                ).mappings().first()
                if not chq_row:
                    return {"status": "error", "message": f"Cheque {cheque_id} no encontrado."}
                if str(chq_row.get('estado') or '').strip().lower() not in ('disponible', 'en cartera'):
                    return {"status": "error", "message": f"El cheque {cheque_id} ya fue utilizado (Estado: {chq_row.get('estado')})."}
                monto_cheque = self._to_float(chq_row.get('monto') or 0.0)
                if not nro_chq_local and chq_row.get('nro_cheque'):
                    nro_chq_local = str(chq_row.get('nro_cheque'))

            monto_egreso = max(sal_lock, monto_cheque) if monto_cheque > 0 else sal_lock

            egreso_id = egreso_id_existing if (egreso_id_existing and egreso_id_existing.startswith('EGR-') and pag_lock <= 0.01) else self._db().next_id_in_tx(conn, 'egresos', 'EGR', 'id_egreso')

            if cuenta_origen:
                medio_egreso = f"{forma_pago} - {cuenta_origen}" if forma_pago and forma_pago.lower() not in cuenta_origen.lower() else cuenta_origen
                pagos_struct = [{"medio": forma_pago or "Transferencia", "cuenta_tesoreria": cuenta_origen, "monto": round(monto_egreso, 2)}]
            elif nro_chq_local or cheque_id:
                medio_egreso = f"Cheque N° {nro_chq_local}" if nro_chq_local else f"Cheque {cheque_id}"
                pagos_struct = [{"medio": "Cheque", "cheque_id": cheque_id, "nro_cheque": nro_chq_local, "monto": round(monto_egreso, 2)}]
            else:
                medio_egreso = forma_pago
                pagos_struct = [{"medio": forma_pago, "cuenta_tesoreria": forma_pago, "monto": round(monto_egreso, 2)}]

            ordenes_imp_struct = [{
                "id_orden": oid_clean,
                "monto_aplicado": round(sal_lock, 2),
                "saldo_anterior": round(sal_lock, 2),
                "saldo_restante": 0.0
            }]

            obs_egreso = (
                f"Generado automáticamente desde Orden de Compra {oid_clean} (Cheque N° {nro_chq_local} por ${monto_egreso:,.2f}). {obs}".strip()
                if nro_chq_local
                else f"Generado automáticamente desde Orden de Compra {oid_clean}. {obs}".strip()
            )

            # Update Orden de Compra
            conn.execute(text("""
                UPDATE ordenes_compra SET
                    estado = 'Pagado',
                    importe_pagado = total,
                    saldo = 0,
                    fecha_pago = CAST(:today AS date),
                    id_egreso = :egr_id,
                    id_cheque = COALESCE(NULLIF(:cid, ''), id_cheque),
                    nro_cheque = COALESCE(NULLIF(:nro_chq, ''), nro_cheque),
                    nro_factura_proveedor = COALESCE(NULLIF(:nro_fact, ''), nro_factura_proveedor),
                    updated_at = NOW()
                WHERE id_orden = :oid
            """), {
                'today': today_date,
                'egr_id': egreso_id,
                'cid': cheque_id,
                'nro_chq': nro_chq_local,
                'nro_fact': nro_comprobante_prov,
                'oid': oid_clean
            })

            # Update Cheque if assigned
            if cheque_id:
                conn.execute(text("""
                    UPDATE cheques SET
                        estado = 'Entregado Proveedor',
                        endosado_tenedor = :proveedor,
                        destino_usado_en = :destino,
                        fecha_uso = CAST(:today AS date),
                        id_egreso = :egr_id,
                        observaciones = TRIM(BOTH ' |' FROM CONCAT(COALESCE(observaciones, ''), ' | Órden ', :oid)),
                        updated_at = NOW()
                    WHERE id_cheque = :cid
                """), {
                    'proveedor': proveedor,
                    'destino': f"Pago Órden {oid_clean} - {proveedor}",
                    'today': today_date,
                    'egr_id': egreso_id,
                    'oid': oid_clean,
                    'cid': cheque_id
                })

            # Upsert Egreso
            id_prov_oc, _ = self._resolve_proveedor_id_in_tx(
                conn, proveedor, cuit, explicit_id=ord_dict.get('id_proveedor')
            )
            conn.execute(text("""
                INSERT INTO egresos (
                    id_egreso, fecha_comprobante, categoria, subcategoria, id_proveedor, proveedor, cuit,
                    tipo_comprobante, nro_comprobante, unidad, descripcion, cantidad_litros,
                    neto, iva, total, estado_pago, importe_pagado, fecha_pago, medio_pago,
                    saldo, observaciones, pagos_json, ordenes_imputadas_json, created_at, updated_at
                ) VALUES (
                    :id_egreso, CAST(:today AS date), :tipo_insumo, 'Órdenes de Compra', :id_proveedor, :proveedor, :cuit,
                    :tipo_comp, :nro_comp, :unidad, :detalle, :litros,
                    :neto, :iva, :total, 'Pagado', :total, CAST(:today AS date), :medio_egreso,
                    0, :obs, CAST(:pagos_json AS jsonb), CAST(:ordenes_json AS jsonb), NOW(), NOW()
                )
                ON CONFLICT (id_egreso) DO UPDATE SET
                    fecha_comprobante = EXCLUDED.fecha_comprobante,
                    id_proveedor = COALESCE(EXCLUDED.id_proveedor, egresos.id_proveedor),
                    proveedor = EXCLUDED.proveedor,
                    cuit = EXCLUDED.cuit,
                    nro_comprobante = EXCLUDED.nro_comprobante,
                    descripcion = EXCLUDED.descripcion,
                    cantidad_litros = EXCLUDED.cantidad_litros,
                    total = EXCLUDED.total,
                    estado_pago = 'Pagado',
                    importe_pagado = EXCLUDED.total,
                    fecha_pago = EXCLUDED.fecha_pago,
                    medio_pago = EXCLUDED.medio_pago,
                    pagos_json = EXCLUDED.pagos_json,
                    ordenes_imputadas_json = EXCLUDED.ordenes_imputadas_json,
                    observaciones = EXCLUDED.observaciones,
                    updated_at = NOW()
            """), {
                'id_egreso': egreso_id,
                'today': today_date,
                'tipo_insumo': tipo_insumo,
                'id_proveedor': id_prov_oc,
                'proveedor': proveedor,
                'cuit': cuit,
                'tipo_comp': 'Factura / Orden de Compra' if nro_comprobante_prov else 'Orden de Compra',
                'nro_comp': nro_comprobante_prov or oid_clean,
                'unidad': unidad if unidad != 'General' else None,
                'detalle': f"[ORDEN DE COMPRA {oid_clean}] {detalle}",
                'litros': litros,
                'neto': neto_orden if pag_lock <= 0.01 else sal_lock,
                'iva': max(0.0, total_orden - neto_orden) if pag_lock <= 0.01 else 0.0,
                'total': monto_egreso,
                'medio_egreso': medio_egreso,
                'obs': obs_egreso,
                'pagos_json': json.dumps(pagos_struct, ensure_ascii=False),
                'ordenes_json': json.dumps(ordenes_imp_struct, ensure_ascii=False)
            })

            conn.execute(text("""
                INSERT INTO egreso_ordenes_compra (id_egreso, id_orden, monto_aplicado, created_at)
                VALUES (:eid, :oid, :monto, NOW())
            """), {'eid': egreso_id, 'oid': oid_clean, 'monto': round(sal_lock, 2)})

            # If Vuelto received
            if vuelto_opcion == 'vuelto_recibido' and vuelto_monto > 0:
                new_ing_id = self._db().next_id_in_tx(conn, 'ingresos', 'ING', 'id_ingreso')
                vuelto_desc = f"Vuelto recibido de {proveedor} por pago en Orden {oid_clean}"
                conn.execute(text("""
                    INSERT INTO ingresos (
                        id_ingreso, fecha_emision, tipo_comprobante, nro_factura_arca, cliente, cuit_cuil,
                        actividad, neto, total, estado_cobro, importe_cobrado, fecha_cobro, medio_cobro,
                        saldo, observaciones, created_at, updated_at
                    ) VALUES (
                        :iid, CAST(:today AS date), 'Vuelto Proveedor', :oid, :proveedor, :cuit,
                        'Vuelto de Pago', :monto, :monto, 'COBRADO', :monto, CAST(:today AS date), :medio,
                        0, :obs, NOW(), NOW()
                    )
                """), {
                    'iid': new_ing_id,
                    'today': today_date,
                    'oid': oid_clean,
                    'proveedor': proveedor,
                    'cuit': cuit,
                    'monto': vuelto_monto,
                    'medio': f"Vuelto - {vuelto_cuenta}",
                    'obs': vuelto_desc
                })

            return {"status": "success", "id": oid_clean, "egreso_id": egreso_id, "monto_pagado": monto_egreso}

        return self._run_tx('confirmar_pago_orden_compra', _tx)

    def delete_orden_compra(self, oid):
        """Deletes a Purchase Order atomically in Supabase, guarding shared multi-OC egresos and compensations."""
        from sqlalchemy import text
        oid_clean = str(oid).strip()

        def _tx(conn):
            row = conn.execute(
                text("SELECT id_egreso, id_cheque FROM ordenes_compra WHERE id_orden = :oid FOR UPDATE"),
                {'oid': oid_clean}
            ).first()
            if not row:
                return {"status": "error", "message": f"Orden de Compra {oid_clean} no encontrada."}

            comp_cnt = conn.execute(
                text("SELECT COUNT(*) FROM compensaciones_cc WHERE tipo_deuda_proveedor = 'ORDEN_COMPRA' AND id_deuda_proveedor = :oid AND COALESCE(estado, 'Activa') = 'Activa'"),
                {'oid': oid_clean}
            ).scalar() or 0
            if comp_cnt > 0:
                return {"status": "error", "message": f"No se puede eliminar la Orden {oid_clean} porque tiene compensaciones de cuenta corriente activas asociadas."}

            egreso_id = str(row[0] or '').strip() or None
            cheque_id = str(row[1] or '').strip() or None

            linked_eids = [
                r[0] for r in conn.execute(
                    text("SELECT DISTINCT id_egreso FROM egreso_ordenes_compra WHERE id_orden = :oid"),
                    {'oid': oid_clean}
                ).fetchall() if r and r[0]
            ]
            if egreso_id and egreso_id not in linked_eids:
                linked_eids.append(egreso_id)

            for eid in linked_eids:
                other_cnt = conn.execute(
                    text("SELECT COUNT(DISTINCT id_orden) FROM egreso_ordenes_compra WHERE id_egreso = :eid AND id_orden <> :oid"),
                    {'eid': eid, 'oid': oid_clean}
                ).scalar() or 0
                if other_cnt > 0:
                    return {
                        "status": "error",
                        "message": f"No se puede eliminar la Orden {oid_clean} porque comparte el pago múltiple {eid} con otras órdenes de compra."
                    }

            conn.execute(text("DELETE FROM egreso_ordenes_compra WHERE id_orden = :oid"), {'oid': oid_clean})
            conn.execute(text("DELETE FROM ordenes_compra WHERE id_orden = :oid"), {'oid': oid_clean})

            for eid in linked_eids:
                conn.execute(text("DELETE FROM egresos WHERE id_egreso = :eid"), {'eid': eid})

            # Remove any Vuelto Proveedor ingreso generated from this OC
            conn.execute(
                text("DELETE FROM ingresos WHERE tipo_comprobante = 'Vuelto Proveedor' AND nro_factura_arca = :oid"),
                {'oid': oid_clean}
            )

            if cheque_id:
                conn.execute(text("""
                    UPDATE cheques SET
                        estado = 'Disponible',
                        destino_usado_en = NULL,
                        fecha_uso = NULL,
                        id_egreso = NULL,
                        updated_at = NOW()
                    WHERE id_cheque = :cid
                """), {'cid': cheque_id})

            return {"status": "success", "id": oid_clean}

        return self._run_tx('delete_orden_compra', _tx)

    @staticmethod
    def _clean_prov_name(name):
        s = str(name or '').strip().lower()
        for prefix in ('proveedor:', 'cliente:', 'empleado:', 'chofer:'):
            if s.startswith(prefix):
                s = s[len(prefix):].strip()
        s = re.sub(r'\s+', ' ', s)
        return s

    def _build_proveedor_attribution_index(self, prov_master=None, all_ordenes=None):
        """
        Builds a deterministic, zero-duplication supplier attribution index from `proveedores`
        and existing `ordenes_compra` links so overlapping names (e.g., 'YPF' vs 'YPF Distribuidora S.A.')
        NEVER double-count debts and ambiguous legacy records are flagged explicitly for review.
        """
        if prov_master is None:
            _, prov_master = self.get_sheet_data('PROVEEDORES')
        if all_ordenes is None:
            all_ordenes = self.get_ordenes_compra()

        norm_cuit = lambda c: re.sub(r'\D', '', str(c or ''))

        masters = []
        by_id = {}
        by_cuit = {}
        by_exact_name = {}

        for pr in (prov_master or []):
            pid = str(self._get_row_prop(pr, ['ID proveedor', 'id_proveedor', 'ID']) or '').strip()
            r_soc = str(self._get_row_prop(pr, ['Razón social / Nombre', 'Razón social', 'Razón Social', 'Nombre', 'Proveedor']) or '').strip()
            n_com = str(self._get_row_prop(pr, ['Nombre comercial', 'nombre_comercial']) or '').strip()
            cuit_raw = str(self._get_row_prop(pr, ['CUIT / CUIL', 'CUIT', 'CUIL', 'cuit']) or '').strip()
            if not pid and not r_soc:
                continue
            entry = {
                'id_proveedor': pid,
                'nombre': r_soc or n_com or pid,
                'nombre_comercial': n_com,
                'cuit': cuit_raw,
                'cuit_digits': norm_cuit(cuit_raw),
                'email': str(self._get_row_prop(pr, ['Correo electrónico', 'Email', 'Correo']) or '').strip(),
                'telefono': str(self._get_row_prop(pr, ['Teléfono', 'Celular']) or '').strip(),
                'iva': str(self._get_row_prop(pr, ['Condición IVA', 'IVA']) or '').strip(),
                'names_clean': []
            }
            seen_n = set()
            for cand in (r_soc, n_com):
                cn = self._clean_prov_name(cand)
                if cn and cn not in seen_n:
                    seen_n.add(cn)
                    entry['names_clean'].append(cn)
            masters.append(entry)
            if pid:
                by_id[pid.lower()] = entry
            if len(entry['cuit_digits']) == 11:
                by_cuit.setdefault(entry['cuit_digits'], []).append(entry)
            for cn in entry['names_clean']:
                by_exact_name.setdefault(cn, []).append(entry)

        # Precompute overlapping master providers for each master (e.g., 'ypf' <-> 'ypf distribuidora s.a.')
        overlaps_by_id = {}
        for a in masters:
            ov = []
            for b in masters:
                if a['id_proveedor'] == b['id_proveedor']:
                    continue
                is_ov = False
                for na in a['names_clean']:
                    for nb in b['names_clean']:
                        if na == nb or (len(na) >= 3 and (na in nb or nb in na)):
                            is_ov = True
                            break
                    if is_ov:
                        break
                if is_ov:
                    ov.append(b)
            overlaps_by_id[a['id_proveedor']] = ov

        idx = {
            'masters': masters,
            'by_id': by_id,
            'by_cuit': by_cuit,
            'by_exact_name': by_exact_name,
            'overlaps_by_id': overlaps_by_id,
            'oc_attr_by_id': {},
            'egreso_to_oc_ids': {}
        }

        # Map OCs first (so linked egresos/compensaciones inherit their exact OC attribution)
        for o in (all_ordenes or []):
            oid = str(o.get('ID orden') or o.get('id') or '').strip()
            if not oid:
                continue
            attr = self._attribute_doc_to_proveedor(
                idx,
                doc_id_prov=o.get('id_proveedor') or o.get('ID proveedor'),
                doc_prov_name=o.get('Proveedor'),
                doc_cuit=o.get('CUIT proveedor')
            )
            idx['oc_attr_by_id'][oid.upper()] = attr
            eid_link = str(o.get('ID egreso') or '').strip()
            if eid_link:
                idx['egreso_to_oc_ids'].setdefault(eid_link.upper(), []).append(oid.upper())

        return idx

    def _attribute_doc_to_proveedor(self, idx, doc_id_prov='', doc_prov_name='', doc_cuit='', linked_oc_ids=None, desc_text=''):
        """
        Deterministically resolves ONE canonical supplier bucket for a document, or flags it as
        ambiguous for review without ever attributing it to multiple suppliers.
        """
        pid_in = str(doc_id_prov or '').strip()
        if pid_in and pid_in.lower() in idx['by_id']:
            m = idx['by_id'][pid_in.lower()]
            return {
                'key': f"ID:{m['id_proveedor']}",
                'id_proveedor': m['id_proveedor'],
                'nombre': m['nombre'],
                'metodo': 'id_proveedor',
                'ambiguo': False,
                'candidatos': [],
                'motivo': ''
            }

        cuit_digits = re.sub(r'\D', '', str(doc_cuit or ''))
        if len(cuit_digits) == 11:
            c_matches = idx['by_cuit'].get(cuit_digits, [])
            if len(c_matches) == 1:
                m = c_matches[0]
                return {
                    'key': f"ID:{m['id_proveedor']}",
                    'id_proveedor': m['id_proveedor'],
                    'nombre': m['nombre'],
                    'metodo': 'cuit',
                    'ambiguo': False,
                    'candidatos': [],
                    'motivo': ''
                }

        # Preserve existing OC <-> Egreso / Compensación links before falling back to name-only matching
        oc_refs = list(linked_oc_ids or [])
        if desc_text:
            for found_ord in re.findall(r'\bORD-[A-Za-z0-9\-]+\b', str(desc_text), re.IGNORECASE):
                fu = found_ord.upper()
                if fu not in oc_refs:
                    oc_refs.append(fu)
        for oc_ref in oc_refs:
            oc_attr = idx['oc_attr_by_id'].get(str(oc_ref).strip().upper())
            if oc_attr and (oc_attr.get('key') or oc_attr.get('ambiguo')):
                res = dict(oc_attr)
                if not res.get('ambiguo'):
                    res['metodo'] = 'oc_vinculada'
                return res

        name_clean = self._clean_prov_name(doc_prov_name)
        if not name_clean:
            return {
                'key': None, 'id_proveedor': None, 'nombre': '',
                'metodo': 'sin_proveedor', 'ambiguo': False, 'candidatos': [], 'motivo': ''
            }

        exact_matches = idx['by_exact_name'].get(name_clean, [])
        if len(exact_matches) == 1:
            m = exact_matches[0]
            # Check if another master supplier overlaps this short/ambiguous legacy name (e.g. 'ypf' vs 'ypf distribuidora s.a.')
            # Only flag when the legacy name itself is contained in another supplier's name (prefix/substring ambiguity)
            overlapping_others = []
            for other in idx['overlaps_by_id'].get(m['id_proveedor'], []):
                if any(name_clean in nb for nb in other['names_clean']):
                    overlapping_others.append(other)
            if overlapping_others:
                ov_str = ", ".join(f"{o['nombre']} ({o['id_proveedor']})" for o in overlapping_others)
                return {
                    'key': f"ID:{m['id_proveedor']}",
                    'id_proveedor': m['id_proveedor'],
                    'nombre': m['nombre'],
                    'metodo': 'nombre_exacto_ambiguo',
                    'ambiguo': True,
                    'candidatos': [{'id_proveedor': o['id_proveedor'], 'nombre': o['nombre']} for o in [m] + overlapping_others],
                    'motivo': f"Registro antiguo sin ID/CUIT con nombre '{doc_prov_name}'. Coincide parcialmente con: {ov_str}. Atribuido una sola vez a {m['nombre']} ({m['id_proveedor']})."
                }
            return {
                'key': f"ID:{m['id_proveedor']}",
                'id_proveedor': m['id_proveedor'],
                'nombre': m['nombre'],
                'metodo': 'nombre_exacto',
                'ambiguo': False,
                'candidatos': [],
                'motivo': ''
            }
        elif len(exact_matches) > 1:
            ov_str = ", ".join(f"{o['nombre']} ({o['id_proveedor']})" for o in exact_matches)
            return {
                'key': None,
                'id_proveedor': None,
                'nombre': str(doc_prov_name).strip(),
                'metodo': 'ambiguo_sin_atribuir',
                'ambiguo': True,
                'candidatos': [{'id_proveedor': o['id_proveedor'], 'nombre': o['nombre']} for o in exact_matches],
                'motivo': f"Nombre '{doc_prov_name}' coincide con múltiples proveedores del maestro: {ov_str}. Requiere asignar ID."
            }

        # No exact match: check partial/substring overlaps with master suppliers
        partial_matches = []
        if len(name_clean) >= 3:
            for m in idx['masters']:
                if any(name_clean in nm or nm in name_clean for nm in m['names_clean']):
                    partial_matches.append(m)

        if len(partial_matches) >= 2:
            ov_str = ", ".join(f"{o['nombre']} ({o['id_proveedor']})" for o in partial_matches)
            return {
                'key': None,
                'id_proveedor': None,
                'nombre': str(doc_prov_name).strip(),
                'metodo': 'ambiguo_sin_atribuir',
                'ambiguo': True,
                'candidatos': [{'id_proveedor': o['id_proveedor'], 'nombre': o['nombre']} for o in partial_matches],
                'motivo': f"Registro antiguo incompleto '{doc_prov_name}' coincide parcialmente con: {ov_str}. No atribuido para evitar duplicar deuda."
            }
        if len(partial_matches) == 1:
            m = partial_matches[0]
            return {
                'key': f"ID:{m['id_proveedor']}",
                'id_proveedor': m['id_proveedor'],
                'nombre': m['nombre'],
                'metodo': 'nombre_parcial_unico',
                'ambiguo': True,
                'candidatos': [{'id_proveedor': m['id_proveedor'], 'nombre': m['nombre']}],
                'motivo': f"Registro antiguo sin ID/CUIT ('{doc_prov_name}') asociado por coincidencia única parcial a {m['nombre']} ({m['id_proveedor']})."
            }

        return {
            'key': f"LEGACY:{name_clean}",
            'id_proveedor': None,
            'nombre': str(doc_prov_name).strip(),
            'metodo': 'sin_maestro',
            'ambiguo': False,
            'candidatos': [],
            'motivo': ''
        }

    def get_proveedor_summary(self, proveedor_nombre, mes=None, anio=None, id_proveedor=None, _preloaded=None):
        """
        Generates structured summary data of purchase orders, payments, vueltos, compensaciones, and balance
        for a specific provider using deterministic ID/CUIT/exact-name attribution (zero double-counting).
        """
        clean_p = self._clean_prov_name
        prov_clean = clean_p(proveedor_nombre)

        if _preloaded is not None:
            p_rows = _preloaded['p_rows']
            all_ordenes = _preloaded['all_ordenes']
            e_rows = _preloaded['e_rows']
            i_rows = _preloaded['i_rows']
            comp_rows = _preloaded['comp_rows']
            attr_idx = _preloaded['attr_idx']
        else:
            _, p_rows = self.get_sheet_data('PROVEEDORES')
            all_ordenes = self.get_ordenes_compra()
            _, e_rows = self.get_sheet_data('EGRESOS')
            _, i_rows = self.get_sheet_data('INGRESOS')
            with self._read_conn() as conn:
                comp_rows = conn.execute(text("""
                    SELECT id_compensacion, fecha, cliente, id_proveedor, proveedor, cuit_proveedor,
                           id_ingreso, tipo_deuda_proveedor, id_deuda_proveedor, monto, observaciones,
                           COALESCE(estado, 'Activa') AS estado, fecha_anulacion, motivo_anulacion
                    FROM compensaciones_cc
                    ORDER BY fecha ASC, id_compensacion ASC
                """)).mappings().fetchall()
            attr_idx = self._build_proveedor_attribution_index(p_rows, all_ordenes)

        # 1. Resolve canonical target supplier key (ID:<id_proveedor> when in master, else LEGACY:<clean_name>)
        prov_info = {}
        target_master = None
        pid_req = str(id_proveedor or '').strip()
        if pid_req and pid_req.lower() in attr_idx['by_id']:
            target_master = attr_idx['by_id'][pid_req.lower()]
        elif prov_clean:
            ex = attr_idx['by_exact_name'].get(prov_clean, [])
            if len(ex) == 1:
                target_master = ex[0]
            elif len(ex) > 1:
                # Prefer exact razon_social match
                for cand in ex:
                    if clean_p(cand['nombre']) == prov_clean:
                        target_master = cand
                        break
                if not target_master:
                    target_master = ex[0]

        if target_master:
            target_key = f"ID:{target_master['id_proveedor']}"
            prov_info = {
                'id_proveedor': target_master['id_proveedor'],
                'nombre': target_master['nombre'],
                'cuit': target_master['cuit'],
                'email': target_master['email'],
                'telefono': target_master['telefono'],
                'iva': target_master['iva']
            }
        else:
            target_key = f"LEGACY:{prov_clean}" if prov_clean else None
            prov_info = {'id_proveedor': '', 'nombre': proveedor_nombre}

        mes_val = None
        if mes and str(mes).lower() not in ['todas', 'todos', 'all', '']:
            try:
                mes_val = int(mes)
            except:
                pass

        anio_val = None
        if anio and str(anio).lower() not in ['todos', 'todas', 'all', '']:
            try:
                anio_val = int(anio)
            except:
                pass

        meses_nombres = {
            1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril", 5: "Mayo", 6: "Junio",
            7: "Julio", 8: "Agosto", 9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre"
        }

        periodo_label = "Todas las Fechas"
        if mes_val and anio_val:
            periodo_label = f"{meses_nombres.get(mes_val, '')} {anio_val}"
        elif mes_val:
            periodo_label = f"Mes {meses_nombres.get(mes_val, '')}"
        elif anio_val:
            periodo_label = f"Año {anio_val}"

        def parse_dt(f_str):
            if not f_str or str(f_str).strip() in ['', '-']:
                return None
            try:
                if isinstance(f_str, datetime):
                    return f_str
                f_clean = str(f_str).strip()
                if ' ' in f_clean:
                    f_clean = f_clean.split(' ')[0]
                if '-' in f_clean:
                    parts = f_clean.split('-')
                    if len(parts) == 3:
                        return datetime(int(parts[0]), int(parts[1]), int(parts[2]))
                elif '/' in f_clean:
                    parts = f_clean.split('/')
                    if len(parts) == 3:
                        return datetime(int(parts[2]), int(parts[1]), int(parts[0]))
            except:
                pass
            return None

        is_period_filtered = False
        period_start = None
        period_end = None

        if mes_val and anio_val:
            is_period_filtered = True
            period_start = datetime(anio_val, mes_val, 1, 0, 0, 0)
            if mes_val == 12:
                period_end = datetime(anio_val + 1, 1, 1, 0, 0, 0)
            else:
                period_end = datetime(anio_val, mes_val + 1, 1, 0, 0, 0)
        elif anio_val:
            is_period_filtered = True
            period_start = datetime(anio_val, 1, 1, 0, 0, 0)
            period_end = datetime(anio_val + 1, 1, 1, 0, 0, 0)

        saldo_anterior_compras = 0.0
        saldo_anterior_pagos = 0.0
        saldo_anterior_vueltos = 0.0

        filtered_ordenes = []
        tot_comprado = 0.0
        tot_litros = 0.0
        registros_ambiguos = []

        # 2a. Purchase Orders attributed strictly to `target_key`
        for o in all_ordenes:
            oid = str(o.get('ID orden') or o.get('id') or '').strip()
            attr = attr_idx['oc_attr_by_id'].get(oid.upper()) if oid else None
            if attr is None:
                attr = self._attribute_doc_to_proveedor(
                    attr_idx,
                    doc_id_prov=o.get('id_proveedor') or o.get('ID proveedor'),
                    doc_prov_name=o.get('Proveedor'),
                    doc_cuit=o.get('CUIT proveedor')
                )
            if not target_key or attr.get('key') != target_key:
                continue

            f_date = o.get('Fecha')
            dt = parse_dt(f_date)
            monto = float(o.get('Total') or 0.0)
            litros = float(o.get('Cantidad/Litros') or o.get('litros') or 0.0)

            if attr.get('ambiguo'):
                registros_ambiguos.append({
                    'origen': 'Orden de Compra',
                    'id_doc': oid,
                    'fecha': str(f_date or '')[:10],
                    'nombre_registrado': str(o.get('Proveedor') or ''),
                    'monto': round(monto, 2),
                    'atribuido_id': attr.get('id_proveedor') or '',
                    'atribuido_a': f"{attr.get('nombre')} ({attr.get('id_proveedor')})" if attr.get('id_proveedor') else attr.get('nombre'),
                    'motivo': attr.get('motivo') or ''
                })

            if is_period_filtered and dt and dt < period_start:
                saldo_anterior_compras += monto
            elif not is_period_filtered or not dt or (dt >= period_start and dt < period_end):
                filtered_ordenes.append(o)
                tot_comprado += monto
                tot_litros += litros

        # 2b. Egresos / Payments attributed strictly to `target_key`
        filtered_egresos = []
        tot_pagado = 0.0
        seen_egr_ids = set()

        for er in e_rows:
            eid = str(self._get_row_prop(er, ['ID egreso', 'ID']) or '').strip()
            p_raw = str(self._get_row_prop(er, ['Proveedor / Destinatario', 'Proveedor', 'Destinatario']) or '').strip()
            pid_er = str(self._get_row_prop(er, ['ID proveedor', 'id_proveedor']) or '').strip()
            cuit_er = str(self._get_row_prop(er, ['CUIT', 'cuit']) or '').strip()
            det_raw_orig = str(self._get_row_prop(er, ['Descripción / Concepto', 'Descripción', 'Detalle']) or '').strip()
            det_str = det_raw_orig.lower()
            cat_str = str(self._get_row_prop(er, ['Categoría / Rubro', 'Categoría', 'Rubro']) or '').strip().lower()
            subcat_str = str(self._get_row_prop(er, ['Subcategoría', 'Subcat']) or '').strip().lower()
            obs_str = str(self._get_row_prop(er, ['Observaciones']) or '').strip().lower()

            if 'sueldo' in cat_str or 'liquidaci' in cat_str:
                continue

            linked_ocs = list(attr_idx['egreso_to_oc_ids'].get(eid.upper(), []))
            ord_imp_raw = er.get('Órdenes imputadas JSON') if er.get('Órdenes imputadas JSON') is not None else er.get('ordenes_imputadas_json')
            if isinstance(ord_imp_raw, str) and ord_imp_raw.strip():
                try:
                    ord_imp_raw = json.loads(ord_imp_raw)
                except Exception:
                    ord_imp_raw = []
            if isinstance(ord_imp_raw, list):
                for oi in ord_imp_raw:
                    if isinstance(oi, dict) and oi.get('id_orden'):
                        linked_ocs.append(str(oi['id_orden']).strip().upper())

            attr = self._attribute_doc_to_proveedor(
                attr_idx,
                doc_id_prov=pid_er,
                doc_prov_name=p_raw,
                doc_cuit=cuit_er,
                linked_oc_ids=linked_ocs,
                desc_text=f"{det_raw_orig} {obs_str}"
            )
            if not target_key or attr.get('key') != target_key:
                continue

            f_date = self._get_row_prop(er, ['Fecha comprobante', 'Fecha egreso', 'Fecha pago', 'Fecha'])
            dt = parse_dt(f_date)
            monto = self._to_float(self._get_row_prop(er, ['Importe Total ($)', 'Total', 'Importe']))
            monto_pagado = self._to_float(self._get_row_prop(er, ['Importe Pagado ($)', 'Importe Pagado', 'Pagado', 'Importe pagado']))
            m_pago_medio = str(self._get_row_prop(er, ['Forma de Pago', 'Medio de Pago', 'Medio Pago', 'Medio pago']) or '').lower()
            st_pago = str(self._get_row_prop(er, ['Estado pago', 'Estado Pago', 'Estado']) or '').strip().upper()
            is_reversion = (st_pago in ['REVERTIDO', 'RECHAZADO'] or 'reversión' in det_str or 'reversion' in det_str or 'revertid' in det_str)

            if is_reversion:
                monto_pagado = 0.0
            elif 'saldo a favor' in m_pago_medio and 'neto' not in m_pago_medio and monto_pagado == monto:
                monto_pagado = 0.0
            elif monto_pagado == 0 and monto > 0 and 'saldo a favor' not in m_pago_medio and 'entrega' not in cat_str and st_pago not in ('PENDIENTE', 'PAGADO PARCIAL'):
                monto_pagado = monto

            is_linked_to_oc = bool(linked_ocs) or ('ord-' in det_str or 'ord-' in obs_str or 'órden de compra' in det_str or 'orden de compra' in det_str)
            is_entrega_cc = any(w in cat_str or w in subcat_str or w in det_str for w in ['entrega a cuenta', 'pago a cuenta', 'adelanto', 'cuenta corriente', 'cc-'])
            is_direct_purchase = (not is_linked_to_oc and not is_entrega_cc and monto > 0 and not is_reversion)
            litros_direct = self._to_float(self._get_row_prop(er, ['Cantidad / Litros', 'Cantidad/Litros', 'Litros', 'Cantidad']))

            if attr.get('ambiguo'):
                registros_ambiguos.append({
                    'origen': 'Egreso / Pago',
                    'id_doc': eid,
                    'fecha': str(f_date or '')[:10],
                    'nombre_registrado': p_raw,
                    'monto': round(monto, 2),
                    'atribuido_id': attr.get('id_proveedor') or '',
                    'atribuido_a': f"{attr.get('nombre')} ({attr.get('id_proveedor')})" if attr.get('id_proveedor') else attr.get('nombre'),
                    'motivo': attr.get('motivo') or ''
                })

            if is_period_filtered and dt and dt < period_start:
                saldo_anterior_pagos += monto_pagado
                if is_direct_purchase:
                    saldo_anterior_compras += monto
            elif not is_period_filtered or not dt or (dt >= period_start and dt < period_end):
                seen_egr_ids.add(eid)
                filtered_egresos.append({
                    'ID': eid,
                    'Fecha': f_date,
                    'Forma de Pago': self._get_row_prop(er, ['Forma de Pago', 'Medio de Pago', 'Medio Pago', 'Medio pago']),
                    'Descripción': det_raw_orig,
                    'Total': monto,
                    'Pagado': monto_pagado,
                    'Estado': st_pago
                })
                tot_pagado += monto_pagado

                if is_direct_purchase:
                    tot_comprado += monto
                    if litros_direct > 0:
                        tot_litros += litros_direct

                    cat_raw = self._get_row_prop(er, ['Categoría / Rubro', 'Categoría', 'Rubro']) or 'Gasto Directo'
                    det_raw = det_raw_orig or 'Gasto operativo'
                    filtered_ordenes.append({
                        'ID orden': eid,
                        'id': eid,
                        'Fecha': f_date,
                        'Proveedor': prov_info.get('nombre') or proveedor_nombre,
                        'Tipo insumo': cat_raw,
                        'litros': litros_direct,
                        'Cantidad/Litros': litros_direct,
                        'Detalle': f"[Gasto Directo] {det_raw}",
                        'Total': monto,
                        'Estado': 'Comprado'
                    })

        # 2c. Vueltos recibidos in INGRESOS attributed strictly to `target_key`
        tot_vueltos = 0.0
        for ir in i_rows:
            det_str = str(self._get_row_prop(ir, ['Actividad', 'Observaciones', 'Tipo comprobante', 'Detalle/Concepto', 'Concepto', 'Detalle']) or '').strip().lower()
            if 'vuelto' not in det_str:
                continue
            p_raw = str(self._get_row_prop(ir, ['Cliente', 'Cliente / Origen', 'Proveedor', 'Origen']) or '').strip()
            cuit_ir = str(self._get_row_prop(ir, ['CUIT/CUIL', 'CUIT']) or '').strip()
            nro_ir = str(self._get_row_prop(ir, ['Nº factura ARCA', 'N° factura ARCA']) or '').strip()
            linked_v_ocs = [nro_ir.upper()] if nro_ir.upper().startswith('ORD-') else []
            attr = self._attribute_doc_to_proveedor(
                attr_idx, doc_prov_name=p_raw, doc_cuit=cuit_ir, linked_oc_ids=linked_v_ocs, desc_text=det_str
            )
            if not target_key or attr.get('key') != target_key:
                continue
            f_date = self._get_row_prop(ir, ['Fecha cobro', 'Fecha cobro/ingreso', 'Fecha emisión', 'Fecha'])
            dt = parse_dt(f_date)
            m_vuelto = self._to_float(self._get_row_prop(ir, ['Importe cobrado', 'Total', 'Monto cobrado ($)', 'Monto']))

            if is_period_filtered and dt and dt < period_start:
                saldo_anterior_vueltos += m_vuelto
            elif not is_period_filtered or not dt or (dt >= period_start and dt < period_end):
                tot_vueltos += m_vuelto

        # 2d. Compensaciones C/C attributed strictly to `target_key` (respetando fechas efectivas de alta y anulación)
        tot_pagado_monetario = round(tot_pagado, 2)
        tot_compensado_prov = 0.0
        for cr in comp_rows:
            linked_c_ocs = [str(cr.get('id_deuda_proveedor')).strip().upper()] if str(cr.get('tipo_deuda_proveedor') or '').upper() == 'ORDEN_COMPRA' and cr.get('id_deuda_proveedor') else []
            attr = self._attribute_doc_to_proveedor(
                attr_idx,
                doc_id_prov=cr.get('id_proveedor'),
                doc_prov_name=cr.get('proveedor'),
                doc_cuit=cr.get('cuit_proveedor'),
                linked_oc_ids=linked_c_ocs
            )
            if not target_key or attr.get('key') != target_key:
                continue
            c_fecha = str(cr.get('fecha') or '')[:10]
            dt = parse_dt(c_fecha)
            c_monto = round(self._to_float(cr.get('monto')), 2)
            if c_monto <= 0:
                continue
            if is_period_filtered and dt and dt < period_start:
                saldo_anterior_pagos += c_monto
            elif not is_period_filtered or not dt or (dt >= period_start and dt < period_end):
                tot_pagado += c_monto
                tot_compensado_prov = round(tot_compensado_prov + c_monto, 2)
                filtered_egresos.append({
                    'ID': cr.get('id_compensacion'),
                    'Fecha': c_fecha,
                    'Forma de Pago': 'Compensación C/C (Sin mov. Tesorería)',
                    'Descripción': f"Compensación {cr.get('id_compensacion')} con Cliente {cr.get('cliente')} ({cr.get('id_ingreso')}) sobre {cr.get('id_deuda_proveedor')}",
                    'Total': c_monto,
                    'Pagado': c_monto,
                    'Estado': 'COMPENSADO'
                })

            if str(cr.get('estado') or 'Activa').strip().lower() == 'anulada' and cr.get('fecha_anulacion'):
                a_fecha = str(cr.get('fecha_anulacion') or '')[:10]
                a_dt = parse_dt(a_fecha)
                if is_period_filtered and a_dt and a_dt < period_start:
                    saldo_anterior_pagos -= c_monto
                elif not is_period_filtered or not a_dt or (a_dt >= period_start and a_dt < period_end):
                    tot_pagado -= c_monto
                    tot_compensado_prov = round(tot_compensado_prov - c_monto, 2)
                    mot_a = str(cr.get('motivo_anulacion') or '').strip()
                    filtered_egresos.append({
                        'ID': f"ANUL-{cr.get('id_compensacion')}",
                        'Fecha': a_fecha,
                        'Forma de Pago': 'Anulación Compensación C/C (Sin mov. Tesorería)',
                        'Descripción': f"Anulación {cr.get('id_compensacion')} ({cr.get('id_deuda_proveedor')}){' · ' + mot_a if mot_a else ''}",
                        'Total': -c_monto,
                        'Pagado': -c_monto,
                        'Estado': 'ANULADA'
                    })

        saldo_anterior = round(saldo_anterior_compras - saldo_anterior_pagos, 2)
        tot_pagado_neto = round(tot_pagado, 2)
        saldo_periodo = round(tot_comprado - tot_pagado_neto, 2)
        saldo_final = round(saldo_anterior + saldo_periodo, 2)

        if saldo_final < -0.01:
            estado_saldo = 'SALDO_A_FAVOR'
            saldo_favor = abs(saldo_final)
            saldo_deudor = 0.0
            saldo_label = f"🟢 SALDO A FAVOR DE LA EMPRESA: ${abs(saldo_final):,.2f}"
        elif saldo_final > 0.01:
            estado_saldo = 'SALDO_ADEUDADO'
            saldo_favor = 0.0
            saldo_deudor = saldo_final
            saldo_label = f"🔴 SALDO ADEUDADO AL PROVEEDOR: ${saldo_final:,.2f}"
        else:
            estado_saldo = 'SALDO_AL_DIA'
            saldo_favor = 0.0
            saldo_deudor = 0.0
            saldo_label = "⚪ SALDO AL DÍA ($0,00)"

        fecha_inicio_label = f"01/{mes_val:02d}/{anio_val}" if (mes_val and anio_val) else f"01/01/{anio_val}" if anio_val else ""

        return {
            'id_proveedor': prov_info.get('id_proveedor', ''),
            'proveedor_nombre': prov_info.get('nombre') or proveedor_nombre,
            'proveedor_info': prov_info,
            'periodo_label': periodo_label,
            'is_period_filtered': is_period_filtered,
            'saldo_anterior': saldo_anterior,
            'fecha_inicio_label': fecha_inicio_label,
            'ordenes': filtered_ordenes,
            'egresos': filtered_egresos,
            'total_comprado': tot_comprado,
            'total_pagado': tot_pagado_neto,
            'total_pagado_monetario': tot_pagado_monetario,
            'total_compensado': round(tot_compensado_prov, 2),
            'total_vueltos': tot_vueltos,
            'total_litros': tot_litros,
            'saldo': saldo_final,
            'registros_ambiguos': registros_ambiguos,
            'requiere_revision': len(registros_ambiguos) > 0,
            'saldo_favor': saldo_favor,
            'saldo_deudor': saldo_deudor,
            'estado_saldo': estado_saldo,
            'saldo_label': saldo_label
        }

    # CHEQUES MODULE
    def get_cheques(self):
        _, data = self.get_sheet_data('CHEQUES')

        rows = []
        for r in data:
            cid = self._get_row_prop(r, ['ID cheque', 'ID', 'id_cheque'])
            if not cid:
                continue
            rows.append({
                "id": cid,
                "fecha_ingreso": self._get_row_prop(r, ['Fecha ingreso', 'Fecha', 'fecha_ingreso']),
                "tipo": self._get_row_prop(r, ['Tipo', 'tipo']) or 'Cheque Físico',
                "monto": self._to_float(self._get_row_prop(r, ['Monto', 'monto'])),
                "cliente": self._get_row_prop(r, ['Cliente / Emisor', 'Cliente', 'Emisor', 'cliente_emisor']),
                "cuit_emisor": self._get_row_prop(r, ['CUIT emisor', 'CUIT', 'cuit_emisor']),
                "banco": self._get_row_prop(r, ['Banco', 'banco']),
                "nro_cheque": self._get_row_prop(r, ['N° Cheque', 'N° cheque', 'Numero', 'nro_cheque']),
                "fecha_cobro": self._get_row_prop(r, ['Fecha cobro', 'Vencimiento', 'fecha_cobro']),
                "endosado": self._get_row_prop(r, ['Endosado / Tenedor', 'Endosado', 'endosado_tenedor']),
                "estado": self._get_row_prop(r, ['Estado', 'estado']) or 'Disponible',
                "destino": self._get_row_prop(r, ['Destino / Usado en', 'Destino', 'destino_usado_en']),
                "fecha_uso": self._get_row_prop(r, ['Fecha uso', 'fecha_uso']),
                "id_egreso": self._get_row_prop(r, ['ID egreso', 'id_egreso']),
                "id_ingreso": self._get_row_prop(r, ['ID ingreso origen', 'ID ingreso', 'id_ingreso_origen']),
                "observaciones": self._get_row_prop(r, ['Observaciones', 'observaciones']),
                "origen": "Propio" if str(cid).startswith("CHQP-") else "Terceros",
                "_row_idx": r.get('_row_idx')
            })
        return sorted(rows, key=lambda x: str(x.get('id', '')), reverse=True)

    def update_cheque(self, cid, cdata):
        """Updates cheque details atomically in Supabase."""
        from sqlalchemy import text
        cid_clean = str(cid).strip()

        def _tx(conn):
            update_fields = []
            params = {"cid": cid_clean}
            if 'tipo' in cdata:
                update_fields.append("tipo = :tipo")
                params["tipo"] = cdata['tipo']
            if 'monto' in cdata:
                update_fields.append("monto = :monto")
                params["monto"] = self._to_float(cdata['monto'])
            if 'cliente' in cdata:
                update_fields.append("cliente_emisor = :cliente")
                params["cliente"] = cdata['cliente']
            if 'cuit_emisor' in cdata:
                update_fields.append("cuit_emisor = :cuit_emisor")
                params["cuit_emisor"] = cdata['cuit_emisor']
            if 'banco' in cdata:
                update_fields.append("banco = :banco")
                params["banco"] = cdata['banco']
            if 'nro_cheque' in cdata:
                update_fields.append("nro_cheque = :nro_cheque")
                params["nro_cheque"] = cdata['nro_cheque']
            if 'fecha_cobro' in cdata:
                if cdata['fecha_cobro']:
                    update_fields.append("fecha_cobro = CAST(:fecha_cobro AS date)")
                    params["fecha_cobro"] = sanitize_date_str(cdata['fecha_cobro'])
                else:
                    update_fields.append("fecha_cobro = NULL")
            if 'endosado' in cdata:
                update_fields.append("endosado_tenedor = :endosado")
                params["endosado"] = cdata['endosado']
            if 'observaciones' in cdata:
                update_fields.append("observaciones = :observaciones")
                params["observaciones"] = cdata['observaciones']

            if update_fields:
                update_fields.append("updated_at = NOW()")
                sql_str = f"UPDATE cheques SET {', '.join(update_fields)} WHERE TRIM(LOWER(id_cheque)) = TRIM(LOWER(:cid))"
                res = conn.execute(text(sql_str), params)
                if res.rowcount == 0:
                    return {"status": "error", "message": f"Cheque {cid_clean} no encontrado."}
            return {"status": "success", "id": cid_clean}

        return self._run_tx('update_cheque', _tx)

    def usar_cheque(self, payload):
        """Marks a cheque as Usado atomically in Supabase and creates/updates the corresponding Egreso."""
        from sqlalchemy import text
        cid = str(payload.get('id') or '').strip()
        destino = payload.get('destino') or payload.get('proveedor') or 'Destinatario Registrado'
        fecha_uso = sanitize_date_str(payload.get('fecha_uso') or datetime.now().strftime('%Y-%m-%d'))
        monto_in = self._to_float(payload.get('monto') or 0)
        nro_cheque_in = str(payload.get('nro_cheque') or '').strip()
        banco_cheque_in = str(payload.get('banco') or '').strip()
        concepto = payload.get('concepto') or f"Uso/Endoso de Cheque a {destino}"
        is_propio = cid.startswith('CHQP-')

        def _tx(conn):
            chq_row = conn.execute(
                text("SELECT id_cheque, monto, nro_cheque, banco, id_egreso FROM cheques WHERE TRIM(LOWER(id_cheque)) = TRIM(LOWER(:cid))"),
                {"cid": cid}
            ).mappings().fetchone()
            if not chq_row:
                return {"status": "error", "message": f"Cheque {cid} no encontrado."}

            monto = monto_in if monto_in > 0 else self._to_float(chq_row.get('monto') or 0)
            nro_cheque = nro_cheque_in or str(chq_row.get('nro_cheque') or '')
            banco_cheque = banco_cheque_in or str(chq_row.get('banco') or '')
            egreso_id = str(chq_row.get('id_egreso') or '').strip()

            if not egreso_id or not egreso_id.startswith('EGR-'):
                egreso_id = self._db().next_id_in_tx(conn, 'egresos', 'EGR', 'id_egreso')

            dest_lower = str(destino).lower()
            if 'empleado' in dest_lower or 'chofer' in dest_lower:
                rubro = 'Liquidación de Sueldos'
            elif 'combustible' in dest_lower or 'ypf' in dest_lower or 'shell' in dest_lower:
                rubro = 'Combustible'
            elif 'repuesto' in dest_lower or 'taller' in dest_lower or 'mantenimiento' in dest_lower:
                rubro = 'Reparaciones & Taller'
            else:
                rubro = 'Otros'

            medio_str = f"Cheque Propio - {banco_cheque}" if is_propio else (f"Cheque N° {nro_cheque}" if nro_cheque else "Cheque de Terceros")

            conn.execute(text("""
                UPDATE cheques
                SET estado = 'Usado',
                    destino_usado_en = :destino,
                    fecha_uso = CAST(:fuso AS date),
                    endosado_tenedor = :destino,
                    id_egreso = :eid,
                    observaciones = CASE
                        WHEN observaciones IS NULL OR observaciones = '' THEN :obs
                        ELSE observaciones || ' | ' || :obs
                    END,
                    updated_at = NOW()
                WHERE TRIM(LOWER(id_cheque)) = TRIM(LOWER(:cid))
            """), {
                "destino": destino,
                "fuso": fecha_uso,
                "eid": egreso_id,
                "obs": concepto,
                "cid": cid
            })

            egr_exists = conn.execute(
                text("SELECT id_egreso FROM egresos WHERE TRIM(LOWER(id_egreso)) = TRIM(LOWER(:eid))"),
                {"eid": egreso_id}
            ).fetchone()

            egr_desc = f"[CHEQUE {'PROPIO ' if is_propio else ''}{cid}] {concepto}"
            egr_obs = f"Egreso generado automáticamente al registrar uso del cheque {cid} ({banco_cheque} N° {nro_cheque}). {concepto}".strip()

            if egr_exists:
                conn.execute(text("""
                    UPDATE egresos
                    SET fecha_comprobante = CAST(:fcomp AS date),
                        categoria = :cat,
                        proveedor = :prov,
                        descripcion = :desc,
                        neto = :neto,
                        total = :total,
                        estado_pago = 'Pagado',
                        importe_pagado = :total,
                        fecha_pago = CAST(:fcomp AS date),
                        medio_pago = :medio,
                        saldo = 0,
                        observaciones = :obs,
                        updated_at = NOW()
                    WHERE TRIM(LOWER(id_egreso)) = TRIM(LOWER(:eid))
                """), {
                    "fcomp": fecha_uso,
                    "cat": rubro,
                    "prov": destino,
                    "desc": egr_desc,
                    "neto": monto,
                    "total": monto,
                    "medio": medio_str,
                    "obs": egr_obs,
                    "eid": egreso_id
                })
            else:
                conn.execute(text("""
                    INSERT INTO egresos (
                        id_egreso, fecha_comprobante, categoria, proveedor,
                        tipo_comprobante, nro_comprobante, descripcion,
                        neto, total, estado_pago, importe_pagado, fecha_pago,
                        medio_pago, saldo, observaciones, created_at, updated_at
                    ) VALUES (
                        :eid, CAST(:fcomp AS date), :cat, :prov,
                        :tipo_comp, :cid, :desc,
                        :neto, :total, 'Pagado', :total, CAST(:fcomp AS date),
                        :medio, 0, :obs, NOW(), NOW()
                    )
                """), {
                    "eid": egreso_id,
                    "fcomp": fecha_uso,
                    "cat": rubro,
                    "prov": destino,
                    "tipo_comp": 'Cheque Propio' if is_propio else 'Cheque',
                    "cid": cid,
                    "desc": egr_desc,
                    "neto": monto,
                    "total": monto,
                    "medio": medio_str,
                    "obs": egr_obs
                })

            return {"status": "success", "id": cid, "monto": monto, "destino": destino, "egreso_id": egreso_id}

        return self._run_tx('usar_cheque', _tx)

    def revertir_uso_cheque(self, payload):
        """Reverts cheque usage atomically in Supabase, updating linked Purchase Orders and Egresos."""
        from sqlalchemy import text
        if isinstance(payload, str):
            cid = payload
            motivo = ''
            accion = 'disponible'
        else:
            cid = payload.get('id')
            motivo = payload.get('motivo', '')
            accion = payload.get('accion', 'rechazado_pendiente')

        cid_clean = str(cid or '').strip()
        today_str = datetime.now().strftime('%Y-%m-%d')

        if accion == 'representacion':
            nuevo_estado = 'En Re-presentación'
        elif accion == 'anulado_incobrable':
            nuevo_estado = 'Anulado / Incobrable'
        elif accion == 'disponible':
            nuevo_estado = 'Disponible'
        else:
            nuevo_estado = 'Rechazado - Pendiente'

        def _tx(conn):
            chq = conn.execute(
                text("SELECT * FROM cheques WHERE TRIM(LOWER(id_cheque)) = TRIM(LOWER(:cid)) FOR UPDATE"),
                {"cid": cid_clean}
            ).mappings().fetchone()
            if not chq:
                return {"status": "error", "message": f"Cheque {cid_clean} no encontrado."}

            nro_cheque = str(chq.get('nro_cheque') or '').strip()
            egreso_id = str(chq.get('id_egreso') or '').strip()
            destino = str(chq.get('destino_usado_en') or '').strip()
            cur_obs = str(chq.get('observaciones') or '').strip()

            linked_oc_ids = set()
            for txt in [destino, cur_obs]:
                for f_ord in re.findall(r'ORD-\d+', txt, re.IGNORECASE):
                    linked_oc_ids.add(f_ord.upper())

            # 1. Revert linked Purchase Orders in PostgreSQL
            oc_rows = conn.execute(text(
                "SELECT id_orden, id_cheque, nro_cheque, id_egreso, observaciones FROM ordenes_compra"
            )).mappings().fetchall()
            for oc in oc_rows:
                oc_id = str(oc.get('id_orden') or '').strip().upper()
                oc_chq_id = str(oc.get('id_cheque') or '').strip()
                oc_chq_nro = str(oc.get('nro_cheque') or '').strip()
                oc_egr_id = str(oc.get('id_egreso') or '').strip()

                is_match = (
                    (cid_clean and oc_chq_id.lower() == cid_clean.lower())
                    or (nro_cheque and oc_chq_nro == nro_cheque)
                    or (egreso_id and oc_egr_id.lower() == egreso_id.lower())
                    or (oc_id in linked_oc_ids)
                )
                if is_match:
                    oc_obs = str(oc.get('observaciones') or '').strip()
                    new_oc_obs = f"{oc_obs} | [Revertido uso de Cheque {cid_clean}]".strip(' |')
                    conn.execute(text("""
                        UPDATE ordenes_compra SET
                            estado = 'Pendiente',
                            fecha_pago = NULL,
                            id_egreso = NULL,
                            id_cheque = NULL,
                            nro_cheque = NULL,
                            observaciones = :obs,
                            updated_at = NOW()
                        WHERE id_orden = :oid
                    """), {"obs": new_oc_obs, "oid": oc.get('id_orden')})
                    if oc_id:
                        linked_oc_ids.add(oc_id)

            # 2. Update or delete linked Egresos in PostgreSQL
            egr_rows = conn.execute(text(
                "SELECT id_egreso, nro_comprobante, descripcion, total, observaciones FROM egresos"
            )).mappings().fetchall()
            found_egreso = False
            nro_chq_str = f" N° {nro_cheque}" if nro_cheque else ""
            motivo_str = f" | Motivo: {motivo}" if motivo else ""

            for er in egr_rows:
                e_id = str(er.get('id_egreso') or '').strip()
                e_nro_comp = str(er.get('nro_comprobante') or '').strip()
                e_det = str(er.get('descripcion') or '').strip().upper()

                should_match = False
                if egreso_id and e_id.lower() == egreso_id.lower():
                    should_match = True
                elif cid_clean and (e_nro_comp.lower() == cid_clean.lower() or f"CHEQUE {cid_clean.upper()}" in e_det or f"CHEQUE PROPIO {cid_clean.upper()}" in e_det):
                    should_match = True
                elif nro_cheque and (e_nro_comp == nro_cheque or f"N° {nro_cheque}" in e_det or f"Nº {nro_cheque}" in e_det):
                    should_match = True
                else:
                    for oc_id in linked_oc_ids:
                        if oc_id and f"[ORDEN DE COMPRA {oc_id}]" in e_det:
                            should_match = True
                            break

                if should_match:
                    found_egreso = True
                    if accion == 'disponible':
                        conn.execute(text("DELETE FROM egresos WHERE id_egreso = :eid"), {"eid": e_id})
                    else:
                        det_curr = str(er.get('descripcion') or '').strip()
                        new_det = det_curr if "[REVERSIÓN" in det_curr.upper() else f"[REVERSIÓN CHEQUE{nro_chq_str}]{motivo_str} - {det_curr}".strip(' -')
                        obs_curr = str(er.get('observaciones') or '').strip()
                        new_e_obs = f"{obs_curr} | [{today_str}] Cheque revertido ({nuevo_estado}){motivo_str}".strip(' |')
                        conn.execute(text("""
                            UPDATE egresos SET
                                estado_pago = 'REVERTIDO',
                                importe_pagado = 0,
                                saldo = total,
                                descripcion = :det,
                                observaciones = :obs,
                                updated_at = NOW()
                            WHERE id_egreso = :eid
                        """), {"det": new_det, "obs": new_e_obs, "eid": e_id})

            if not found_egreso and accion != 'disponible' and destino:
                reversal_e_id = self._db().next_id_in_tx(conn, 'egresos', 'EGR', 'id_egreso')
                conn.execute(text("""
                    INSERT INTO egresos (
                        id_egreso, fecha_comprobante, categoria, proveedor, descripcion,
                        neto, total, estado_pago, importe_pagado, medio_pago, saldo,
                        observaciones, created_at, updated_at
                    ) VALUES (
                        :eid, CAST(:today AS date), 'Devolución / Reversión', :prov, :det,
                        0, 0, 'REVERTIDO', 0, :medio, 0, :obs, NOW(), NOW()
                    )
                """), {
                    "eid": reversal_e_id,
                    "today": today_str,
                    "prov": destino,
                    "det": f"[REVERSIÓN CHEQUE{nro_chq_str}]{motivo_str} | Deuda Reabierta",
                    "medio": f"Cheque{nro_chq_str} (REVERTIDO)",
                    "obs": f"Reversión de cheque {cid_clean} ({nuevo_estado}). {motivo}".strip()
                })

            # 3. Update Cheque row
            motivo_lbl = f"Motivo: {motivo}" if motivo else ""
            obs_entry = f"[{today_str}] Estado: {nuevo_estado} ({motivo_lbl})" if motivo_lbl else f"[{today_str}] Estado: {nuevo_estado}"
            if nuevo_estado == 'Disponible':
                conn.execute(text("""
                    UPDATE cheques SET
                        estado = 'Disponible',
                        destino_usado_en = NULL,
                        fecha_uso = NULL,
                        id_egreso = NULL,
                        observaciones = CASE
                            WHEN observaciones IS NULL OR observaciones = '' THEN :obs
                            ELSE observaciones || ' | ' || :obs
                        END,
                        updated_at = NOW()
                    WHERE TRIM(LOWER(id_cheque)) = TRIM(LOWER(:cid))
                """), {"obs": obs_entry, "cid": cid_clean})
            else:
                conn.execute(text("""
                    UPDATE cheques SET
                        estado = :st,
                        observaciones = CASE
                            WHEN observaciones IS NULL OR observaciones = '' THEN :obs
                            ELSE observaciones || ' | ' || :obs
                        END,
                        updated_at = NOW()
                    WHERE TRIM(LOWER(id_cheque)) = TRIM(LOWER(:cid))
                """), {"st": nuevo_estado, "obs": obs_entry, "cid": cid_clean})

            return {"status": "success", "id": cid_clean, "estado": nuevo_estado}

        return self._run_tx('revertir_uso_cheque', _tx)

    def regularizar_cheque(self, payload):
        """Regularises a rejected cheque via Transfer/Cash/Acreditación or Replacement Cheque atomically in Supabase."""
        from sqlalchemy import text
        cid_clean = str(payload.get('id') or '').strip()
        metodo = payload.get('metodo')
        fecha = sanitize_date_str(payload.get('fecha') or datetime.now().strftime('%Y-%m-%d'))
        monto_in = self._to_float(payload.get('monto'))
        concepto = payload.get('concepto') or f"Regularización de Cheque {cid_clean}"
        obs = str(payload.get('observaciones') or '').strip()

        if metodo not in ['efectivo', 'transferencia', 'acreditado', 'cobrado', 'acreditacion', 'nuevo_cheque']:
            return {"status": "error", "message": f"Método de regularización no válido: {metodo}"}

        def _tx(conn):
            chq = conn.execute(
                text("SELECT * FROM cheques WHERE TRIM(LOWER(id_cheque)) = TRIM(LOWER(:cid)) FOR UPDATE"),
                {"cid": cid_clean}
            ).mappings().fetchone()
            if not chq:
                return {"status": "error", "message": f"Cheque {cid_clean} no encontrado."}

            cur_estado = str(chq.get('estado') or '').strip()
            if 'regularizado' in cur_estado.lower():
                return {"status": "error", "message": f"El cheque {cid_clean} ya se encuentra regularizado ({cur_estado})."}

            cliente_emisor = str(chq.get('cliente_emisor') or '').strip()
            cuit_emisor = str(chq.get('cuit_emisor') or '').strip()
            nro_cheque = str(chq.get('nro_cheque') or '').strip()
            egreso_id = str(chq.get('id_egreso') or '').strip()
            destino = str(chq.get('destino_usado_en') or '').strip()
            cur_obs = str(chq.get('observaciones') or '').strip()
            monto_original = self._to_float(chq.get('monto') or 0)
            monto_final = monto_in if monto_in > 0 else monto_original

            if metodo in ['efectivo', 'transferencia', 'acreditado', 'cobrado', 'acreditacion']:
                nuevo_st = 'Regularizado - Cobrado'
                lbl_met = "Acreditación 2° Intento" if metodo in ['acreditado', 'cobrado', 'acreditacion'] else metodo.capitalize()

                conn.execute(text("""
                    UPDATE cheques SET
                        estado = :st,
                        observaciones = CASE
                            WHEN observaciones IS NULL OR observaciones = '' THEN :obs
                            ELSE observaciones || ' | ' || :obs
                        END,
                        updated_at = NOW()
                    WHERE TRIM(LOWER(id_cheque)) = TRIM(LOWER(:cid))
                """), {"st": nuevo_st, "obs": f"{lbl_met} ({fecha})", "cid": cid_clean})

                linked_oc_ids = set()
                for txt in [destino, cur_obs]:
                    for f_ord in re.findall(r'ORD-\d+', txt, re.IGNORECASE):
                        linked_oc_ids.add(f_ord.upper())

                # 1. Update matching Purchase Orders
                oc_rows = conn.execute(text(
                    "SELECT id_orden, id_cheque, nro_cheque, id_egreso, observaciones, proveedor, detalle, total FROM ordenes_compra"
                )).mappings().fetchall()
                matched_oc_meta = None
                for oc in oc_rows:
                    oc_id = str(oc.get('id_orden') or '').strip().upper()
                    oc_chq_id = str(oc.get('id_cheque') or '').strip()
                    oc_chq_nro = str(oc.get('nro_cheque') or '').strip()
                    oc_egr_id = str(oc.get('id_egreso') or '').strip()
                    oc_obs = str(oc.get('observaciones') or '').strip().upper()

                    is_oc_match = (
                        (cid_clean and oc_chq_id.lower() == cid_clean.lower())
                        or (nro_cheque and oc_chq_nro == nro_cheque)
                        or (egreso_id and oc_egr_id.lower() == egreso_id.lower())
                        or (oc_id in linked_oc_ids)
                        or (cid_clean and f"CHEQUE {cid_clean.upper()}" in oc_obs)
                    )
                    if is_oc_match:
                        conn.execute(text("""
                            UPDATE ordenes_compra SET
                                estado = 'Pagado',
                                fecha_pago = CAST(:fecha AS date),
                                id_cheque = :cid,
                                nro_cheque = :nro,
                                updated_at = NOW()
                            WHERE id_orden = :oid
                        """), {"fecha": fecha, "cid": cid_clean, "nro": nro_cheque or None, "oid": oc.get('id_orden')})
                        if oc_id:
                            linked_oc_ids.add(oc_id)
                        if not matched_oc_meta:
                            matched_oc_meta = dict(oc)

                # 2. Update or recreate matching EGRESOS row
                found_linked_egreso = False
                egr_rows = conn.execute(text(
                    "SELECT id_egreso, nro_comprobante, descripcion, total FROM egresos"
                )).mappings().fetchall()
                for er in egr_rows:
                    e_id = str(er.get('id_egreso') or '').strip()
                    e_nro_comp = str(er.get('nro_comprobante') or '').strip()
                    e_det = str(er.get('descripcion') or '').strip().upper()

                    is_e_match = False
                    if egreso_id and e_id.lower() == egreso_id.lower():
                        is_e_match = True
                    elif cid_clean and (e_nro_comp.lower() == cid_clean.lower() or f"CHEQUE {cid_clean.upper()}" in e_det):
                        is_e_match = True
                    elif nro_cheque and f"N° {nro_cheque}" in e_det:
                        is_e_match = True
                    else:
                        for oc_id in linked_oc_ids:
                            if oc_id and f"[ORDEN DE COMPRA {oc_id}]" in e_det:
                                is_e_match = True
                                break

                    if is_e_match:
                        found_linked_egreso = True
                        m_total_e = self._to_float(er.get('total') or 0)
                        pay_amt = m_total_e if m_total_e > 0 else monto_final
                        conn.execute(text("""
                            UPDATE egresos SET
                                estado_pago = 'Pagado',
                                importe_pagado = :amt,
                                fecha_pago = CAST(:fecha AS date),
                                medio_pago = :medio,
                                saldo = 0,
                                updated_at = NOW()
                            WHERE id_egreso = :eid
                        """), {
                            "amt": pay_amt,
                            "fecha": fecha,
                            "medio": f"Cheque N° {nro_cheque} (Acreditado)" if nro_cheque else "Cheque (Acreditado)",
                            "eid": e_id
                        })

                if not found_linked_egreso and (destino or linked_oc_ids):
                    new_e_id = egreso_id if (egreso_id and egreso_id.startswith('EGR-')) else self._db().next_id_in_tx(conn, 'egresos', 'EGR', 'id_egreso')
                    final_prov = (matched_oc_meta.get('proveedor') if matched_oc_meta else None) or destino or "Proveedor"
                    final_monto = self._to_float(matched_oc_meta.get('total') if matched_oc_meta else 0) or monto_final
                    oc_label = f" [ORDEN DE COMPRA {sorted(linked_oc_ids)[0]}]" if linked_oc_ids else ""
                    nro_chq_str = f" N° {nro_cheque}" if nro_cheque else ""

                    conn.execute(text("""
                        INSERT INTO egresos (
                            id_egreso, fecha_comprobante, categoria, proveedor, tipo_comprobante, nro_comprobante,
                            descripcion, neto, total, estado_pago, importe_pagado, fecha_pago,
                            medio_pago, saldo, observaciones, created_at, updated_at
                        ) VALUES (
                            :eid, CAST(:fecha AS date), 'Combustible / Insumos', :prov, 'Cheque', :cid,
                            :det, :monto, :monto, 'Pagado', :monto, CAST(:fecha AS date),
                            :medio, 0, :obs, NOW(), NOW()
                        )
                        ON CONFLICT (id_egreso) DO UPDATE SET
                            estado_pago = 'Pagado',
                            importe_pagado = EXCLUDED.importe_pagado,
                            fecha_pago = EXCLUDED.fecha_pago,
                            medio_pago = EXCLUDED.medio_pago,
                            saldo = 0,
                            updated_at = NOW()
                    """), {
                        "eid": new_e_id,
                        "fecha": fecha,
                        "prov": final_prov,
                        "cid": cid_clean,
                        "det": f"Pago de Compra{oc_label} vía Cheque{nro_chq_str} Acreditado".strip(),
                        "monto": final_monto,
                        "medio": f"Cheque{nro_chq_str} (Acreditado)",
                        "obs": f"Egreso restablecido al acreditar cheque {cid_clean} en 2° intento."
                    })

                    conn.execute(text(
                        "UPDATE cheques SET id_egreso = :eid, updated_at = NOW() WHERE TRIM(LOWER(id_cheque)) = TRIM(LOWER(:cid))"
                    ), {"eid": new_e_id, "cid": cid_clean})
                    for oc_id in linked_oc_ids:
                        conn.execute(text(
                            "UPDATE ordenes_compra SET id_egreso = :eid, updated_at = NOW() WHERE UPPER(id_orden) = :oid"
                        ), {"eid": new_e_id, "oid": oc_id})

                # 3. Record in INGRESOS if this was a client third-party cheque cobro (not endorsed to provider)
                if cliente_emisor and not destino and not linked_oc_ids:
                    ingreso_id = self._db().next_id_in_tx(conn, 'ingresos', 'ING', 'id_ingreso')
                    medio_cobro_lbl = (
                        "Efectivo" if metodo == 'efectivo'
                        else ("Cheque Acreditado (2° Intento)" if metodo in ['acreditado', 'cobrado', 'acreditacion'] else "Transferencia Bancaria")
                    )
                    conn.execute(text("""
                        INSERT INTO ingresos (
                            id_ingreso, fecha_emision, tipo_comprobante, cliente, cuit_cuil, actividad,
                            neto, iva_pct, iva, total, estado_cobro, importe_cobrado, fecha_cobro,
                            medio_cobro, saldo, observaciones, created_at, updated_at
                        ) VALUES (
                            :iid, CAST(:fecha AS date), 'Regularización Cheque', :cliente, :cuit, :concepto,
                            :monto, 0, 0, :monto, 'COBRADO', :monto, CAST(:fecha AS date),
                            :medio, 0, :obs, NOW(), NOW()
                        )
                    """), {
                        "iid": ingreso_id,
                        "fecha": fecha,
                        "cliente": cliente_emisor,
                        "cuit": cuit_emisor or None,
                        "concepto": concepto,
                        "monto": monto_final,
                        "medio": medio_cobro_lbl,
                        "obs": f"Regularización de Cheque {cid_clean}. {obs}".strip()
                    })

                return {"status": "success", "id": cid_clean, "estado": nuevo_st}

            else:  # metodo == 'nuevo_cheque'
                conn.execute(text("""
                    UPDATE cheques SET
                        estado = 'Regularizado - Sustituido',
                        observaciones = CASE
                            WHEN observaciones IS NULL OR observaciones = '' THEN :obs
                            ELSE observaciones || ' | ' || :obs
                        END,
                        updated_at = NOW()
                    WHERE TRIM(LOWER(id_cheque)) = TRIM(LOWER(:cid))
                """), {"obs": f"Sustituido por nuevo cheque ({fecha})", "cid": cid_clean})

                new_cid = self._db().next_id_in_tx(conn, 'cheques', 'CHQ', 'id_cheque')
                venc_nuevo = sanitize_date_str(payload.get('vencimiento_nuevo') or fecha)
                conn.execute(text("""
                    INSERT INTO cheques (
                        id_cheque, fecha_ingreso, tipo, monto, cliente_emisor, cuit_emisor,
                        banco, nro_cheque, fecha_cobro, endosado_tenedor, estado,
                        observaciones, created_at, updated_at
                    ) VALUES (
                        :id_cheque, CAST(:fecha_ingreso AS date), :tipo, :monto, :cliente_emisor, :cuit_emisor,
                        :banco, :nro_cheque, CAST(:fecha_cobro AS date), 'ECONCATIVO S.A.S.', 'Disponible',
                        :obs, NOW(), NOW()
                    )
                """), {
                    "id_cheque": new_cid,
                    "fecha_ingreso": fecha,
                    "tipo": payload.get('tipo_nuevo', 'Cheque Físico'),
                    "monto": monto_final,
                    "cliente_emisor": cliente_emisor,
                    "cuit_emisor": cuit_emisor or None,
                    "banco": payload.get('banco_nuevo', ''),
                    "nro_cheque": payload.get('nro_nuevo', ''),
                    "fecha_cobro": venc_nuevo,
                    "obs": f"Reemplazo de Cheque Rebotado {cid_clean}. {obs}".strip()
                })
                return {"status": "success", "id": cid_clean, "estado": "Regularizado - Sustituido", "nuevo_cheque_id": new_cid}

        return self._run_tx('regularizar_cheque', _tx)

    def representar_cheque(self, payload):
        """Sets cheque status to En Re-presentación atomically in Supabase."""
        from sqlalchemy import text
        cid = payload.get('id') if isinstance(payload, dict) else payload
        cid_clean = str(cid).strip()
        obs_msg = f"Re-presentado al banco ({datetime.now().strftime('%Y-%m-%d')})"

        def _tx(conn):
            res = conn.execute(text("""
                UPDATE cheques
                SET estado = 'En Re-presentación',
                    observaciones = CASE
                        WHEN observaciones IS NULL OR observaciones = '' THEN :obs
                        ELSE observaciones || ' | ' || :obs
                    END,
                    updated_at = NOW()
                WHERE TRIM(LOWER(id_cheque)) = TRIM(LOWER(:cid))
            """), {"obs": obs_msg, "cid": cid_clean})
            if res.rowcount == 0:
                return {"status": "error", "message": f"Cheque {cid_clean} no encontrado."}
            return {"status": "success", "id": cid_clean, "estado": "En Re-presentación"}

        return self._run_tx('representar_cheque', _tx)

    def marcar_incobrable_cheque(self, payload):
        """Marks cheque as Anulado / Incobrable atomically in Supabase."""
        from sqlalchemy import text
        cid = payload.get('id') if isinstance(payload, dict) else payload
        cid_clean = str(cid).strip()
        obs_msg = f"Declarado Incobrable ({datetime.now().strftime('%Y-%m-%d')})"

        def _tx(conn):
            res = conn.execute(text("""
                UPDATE cheques
                SET estado = 'Anulado / Incobrable',
                    observaciones = CASE
                        WHEN observaciones IS NULL OR observaciones = '' THEN :obs
                        ELSE observaciones || ' | ' || :obs
                    END,
                    updated_at = NOW()
                WHERE TRIM(LOWER(id_cheque)) = TRIM(LOWER(:cid))
            """), {"obs": obs_msg, "cid": cid_clean})
            if res.rowcount == 0:
                return {"status": "error", "message": f"Cheque {cid_clean} no encontrado."}
            return {"status": "success", "id": cid_clean, "estado": "Anulado / Incobrable"}

        return self._run_tx('marcar_incobrable_cheque', _tx)

    def delete_cheque(self, cid):
        """Deletes a Cheque entry atomically in Supabase, clears OC link, and removes its associated auto-Egreso."""
        from sqlalchemy import text
        cid_clean = str(cid).strip()

        def _tx(conn):
            row = conn.execute(
                text("SELECT id_cheque, id_egreso FROM cheques WHERE TRIM(LOWER(id_cheque)) = TRIM(LOWER(:cid))"),
                {"cid": cid_clean}
            ).fetchone()
            if not row:
                return {"status": "error", "message": f"Cheque {cid_clean} no encontrado."}

            egreso_id = str(row[1] or '').strip() if row[1] else None
            conn.execute(
                text("DELETE FROM cheques WHERE TRIM(LOWER(id_cheque)) = TRIM(LOWER(:cid))"),
                {"cid": cid_clean}
            )
            conn.execute(
                text("UPDATE ordenes_compra SET id_cheque = NULL, nro_cheque = NULL, updated_at = NOW() WHERE TRIM(LOWER(id_cheque)) = TRIM(LOWER(:cid))"),
                {"cid": cid_clean}
            )
            if egreso_id and egreso_id.startswith('EGR-'):
                conn.execute(
                    text("DELETE FROM egresos WHERE TRIM(LOWER(id_egreso)) = TRIM(LOWER(:eid))"),
                    {"eid": egreso_id}
                )
            return {"status": "success", "id": cid_clean}

        return self._run_tx('delete_cheque', _tx)

    def add_adelanto_viaje(self, viaje_id, fecha, monto, medio_pago, comprobante='', observaciones='', cuenta_tesoreria='', cheque_banco='', cheque_numero='', cheque_vencimiento=''):
        """Registers an advance payment for a Viaje and immediately creates an entry in INGRESOS (+ CHEQUES if cheque) atomically in Supabase."""
        viaje_id_clean = str(viaje_id or '').strip()
        monto_float = self._to_float(monto)
        fecha_str = sanitize_date_str(fecha)

        med_lower = str(medio_pago or '').lower()
        is_cheque = 'cheque' in med_lower or 'echeq' in med_lower or 'e-cheq' in med_lower

        chq_nro = ''
        if is_cheque:
            cuenta_tesoreria = "Cartera de Cheques"
            chq_nro = str(cheque_numero or comprobante or '').replace('CHQ N°', '').replace('CHQ', '').strip()
            banco_disp = str(cheque_banco or '').strip()
            detalles = []
            if chq_nro: detalles.append(f"N° {chq_nro}")
            if banco_disp: detalles.append(banco_disp)
            detalles_str = f" ({', '.join(detalles)})" if detalles else ""
            medio_str = f"{medio_pago}{detalles_str} - Cartera de Cheques"
            comprobante = chq_nro or comprobante or 'CHEQUE'
        else:
            medio_str = medio_pago or "Transferencia"
            if cuenta_tesoreria and cuenta_tesoreria.lower() not in medio_str.lower():
                medio_str = f"{medio_str} - {cuenta_tesoreria}"

        new_adelanto = {
            "fecha": fecha_str,
            "monto": monto_float,
            "medio_pago": medio_str,
            "cuenta_tesoreria": cuenta_tesoreria,
            "comprobante": comprobante,
            "observaciones": observaciones
        }
        obs_adelanto = f"Adelanto / Seña por Viaje {viaje_id_clean}. {observaciones}".strip()

        def _tx(conn):
            v_res = conn.execute(
                text("SELECT cliente, chofer, unidad, actividad FROM viajes WHERE id_viaje = :vid"),
                {'vid': viaje_id_clean}
            ).mappings().fetchone()
            v_cliente = (v_res.get('cliente') if v_res else None) or 'Cliente'
            v_chofer = (v_res.get('chofer') if v_res else None) or '-'
            v_unidad = (v_res.get('unidad') if v_res else None) or '-'
            v_actividad = (v_res.get('actividad') if v_res else None) or 'Viaje'

            p_res = conn.execute(
                text("SELECT cuit FROM presupuestos WHERE id_viaje_asociado = :vid LIMIT 1"),
                {'vid': viaje_id_clean}
            ).fetchone()
            cuit = (p_res[0] if p_res else '') or ''

            ingreso_id = self._db().next_id_in_tx(conn, 'ingresos', 'ING', 'id_ingreso')
            recibo_id = self._db().next_id_in_tx(conn, 'ingresos', 'REC', 'id_acuerdo')

            conn.execute(text("""
                INSERT INTO ingresos (
                    id_ingreso, fecha_emision, tipo_comprobante, punto_venta,
                    nro_factura_arca, cliente, cuit_cuil, actividad, chofer, unidad,
                    neto, iva_pct, iva, total, estado_cobro, importe_cobrado,
                    fecha_cobro, medio_cobro, saldo, id_acuerdo, observaciones,
                    created_at, updated_at
                ) VALUES (
                    :id_ingreso, CAST(:fecha AS date), 'Adelanto / Seña', '0001',
                    :comprobante, :cliente, :cuit, :actividad, :chofer, :unidad,
                    :monto, 0, 0, :monto, 'COBRADO', :monto,
                    CAST(:fecha AS date), :medio, 0, :recibo_id, :obs,
                    NOW(), NOW()
                )
            """), {
                'id_ingreso': ingreso_id, 'fecha': fecha_str,
                'comprobante': comprobante or 'SEÑA-PREVIA', 'cliente': v_cliente,
                'cuit': cuit or None, 'actividad': f"Seña / Adelanto - {v_actividad}",
                'chofer': v_chofer, 'unidad': v_unidad, 'monto': monto_float,
                'medio': medio_str, 'recibo_id': recibo_id, 'obs': obs_adelanto
            })

            chq_id = None
            if is_cheque:
                chq_id = self._db().next_id_in_tx(conn, 'cheques', 'CHQ', 'id_cheque')
                tipo_chq = 'E-Cheq' if ('echeq' in med_lower or 'e-cheq' in med_lower) else 'Cheque Físico'
                f_cobro = sanitize_date_str(cheque_vencimiento or fecha_str)
                conn.execute(text("""
                    INSERT INTO cheques (
                        id_cheque, fecha_ingreso, tipo, monto, cliente_emisor,
                        cuit_emisor, banco, nro_cheque, fecha_cobro, endosado_tenedor,
                        estado, id_ingreso_origen, observaciones, created_at, updated_at
                    ) VALUES (
                        :cid, CAST(:fecha AS date), :tipo, :monto, :cliente,
                        :cuit, :banco, :nro, CAST(:f_cobro AS date), 'ECONCATIVO S.A.S.',
                        'Disponible', :iid, :obs, NOW(), NOW()
                    )
                """), {
                    'cid': chq_id, 'fecha': fecha_str, 'tipo': tipo_chq, 'monto': monto_float,
                    'cliente': v_cliente, 'cuit': cuit or None, 'banco': cheque_banco or '',
                    'nro': chq_nro, 'f_cobro': f_cobro, 'iid': ingreso_id,
                    'obs': f"Seña / Adelanto por Viaje {viaje_id_clean} - {v_cliente}"
                })

            return {
                "status": "success",
                "id": ingreso_id,
                "viaje_id": viaje_id_clean,
                "ingreso_id": ingreso_id,
                "cheque_id": chq_id,
                "adelanto": new_adelanto
            }

        return self._run_tx("add_adelanto_viaje", _tx)

    def add_adicional_viaje(self, viaje_id, concepto, monto):
        """Adds an additional concept/cost to a Viaje atomically in Supabase (persisting structured adicionales_json)."""
        viaje_id_clean = str(viaje_id or '').strip()
        monto_float = self._to_float(monto)
        new_adicional = {
            "concepto": concepto or "Hora Extra / Adicional",
            "monto": monto_float,
            "fecha": datetime.now().strftime('%Y-%m-%d')
        }
        add_note = f"Extra: {new_adicional['concepto']} (${monto_float:,.2f})"
        item_json = json.dumps([new_adicional], ensure_ascii=False)

        def _tx(conn):
            res = conn.execute(text("""
                UPDATE viajes SET
                    valor_servicio = COALESCE(valor_servicio, 0) + :extra_monto,
                    gastos_viaje = COALESCE(gastos_viaje, 0) + :extra_monto,
                    adicionales_json = COALESCE(adicionales_json, '[]'::jsonb) || CAST(:item_json AS jsonb),
                    observaciones = CASE
                        WHEN observaciones IS NULL OR observaciones = '' THEN :nota
                        WHEN observaciones NOT LIKE :nota_like THEN observaciones || ' | ' || :nota
                        ELSE observaciones
                    END,
                    updated_at = NOW()
                WHERE id_viaje = :vid
            """), {
                'vid': viaje_id_clean,
                'extra_monto': monto_float,
                'item_json': item_json,
                'nota': add_note,
                'nota_like': f"%{add_note}%"
            })
            if res.rowcount == 0:
                return {"status": "error", "message": f"Viaje {viaje_id_clean} no encontrado."}
            return {"status": "success", "id": viaje_id_clean, "viaje_id": viaje_id_clean, "adicional": new_adicional}

        return self._run_tx("add_adicional_viaje", _tx)

    def get_viaje_facturacion_summary(self, viaje_id):
        """Returns complete financial & operational summary of a Viaje (Base + Adicionales - Adelantos = Saldo) 100% from Supabase."""
        viaje_id_clean = str(viaje_id or '').strip()
        v_data = None
        assoc_pdata = {}
        items_pdata = []
        cuit = ''
        adicionales = []
        adelantos = []

        with self._read_conn() as conn:
            v_row = conn.execute(text("SELECT * FROM viajes WHERE id_viaje = :vid"), {'vid': viaje_id_clean}).mappings().fetchone()
            if not v_row:
                return None

            raw_adic = v_row.get('adicionales_json')
            if isinstance(raw_adic, list):
                adicionales = raw_adic
            elif isinstance(raw_adic, str) and raw_adic.strip().startswith('['):
                try:
                    adicionales = json.loads(raw_adic)
                except Exception:
                    adicionales = []

            v_data = {
                'id': viaje_id_clean,
                'fecha': str(v_row.get('fecha_salida') or datetime.now().strftime('%Y-%m-%d')),
                'chofer': v_row.get('chofer') or '-',
                'unidad': v_row.get('unidad') or '-',
                'origen': v_row.get('origen') or '',
                'destino': v_row.get('destino') or '',
                'cliente': v_row.get('cliente') or 'Cliente',
                'tipo_op': v_row.get('actividad') or 'Viaje',
                'carga': v_row.get('carga') or '',
                'remito': v_row.get('nro_remito') or '',
                'cpe': v_row.get('cpe') or '',
                'km_hs': str(v_row.get('km_hs_texto') or v_row.get('km_recorridos') or ''),
                'valor_servicio': float(v_row.get('valor_servicio') or 0),
                'observaciones': v_row.get('observaciones') or ''
            }

            p_row = conn.execute(text("""
                SELECT * FROM presupuestos
                WHERE id_viaje_asociado = :vid
                ORDER BY id_presupuesto DESC LIMIT 1
            """), {'vid': viaje_id_clean}).mappings().fetchone()
            if not p_row and v_data.get('carga'):
                m = re.search(r'(PRE-\d+)', str(v_data.get('carga')))
                if m:
                    p_row = conn.execute(text("SELECT * FROM presupuestos WHERE id_presupuesto = :pid"), {'pid': m.group(1)}).mappings().fetchone()

            if p_row:
                cuit = str(p_row.get('cuit') or '')
                raw_items = str(p_row.get('items_json') or '')
                if raw_items and raw_items.startswith('['):
                    try:
                        items_pdata = json.loads(raw_items)
                    except Exception:
                        pass
                assoc_pdata = {
                    'id_presupuesto': p_row.get('id_presupuesto'),
                    'cliente': p_row.get('cliente'),
                    'cuit': cuit,
                    'total_neto': float(p_row.get('total') or 0),
                    'iva_pct': float(p_row.get('iva_pct')) if p_row.get('iva_pct') is not None else 21.0,
                    'detalle': p_row.get('detalle_concepto')
                }

            adv_rows = conn.execute(text("""
                SELECT id_ingreso, fecha_emision, total, medio_cobro, observaciones
                FROM ingresos
                WHERE observaciones ILIKE :obs_pattern
                  AND (tipo_comprobante ILIKE '%Adelanto%' OR tipo_comprobante ILIKE '%Seña%')
            """), {'obs_pattern': f'%{viaje_id_clean}%'}).mappings().fetchall()
            for adv in adv_rows:
                adelantos.append({
                    'id': adv.get('id_ingreso'),
                    'fecha': str(adv.get('fecha_emision') or ''),
                    'monto': float(adv.get('total') or 0),
                    'medio_pago': adv.get('medio_cobro') or '',
                    'observaciones': adv.get('observaciones') or ''
                })

        tot_adicionales = sum(float(a.get('monto', 0)) for a in adicionales)
        if assoc_pdata.get('total_neto') is not None and float(assoc_pdata.get('total_neto') or 0) > 0:
            base_neto = float(assoc_pdata['total_neto'])
        else:
            # valor_servicio ya incluye los adicionales agregados en add_adicional_viaje
            base_neto = max(0.0, self._to_float(v_data.get('valor_servicio')) - tot_adicionales)

        subtotal_neto = base_neto + tot_adicionales
        iva_pct = assoc_pdata.get('iva_pct', 21.0)
        iva_amt = subtotal_neto * (iva_pct / 100.0)
        total_con_iva = subtotal_neto + iva_amt

        tot_adelantos = sum(float(ad.get('monto', 0)) for ad in adelantos)
        saldo_neto_facturar = max(0.0, total_con_iva - tot_adelantos)

        return {
            'viaje_id': viaje_id_clean,
            'fecha': v_data.get('fecha', datetime.now().strftime('%Y-%m-%d')),
            'cliente': v_data.get('cliente'),
            'cuit': cuit or assoc_pdata.get('cuit', '-'),
            'chofer': v_data.get('chofer'),
            'unidad': v_data.get('unidad'),
            'origen': v_data.get('origen'),
            'destino': v_data.get('destino'),
            'carga': v_data.get('carga'),
            'tipo_op': v_data.get('tipo_op'),
            'id_presupuesto': assoc_pdata.get('id_presupuesto', '-'),
            'detalle_presupuesto': assoc_pdata.get('detalle', '-'),
            'items_presupuesto': items_pdata,
            'base_neto': base_neto,
            'adicionales': adicionales,
            'tot_adicionales': tot_adicionales,
            'subtotal_neto': subtotal_neto,
            'iva_pct': iva_pct,
            'iva_amt': iva_amt,
            'total_con_iva': total_con_iva,
            'adelantos': adelantos,
            'tot_adelantos': tot_adelantos,
            'saldo_neto_facturar': saldo_neto_facturar
        }

    # CUENTAS CORRIENTES DE CLIENTES MODULE
    def get_cuenta_corriente_cliente(self, cliente_nombre, fecha_desde=None, fecha_hasta=None, _preloaded=None):
        """Returns chronological statement of account (Libro Mayor) for a specific client (100% Supabase)."""
        from sqlalchemy import text
        if _preloaded is not None:
            raw_rows = _preloaded['cc_rows']
            ing_rows = _preloaded['ing_rows']
            viajes_cc_rows = _preloaded['viajes_cc_rows']
            viaje_adelantos_cc_map = _preloaded['viaje_adelantos_cc_map']
            ingreso_to_viaje_cc = _preloaded['ingreso_to_viaje_cc']
            entrega_cc_ids = _preloaded['entrega_cc_ids']
        else:
            _, raw_rows = self.get_sheet_data('CUENTAS_CORRIENTES')
            _, ing_rows = self.get_sheet_data('INGRESOS')
            _, viajes_cc_rows = self.get_sheet_data('VIAJES')
            viaje_adelantos_cc_map = self._get_viaje_adelantos_map(ing_rows)
            ingreso_to_viaje_cc = self._build_ingreso_to_viaje_map(viajes_cc_rows)
            entrega_cc_ids = self._get_entrega_cc_ids(ing_rows)

        client_norm = str(cliente_nombre or '').strip().lower()

        # Build list of all raw movements for this client
        all_movs = []
        for r in raw_rows:
            c_name = self._get_row_prop(r, ['Cliente', 'Nombre'])
            if str(c_name or '').strip().lower() == client_norm:
                all_movs.append({
                    'id': self._get_row_prop(r, ['ID movimiento', 'ID']),
                    'fecha': self._get_row_prop(r, ['Fecha']),
                    'vencimiento': self._get_row_prop(r, ['Fecha vencimiento', 'Vencimiento']) or self._get_row_prop(r, ['Fecha']),
                    'cliente': c_name,
                    'cuit': self._get_row_prop(r, ['CUIT']),
                    'tipo': self._get_row_prop(r, ['Tipo comprobante', 'Tipo']),
                    'ref_id': self._get_row_prop(r, ['Referencia ID', 'Referencia']),
                    'concepto': self._get_row_prop(r, ['Concepto']),
                    'debe': self._to_float(self._get_row_prop(r, ['Debe'])),
                    'haber': self._to_float(self._get_row_prop(r, ['Haber'])),
                    'observaciones': self._get_row_prop(r, ['Observaciones'])
                })

        logged_refs = set(m['ref_id'] for m in all_movs if m.get('ref_id'))
        logged_cc_ids = {
            str(m.get('id') or '').strip().upper()
            for m in all_movs
            if str(m.get('id') or '').strip().upper().startswith('CC-')
        } | entrega_cc_ids
        explicit_sf_debe_by_ref = {}
        for m in all_movs:
            ref_m = str(m.get('ref_id') or '').strip()
            tipo_m = str(m.get('tipo') or '').strip().lower()
            if ref_m and 'aplicaci' in tipo_m and 'saldo a favor' in tipo_m and m.get('debe', 0) > 0:
                explicit_sf_debe_by_ref[ref_m] = explicit_sf_debe_by_ref.get(ref_m, 0.0) + float(m['debe'])

        sf_remaining_by_rec = {}
        for r in (ing_rows or []):
            tipo_comp = str(self._get_row_prop(r, ['Tipo comprobante', 'Tipo']) or '').strip()

            # Skip 'Entrega CC' rows (which are cash inflows generated by CC payments)
            if tipo_comp == 'Entrega CC':
                continue

            c_name = self._get_row_prop(r, ['Cliente', 'Razon social / Nombre', 'Nombre'])
            if str(c_name or '').strip().lower() == client_norm:
                ing_id = self._get_row_prop(r, ['ID ingreso', 'ID'])
                if ing_id and ing_id not in logged_refs:
                    f_ing = self._get_row_prop(r, ['Fecha emision', 'Fecha emisión', 'Fecha cobro / depósito', 'Fecha cobro', 'Fecha'])
                    con = self._get_row_prop(r, ['Concepto / Descripción del servicio', 'Actividad', 'Concepto'])
                    est_cobro = str(self._get_row_prop(r, ['Estado cobro', 'Estado'])).lower()
                    ref_cc = str(self._get_row_prop(r, ['ID acuerdo', 'Observaciones']) or '').strip()
                    nro_fact = self._get_row_prop(r, ['N° factura ARCA', 'Factura', 'nro_factura_arca'])
                    fact_label = f"Factura {nro_fact}" if nro_fact and nro_fact != ing_id else f"Factura {ing_id}"

                    m_tot = self._to_float(self._get_row_prop(r, ['Total', 'Importe total con IVA', 'Total con IVA', 'Importe total', 'Total con IVA ($)', 'Monto Total']))
                    if m_tot <= 0:
                        m_neto = self._to_float(self._get_row_prop(r, ['Neto', 'Importe neto', 'Neto gravado']))
                        m_iva = self._to_float(self._get_row_prop(r, ['IVA', 'Importe IVA']))
                        iva_pct = self._to_float(self._get_row_prop(r, ['IVA %', 'Porcentaje IVA (%)', 'Porcentaje IVA']), 21)
                        if m_iva <= 0 and m_neto > 0:
                            m_iva = m_neto * (iva_pct / 100.0)
                        m_fact = m_neto + m_iva
                    else:
                        m_fact = m_tot

                    m_cob = self._to_float(self._get_row_prop(r, ['Importe cobrado', 'Monto']))
                    is_adelanto = self._is_adelanto_entry(r)

                    # Invoice charge (DEBE) - ONLY if NOT an advance payment receipt!
                    if m_fact > 0 and not is_adelanto:
                        desc_fact = f"{fact_label} - {con}".strip(' -')
                        all_movs.append({
                            'id': f"CC-FACT-{ing_id}",
                            'fecha': f_ing,
                            'vencimiento': f_ing,
                            'cliente': cliente_nombre,
                            'cuit': self._get_row_prop(r, ['CUIT / CUIL', 'CUIT']),
                            'tipo': 'Facturación / Servicio',
                            'ref_id': ing_id,
                            'concepto': desc_fact,
                            'debe': m_fact,
                            'haber': 0.0,
                            'observaciones': ''
                        })

                    rec_id_row, has_batch_tag_row, medio_str = self._extract_recibo_ref(r)
                    medio_lower = medio_str.lower()

                    sf_amt = 0.0
                    if 'saldo a favor' in medio_lower or 'saldo' in medio_lower:
                        sf_match = re.search(r'Saldo a Favor C\/C:\s*\$?([\d\.,]+)', medio_str, re.IGNORECASE)
                        if sf_match:
                            sf_amt = self._to_float(sf_match.group(1).strip())

                    sf_deduct = 0.0
                    if sf_amt > 0.0:
                        if rec_id_row and explicit_sf_debe_by_ref.get(rec_id_row, 0.0) > 0.01:
                            sf_deduct = 0.0
                        elif rec_id_row and has_batch_tag_row:
                            if rec_id_row not in sf_remaining_by_rec:
                                sf_remaining_by_rec[rec_id_row] = sf_amt
                            sf_deduct = min(m_cob, sf_remaining_by_rec[rec_id_row])
                            sf_remaining_by_rec[rec_id_row] = max(0.0, round(sf_remaining_by_rec[rec_id_row] - sf_deduct, 2))
                        else:
                            sf_deduct = sf_amt

                    cc_imputed_amt, _ = self._extract_cc_imputado_from_row(r, logged_cc_ids)
                    viaje_adv_overlap = self._extract_viaje_adelanto_overlap(
                        r, viaje_adelantos_cc_map, ingreso_to_viaje=ingreso_to_viaje_cc, cc_imp=cc_imputed_amt
                    )
                    real_cash_cobro = max(0.0, round(m_cob - sf_deduct - cc_imputed_amt - viaje_adv_overlap, 2))

                    # Filter out [Pago CC CC-...] tags from label when displaying the non-CC portion of cobro
                    non_cc_medio_parts = [
                        p for p in self._split_chained_medio_parts(medio_str)
                        if not re.match(r'^\[Pago CC\s+CC-[^\]]+\]', p, re.IGNORECASE)
                    ]
                    display_medio_str = " + ".join(non_cc_medio_parts).strip() if non_cc_medio_parts else medio_str

                    is_pure_legacy_cc = (cc_imputed_amt <= 0 and (ref_cc.startswith('CC-') or 'Cuentas Corrientes' in ref_cc))
                    if ('cobrado' in est_cobro or 'parcial' in est_cobro) and real_cash_cobro > 0.01 and not is_pure_legacy_cc:
                        f_cobro = self._get_row_prop(r, ['Fecha cobro / depósito', 'Fecha cobro']) or f_ing
                        # Si existen múltiples cobros monetarios fechados ([Cobro REC-... | Fecha: YYYY-MM-DD]), reflejar cada evento en su fecha efectiva para cierres mensuales exactos
                        def _parse_iso_str_cc(val):
                            s = str(val or '').strip().split('T')[0].split(' ')[0]
                            return s if re.match(r'^\d{4}-\d{2}-\d{2}$', s) else ''
                        tagged_ev_list = self._extract_tagged_cobro_events(r, parse_dt=_parse_iso_str_cc) if not is_adelanto else []
                        tagged_sum_cc = round(sum(a for _, a in tagged_ev_list), 2)
                        if len(tagged_ev_list) > 1 and abs(tagged_sum_cc - real_cash_cobro) <= 0.05:
                            for idx_ev, (ev_f, ev_amt) in enumerate(tagged_ev_list, start=1):
                                ev_fecha_eff = ev_f or f_cobro
                                all_movs.append({
                                    'id': f"CC-PAGO-{ing_id}-{idx_ev}",
                                    'fecha': ev_fecha_eff,
                                    'vencimiento': ev_fecha_eff,
                                    'cliente': cliente_nombre,
                                    'cuit': self._get_row_prop(r, ['CUIT / CUIL', 'CUIT']),
                                    'tipo': f"Cobro Parcial #{idx_ev}",
                                    'ref_id': ing_id,
                                    'concepto': f"Cobro #{idx_ev} de {fact_label} ({display_medio_str})",
                                    'debe': 0.0,
                                    'haber': round(ev_amt, 2),
                                    'observaciones': ''
                                })
                        else:
                            if sf_deduct > 0:
                                cash_part_str = re.sub(r'\s*\+\s*Saldo a Favor C\/C:\s*\$?[\d\.,]+', '', display_medio_str, flags=re.IGNORECASE).strip()
                                sf_formatted = f"${sf_deduct:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')
                                pago_tipo = f"Pago Parcial / {cash_part_str}" if 'parcial' in est_cobro else f"Pago / {cash_part_str}"
                                pago_concepto = f"Cobro Parcial de {fact_label} vía {cash_part_str} (+ {sf_formatted} imputados de Saldo a Favor preexistente)" if 'parcial' in est_cobro else f"Cobro de {fact_label} vía {cash_part_str} (+ {sf_formatted} imputados de Saldo a Favor preexistente)"
                            else:
                                pago_tipo = f"Seña / Adelanto ({display_medio_str})" if is_adelanto else (f"Pago Parcial / {display_medio_str}" if 'parcial' in est_cobro else f"Pago / {display_medio_str}")
                                pago_concepto = f"Seña / Adelanto cobrado vía {display_medio_str}" if is_adelanto else (f"Cobro Parcial de {fact_label} vía {display_medio_str}" if 'parcial' in est_cobro else f"Cobro de {fact_label} vía {display_medio_str}")

                            all_movs.append({
                                'id': f"CC-PAGO-{ing_id}",
                                'fecha': f_cobro,
                                'vencimiento': f_cobro,
                                'cliente': cliente_nombre,
                                'cuit': self._get_row_prop(r, ['CUIT / CUIL', 'CUIT']),
                                'tipo': pago_tipo,
                                'ref_id': ing_id,
                                'concepto': pago_concepto,
                                'debe': 0.0,
                                'haber': real_cash_cobro,
                                'observaciones': ''
                            })

        # Sort movements by date
        all_movs.sort(key=lambda x: str(x.get('fecha') or ''))

        # Calculate initial balance (prior to fecha_desde) and period movements
        saldo_anterior = 0.0
        movimientos_periodo = []

        for m in all_movs:
            f = str(m.get('fecha') or '')
            if fecha_desde and f < fecha_desde:
                saldo_anterior += (m['debe'] - m['haber'])
            elif fecha_hasta and f > fecha_hasta:
                continue
            else:
                movimientos_periodo.append(m)

        # Calculate running balance for filtered period
        running_balance = saldo_anterior
        total_debe = 0.0
        total_haber = 0.0

        for m in movimientos_periodo:
            total_debe += m['debe']
            total_haber += m['haber']
            running_balance += (m['debe'] - m['haber'])
            m['saldo_acumulado'] = running_balance

        saldo_final = running_balance
        if abs(saldo_final) < 0.01:
            estado_saldo = "AL DÍA"
        elif saldo_final > 0:
            estado_saldo = "SALDO DEUDOR"
        else:
            estado_saldo = "SALDO ACREEDOR"

        # Resolve client CUIT/CUIL (reusing preloaded master when available to avoid N+1 queries)
        client_cuit = None
        if _preloaded is not None:
            cli_cuit_exact = _preloaded.get('cli_cuit_by_name', {})
            if client_norm in cli_cuit_exact:
                client_cuit = cli_cuit_exact[client_norm]
            else:
                for kn, cv in cli_cuit_exact.items():
                    if client_norm and client_norm in kn:
                        client_cuit = cv
                        break
        else:
            with self._read_conn() as conn:
                res_c = conn.execute(text("""
                    SELECT cuit_cuil FROM clientes
                    WHERE LOWER(TRIM(razon_social)) = :cname
                    LIMIT 1
                """), {"cname": client_norm}).fetchone()
                if res_c and res_c[0] and str(res_c[0]).strip().lower() not in ['none', 'null', '-', '']:
                    client_cuit = str(res_c[0]).strip()
                else:
                    res_c = conn.execute(text("""
                        SELECT cuit_cuil FROM clientes
                        WHERE LOWER(TRIM(razon_social)) LIKE :cname
                        LIMIT 1
                    """), {"cname": f"%{client_norm}%"}).fetchone()
                    if res_c and res_c[0] and str(res_c[0]).strip().lower() not in ['none', 'null', '-', '']:
                        client_cuit = str(res_c[0]).strip()

        if not client_cuit:
            for m in all_movs:
                mc = str(m.get('cuit') or '').strip()
                if mc and mc.lower() not in ['none', 'null', '-', '']:
                    client_cuit = mc
                    break

        if not client_cuit:
            for ir in (ing_rows or []):
                ir_name = str(self._get_row_prop(ir, ['Cliente', 'Razon social / Nombre', 'Nombre']) or '').strip().lower()
                if ir_name == client_norm or (ir_name and (client_norm in ir_name or ir_name in client_norm)):
                    cval = self._get_row_prop(ir, ['CUIT / CUIL', 'cuit_cuil', 'CUIT', 'cuit'])
                    if cval and str(cval).strip().lower() not in ['none', 'null', '-', '']:
                        client_cuit = str(cval).strip()
                        break

        if not client_cuit:
            pres_rows = _preloaded['pres_rows'] if _preloaded is not None else self.get_sheet_data('PRESUPUESTOS')[1]
            for pr in (pres_rows or []):
                pr_name = str(self._get_row_prop(pr, ['Cliente', 'Razon social / Nombre']) or '').strip().lower()
                if pr_name == client_norm or (pr_name and (client_norm in pr_name or pr_name in client_norm)):
                    cval = self._get_row_prop(pr, ['CUIT', 'cuit', 'CUIT / CUIL'])
                    if cval and str(cval).strip().lower() not in ['none', 'null', '-', '']:
                        client_cuit = str(cval).strip()
                        break

        # Format CUIT as XX-XXXXXXXX-X if 11 digits
        clean_digits = re.sub(r'\D', '', client_cuit) if client_cuit else ''
        if len(clean_digits) == 11:
            formatted_cuit = f"{clean_digits[:2]}-{clean_digits[2:10]}-{clean_digits[10]}"
        elif client_cuit and client_cuit.lower() not in ['none', 'null', '']:
            formatted_cuit = client_cuit
        else:
            formatted_cuit = '-'

        return {
            'status': 'success',
            'cliente': cliente_nombre,
            'cuit': formatted_cuit,
            'fecha_desde': fecha_desde,
            'fecha_hasta': fecha_hasta,
            'saldo_anterior': saldo_anterior,
            'movimientos': movimientos_periodo,
            'total_debe': total_debe,
            'total_haber': total_haber,
            'saldo_final': saldo_final,
            'estado_saldo': estado_saldo
        }

    def get_unpaid_invoices_client(self, cliente_nombre):
        """Returns list of pending/unpaid invoices for a client (100% Supabase)."""
        client_norm = str(cliente_nombre or '').strip().lower()
        _, ing_rows = self.get_sheet_data('INGRESOS')

        unpaid = []
        for r in ing_rows:
            c_name = self._get_row_prop(r, ['Cliente', 'Razón social / Nombre', 'Razon social / Nombre', 'Nombre'])
            if str(c_name or '').strip().lower() == client_norm:
                est = str(self._get_row_prop(r, ['Estado cobro', 'Estado']) or '').strip().upper()
                tipo_comp = str(self._get_row_prop(r, ['Tipo comprobante', 'Tipo']) or '').strip()
                if tipo_comp == 'Entrega CC':
                    continue
                if any(k in est for k in ['PENDIENTE', 'PARCIAL', 'POR COBRAR', 'FACTURADO']) or (est != 'COBRADO' and est != ''):
                    ing_id = self._get_row_prop(r, ['ID ingreso', 'ID'])
                    nro_fact = self._get_row_prop(r, ['N° factura ARCA', 'Factura']) or ing_id
                    f_ing = self._get_row_prop(r, ['Fecha emisión', 'Fecha'])
                    con = self._get_row_prop(r, ['Concepto / Descripción del servicio', 'Actividad', 'Concepto'])
                    tot = round(self._to_float(self._get_row_prop(r, ['Total', 'Importe total'])), 2)
                    cob = round(self._to_float(self._get_row_prop(r, ['Importe cobrado'])), 2)
                    comp = round(self._to_float(self._get_row_prop(r, ['Monto compensado', 'monto_compensado'])), 2)
                    calc_sal = round(max(0.0, tot - cob - comp), 2)
                    raw_sal = r.get('Saldo') if 'Saldo' in r else r.get('saldo')
                    saldo = round(min(calc_sal, max(0.0, self._to_float(raw_sal))), 2) if raw_sal not in (None, '', '-') else calc_sal

                    if tot > 0 and est != 'ANULADO' and saldo > 0.01:
                        unpaid.append({
                            'id': ing_id,
                            'nro_factura': nro_fact,
                            'fecha': f_ing,
                            'concepto': con,
                            'total': tot,
                            'cobrado': cob,
                            'monto_compensado': comp,
                            'saldo_pendiente': saldo,
                            'label': f"Factura {nro_fact} ({con}) - Pendiente: ${saldo:,.2f}"
                        })
        return sorted(unpaid, key=lambda x: str(x.get('fecha') or ''))

    def add_pago_cuenta_corriente(self, payload):
        """Registers a payment or credit note in Cuenta Corriente atomically in Supabase."""
        from sqlalchemy import text
        cliente = payload.get('cliente')
        if not cliente:
            return {"status": "error", "message": "Cliente es requerido."}

        metodo_raw = str(payload.get('metodo') or '').lower().strip()
        fecha = sanitize_date_str(payload.get('fecha') or datetime.now().strftime('%Y-%m-%d'))
        vencimiento = sanitize_date_str(payload.get('vencimiento') or fecha)
        monto = self._to_float(payload.get('monto'))
        concepto = payload.get('concepto') or f"Entrega a cuenta ({metodo_raw.capitalize()})"
        cuit = payload.get('cuit', '')
        imputar_id = payload.get('imputar_a_ingreso_id') or payload.get('ingreso_id') or ''
        obs = payload.get('observaciones', '')

        if not cuit:
            masters = self.get_master_lists()
            cli_info = masters.get('clientes_dict', {}).get(cliente, {})
            cuit = cli_info.get('cuit', '')

        is_cheque = any(k in metodo_raw for k in ['cheque', 'echeq', 'e_cheq', 'e-cheq', 'chq'])
        tipo_chq = 'E-Cheq' if ('echeq' in metodo_raw or 'e_cheq' in metodo_raw or 'e-cheq' in metodo_raw) else 'Cheque Físico'
        banco = payload.get('banco') or 'A completar'
        nro_chq = str(payload.get('nro_cheque') or payload.get('nro_chq') or '').strip()

        medio_clean = metodo_raw.replace('_', ' ').title()
        cuenta_tesoreria = payload.get('cuenta_tesoreria') or payload.get('cuenta_destino') or ''
        if cuenta_tesoreria:
            medio_clean = f"{medio_clean} - {cuenta_tesoreria}" if cuenta_tesoreria.lower() not in medio_clean.lower() else cuenta_tesoreria

        def _tx(conn):
            cc_id = self._db().next_id_in_tx(conn, 'cuentas_corrientes', 'CC', 'id_movimiento')
            new_ing_id = self._db().next_id_in_tx(conn, 'ingresos', 'ING', 'id_ingreso')

            tipo_lbl = f"Entrega / {metodo_raw.replace('_', ' ').title()}"
            ref_id = ""
            if is_cheque:
                if nro_chq and banco:
                    dup = conn.execute(
                        text("SELECT id_cheque FROM cheques WHERE nro_cheque = :nro AND LOWER(banco) = LOWER(:banco)"),
                        {'nro': nro_chq, 'banco': str(banco).strip()}
                    ).fetchone()
                    if dup:
                        return {"status": "error", "message": f"El cheque N° {nro_chq} ({banco}) ya se encuentra registrado en el sistema."}

                chq_id = self._db().next_id_in_tx(conn, 'cheques', 'CHQ', 'id_cheque')
                ref_id = chq_id
                tipo_lbl = f"Entrega {tipo_chq} ({nro_chq or chq_id})"

                conn.execute(text("""
                    INSERT INTO cheques (
                        id_cheque, fecha_ingreso, tipo, monto, cliente_emisor, cuit_emisor, banco,
                        nro_cheque, fecha_cobro, endosado_tenedor, estado, id_ingreso_origen, observaciones, created_at, updated_at
                    ) VALUES (
                        :cid, CAST(:fecha AS date), :tipo_chq, :monto, :cliente, :cuit, :banco,
                        :nro_chq, CAST(:vencimiento AS date), 'ECONCATIVO S.A.S.', 'Disponible', :cc_id, :obs_chq, NOW(), NOW()
                    )
                """), {
                    'cid': chq_id,
                    'fecha': fecha,
                    'tipo_chq': tipo_chq,
                    'monto': monto,
                    'cliente': cliente,
                    'cuit': cuit or None,
                    'banco': banco,
                    'nro_chq': nro_chq,
                    'vencimiento': vencimiento,
                    'cc_id': cc_id,
                    'obs_chq': f"Ingresado como entrega a cuenta de {cliente}. {obs}".strip()
                })

            conn.execute(text("""
                INSERT INTO cuentas_corrientes (
                    id_movimiento, fecha, fecha_vencimiento, cliente, cuit,
                    tipo_comprobante, referencia_id, concepto, debe, haber, observaciones, created_at
                ) VALUES (
                    :cc_id, CAST(:fecha AS date), CAST(:vencimiento AS date), :cliente, :cuit,
                    :tipo_lbl, :ref_id, :concepto, 0.0, :monto, :obs, NOW()
                )
            """), {
                'cc_id': cc_id,
                'fecha': fecha,
                'vencimiento': vencimiento,
                'cliente': cliente,
                'cuit': cuit or None,
                'tipo_lbl': tipo_lbl,
                'ref_id': ref_id,
                'concepto': concepto,
                'monto': monto,
                'obs': obs
            })

            conn.execute(text("""
                INSERT INTO ingresos (
                    id_ingreso, fecha_emision, tipo_comprobante, nro_factura_arca, cliente, cuit_cuil,
                    actividad, neto, iva_pct, iva, total, estado_cobro, importe_cobrado,
                    fecha_cobro, medio_cobro, saldo, id_acuerdo, observaciones, created_at, updated_at
                ) VALUES (
                    :iid, CAST(:fecha AS date), 'Entrega CC', :cc_id, :cliente, :cuit,
                    :concepto, :monto, 0, 0, :monto, 'COBRADO', :monto,
                    CAST(:fecha AS date), :medio_clean, 0, :cc_id, :obs_ing, NOW(), NOW()
                )
            """), {
                'iid': new_ing_id,
                'fecha': fecha,
                'cc_id': cc_id,
                'cliente': cliente,
                'cuit': cuit or None,
                'concepto': concepto,
                'monto': monto,
                'medio_clean': medio_clean,
                'obs_ing': f"Entrega a cuenta Cuentas Corrientes ({cc_id}). {obs}".strip()
            })

            def _apply_cc_imputation_to_invoice(inv_id, inv_row_map, apply_amount):
                tot_val = round(float(inv_row_map.get('total') or 0.0), 2)
                prev_cob_val = round(float(inv_row_map.get('importe_cobrado') or 0.0), 2)
                prev_comp_val = round(float(inv_row_map.get('monto_compensado') or 0.0), 2)
                prev_medio = str(inv_row_map.get('medio_cobro') or '').strip()
                prev_obs = str(inv_row_map.get('observaciones') or '').strip()
                prev_acuerdo = str(inv_row_map.get('id_acuerdo') or '').strip()

                new_cob = round(prev_cob_val + apply_amount, 2)
                new_saldo = max(0.0, round(tot_val - new_cob - prev_comp_val, 2))
                new_st = 'COBRADO' if new_saldo <= 0.01 else 'Cobrado Parcial'

                cc_medio_tag = f"[Pago CC {cc_id}] Imputación Entrega CC ({cc_id}): ${apply_amount:,.2f}"
                if prev_cob_val > 0.01 and prev_medio:
                    prev_medio_tagged = prev_medio
                    if prev_acuerdo.upper().startswith('REC-') and not re.search(r'\[Recibo\s+REC-', prev_medio_tagged, re.IGNORECASE):
                        prev_medio_tagged = f"[Recibo {prev_acuerdo}] {prev_medio_tagged}"
                    new_medio = f"{prev_medio_tagged} + {cc_medio_tag}"
                else:
                    new_medio = cc_medio_tag

                obs_tag = f"[Imputación CC {cc_id}: ${apply_amount:,.2f} | Fecha: {fecha}]"
                new_obs = f"{prev_obs} | {obs_tag}".strip(' |') if obs_tag not in prev_obs else prev_obs
                kept_acuerdo = prev_acuerdo if prev_acuerdo.upper().startswith('REC-') else cc_id

                conn.execute(text("""
                    UPDATE ingresos SET
                        importe_cobrado = :cob,
                        fecha_cobro = CAST(:fecha AS date),
                        medio_cobro = :medio,
                        saldo = :saldo,
                        estado_cobro = :st,
                        id_acuerdo = :acuerdo,
                        observaciones = :obs,
                        updated_at = NOW()
                    WHERE id_ingreso = :iid
                """), {
                    'cob': new_cob,
                    'fecha': fecha,
                    'medio': new_medio,
                    'saldo': new_saldo,
                    'st': new_st,
                    'acuerdo': kept_acuerdo,
                    'obs': new_obs,
                    'iid': inv_id
                })

            if imputar_id:
                if imputar_id == 'auto_fifo':
                    unpaid_rows = conn.execute(text("""
                        SELECT id_ingreso, total, importe_cobrado, COALESCE(monto_compensado, 0) AS monto_compensado,
                               medio_cobro, observaciones, id_acuerdo FROM ingresos
                        WHERE LOWER(cliente) = LOWER(:cli)
                          AND COALESCE(tipo_comprobante, '') <> 'Entrega CC'
                          AND (UPPER(COALESCE(estado_cobro, '')) NOT IN ('COBRADO', 'ANULADO'))
                        ORDER BY fecha_emision ASC, id_ingreso ASC
                        FOR UPDATE
                    """), {'cli': cliente}).mappings().fetchall()
                    rem_monto = monto
                    for u_row in unpaid_rows:
                        if rem_monto <= 0.001:
                            break
                        u_id = str(u_row.get('id_ingreso') or '').strip()
                        tot_val = round(float(u_row.get('total') or 0.0), 2)
                        prev_cob_val = round(float(u_row.get('importe_cobrado') or 0.0), 2)
                        prev_comp_val = round(float(u_row.get('monto_compensado') or 0.0), 2)
                        pend_val = round(max(0.0, tot_val - prev_cob_val - prev_comp_val), 2)
                        apply_amt = min(rem_monto, pend_val)
                        if apply_amt <= 0.001:
                            continue
                        _apply_cc_imputation_to_invoice(u_id, u_row, apply_amt)
                        rem_monto = round(rem_monto - apply_amt, 2)
                else:
                    inv_row = conn.execute(
                        text("SELECT total, importe_cobrado, COALESCE(monto_compensado, 0) AS monto_compensado, medio_cobro, observaciones, id_acuerdo FROM ingresos WHERE id_ingreso = :iid FOR UPDATE"),
                        {'iid': imputar_id}
                    ).mappings().fetchone()
                    if inv_row:
                        tot_val = round(float(inv_row.get('total') or 0.0), 2)
                        prev_cob_val = round(float(inv_row.get('importe_cobrado') or 0.0), 2)
                        prev_comp_val = round(float(inv_row.get('monto_compensado') or 0.0), 2)
                        pend_val = round(max(0.0, tot_val - prev_cob_val - prev_comp_val), 2)
                        apply_amt = min(monto, pend_val) if (tot_val > 0 and pend_val > 0) else 0.0
                        if apply_amt > 0.001:
                            _apply_cc_imputation_to_invoice(imputar_id, inv_row, apply_amt)

            return {
                'status': 'success',
                'cc_id': cc_id,
                'ref_id': ref_id,
                'cliente': cliente,
                'monto': monto,
                'fecha': fecha
            }

        return self._run_tx('add_pago_cuenta_corriente', _tx)

    # TESORERIA & CONCILIACION BANCARIA / CAJA MODULE

    def _extract_income_for_account(self, ing, acc, accounts):
        """Extracts the amount of an income entry attributed to a given treasury account, handling combined payment method breakdowns."""
        med_orig = ing.get('medio') or ''
        m_total = ing.get('monto', 0.0)
        if m_total <= 0 or not med_orig:
            return 0.0

        med_l = med_orig.lower()
        # Protección de Tesorería: Cobros históricos o previos al saldo inicial nunca suman a las cuentas
        if any(k in med_l for k in ['pre-saldo', 'pre_saldo', 'histórico', 'historico', 'saldo inicial', 'cobro previo', 'no sumar a tesorería', 'no sumar a tesoreria']):
            return 0.0

        cid = acc['id']
        nomb = acc['nombre']
        nomb_l = nomb.lower()
        tipo = acc['tipo']
        cbu = (acc.get('cbu') or '').lower()

        # Si la cuenta es de tipo Cheques, esta función no suma ingresos de aquí porque los cheques se obtienen de la cartera real de cheques
        if tipo == 'Cheques' or 'cheque' in nomb_l:
            return 0.0

        def matches_acc(label_str, part_str, target_acc=''):
            lbl_l = label_str.lower()
            part_l = part_str.lower()
            target_l = target_acc.lower().strip()
            
            # Protección de Tesorería: Retenciones impositivas, excedentes y saldos a favor NUNCA suman a cuentas bancarias o cajas
            if any(k in lbl_l or k in part_l for k in ['retenci', 'retencion', 'retención', 'saldo a favor', 'excedente', 'credito fiscal', 'descuento', 'ganancias', 'iibb', 'suss']):
                return False

            # Los cheques físicos y e-cheqs NUNCA suman a Efectivo ni a Bancos (se gestionan en Cartera de Cheques)
            if any(k in lbl_l or k in part_l for k in ['cheque', 'echeq', 'e-cheq', 'chq']):
                return False

            # Si se especificó una cuenta destino explícita para este medio
            if target_l:
                # 1. ¿Coincide con ESTA cuenta?
                matches_this = (target_l == nomb_l) or (target_l == cid.lower()) or (nomb_l in target_l) or (target_l in nomb_l)
                if matches_this:
                    return True
                # 2. ¿Coincide con OTRA cuenta conocida de tesorería?
                for other_acc in accounts:
                    if other_acc['id'] != cid:
                        oth_n = other_acc['nombre'].lower()
                        oth_id = other_acc['id'].lower()
                        if (target_l == oth_n) or (target_l == oth_id) or (oth_n in target_l) or (target_l in oth_n):
                            return False

            if tipo == 'Efectivo':
                # No debe ser transferencia bancaria ni banco
                if any(w in part_l for w in ['transfer', 'banco', 'bancari', 'deposito']):
                    return False
                if not ('efectivo' in lbl_l or 'caja' in lbl_l or 'efectivo' in part_l or 'caja' in part_l):
                    return False

                # Si no había target_acc o no coincidió explícitamente:
                # Verificar si se menciona explícitamente a otra caja de efectivo en el texto
                other_cash_mentioned = False
                for other_acc in accounts:
                    if other_acc['id'] != cid and other_acc['tipo'] == 'Efectivo':
                        other_nomb_l = other_acc['nombre'].lower()
                        other_clean = other_nomb_l.replace('caja', '').replace('efectivo', '').strip()
                        if (other_nomb_l in part_l) or (other_acc['id'].lower() in part_l) or (len(other_clean) > 2 and other_clean in part_l):
                            other_cash_mentioned = True
                            break

                if other_cash_mentioned:
                    return False

                nomb_clean = nomb_l.replace('caja', '').replace('efectivo', '').strip()
                if len(nomb_clean) > 2:
                    return nomb_clean in part_l or cid.lower() in part_l

                # Si es la caja principal o de nombre genérico EFECTIVO
                is_primary_cash = (cid == 'CTA-000009' or nomb_l == 'efectivo')
                return is_primary_cash

            elif tipo == 'Billetera':
                if not any(w in lbl_l or w in part_l for w in ['mercado', 'billetera', 'ualá', 'uala', 'personal', 'tarjeta']):
                    return False
                return True

            elif tipo == 'Banco':
                if 'efectivo' in lbl_l or 'caja' in lbl_l:
                    return False
                if not any(w in part_l or w in lbl_l for w in ['transfer', 'banco', 'bancari', 'deposito']):
                    return False

                # Si nombra explícitamente a este banco o su CBU o ID
                nomb_words = [w for w in re.split(r'\s+', nomb_l) if w not in ['banco', 'cta', 'cte', 'caja', 'ahorro', 'de', 'el', 'la', 'y']]
                matches_specific = any(w in part_l for w in nomb_words if len(w) > 2) or (cbu and cbu in part_l) or (cid.lower() in part_l)
                if matches_specific:
                    return True

                # Verificar si menciona a otro banco
                other_bank_mentioned = False
                for other_acc in accounts:
                    if other_acc['id'] != cid and other_acc['tipo'] == 'Banco':
                        other_nomb_l = other_acc['nombre'].lower()
                        other_words = [w for w in re.split(r'\s+', other_nomb_l) if w not in ['banco', 'cta', 'cte', 'caja', 'ahorro', 'de', 'el', 'la', 'y']]
                        if any(w in part_l for w in other_words if len(w) > 2):
                            other_bank_mentioned = True
                            break

                is_primary = (cid == 'CTA-002' or 'galicia' in nomb_l or cid == 'CTA-000006')
                if not other_bank_mentioned:
                    return is_primary

            return False

        matched_amount = 0.0
        chained_parts = self._split_chained_medio_parts(med_orig)
        for ch_part in chained_parts:
            fallback_amt = m_total if len(chained_parts) == 1 else 0.0
            segs = self._parse_medio_segments(ch_part, fallback_total=fallback_amt)
            for seg in segs:
                if seg['is_excedente'] or seg['is_saldo_favor'] or seg['is_retencion'] or seg['is_cheque']:
                    continue
                if matches_acc(seg['label'], seg['raw'], seg['account']):
                    if seg['has_explicit_amount']:
                        matched_amount += seg['amount']
                    else:
                        matched_amount += (seg['amount'] if seg['amount'] > 0 else m_total)
        return matched_amount

    

    def validate_treasury_disponibilidad(self, cuenta_tesoreria, monto_desembolso):
        """Validates if a treasury/cash account has sufficient available funds for an outflow operation.
           Returns (is_valid: bool, available_balance: float, account_name: str, error_msg: str or None)
        """
        try:
            monto_val = float(monto_desembolso or 0.0)
        except (ValueError, TypeError):
            monto_val = 0.0

        if monto_val <= 0.01:
            return True, 0.0, '', None
            
        cuenta_clean = str(cuenta_tesoreria or '').strip()
        if not cuenta_clean or any(k in cuenta_clean.lower() for k in ['saldo a favor', 'cheque de terceros', 'e-cheq']):
            return True, 0.0, cuenta_clean, None

        summary = self.get_tesoreria_summary()
        accounts = summary.get('accounts', [])

        matched_acc = None
        c_lower = cuenta_clean.lower()
        
        # 1. Exact name or ID match
        for acc in accounts:
            acc_name = str(acc.get('nombre') or '').strip().lower()
            if acc_name == c_lower or acc.get('id', '').lower() == c_lower:
                matched_acc = acc
                break

        # 2. Key phrase / substring match
        if not matched_acc:
            for acc in accounts:
                acc_name = str(acc.get('nombre') or '').strip().lower()
                acc_tipo = str(acc.get('tipo') or '').strip().lower()
                if acc_name in c_lower or c_lower in acc_name:
                    matched_acc = acc
                    break
                if ('efectivo' in c_lower or 'caja' in c_lower) and (acc_tipo == 'efectivo' or 'caja' in acc_name):
                    matched_acc = acc
                    break
                elif 'galicia' in c_lower and 'galicia' in acc_name:
                    matched_acc = acc
                    break
                elif 'macro' in c_lower and 'macro' in acc_name:
                    matched_acc = acc
                    break
                elif 'mercado' in c_lower and 'mercado' in acc_name:
                    matched_acc = acc
                    break

        if matched_acc:
            saldo_disp = float(matched_acc.get('saldo_calculado', 0.0))
            acc_name_disp = matched_acc.get('nombre')

            if monto_val > saldo_disp:
                sf_formatted = f"${saldo_disp:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')
                des_formatted = f"${monto_val:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')
                msg = f"Fondos insuficientes en la cuenta '{acc_name_disp}'. Disponibilidad actual: {sf_formatted} | Intentas gastar/pagar: {des_formatted}."
                return False, saldo_disp, acc_name_disp, msg

        return True, 0.0, cuenta_clean, None

    def _egreso_text_matches_account(self, med_text, acc, accounts, allow_cheque_propio=False):
        """Matches a single egreso payment descriptor string against a treasury account."""
        med = str(med_text or '').strip().lower()
        if not med:
            return False
        if any(k in med for k in ['saldo a favor', 'compensaci', 'compensación']):
            return False
        if not allow_cheque_propio and any(k in med for k in ['cheque', 'echeq', 'e-cheq', 'chq']):
            return False

        cid = acc['id']
        nomb = acc['nombre']
        tipo = acc['tipo']
        nomb_l = nomb.lower()
        if nomb_l in med or cid.lower() in med:
            return True
        if tipo == 'Efectivo' and ('efectivo' in med or 'caja' in med):
            return True
        if tipo == 'Billetera' and ('mercado' in med or 'billetera' in med or 'ualá' in med or 'uala' in med or 'personal' in med):
            return True
        if tipo == 'Banco':
            is_primary = (cid == 'CTA-002' or 'galicia' in nomb_l)
            nomb_words = [w for w in re.split(r'\s+', nomb_l) if w not in ['banco', 'cta', 'cte', 'caja', 'ahorro', 'de', 'el', 'la', 'y']]
            matches_specific = any(w in med for w in nomb_words if len(w) > 2) or (acc.get('cbu') and str(acc['cbu']).lower() in med)

            other_bank_mentioned = False
            for other_acc in accounts:
                if other_acc['id'] != cid and other_acc['tipo'] == 'Banco':
                    other_nomb_l = other_acc['nombre'].lower()
                    other_words = [w for w in re.split(r'\s+', other_nomb_l) if w not in ['banco', 'cta', 'cte', 'caja', 'ahorro', 'de', 'el', 'la', 'y']]
                    if any(w in med for w in other_words if len(w) > 2):
                        other_bank_mentioned = True
                        break

            if matches_specific:
                return True
            if is_primary and not other_bank_mentioned and ('banco' in med or 'transfer' in med):
                return True
        return False

    def _extract_egreso_for_account(self, egr, acc, accounts):
        """
        Extracts the exact amount of an egreso attributable to `acc`.
        - Uses structured `pagos_json` when available (splitting multi-method payments accurately and ignoring Cheque / Saldo a Favor tramos).
        - Falls back to legacy `medio_pago` string matching for historical rows.
        """
        pagos = egr.get('pagos_json')
        if isinstance(pagos, str):
            try:
                pagos = json.loads(pagos)
            except Exception:
                pagos = []
        if isinstance(pagos, list) and len(pagos) > 0:
            acc_sum = 0.0
            for tramo in pagos:
                if not isinstance(tramo, dict):
                    continue
                m_tramo = round(self._to_float(tramo.get('monto')), 2)
                if m_tramo <= 0:
                    continue
                medio_t = str(tramo.get('medio') or '').strip().lower()
                cta_t = str(tramo.get('cuenta_tesoreria') or '').strip()
                if tramo.get('cheque_id') or any(k in medio_t for k in ['cheque', 'echeq', 'chq', 'saldo a favor', 'compensaci']):
                    continue
                descriptor = cta_t or medio_t
                if self._egreso_text_matches_account(descriptor, acc, accounts, allow_cheque_propio=False):
                    acc_sum += m_tramo
            return round(acc_sum, 2)

        m = round(self._to_float(egr.get('monto')), 2)
        if m <= 0:
            return 0.0
        is_chqp = bool(egr.get('is_cheque_propio_debitado'))
        if self._egreso_text_matches_account(egr.get('medio'), acc, accounts, allow_cheque_propio=is_chqp):
            return m
        return 0.0

    def get_tesoreria_summary(self):
        """Calculates real-time financial balances and reconciliation state exclusively from Supabase."""
        from sqlalchemy import text
        accounts = []
        _, tes_rows = self.get_sheet_data('TESORERIA')
        for r_idx, r in enumerate(tes_rows, 5):
            cid = str(self._get_row_prop(r, ['ID cuenta', 'ID']) or '').strip()
            if cid.startswith('CTA-'):
                accounts.append({
                    'id': cid,
                    'nombre': str(self._get_row_prop(r, ['Nombre cuenta', 'Nombre']) or ''),
                    'tipo': str(self._get_row_prop(r, ['Tipo']) or 'Banco'),
                    'cbu': str(self._get_row_prop(r, ['Nº Cuenta / CBU / Alias', 'CBU']) or ''),
                    'saldo_inicial': self._to_float(self._get_row_prop(r, ['Saldo inicial'])),
                    'saldo_real': self._to_float(self._get_row_prop(r, ['Saldo real cotejado'])),
                    'fecha_cotejo': str(self._get_row_prop(r, ['Fecha ultimo cotejo']) or '-'),
                    'observaciones': str(self._get_row_prop(r, ['Observaciones']) or ''),
                    'row_idx': r_idx
                })

        # Load Cheques early so receipt-level grouping can use them if needed for verifiable conflict resolution
        _, chq_data = self.get_sheet_data('CHEQUES')

        # Calculate Income by Account / Method (grouped by REC-... so Cobranza Múltiple is counted once per receipt)
        _, ing_data = self.get_sheet_data('INGRESOS')
        _, viajes_tes_data = self.get_sheet_data('VIAJES')
        ing_valid_rows = [
            r for r in (ing_data or [])
            if str(self._get_row_prop(r, ['ID ingreso', 'ID']) or '').strip().startswith('ING-')
        ]
        ingresos_raw, tes_ambiguous = self._group_ingresos_by_recibo(
            ing_valid_rows, chq_rows=chq_data, viajes_rows=viajes_tes_data
        )

        # Calculate Expenses by Account / Method
        egresos_raw = []
        _, egr_data = self.get_sheet_data('EGRESOS')
        for r in egr_data:
            eid = str(self._get_row_prop(r, ['ID egreso', 'ID']) or '').strip()
            if eid.startswith('EGR-'):
                st_p = str(self._get_row_prop(r, ['Estado pago', 'estado_pago']) or '').strip().upper()
                if st_p in ('REVERTIDO', 'ANULADO', 'RECHAZADO'):
                    continue
                monto_pag = self._to_float(self._get_row_prop(r, ['Importe pagado', 'Total']))
                if monto_pag <= 0:
                    continue
                medio = str(self._get_row_prop(r, ['Medio de pago', 'Medio pago', 'Tipo comprobante']) or '').strip()
                prov = str(self._get_row_prop(r, ['Proveedor']) or '')
                cat = str(self._get_row_prop(r, ['Categoría', 'Categoria']) or '')
                egresos_raw.append({
                    'id': eid,
                    'monto': monto_pag,
                    'medio': medio,
                    'proveedor': prov,
                    'categoria': cat,
                    'pagos_json': r.get('pagos_json') or r.get('Pagos JSON'),
                    'is_cheque_propio_debitado': False
                })

        # Calculate Debited Own Checks (Cheques Propios Debitados)
        for r in chq_data:
            cid = str(self._get_row_prop(r, ['ID cheque', 'ID']) or '').strip()
            st = str(self._get_row_prop(r, ['Estado']) or '').strip()
            banco = str(self._get_row_prop(r, ['Banco']) or '').strip()
            monto = self._to_float(self._get_row_prop(r, ['Monto', 'monto', 'Importe', 'Importe / Monto']))
            tipo_prop = str(self._get_row_prop(r, ['Tipo']) or '').strip().lower()

            if (cid.startswith('CHQP-') or tipo_prop == 'propio') and 'debitado' in st.lower() and monto > 0:
                egresos_raw.append({
                    'id': cid,
                    'monto': monto,
                    'medio': f"Cheque Propio - {banco}",
                    'proveedor': str(self._get_row_prop(r, ['Destinatario', 'Proveedor']) or ''),
                    'categoria': 'Cheque Propio Debitado',
                    'pagos_json': None,
                    'is_cheque_propio_debitado': True
                })

        # Calculate Internal Transfers & Third-Party Check Portfolio Totals from Supabase
        transfers_raw = []
        total_cheques_disponibles = 0.0
        total_cheques_ingresados = 0.0
        total_cheques_usados = 0.0

        with self._read_conn() as conn:
            tr_rows = conn.execute(text(
                "SELECT id_movimiento, fecha, cuenta_origen, cuenta_destino, monto, concepto "
                "FROM tesoreria_movimientos WHERE id_movimiento LIKE 'TRF-%'"
            )).fetchall()
            for tr in tr_rows:
                trm = dict(tr._mapping)
                transfers_raw.append({
                    'id': trm.get('id_movimiento'),
                    'fecha': str(trm.get('fecha') or ''),
                    'origen': str(trm.get('cuenta_origen') or ''),
                    'destino': str(trm.get('cuenta_destino') or ''),
                    'monto': self._to_float(trm.get('monto')),
                    'concepto': str(trm.get('concepto') or '')
                })

            chq_agg = conn.execute(text("""
                SELECT
                    COALESCE(SUM(CASE WHEN LOWER(TRIM(estado)) IN ('disponible', 'en cartera') THEN monto ELSE 0 END), 0) AS disp,
                    COALESCE(SUM(monto), 0) AS ing,
                    COALESCE(SUM(CASE WHEN LOWER(TRIM(estado)) NOT IN ('disponible', 'en cartera', 'anulado') THEN monto ELSE 0 END), 0) AS used
                FROM cheques
                WHERE id_cheque NOT LIKE 'CHQP-%'
            """)).first()
            if chq_agg:
                total_cheques_disponibles = float(chq_agg[0] or 0.0)
                total_cheques_ingresados = float(chq_agg[1] or 0.0)
                total_cheques_usados = float(chq_agg[2] or 0.0)

        # Process Each Account
        result_accounts = []
        for acc in accounts:
            cid = acc['id']
            nomb = acc['nombre']
            tipo = acc['tipo']
            s_init = acc['saldo_inicial']

            tot_ing = 0.0
            tot_egr = 0.0
            tot_trf_in = 0.0
            tot_trf_out = 0.0

            if tipo == 'Cheques' or 'cheque' in nomb.lower():
                s_calc = total_cheques_disponibles
                tot_ing = total_cheques_ingresados
                tot_egr = total_cheques_usados
            else:
                for ing in ingresos_raw:
                    tot_ing += self._extract_income_for_account(ing, acc, accounts)

                for egr in egresos_raw:
                    tot_egr += self._extract_egreso_for_account(egr, acc, accounts)

                for trf in transfers_raw:
                    m = trf['monto']
                    orig = trf['origen'].lower()
                    dest = trf['destino'].lower()
                    nomb_l = nomb.lower()

                    if nomb_l in dest or cid.lower() in dest:
                        tot_trf_in += m
                    if nomb_l in orig or cid.lower() in orig:
                        tot_trf_out += m

                s_calc = s_init + tot_ing - tot_egr + tot_trf_in - tot_trf_out

            s_real = acc['saldo_real']
            dif = round(s_real - s_calc, 2) if s_real > 0 else 0.0

            if s_real <= 0:
                estado_conciliacion = 'SIN_COTEJO'
            elif abs(dif) < 0.01:
                estado_conciliacion = 'CONCILIADO'
            else:
                estado_conciliacion = 'PENDIENTE_AJUSTE'

            result_accounts.append({
                'id': cid,
                'nombre': nomb,
                'tipo': tipo,
                'cbu': acc['cbu'],
                'saldo_inicial': s_init,
                'total_ingresos': tot_ing,
                'total_egresos': tot_egr,
                'transferencias_entrantes': tot_trf_in,
                'transferencias_salientes': tot_trf_out,
                'saldo_calculado': round(s_calc, 2),
                'saldo_real': s_real,
                'diferencia': dif,
                'fecha_cotejo': acc['fecha_cotejo'],
                'estado_conciliacion': estado_conciliacion,
                'observaciones': acc['observaciones']
            })

        total_disponible = sum(a['saldo_calculado'] for a in result_accounts)
        total_bancos = sum(a['saldo_calculado'] for a in result_accounts if a['tipo'] == 'Banco')
        total_efectivo = sum(a['saldo_calculado'] for a in result_accounts if a['tipo'] == 'Efectivo')
        total_billeteras = sum(a['saldo_calculado'] for a in result_accounts if a['tipo'] == 'Billetera')
        total_cheques = sum(a['saldo_calculado'] for a in result_accounts if a['tipo'] == 'Cheques' or 'cheque' in a['nombre'].lower())

        return {
            'status': 'success',
            'accounts': result_accounts,
            'totals': {
                'total_disponible': round(total_disponible, 2),
                'total_bancos': round(total_bancos, 2),
                'total_efectivo': round(total_efectivo, 2),
                'total_billeteras': round(total_billeteras, 2),
                'total_cheques': round(total_cheques, 2)
            },
            'ambiguous_recibos': tes_ambiguous
        }

    def get_tesoreria_movimientos_cuenta(self, cuenta_id_or_name, fecha_desde=None, fecha_hasta=None):
        """
        Returns the chronological movement ledger for a single Treasury account in [fecha_desde, fecha_hasta]
        (inclusive on both endpoints), matching the exact attribution rules of `get_tesoreria_summary()`.
        Internal transfers show Salida on origin account and Entrada on destination account.
        """
        from sqlalchemy import text
        target_q = str(cuenta_id_or_name or '').strip()
        if not target_q:
            return {"status": "error", "message": "Debe especificar una cuenta de Tesorería."}

        f_desde = sanitize_date_str(fecha_desde) if fecha_desde else ''
        f_hasta = sanitize_date_str(fecha_hasta) if fecha_hasta else ''

        accounts = []
        _, tes_rows = self.get_sheet_data('TESORERIA')
        for r in tes_rows:
            cid = str(self._get_row_prop(r, ['ID cuenta', 'ID']) or '').strip()
            if cid.startswith('CTA-'):
                accounts.append({
                    'id': cid,
                    'nombre': str(self._get_row_prop(r, ['Nombre cuenta', 'Nombre']) or ''),
                    'tipo': str(self._get_row_prop(r, ['Tipo']) or 'Banco'),
                    'cbu': str(self._get_row_prop(r, ['Nº Cuenta / CBU / Alias', 'CBU']) or ''),
                    'saldo_inicial': self._to_float(self._get_row_prop(r, ['Saldo inicial'])),
                })

        acc = next((a for a in accounts if a['id'].lower() == target_q.lower() or a['nombre'].lower() == target_q.lower()), None)
        if not acc:
            acc = next((a for a in accounts if target_q.lower() in a['nombre'].lower()), None)
        if not acc:
            return {"status": "error", "message": f"Cuenta de Tesorería '{target_q}' no encontrada."}

        def _norm_dt(val):
            s = str(val or '').strip().split('T')[0].split(' ')[0]
            if not s or s == '-':
                return ''
            return sanitize_date_str(s) if ('/' in s or '-' in s) else s

        _, chq_data = self.get_sheet_data('CHEQUES')
        all_movs = []

        is_cheques_acc = (acc['tipo'] == 'Cheques' or 'cheque' in acc['nombre'].lower())
        if is_cheques_acc:
            for c in chq_data:
                cid = str(self._get_row_prop(c, ['ID cheque', 'ID']) or '').strip()
                if cid.startswith('CHQP-'):
                    continue
                monto = round(self._to_float(self._get_row_prop(c, ['Monto', 'monto'])), 2)
                if monto <= 0:
                    continue
                nro = str(self._get_row_prop(c, ['Nº Cheque', 'nro_cheque']) or '').strip()
                banco = str(self._get_row_prop(c, ['Banco']) or '').strip()
                emisor = str(self._get_row_prop(c, ['Cliente / Emisor', 'cliente_emisor']) or '').strip()
                f_ing = _norm_dt(self._get_row_prop(c, ['Fecha ingreso', 'fecha_ingreso']))
                all_movs.append({
                    'fecha': f_ing,
                    'referencia': cid,
                    'concepto': f"Ingreso Cheque N° {nro} ({banco})".strip(),
                    'tipo': 'Entrada',
                    'entrada': monto,
                    'salida': 0.0,
                    'importe': monto,
                    'origen': emisor or 'Cliente',
                    'destino': acc['nombre']
                })
                st = str(self._get_row_prop(c, ['Estado']) or '').strip().lower()
                if st not in ('disponible', 'en cartera', 'anulado'):
                    f_uso = _norm_dt(self._get_row_prop(c, ['Fecha uso', 'fecha_uso'])) or f_ing
                    dest = str(self._get_row_prop(c, ['Destino / Usado en', 'destino_usado_en', 'Endosado / Tenedor']) or st).strip()
                    all_movs.append({
                        'fecha': f_uso,
                        'referencia': cid,
                        'concepto': f"Salida Cheque N° {nro} ({st})",
                        'tipo': 'Salida',
                        'entrada': 0.0,
                        'salida': monto,
                        'importe': monto,
                        'origen': acc['nombre'],
                        'destino': dest
                    })
            base_opening = 0.0
        else:
            # 1. Cobros (INGRESOS grouped by REC)
            _, ing_data = self.get_sheet_data('INGRESOS')
            _, viajes_tes_data = self.get_sheet_data('VIAJES')
            ing_valid_rows = [
                r for r in (ing_data or [])
                if str(self._get_row_prop(r, ['ID ingreso', 'ID']) or '').strip().startswith('ING-')
            ]
            ingresos_raw, _ = self._group_ingresos_by_recibo(
                ing_valid_rows, chq_rows=chq_data, viajes_rows=viajes_tes_data
            )
            for ing in ingresos_raw:
                amt = round(self._extract_income_for_account(ing, acc, accounts), 2)
                if amt <= 0.001:
                    continue
                rec_id = str(ing.get('recibo_id') or '').strip()
                rows_g = ing.get('rows') or []
                first_row = rows_g[0] if rows_g else {}
                f_mov = ''
                if rec_id and first_row:
                    f_mov = _norm_dt(self._extract_fecha_for_recibo(first_row, rec_id))
                if not f_mov:
                    f_mov = _norm_dt(
                        self._get_row_prop(first_row, ['Fecha cobro', 'fecha_cobro', 'Fecha emisión', 'fecha_emision'])
                        if first_row else ''
                    )
                cli = str(self._get_row_prop(first_row, ['Cliente']) or ing.get('cliente') or 'Cliente').strip()
                ref_lbl = rec_id or str(self._get_row_prop(first_row, ['ID ingreso', 'id_ingreso']) or '').strip()
                nro_f = str(self._get_row_prop(first_row, ['Nº factura ARCA', 'nro_factura_arca']) or '').strip()
                con_extra = f" · Fact. {nro_f}" if (nro_f and nro_f != ref_lbl and len(rows_g) == 1) else (f" ({len(rows_g)} facturas)" if len(rows_g) > 1 else "")
                all_movs.append({
                    'fecha': f_mov,
                    'referencia': ref_lbl,
                    'concepto': f"Cobro {cli}{con_extra}".strip(),
                    'tipo': 'Entrada',
                    'entrada': amt,
                    'salida': 0.0,
                    'importe': amt,
                    'origen': cli,
                    'destino': acc['nombre']
                })

            # 2. Egresos (Payments)
            _, egr_data = self.get_sheet_data('EGRESOS')
            for r in egr_data:
                eid = str(self._get_row_prop(r, ['ID egreso', 'ID']) or '').strip()
                if not eid.startswith('EGR-'):
                    continue
                st_p = str(self._get_row_prop(r, ['Estado pago', 'estado_pago']) or '').strip().upper()
                if st_p in ('REVERTIDO', 'ANULADO', 'RECHAZADO'):
                    continue
                monto_pag = self._to_float(self._get_row_prop(r, ['Importe pagado', 'Total']))
                if monto_pag <= 0:
                    continue
                egr_obj = {
                    'id': eid,
                    'monto': monto_pag,
                    'medio': str(self._get_row_prop(r, ['Medio de pago', 'Medio pago', 'Tipo comprobante']) or '').strip(),
                    'pagos_json': r.get('pagos_json') or r.get('Pagos JSON'),
                    'is_cheque_propio_debitado': False
                }
                amt = round(self._extract_egreso_for_account(egr_obj, acc, accounts), 2)
                if amt <= 0.001:
                    continue
                f_mov = _norm_dt(self._get_row_prop(r, ['Fecha pago', 'fecha_pago', 'Fecha comprobante', 'fecha_comprobante']))
                prov = str(self._get_row_prop(r, ['Proveedor']) or self._get_row_prop(r, ['Empleado']) or '').strip()
                cat = str(self._get_row_prop(r, ['Categoría', 'Categoria']) or 'Egreso').strip()
                desc = str(self._get_row_prop(r, ['Descripción', 'descripcion']) or '').strip()
                nro_c = str(self._get_row_prop(r, ['Nº comprobante', 'nro_comprobante']) or '').strip()
                ref_lbl = f"{eid} ({nro_c})" if (nro_c and nro_c != eid) else eid
                all_movs.append({
                    'fecha': f_mov,
                    'referencia': ref_lbl,
                    'concepto': f"{cat} - {desc or prov}".strip(' -'),
                    'tipo': 'Salida',
                    'entrada': 0.0,
                    'salida': amt,
                    'importe': amt,
                    'origen': acc['nombre'],
                    'destino': prov or cat
                })

            # 3. Cheques Propios Debitados
            for r in chq_data:
                cid = str(self._get_row_prop(r, ['ID cheque', 'ID']) or '').strip()
                st = str(self._get_row_prop(r, ['Estado']) or '').strip()
                banco = str(self._get_row_prop(r, ['Banco']) or '').strip()
                monto = round(self._to_float(self._get_row_prop(r, ['Monto', 'monto', 'Importe'])), 2)
                tipo_prop = str(self._get_row_prop(r, ['Tipo']) or '').strip().lower()
                if (cid.startswith('CHQP-') or tipo_prop == 'propio') and 'debitado' in st.lower() and monto > 0:
                    egr_chqp = {'monto': monto, 'medio': f"Cheque Propio - {banco}", 'pagos_json': None, 'is_cheque_propio_debitado': True}
                    amt = round(self._extract_egreso_for_account(egr_chqp, acc, accounts), 2)
                    if amt <= 0.001:
                        continue
                    f_mov = _norm_dt(self._get_row_prop(r, ['Fecha uso', 'fecha_uso', 'Fecha cobro', 'fecha_cobro']))
                    nro = str(self._get_row_prop(r, ['Nº Cheque', 'nro_cheque']) or '').strip()
                    dest = str(self._get_row_prop(r, ['Endosado / Tenedor', 'Destino / Usado en']) or 'Proveedor').strip()
                    all_movs.append({
                        'fecha': f_mov,
                        'referencia': cid,
                        'concepto': f"Débito Cheque Propio N° {nro}".strip(),
                        'tipo': 'Salida',
                        'entrada': 0.0,
                        'salida': amt,
                        'importe': amt,
                        'origen': acc['nombre'],
                        'destino': dest
                    })

            # 4. Transferencias Internas (tesoreria_movimientos)
            with self._read_conn() as conn:
                tr_rows = conn.execute(text(
                    "SELECT id_movimiento, fecha, cuenta_origen, cuenta_destino, monto, concepto "
                    "FROM tesoreria_movimientos WHERE id_movimiento LIKE 'TRF-%' ORDER BY fecha ASC, id_movimiento ASC"
                )).mappings().fetchall()
            nomb_l = acc['nombre'].lower()
            cid_l = acc['id'].lower()
            for tr in tr_rows:
                m_trf = round(self._to_float(tr.get('monto')), 2)
                if m_trf <= 0:
                    continue
                orig_s = str(tr.get('cuenta_origen') or '')
                dest_s = str(tr.get('cuenta_destino') or '')
                f_mov = _norm_dt(tr.get('fecha'))
                tr_id = str(tr.get('id_movimiento') or '')
                conc = str(tr.get('concepto') or 'Transferencia Interna').strip()
                if nomb_l in orig_s.lower() or cid_l in orig_s.lower():
                    all_movs.append({
                        'fecha': f_mov,
                        'referencia': tr_id,
                        'concepto': f"Transferencia Interna (Salida) - {conc}",
                        'tipo': 'Salida',
                        'entrada': 0.0,
                        'salida': m_trf,
                        'importe': m_trf,
                        'origen': orig_s,
                        'destino': dest_s
                    })
                if nomb_l in dest_s.lower() or cid_l in dest_s.lower():
                    all_movs.append({
                        'fecha': f_mov,
                        'referencia': tr_id,
                        'concepto': f"Transferencia Interna (Entrada) - {conc}",
                        'tipo': 'Entrada',
                        'entrada': m_trf,
                        'salida': 0.0,
                        'importe': m_trf,
                        'origen': orig_s,
                        'destino': dest_s
                    })

            base_opening = round(acc['saldo_inicial'], 2)

        all_movs.sort(key=lambda x: (str(x.get('fecha') or ''), str(x.get('referencia') or '')))

        saldo_anterior = base_opening
        movs_periodo = []
        for m in all_movs:
            fm = str(m.get('fecha') or '')
            if f_desde and fm and fm < f_desde:
                saldo_anterior = round(saldo_anterior + m['entrada'] - m['salida'], 2)
                continue
            if f_hasta and fm and fm > f_hasta:
                continue
            if f_desde and not fm:
                continue
            movs_periodo.append(dict(m))

        running = saldo_anterior
        tot_entradas = 0.0
        tot_salidas = 0.0
        for m in movs_periodo:
            tot_entradas = round(tot_entradas + m['entrada'], 2)
            tot_salidas = round(tot_salidas + m['salida'], 2)
            running = round(running + m['entrada'] - m['salida'], 2)
            m['saldo_acumulado'] = running

        return {
            'status': 'success',
            'cuenta': acc,
            'fecha_desde': f_desde,
            'fecha_hasta': f_hasta,
            'saldo_anterior': round(saldo_anterior, 2),
            'total_entradas': round(tot_entradas, 2),
            'total_salidas': round(tot_salidas, 2),
            'saldo_final': round(running, 2),
            'movimientos': movs_periodo
        }

    def _to_dec(self, val):
        """Converts numeric input safely to exact 2-decimal Decimal (ROUND_HALF_UP)."""
        from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
        if val is None or val == '' or val == '-':
            return Decimal('0.00')
        if isinstance(val, Decimal):
            return val.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        try:
            s = str(val).strip()
            if isinstance(val, (int, float)):
                return Decimal(str(val)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            return Decimal(str(self._to_float(s))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError, TypeError):
            return Decimal('0.00')

    def get_compensacion_candidatos(self):
        """Returns ALL clients with pending invoices, ALL suppliers with pending debts, and suggested CUIT/name matches.
        Matching CUIT/name is strictly an automatic suggestion, never a mandatory restriction."""
        from decimal import Decimal
        from sqlalchemy import text
        with self._read_conn() as conn:
            cli_rows = conn.execute(text("SELECT id_cliente, razon_social, cuit_cuil FROM clientes ORDER BY razon_social ASC")).mappings().fetchall()
            prov_rows = conn.execute(text("SELECT id_proveedor, razon_social, nombre_comercial, cuit FROM proveedores ORDER BY razon_social ASC")).mappings().fetchall()
            ing_rows = conn.execute(text("""
                SELECT id_ingreso, fecha_emision, nro_factura_arca, tipo_comprobante, cliente, cuit_cuil,
                       total, importe_cobrado, COALESCE(monto_compensado, 0) AS monto_compensado, saldo, estado_cobro
                FROM ingresos
                WHERE LOWER(TRIM(COALESCE(estado_cobro, ''))) NOT IN ('cobrado', 'anulado', 'anulada')
                  AND LOWER(COALESCE(tipo_comprobante, '')) NOT LIKE '%vuelto%'
                  AND LOWER(COALESCE(tipo_comprobante, '')) NOT LIKE '%entrega cc%'
                  AND LOWER(COALESCE(tipo_comprobante, '')) NOT LIKE '%adelanto%'
                  AND LOWER(COALESCE(tipo_comprobante, '')) NOT LIKE '%seña%'
                ORDER BY fecha_emision ASC, id_ingreso ASC
            """)).mappings().fetchall()
            oc_rows = conn.execute(text("""
                SELECT id_orden, fecha, id_proveedor, proveedor, cuit_proveedor, detalle, tipo_insumo,
                       total, COALESCE(importe_pagado, 0) AS importe_pagado, saldo, importe_pendiente,
                       nro_factura_proveedor, estado
                FROM ordenes_compra
                WHERE COALESCE(importe_pendiente, FALSE) = FALSE
                  AND COALESCE(total, 0) > 0
                  AND LOWER(TRIM(COALESCE(estado, ''))) NOT IN ('pagado', 'pagada', 'anulado', 'anulada', 'cancelado', 'cancelada')
                ORDER BY fecha ASC, id_orden ASC
            """)).mappings().fetchall()
            egr_pend_rows = conn.execute(text("""
                SELECT id_egreso, fecha_comprobante, id_proveedor, proveedor, cuit, descripcion, nro_comprobante,
                       total, COALESCE(importe_pagado, 0) AS importe_pagado, saldo, estado_pago
                FROM egresos
                WHERE LOWER(TRIM(COALESCE(estado_pago, ''))) IN ('pendiente', 'pagado parcial')
                  AND COALESCE(saldo, 0) > 0.01
                ORDER BY fecha_comprobante ASC, id_egreso ASC
            """)).mappings().fetchall()
            comp_agg_rows = conn.execute(text("""
                SELECT tipo_deuda_proveedor, id_deuda_proveedor, COALESCE(SUM(monto), 0) AS comp_sum
                FROM compensaciones_cc
                WHERE COALESCE(estado, 'Activa') = 'Activa'
                GROUP BY tipo_deuda_proveedor, id_deuda_proveedor
            """)).fetchall()

        comp_by_deuda = {
            (str(r[0] or '').strip().upper(), str(r[1] or '').strip().upper()): self._to_dec(r[2])
            for r in comp_agg_rows if r[1]
        }

        norm_cuit = lambda s: re.sub(r'\D', '', str(s or ''))
        cli_meta_by_name = {}
        for c in cli_rows:
            nm = str(c.get('razon_social') or '').strip()
            if nm:
                cli_meta_by_name[nm.lower()] = {
                    'id_cliente': str(c.get('id_cliente') or '').strip(),
                    'cuit_raw': str(c.get('cuit_cuil') or '').strip(),
                    'cuit_norm': norm_cuit(c.get('cuit_cuil'))
                }
        prov_meta_by_name = {}
        prov_meta_by_id = {}
        for p in prov_rows:
            nm = str(p.get('razon_social') or '').strip()
            pid = str(p.get('id_proveedor') or '').strip()
            meta = {
                'id_proveedor': pid,
                'nombre': nm,
                'cuit_raw': str(p.get('cuit') or '').strip(),
                'cuit_norm': norm_cuit(p.get('cuit'))
            }
            if nm:
                prov_meta_by_name[nm.lower()] = meta
            if pid:
                prov_meta_by_id[pid.lower()] = meta

        facturas_by_cli = {}
        for r in ing_rows:
            tot = self._to_dec(r.get('total'))
            cob = self._to_dec(r.get('importe_cobrado'))
            comp = self._to_dec(r.get('monto_compensado'))
            calc_sal = max(Decimal('0.00'), tot - cob - comp)
            sal_raw = r.get('saldo')
            sal = min(calc_sal, max(Decimal('0.00'), self._to_dec(sal_raw))) if sal_raw is not None else calc_sal
            if sal <= Decimal('0.00'):
                continue
            cli = str(r.get('cliente') or '').strip()
            cmeta = cli_meta_by_name.get(cli.lower(), {})
            cuit_display = str(r.get('cuit_cuil') or cmeta.get('cuit_raw') or '').strip()
            facturas_by_cli.setdefault(cli, []).append({
                'id_ingreso': r.get('id_ingreso'),
                'id_cliente': cmeta.get('id_cliente', ''),
                'fecha': str(r.get('fecha_emision') or '')[:10],
                'nro_factura': r.get('nro_factura_arca') or r.get('id_ingreso'),
                'tipo_comprobante': r.get('tipo_comprobante') or '',
                'cliente': cli,
                'cuit': cuit_display,
                'total': float(tot),
                'importe_cobrado': float(cob),
                'monto_compensado': float(comp),
                'saldo': float(sal),
                'estado_cobro': r.get('estado_cobro') or ''
            })

        deudas_by_prov = {}
        for o in oc_rows:
            tot = self._to_dec(o.get('total'))
            pag = self._to_dec(o.get('importe_pagado'))
            calc_sal = max(Decimal('0.00'), tot - pag)
            sal_raw = o.get('saldo')
            sal = min(calc_sal, max(Decimal('0.00'), self._to_dec(sal_raw))) if sal_raw is not None else calc_sal
            if sal <= Decimal('0.00'):
                continue
            prov = str(o.get('proveedor') or '').strip()
            oid = str(o.get('id_orden') or '').strip()
            pmeta = prov_meta_by_id.get(str(o.get('id_proveedor') or '').strip().lower()) or prov_meta_by_name.get(prov.lower(), {})
            comp_oc = comp_by_deuda.get(('ORDEN_COMPRA', oid.upper()), Decimal('0.00'))
            pag_mon = max(Decimal('0.00'), pag - comp_oc)
            cuit_display = str(o.get('cuit_proveedor') or pmeta.get('cuit_raw') or '').strip()
            deudas_by_prov.setdefault(prov, []).append({
                'tipo_deuda': 'ORDEN_COMPRA',
                'id_deuda': oid,
                'id_proveedor': str(o.get('id_proveedor') or pmeta.get('id_proveedor') or '').strip(),
                'fecha': str(o.get('fecha') or '')[:10],
                'proveedor': prov,
                'cuit': cuit_display,
                'concepto': o.get('detalle') or o.get('tipo_insumo') or oid,
                'nro_comprobante': o.get('nro_factura_proveedor') or '',
                'total': float(tot),
                'importe_pagado': float(pag),
                'importe_pagado_monetario': float(pag_mon),
                'monto_compensado': float(comp_oc),
                'saldo': float(sal),
                'estado': o.get('estado') or 'Pendiente'
            })
        for e in egr_pend_rows:
            tot = self._to_dec(e.get('total'))
            pag = self._to_dec(e.get('importe_pagado'))
            sal = max(Decimal('0.00'), self._to_dec(e.get('saldo')))
            if sal <= Decimal('0.00'):
                continue
            prov = str(e.get('proveedor') or '').strip()
            if not prov:
                continue
            eid = str(e.get('id_egreso') or '').strip()
            pmeta = prov_meta_by_id.get(str(e.get('id_proveedor') or '').strip().lower()) or prov_meta_by_name.get(prov.lower(), {})
            comp_e = comp_by_deuda.get(('EGRESO', eid.upper()), Decimal('0.00'))
            cuit_display = str(e.get('cuit') or pmeta.get('cuit_raw') or '').strip()
            deudas_by_prov.setdefault(prov, []).append({
                'tipo_deuda': 'EGRESO',
                'id_deuda': eid,
                'id_proveedor': str(e.get('id_proveedor') or pmeta.get('id_proveedor') or '').strip(),
                'fecha': str(e.get('fecha_comprobante') or '')[:10],
                'proveedor': prov,
                'cuit': cuit_display,
                'concepto': e.get('descripcion') or eid,
                'nro_comprobante': e.get('nro_comprobante') or '',
                'total': float(tot),
                'importe_pagado': float(pag),
                'importe_pagado_monetario': float(pag),
                'monto_compensado': float(comp_e),
                'saldo': float(sal),
                'estado': e.get('estado_pago') or 'Pendiente'
            })

        suggested_pairs = []
        for cli_name, facts in facturas_by_cli.items():
            cmeta = cli_meta_by_name.get(cli_name.lower(), {})
            c_cuit = cmeta.get('cuit_norm') or (norm_cuit(facts[0].get('cuit')) if facts else '')
            for prov_name, debts in deudas_by_prov.items():
                pmeta = prov_meta_by_name.get(prov_name.lower(), {})
                p_cuit = pmeta.get('cuit_norm') or (norm_cuit(debts[0].get('cuit')) if debts else '')
                match_reason = ''
                if c_cuit and len(c_cuit) == 11 and c_cuit == p_cuit:
                    match_reason = f"CUIT coincidente ({c_cuit})"
                elif cli_name.lower() == prov_name.lower():
                    match_reason = "Razón social coincidente"
                if match_reason:
                    suggested_pairs.append({
                        'cliente': cli_name,
                        'proveedor': prov_name,
                        'cuit': c_cuit or p_cuit,
                        'motivo': match_reason
                    })

        return {
            'status': 'success',
            'clientes': [
                {
                    'id_cliente': cli_meta_by_name.get(k.lower(), {}).get('id_cliente', ''),
                    'nombre': k,
                    'cuit': cli_meta_by_name.get(k.lower(), {}).get('cuit_raw') or (v[0].get('cuit', '') if v else ''),
                    'cuit_norm': cli_meta_by_name.get(k.lower(), {}).get('cuit_norm') or norm_cuit(v[0].get('cuit', '') if v else ''),
                    'facturas': v
                }
                for k, v in sorted(facturas_by_cli.items())
            ],
            'proveedores': [
                {
                    'id_proveedor': prov_meta_by_name.get(k.lower(), {}).get('id_proveedor', ''),
                    'nombre': k,
                    'cuit': prov_meta_by_name.get(k.lower(), {}).get('cuit_raw') or (v[0].get('cuit', '') if v else ''),
                    'cuit_norm': prov_meta_by_name.get(k.lower(), {}).get('cuit_norm') or norm_cuit(v[0].get('cuit', '') if v else ''),
                    'deudas': v
                }
                for k, v in sorted(deudas_by_prov.items())
            ],
            'suggested_pairs': suggested_pairs
        }

    def registrar_compensacion_cc(self, payload):
        """
        Compensates a pending supplier debt (ORDEN_COMPRA or pending EGRESO) against a pending client invoice
        atomically in PostgreSQL using exact Decimal arithmetic:
        - Supports same-CUIT and authorized cross-CUIT (different companies/economic group) compensations.
        - When CUITs differ, requires explicit confirmation (`confirmar_distinto_cuit=True`) and mandatory
          observation documenting the agreement.
        - Reduces both pending balances by the exact same amount (capped at min(pend_cli, pend_prov)).
        - Preserves original total/neto/IVA, generates ZERO movement in Tesorería/Cheques, and never mutates master data.
        """
        from decimal import Decimal
        from sqlalchemy import text
        payload = payload or {}
        id_ingreso = str(payload.get('id_ingreso') or '').strip()
        tipo_deuda = str(payload.get('tipo_deuda_proveedor') or 'ORDEN_COMPRA').strip().upper()
        id_deuda = str(payload.get('id_deuda_proveedor') or '').strip()
        monto_raw = payload.get('monto')
        if monto_raw is None or str(monto_raw).strip() == '':
            return {"status": "error", "http_status": 400, "message": "El importe a compensar es obligatorio y debe ser mayor a $0."}
        monto_req = self._to_dec(monto_raw)
        fecha_raw = str(payload.get('fecha') or datetime.now().strftime('%Y-%m-%d')).strip()
        try:
            fecha_val = datetime.strptime(fecha_raw[:10], '%Y-%m-%d').date().isoformat()
        except ValueError:
            return {"status": "error", "http_status": 400, "message": "La fecha efectiva de compensación no es válida (se espera AAAA-MM-DD)."}
        obs_in = str(payload.get('observaciones') or '').strip()
        usuario_resp = str(payload.get('usuario') or 'Sistema').strip() or 'Sistema'
        confirmar_diff_cuit = bool(payload.get('confirmar_distinto_cuit') in (True, 'true', 'True', 1, '1', 'si', 'sí'))

        if not id_ingreso or not id_deuda:
            return {"status": "error", "http_status": 400, "message": "Debe seleccionar la factura de cliente y la deuda de proveedor a compensar."}
        if tipo_deuda not in ('ORDEN_COMPRA', 'EGRESO'):
            return {"status": "error", "http_status": 400, "message": "Tipo de deuda de proveedor inválido."}
        if monto_req <= Decimal('0.00'):
            return {"status": "error", "http_status": 400, "message": "El importe a compensar debe ser mayor a $0."}

        norm_cuit = lambda s: re.sub(r'\D', '', str(s or ''))

        def _tx(conn):
            # 1. Lock invoice first, then supplier debt (deterministic lock order)
            ing = conn.execute(
                text("SELECT * FROM ingresos WHERE id_ingreso = :iid FOR UPDATE"),
                {'iid': id_ingreso}
            ).mappings().fetchone()
            if not ing:
                return {"status": "error", "http_status": 404, "message": f"Factura de cliente {id_ingreso} no encontrada."}

            est_ing_up = str(ing.get('estado_cobro') or '').strip().upper()
            tipo_ing_low = str(ing.get('tipo_comprobante') or '').strip().lower()
            if any(k in tipo_ing_low for k in ('vuelto', 'entrega cc', 'adelanto', 'seña')):
                return {"status": "error", "http_status": 400, "message": f"El comprobante {id_ingreso} ({ing.get('tipo_comprobante')}) no es una factura compensable."}

            tot_cli = self._to_dec(ing.get('total'))
            cob_cli = self._to_dec(ing.get('importe_cobrado'))
            comp_cli = self._to_dec(ing.get('monto_compensado'))
            calc_pend_cli = max(Decimal('0.00'), tot_cli - cob_cli - comp_cli)
            sal_cli_col = ing.get('saldo')
            pend_cli = min(calc_pend_cli, max(Decimal('0.00'), self._to_dec(sal_cli_col))) if sal_cli_col is not None else calc_pend_cli

            if est_ing_up in ('COBRADO', 'ANULADO', 'ANULADA') or pend_cli <= Decimal('0.00'):
                return {"status": "error", "http_status": 400, "message": f"La factura {id_ingreso} no tiene saldo pendiente de cobro (Estado: {ing.get('estado_cobro')})."}

            if tipo_deuda == 'ORDEN_COMPRA':
                deb = conn.execute(
                    text("SELECT * FROM ordenes_compra WHERE id_orden = :oid FOR UPDATE"),
                    {'oid': id_deuda}
                ).mappings().fetchone()
                if not deb:
                    return {"status": "error", "http_status": 404, "message": f"Orden de Compra {id_deuda} no encontrada."}
                est_deb_low = str(deb.get('estado') or '').strip().lower()
                if est_deb_low in ('anulado', 'anulada', 'cancelado', 'cancelada'):
                    return {"status": "error", "http_status": 400, "message": f"La Orden de Compra {id_deuda} está anulada y no puede compensarse."}
                tot_prov = self._to_dec(deb.get('total'))
                if bool(deb.get('importe_pendiente')) or tot_prov <= Decimal('0.00'):
                    return {"status": "error", "http_status": 400, "message": f"La Orden de Compra {id_deuda} no tiene monto confirmado."}
                pag_prov = self._to_dec(deb.get('importe_pagado'))
                calc_pend_prov = max(Decimal('0.00'), tot_prov - pag_prov)
                sal_deb_col = deb.get('saldo')
                pend_prov = min(calc_pend_prov, max(Decimal('0.00'), self._to_dec(sal_deb_col))) if sal_deb_col is not None else calc_pend_prov
                if est_deb_low in ('pagado', 'pagada') or pend_prov <= Decimal('0.00'):
                    return {"status": "error", "http_status": 400, "message": f"La Orden de Compra {id_deuda} ya no tiene saldo pendiente."}
                prov_nombre = str(deb.get('proveedor') or '').strip()
                cuit_prov = str(deb.get('cuit_proveedor') or '').strip()
            else:
                deb = conn.execute(
                    text("SELECT * FROM egresos WHERE id_egreso = :eid FOR UPDATE"),
                    {'eid': id_deuda}
                ).mappings().fetchone()
                if not deb:
                    return {"status": "error", "http_status": 404, "message": f"Egreso {id_deuda} no encontrado."}
                est_deb_low = str(deb.get('estado_pago') or '').strip().lower()
                if est_deb_low in ('anulado', 'anulada', 'revertido', 'rechazado', 'pagado'):
                    return {"status": "error", "http_status": 400, "message": f"El egreso {id_deuda} no está habilitado para compensar (Estado: {deb.get('estado_pago')})."}
                tot_prov = self._to_dec(deb.get('total'))
                pag_prov = self._to_dec(deb.get('importe_pagado'))
                pend_prov = max(Decimal('0.00'), self._to_dec(deb.get('saldo')))
                if pend_prov <= Decimal('0.00'):
                    return {"status": "error", "http_status": 400, "message": f"El egreso {id_deuda} no tiene saldo pendiente."}
                prov_nombre = str(deb.get('proveedor') or '').strip()
                cuit_prov = str(deb.get('cuit') or '').strip()

            cli_nombre = str(ing.get('cliente') or '').strip()
            cuit_cli = str(ing.get('cuit_cuil') or '').strip()
            nro_fact = str(ing.get('nro_factura_arca') or id_ingreso).strip()

            # Resolve master IDs & canonical CUITs without modifying master tables
            cli_row = conn.execute(
                text("SELECT id_cliente, cuit_cuil FROM clientes WHERE LOWER(TRIM(razon_social)) = LOWER(TRIM(:cn)) LIMIT 1"),
                {'cn': cli_nombre}
            ).mappings().fetchone()
            id_cli_comp = str(cli_row.get('id_cliente') or '').strip() if cli_row else ''
            if not cuit_cli and cli_row and cli_row.get('cuit_cuil'):
                cuit_cli = str(cli_row.get('cuit_cuil')).strip()

            id_prov_comp, cuit_prov_res = self._resolve_proveedor_id_in_tx(
                conn, prov_nombre, cuit_prov, explicit_id=deb.get('id_proveedor')
            )
            if not cuit_prov and cuit_prov_res:
                cuit_prov = str(cuit_prov_res).strip()

            # Cross-CUIT detection & authorization enforcement (Section 1)
            cuit_cli_digits = norm_cuit(cuit_cli)
            cuit_prov_digits = norm_cuit(cuit_prov)
            if cuit_cli_digits and cuit_prov_digits:
                is_distinto_cuit = (cuit_cli_digits != cuit_prov_digits)
            else:
                is_distinto_cuit = (cli_nombre.lower() != prov_nombre.lower())

            if is_distinto_cuit:
                if not confirmar_diff_cuit:
                    return {
                        "status": "error",
                        "http_status": 400,
                        "error_code": "CROSS_CUIT_CONFIRMATION_REQUIRED",
                        "message": f"El cliente ({cli_nombre} · CUIT {cuit_cli or 'sin CUIT'}) y el proveedor ({prov_nombre} · CUIT {cuit_prov or 'sin CUIT'}) poseen distinto CUIT. Confirmá expresamente la autorización de compensación entre terceros para continuar."
                    }
                if len(obs_in) < 5:
                    return {
                        "status": "error",
                        "http_status": 400,
                        "error_code": "CROSS_CUIT_OBSERVATION_REQUIRED",
                        "message": "Para compensaciones entre empresas con distinto CUIT es obligatorio ingresar una observación que documente el acuerdo entre las partes."
                    }

            max_comp = min(pend_cli, pend_prov)
            if monto_req > max_comp:
                return {
                    "status": "error",
                    "http_status": 400,
                    "message": f"El importe a compensar (${float(monto_req):,.2f}) supera el máximo compensable (${float(max_comp):,.2f}, menor saldo pendiente entre ambos documentos)."
                }
            monto_eff = monto_req

            new_pend_cli = max(Decimal('0.00'), pend_cli - monto_eff)
            new_pend_prov = max(Decimal('0.00'), pend_prov - monto_eff)

            comp_id = self._db().next_id_in_tx(conn, 'compensaciones_cc', 'COMP', 'id_compensacion')
            cc_id = self._db().next_id_in_tx(conn, 'cuentas_corrientes', 'CC', 'id_movimiento')

            # 1. Update client invoice (reduces saldo & records monto_compensado WITHOUT touching importe_cobrado, total, neto or iva)
            new_est_cli = 'COBRADO' if new_pend_cli <= Decimal('0.00') else 'Cobrado Parcial'
            obs_cli_prev = str(ing.get('observaciones') or '').strip()
            cuit_tag = " [Distinto CUIT autorizado]" if is_distinto_cuit else ""
            obs_cli_note = f"[Compensación {comp_id}: ${float(monto_eff):,.2f} vs {prov_nombre} ({id_deuda}) | Fecha: {fecha_val}{cuit_tag}]"
            obs_cli_new = f"{obs_cli_prev} | {obs_cli_note}".strip(' |')
            conn.execute(text("""
                UPDATE ingresos SET
                    monto_compensado = COALESCE(monto_compensado, 0) + :m,
                    saldo = :new_sal,
                    estado_cobro = :est,
                    observaciones = :obs,
                    updated_at = NOW()
                WHERE id_ingreso = :iid
            """), {
                'm': monto_eff, 'new_sal': new_pend_cli, 'est': new_est_cli,
                'obs': obs_cli_new, 'iid': id_ingreso
            })

            # 2. Insert Client CC movement (referencia_id = comp_id so CC-FACT-<id_ingreso> DEBE is preserved!)
            cc_concepto = f"Compensación {comp_id} · Factura {nro_fact} ({id_ingreso}) con Proveedor {prov_nombre} ({id_deuda}){' [Distinto CUIT]' if is_distinto_cuit else ''}"
            conn.execute(text("""
                INSERT INTO cuentas_corrientes (
                    id_movimiento, fecha, fecha_vencimiento, cliente, cuit,
                    tipo_comprobante, referencia_id, concepto, debe, haber, observaciones, created_at
                ) VALUES (
                    :ccid, CAST(:fecha AS date), CAST(:fecha AS date), :cli, :cuit,
                    'Compensación C/C', :ref_id, :concepto, 0, :haber, :obs, NOW()
                )
            """), {
                'ccid': cc_id, 'fecha': fecha_val, 'cli': cli_nombre, 'cuit': cuit_cli or None,
                'ref_id': comp_id, 'concepto': cc_concepto, 'haber': monto_eff,
                'obs': obs_in or f"Compensación sin movimiento de Tesorería ({id_ingreso} <-> {id_deuda})"
            })

            # 3. Update supplier debt
            if tipo_deuda == 'ORDEN_COMPRA':
                new_pag_prov = pag_prov + monto_eff
                new_est_prov = 'Pagado' if new_pend_prov <= Decimal('0.00') else 'Pagado Parcial'
                obs_oc_prev = str(deb.get('observaciones') or '').strip()
                obs_oc_new = f"{obs_oc_prev} | [Compensación {comp_id}: ${float(monto_eff):,.2f} vs {cli_nombre} ({id_ingreso}){cuit_tag}]".strip(' |')
                conn.execute(text("""
                    UPDATE ordenes_compra SET
                        importe_pagado = :pag,
                        saldo = :sal,
                        estado = :est,
                        fecha_pago = CAST(:fecha AS date),
                        observaciones = :obs,
                        updated_at = NOW()
                    WHERE id_orden = :oid
                """), {
                    'pag': new_pag_prov, 'sal': new_pend_prov, 'est': new_est_prov,
                    'fecha': fecha_val, 'obs': obs_oc_new, 'oid': id_deuda
                })
            else:
                new_est_egr = 'Pagado' if new_pend_prov <= Decimal('0.00') else 'Pagado Parcial'
                obs_e_prev = str(deb.get('observaciones') or '').strip()
                obs_e_new = f"{obs_e_prev} | [Compensación {comp_id}: ${float(monto_eff):,.2f} vs {cli_nombre} ({id_ingreso}){cuit_tag}]".strip(' |')
                conn.execute(text("""
                    UPDATE egresos SET
                        saldo = :sal,
                        estado_pago = :est,
                        observaciones = :obs,
                        updated_at = NOW()
                    WHERE id_egreso = :eid
                """), {'sal': new_pend_prov, 'est': new_est_egr, 'obs': obs_e_new, 'eid': id_deuda})

            # 4. Insert paired audit record in compensaciones_cc with full traceability
            conn.execute(text("""
                INSERT INTO compensaciones_cc (
                    id_compensacion, fecha, id_cliente, cliente, cuit_cliente, id_proveedor, proveedor, cuit_proveedor,
                    id_ingreso, tipo_deuda_proveedor, id_deuda_proveedor, monto,
                    pendiente_cliente_antes, pendiente_cliente_despues,
                    pendiente_proveedor_antes, pendiente_proveedor_despues,
                    id_movimiento_cc, observaciones, usuario, distinto_cuit, estado, created_at
                ) VALUES (
                    :cid, CAST(:fecha AS date), :id_cli, :cli, :cuit_c, :id_prov, :prov, :cuit_p,
                    :iid, :tdeuda, :ideuda, :monto,
                    :pca, :pcd, :ppa, :ppd,
                    :ccid, :obs, :usr, :diff_cuit, 'Activa', NOW()
                )
            """), {
                'cid': comp_id, 'fecha': fecha_val, 'id_cli': id_cli_comp or None, 'cli': cli_nombre,
                'cuit_c': cuit_cli or None, 'id_prov': id_prov_comp or None, 'prov': prov_nombre, 'cuit_p': cuit_prov or None,
                'iid': id_ingreso, 'tdeuda': tipo_deuda, 'ideuda': id_deuda, 'monto': monto_eff,
                'pca': pend_cli, 'pcd': new_pend_cli, 'ppa': pend_prov, 'ppd': new_pend_prov,
                'ccid': cc_id, 'obs': obs_in, 'usr': usuario_resp, 'diff_cuit': is_distinto_cuit
            })

            return {
                "status": "success",
                "id": comp_id,
                "id_movimiento_cc": cc_id,
                "fecha": fecha_val,
                "monto_compensado": float(monto_eff),
                "id_cliente": id_cli_comp,
                "cliente": cli_nombre,
                "cuit_cliente": cuit_cli,
                "id_proveedor": id_prov_comp or '',
                "proveedor": prov_nombre,
                "cuit_proveedor": cuit_prov,
                "distinto_cuit": is_distinto_cuit,
                "usuario": usuario_resp,
                "observaciones": obs_in,
                "id_ingreso": id_ingreso,
                "tipo_deuda_proveedor": tipo_deuda,
                "id_deuda_proveedor": id_deuda,
                "pendiente_cliente_antes": float(pend_cli),
                "pendiente_cliente_despues": float(new_pend_cli),
                "pendiente_proveedor_antes": float(pend_prov),
                "pendiente_proveedor_despues": float(new_pend_prov),
                "message": f"Compensación {comp_id} registrada por ${float(monto_eff):,.2f} sin movimiento en Tesorería."
            }

        return self._run_tx("registrar_compensacion_cc", _tx)

    def get_compensaciones_cc(self, cliente=None, proveedor=None, fecha_desde=None, fecha_hasta=None, estado=None, solo_distinto_cuit=None):
        """Returns full audit history of CC compensations with counterpart details and annulment trace."""
        from sqlalchemy import text
        where = ["1=1"]
        params = {}
        if cliente and str(cliente).strip():
            where.append("LOWER(TRIM(c.cliente)) LIKE :cli")
            params['cli'] = f"%{str(cliente).strip().lower()}%"
        if proveedor and str(proveedor).strip():
            where.append("LOWER(TRIM(c.proveedor)) LIKE :prov")
            params['prov'] = f"%{str(proveedor).strip().lower()}%"
        if fecha_desde and str(fecha_desde).strip():
            where.append("c.fecha >= CAST(:fd AS date)")
            params['fd'] = str(fecha_desde).strip()[:10]
        if fecha_hasta and str(fecha_hasta).strip():
            where.append("c.fecha <= CAST(:fh AS date)")
            params['fh'] = str(fecha_hasta).strip()[:10]
        if estado and str(estado).strip().lower() not in ('', 'todos', 'todas'):
            where.append("LOWER(COALESCE(c.estado, 'Activa')) = :est")
            params['est'] = str(estado).strip().lower()
        if str(solo_distinto_cuit or '').strip().lower() in ('1', 'true', 'si', 'sí'):
            where.append("COALESCE(c.distinto_cuit, FALSE) = TRUE")

        sql = f"""
            SELECT c.id_compensacion, c.fecha, c.id_cliente, c.cliente, c.cuit_cliente,
                   c.id_proveedor, c.proveedor, c.cuit_proveedor,
                   c.id_ingreso, i.nro_factura_arca, c.tipo_deuda_proveedor, c.id_deuda_proveedor,
                   c.monto, c.pendiente_cliente_antes, c.pendiente_cliente_despues,
                   c.pendiente_proveedor_antes, c.pendiente_proveedor_despues,
                   c.id_movimiento_cc, c.observaciones, c.usuario,
                   COALESCE(c.distinto_cuit, FALSE) AS distinto_cuit,
                   COALESCE(c.estado, 'Activa') AS estado,
                   c.fecha_anulacion, c.usuario_anulacion, c.motivo_anulacion,
                   c.id_movimiento_cc_anulacion, c.created_at
            FROM compensaciones_cc c
            LEFT JOIN ingresos i ON i.id_ingreso = c.id_ingreso
            WHERE {' AND '.join(where)}
            ORDER BY c.fecha DESC, c.id_compensacion DESC
        """
        items = []
        tot_activo = 0.0
        with self._read_conn() as conn:
            rows = conn.execute(text(sql), params).mappings().fetchall()
            for r in rows:
                amt = round(float(r['monto'] or 0.0), 2)
                est = str(r['estado'] or 'Activa')
                if est.lower() == 'activa':
                    tot_activo = round(tot_activo + amt, 2)
                items.append({
                    'id_compensacion': r['id_compensacion'],
                    'fecha': str(r['fecha'] or '')[:10],
                    'id_cliente': r['id_cliente'] or '',
                    'cliente': r['cliente'] or '',
                    'cuit_cliente': r['cuit_cliente'] or '',
                    'id_proveedor': r['id_proveedor'] or '',
                    'proveedor': r['proveedor'] or '',
                    'cuit_proveedor': r['cuit_proveedor'] or '',
                    'id_ingreso': r['id_ingreso'] or '',
                    'nro_factura': r['nro_factura_arca'] or r['id_ingreso'] or '',
                    'tipo_deuda_proveedor': r['tipo_deuda_proveedor'] or '',
                    'id_deuda_proveedor': r['id_deuda_proveedor'] or '',
                    'monto': amt,
                    'pendiente_cliente_antes': round(float(r['pendiente_cliente_antes'] or 0.0), 2),
                    'pendiente_cliente_despues': round(float(r['pendiente_cliente_despues'] or 0.0), 2),
                    'pendiente_proveedor_antes': round(float(r['pendiente_proveedor_antes'] or 0.0), 2),
                    'pendiente_proveedor_despues': round(float(r['pendiente_proveedor_despues'] or 0.0), 2),
                    'id_movimiento_cc': r['id_movimiento_cc'] or '',
                    'observaciones': r['observaciones'] or '',
                    'usuario': r['usuario'] or '',
                    'distinto_cuit': bool(r['distinto_cuit']),
                    'estado': est,
                    'fecha_anulacion': str(r['fecha_anulacion'])[:10] if r['fecha_anulacion'] else None,
                    'usuario_anulacion': r['usuario_anulacion'] or '',
                    'motivo_anulacion': r['motivo_anulacion'] or '',
                    'id_movimiento_cc_anulacion': r['id_movimiento_cc_anulacion'] or ''
                })
        return {
            'status': 'success',
            'compensaciones': items,
            'count': len(items),
            'total_activo': tot_activo
        }

    def anular_compensacion_cc(self, comp_id, payload=None):
        """
        Safely annuls an active compensation atomically in PostgreSQL:
        - Locks compensation, client invoice, and supplier debt (FOR UPDATE).
        - Prevents double reversal and validates document integrity/balances.
        - Restores exact compensated amount to both documents WITHOUT generating Tesorería cash movement.
        - Preserves historical trail by inserting a dated counter-entry on `fecha_anulacion` (preserving prior monthly closings).
        """
        from decimal import Decimal
        from sqlalchemy import text
        payload = payload or {}
        cid_clean = str(comp_id or '').strip()
        motivo = str(payload.get('motivo') or payload.get('observaciones') or '').strip()
        usuario_anul = str(payload.get('usuario') or 'Sistema').strip() or 'Sistema'
        f_anul_raw = str(payload.get('fecha_anulacion') or datetime.now().strftime('%Y-%m-%d')).strip()

        if not cid_clean:
            return {"status": "error", "http_status": 400, "message": "ID de compensación requerido."}
        if len(motivo) < 4:
            return {"status": "error", "http_status": 400, "message": "Debe ingresar un motivo de anulación."}
        try:
            f_anul_dt = datetime.strptime(f_anul_raw[:10], '%Y-%m-%d').date()
        except ValueError:
            return {"status": "error", "http_status": 400, "message": "Fecha de anulación inválida (AAAA-MM-DD)."}

        def _tx(conn):
            comp = conn.execute(
                text("SELECT * FROM compensaciones_cc WHERE id_compensacion = :cid FOR UPDATE"),
                {'cid': cid_clean}
            ).mappings().fetchone()
            if not comp:
                return {"status": "error", "http_status": 404, "message": f"Compensación {cid_clean} no encontrada."}

            if str(comp.get('estado') or 'Activa').strip().lower() == 'anulada':
                return {"status": "error", "http_status": 409, "message": f"La compensación {cid_clean} ya fue anulada previamente (el {comp.get('fecha_anulacion')})."}

            comp_fecha = comp.get('fecha')
            if comp_fecha and f_anul_dt < comp_fecha:
                return {
                    "status": "error",
                    "http_status": 400,
                    "message": f"La fecha de anulación ({f_anul_dt.isoformat()}) no puede ser anterior a la fecha de la compensación ({comp_fecha.isoformat()})."
                }

            monto = self._to_dec(comp.get('monto'))
            id_ingreso = str(comp.get('id_ingreso') or '').strip()
            tipo_deuda = str(comp.get('tipo_deuda_proveedor') or 'ORDEN_COMPRA').strip().upper()
            id_deuda = str(comp.get('id_deuda_proveedor') or '').strip()

            ing = conn.execute(
                text("SELECT * FROM ingresos WHERE id_ingreso = :iid FOR UPDATE"),
                {'iid': id_ingreso}
            ).mappings().fetchone()
            if not ing:
                return {"status": "error", "http_status": 409, "message": f"No se puede anular: la factura vinculada {id_ingreso} ya no existe."}
            if str(ing.get('estado_cobro') or '').strip().upper() in ('ANULADO', 'ANULADA'):
                return {"status": "error", "http_status": 409, "message": f"No se puede anular: la factura vinculada {id_ingreso} está anulada."}

            tot_cli = self._to_dec(ing.get('total'))
            cob_cli = self._to_dec(ing.get('importe_cobrado'))
            comp_cli = self._to_dec(ing.get('monto_compensado'))
            if comp_cli + Decimal('0.01') < monto:
                return {"status": "error", "http_status": 409, "message": f"Inconsistencia detectada: la factura {id_ingreso} registra monto compensado (${float(comp_cli):,.2f}) menor al importe a revertir (${float(monto):,.2f})."}

            new_comp_cli = max(Decimal('0.00'), comp_cli - monto)
            new_sal_cli = min(tot_cli, max(Decimal('0.00'), tot_cli - cob_cli - new_comp_cli))
            new_est_cli = 'COBRADO' if new_sal_cli <= Decimal('0.00') else ('Cobrado Parcial' if (cob_cli + new_comp_cli) > Decimal('0.00') else 'Pendiente de Cobro')

            if tipo_deuda == 'ORDEN_COMPRA':
                deb = conn.execute(
                    text("SELECT * FROM ordenes_compra WHERE id_orden = :oid FOR UPDATE"),
                    {'oid': id_deuda}
                ).mappings().fetchone()
                if not deb:
                    return {"status": "error", "http_status": 409, "message": f"No se puede anular: la Orden de Compra vinculada {id_deuda} ya no existe."}
                tot_prov = self._to_dec(deb.get('total'))
                pag_prov = self._to_dec(deb.get('importe_pagado'))
                if pag_prov + Decimal('0.01') < monto:
                    return {"status": "error", "http_status": 409, "message": f"Inconsistencia detectada: la Orden {id_deuda} registra importe pagado (${float(pag_prov):,.2f}) menor al monto a revertir (${float(monto):,.2f})."}
                new_pag_prov = max(Decimal('0.00'), pag_prov - monto)
                new_sal_prov = min(tot_prov, max(Decimal('0.00'), tot_prov - new_pag_prov))
                new_est_prov = 'Pagado' if new_sal_prov <= Decimal('0.00') else ('Pagado Parcial' if new_pag_prov > Decimal('0.00') else 'Pendiente')
            else:
                deb = conn.execute(
                    text("SELECT * FROM egresos WHERE id_egreso = :eid FOR UPDATE"),
                    {'eid': id_deuda}
                ).mappings().fetchone()
                if not deb:
                    return {"status": "error", "http_status": 409, "message": f"No se puede anular: el egreso vinculado {id_deuda} ya no existe."}
                tot_prov = self._to_dec(deb.get('total'))
                pag_prov = self._to_dec(deb.get('importe_pagado'))
                sal_prov_curr = self._to_dec(deb.get('saldo'))
                new_sal_prov = min(tot_prov, sal_prov_curr + monto)
                new_est_prov = 'Pagado' if new_sal_prov <= Decimal('0.00') else ('Pagado Parcial' if pag_prov > Decimal('0.00') else 'Pendiente')

            # 1. Restore client invoice
            obs_ing_new = f"{str(ing.get('observaciones') or '').strip()} | [Anulación {cid_clean}: +${float(monto):,.2f} | Fecha: {f_anul_dt.isoformat()} | Motivo: {motivo}]".strip(' |')
            conn.execute(text("""
                UPDATE ingresos SET
                    monto_compensado = :mcomp,
                    saldo = :sal,
                    estado_cobro = :est,
                    observaciones = :obs,
                    updated_at = NOW()
                WHERE id_ingreso = :iid
            """), {'mcomp': new_comp_cli, 'sal': new_sal_cli, 'est': new_est_cli, 'obs': obs_ing_new, 'iid': id_ingreso})

            # 2. Restore supplier debt
            if tipo_deuda == 'ORDEN_COMPRA':
                obs_oc_new = f"{str(deb.get('observaciones') or '').strip()} | [Anulación {cid_clean}: +${float(monto):,.2f} | Fecha: {f_anul_dt.isoformat()} | Motivo: {motivo}]".strip(' |')
                conn.execute(text("""
                    UPDATE ordenes_compra SET
                        importe_pagado = :pag,
                        saldo = :sal,
                        estado = :est,
                        observaciones = :obs,
                        updated_at = NOW()
                    WHERE id_orden = :oid
                """), {'pag': new_pag_prov, 'sal': new_sal_prov, 'est': new_est_prov, 'obs': obs_oc_new, 'oid': id_deuda})
            else:
                obs_e_new = f"{str(deb.get('observaciones') or '').strip()} | [Anulación {cid_clean}: +${float(monto):,.2f} | Fecha: {f_anul_dt.isoformat()} | Motivo: {motivo}]".strip(' |')
                conn.execute(text("""
                    UPDATE egresos SET
                        saldo = :sal,
                        estado_pago = :est,
                        observaciones = :obs,
                        updated_at = NOW()
                    WHERE id_egreso = :eid
                """), {'sal': new_sal_prov, 'est': new_est_prov, 'obs': obs_e_new, 'eid': id_deuda})

            # 3. Insert dated counter-entry in Client CC (preserves original movement & prior monthly closings!)
            cc_anul_id = self._db().next_id_in_tx(conn, 'cuentas_corrientes', 'CC', 'id_movimiento')
            nro_fact = str(ing.get('nro_factura_arca') or id_ingreso).strip()
            conn.execute(text("""
                INSERT INTO cuentas_corrientes (
                    id_movimiento, fecha, fecha_vencimiento, cliente, cuit,
                    tipo_comprobante, referencia_id, concepto, debe, haber, observaciones, created_at
                ) VALUES (
                    :ccid, CAST(:fecha AS date), CAST(:fecha AS date), :cli, :cuit,
                    'Anulación Compensación C/C', :ref_id, :concepto, :debe, 0, :obs, NOW()
                )
            """), {
                'ccid': cc_anul_id,
                'fecha': f_anul_dt.isoformat(),
                'cli': comp.get('cliente'),
                'cuit': comp.get('cuit_cliente'),
                'ref_id': f"ANUL-{cid_clean}",
                'concepto': f"Anulación {cid_clean} · Restitución Factura {nro_fact} ({id_ingreso}) / {comp.get('proveedor')} ({id_deuda})",
                'debe': monto,
                'obs': f"Motivo: {motivo} (Usuario: {usuario_anul})"
            })

            # 4. Mark compensation row as Anulada (preserving full historical record)
            conn.execute(text("""
                UPDATE compensaciones_cc SET
                    estado = 'Anulada',
                    fecha_anulacion = CAST(:fanul AS date),
                    usuario_anulacion = :uanul,
                    motivo_anulacion = :mot,
                    id_movimiento_cc_anulacion = :ccanul
                WHERE id_compensacion = :cid
            """), {
                'fanul': f_anul_dt.isoformat(),
                'uanul': usuario_anul,
                'mot': motivo,
                'ccanul': cc_anul_id,
                'cid': cid_clean
            })

            return {
                "status": "success",
                "id": cid_clean,
                "estado": "Anulada",
                "fecha_anulacion": f_anul_dt.isoformat(),
                "id_movimiento_cc_anulacion": cc_anul_id,
                "monto_restituido": float(monto),
                "saldo_cliente_restituido": float(new_sal_cli),
                "saldo_proveedor_restituido": float(new_sal_prov),
                "message": f"Compensación {cid_clean} anulada correctamente. Se restituyeron ${float(monto):,.2f} en ambos comprobantes sin mover Tesorería."
            }

        return self._run_tx("anular_compensacion_cc", _tx)

    def get_estado_general_cuentas_corrientes(self):
        """
        Computes consolidated General Account Status for ALL Clients and ALL Suppliers using the exact
        same reconciliation rules as `get_cuenta_corriente_cliente` and `get_proveedor_summary`.
        """
        _, cli_master = self.get_sheet_data('CLIENTES')
        _, prov_master = self.get_sheet_data('PROVEEDORES')
        _, ing_rows = self.get_sheet_data('INGRESOS')
        _, cc_rows = self.get_sheet_data('CUENTAS_CORRIENTES')
        _, viajes_cc_rows = self.get_sheet_data('VIAJES')
        _, pres_rows = self.get_sheet_data('PRESUPUESTOS')
        all_ordenes = self.get_ordenes_compra()
        _, egr_rows = self.get_sheet_data('EGRESOS')

        cli_cuit_by_name = {}
        for c in (cli_master or []):
            nm = str(self._get_row_prop(c, ['Razón social / Nombre', 'razon_social', 'Nombre']) or '').strip()
            cv = str(self._get_row_prop(c, ['CUIT/CUIL', 'cuit_cuil']) or '').strip()
            if nm and cv and cv.lower() not in ('none', 'null', '-', ''):
                cli_cuit_by_name[nm.lower()] = cv

        preloaded_cli = {
            'cc_rows': cc_rows or [],
            'ing_rows': ing_rows or [],
            'viajes_cc_rows': viajes_cc_rows or [],
            'pres_rows': pres_rows or [],
            'viaje_adelantos_cc_map': self._get_viaje_adelantos_map(ing_rows or []),
            'ingreso_to_viaje_cc': self._build_ingreso_to_viaje_map(viajes_cc_rows or []),
            'entrega_cc_ids': self._get_entrega_cc_ids(ing_rows or []),
            'cli_cuit_by_name': cli_cuit_by_name
        }

        # Gather unique client names (master + any referenced in ingresos/cc)
        client_names = {}
        for c in (cli_master or []):
            nm = str(self._get_row_prop(c, ['Razón social / Nombre', 'razon_social', 'Nombre']) or '').strip()
            if nm and nm.lower() not in client_names:
                client_names[nm.lower()] = (nm, str(self._get_row_prop(c, ['CUIT/CUIL', 'cuit_cuil']) or '').strip())
        for r in (ing_rows or []):
            t_comp = str(self._get_row_prop(r, ['Tipo comprobante']) or '').strip().lower()
            if 'vuelto' in t_comp:
                continue
            nm = str(self._get_row_prop(r, ['Cliente']) or '').strip()
            if nm and nm.lower() not in client_names:
                client_names[nm.lower()] = (nm, str(self._get_row_prop(r, ['CUIT/CUIL', 'cuit_cuil']) or '').strip())
        for r in (cc_rows or []):
            nm = str(self._get_row_prop(r, ['Cliente']) or '').strip()
            if nm and nm.lower() not in client_names:
                client_names[nm.lower()] = (nm, str(self._get_row_prop(r, ['CUIT', 'cuit']) or '').strip())

        clientes_out = []
        total_a_cobrar = 0.0
        total_sf_clientes = 0.0
        for _, (cname, cuit_fallback) in sorted(client_names.items(), key=lambda x: x[1][0].lower()):
            cc = self.get_cuenta_corriente_cliente(cname, _preloaded=preloaded_cli)
            sal = round(float(cc.get('saldo_final', 0.0) or 0.0), 2)
            if sal > 0.01:
                estado = 'Pendiente de cobro'
                total_a_cobrar = round(total_a_cobrar + sal, 2)
            elif sal < -0.01:
                estado = 'Saldo a favor cliente'
                total_sf_clientes = round(total_sf_clientes + abs(sal), 2)
            else:
                estado = 'Al día'
            clientes_out.append({
                'nombre': cname,
                'cuit': cc.get('cuit') or cuit_fallback or '-',
                'total_debe': round(float(cc.get('total_debe', 0.0) or 0.0), 2),
                'total_haber': round(float(cc.get('total_haber', 0.0) or 0.0), 2),
                'saldo': sal,
                'estado': estado
            })

        # Build deterministic, zero-duplication supplier attribution index once for all suppliers
        with self._read_conn() as conn:
            comp_rows = conn.execute(text("""
                SELECT id_compensacion, fecha, cliente, id_proveedor, proveedor, cuit_proveedor,
                       id_ingreso, tipo_deuda_proveedor, id_deuda_proveedor, monto, observaciones,
                       COALESCE(estado, 'Activa') AS estado, fecha_anulacion, motivo_anulacion
                FROM compensaciones_cc
                ORDER BY fecha ASC, id_compensacion ASC
            """)).mappings().fetchall()
        attr_idx = self._build_proveedor_attribution_index(prov_master, all_ordenes)
        preloaded_prov = {
            'p_rows': prov_master or [],
            'all_ordenes': all_ordenes or [],
            'e_rows': egr_rows or [],
            'i_rows': ing_rows or [],
            'comp_rows': comp_rows,
            'attr_idx': attr_idx
        }

        # Canonical supplier buckets: master suppliers keyed by ID + non-ambiguous legacy-only names
        canonical_provs = {}
        for m in attr_idx['masters']:
            canonical_provs[f"ID:{m['id_proveedor']}"] = (m['id_proveedor'], m['nombre'], m['cuit'])

        # Collect unattributed ambiguous legacy docs (never duplicated into any master supplier!)
        registros_ambiguos_all = []
        seen_amb_keys = set()
        total_ambiguo_sin_atribuir = 0.0
        unattributed_docs_by_prov_id = {}

        for o in (all_ordenes or []):
            oid = str(o.get('ID orden') or o.get('id') or '').strip()
            attr = attr_idx['oc_attr_by_id'].get(oid.upper()) if oid else None
            if not attr:
                continue
            key = attr.get('key')
            if key and key.startswith('LEGACY:') and key not in canonical_provs:
                canonical_provs[key] = ('', attr.get('nombre') or str(o.get('Proveedor') or '').strip(), str(o.get('CUIT proveedor') or '').strip())
            elif attr.get('ambiguo') and not key:
                amb_k = ('OC', oid)
                if amb_k not in seen_amb_keys:
                    seen_amb_keys.add(amb_k)
                    sal_o = round(self._to_float(o.get('Saldo') if 'Saldo' in o else o.get('Total')), 2)
                    tot_o = round(self._to_float(o.get('Total')), 2)
                    if str(o.get('Estado') or '').strip().lower() != 'pagado' and sal_o > 0.01:
                        total_ambiguo_sin_atribuir = round(total_ambiguo_sin_atribuir + sal_o, 2)
                    cands = attr.get('candidatos') or []
                    for cnd in cands:
                        cid_c = str(cnd.get('id_proveedor') or '').strip()
                        if cid_c:
                            unattributed_docs_by_prov_id.setdefault(cid_c, []).append(oid)
                    registros_ambiguos_all.append({
                        'origen': 'Orden de Compra',
                        'id_doc': oid,
                        'fecha': str(o.get('Fecha') or '')[:10],
                        'nombre_registrado': str(o.get('Proveedor') or ''),
                        'monto': tot_o,
                        'saldo_pendiente': sal_o,
                        'atribuido_id': '',
                        'atribuido_a': 'Sin atribuir (requiere revisión)',
                        'candidatos': cands,
                        'motivo': attr.get('motivo') or ''
                    })

        for e in (egr_rows or []):
            cat = str(self._get_row_prop(e, ['Categoría']) or '').strip().lower()
            if 'sueldo' in cat or 'liquidaci' in cat:
                continue
            eid = str(self._get_row_prop(e, ['ID egreso', 'ID']) or '').strip()
            p_raw = str(self._get_row_prop(e, ['Proveedor']) or '').strip()
            pid_e = str(self._get_row_prop(e, ['ID proveedor', 'id_proveedor']) or '').strip()
            cuit_e = str(self._get_row_prop(e, ['CUIT', 'cuit']) or '').strip()
            det_e = str(self._get_row_prop(e, ['Descripción', 'Detalle']) or '').strip()
            obs_e = str(self._get_row_prop(e, ['Observaciones']) or '').strip()
            linked_ocs = list(attr_idx['egreso_to_oc_ids'].get(eid.upper(), []))
            attr = self._attribute_doc_to_proveedor(
                attr_idx, doc_id_prov=pid_e, doc_prov_name=p_raw, doc_cuit=cuit_e,
                linked_oc_ids=linked_ocs, desc_text=f"{det_e} {obs_e}"
            )
            key = attr.get('key')
            if key and key.startswith('LEGACY:') and key not in canonical_provs:
                canonical_provs[key] = ('', attr.get('nombre') or p_raw, cuit_e)
            elif attr.get('ambiguo') and not key:
                amb_k = ('EGR', eid)
                if amb_k not in seen_amb_keys:
                    seen_amb_keys.add(amb_k)
                    tot_e = round(self._to_float(self._get_row_prop(e, ['Total', 'Importe'])), 2)
                    cands = attr.get('candidatos') or []
                    for cnd in cands:
                        cid_c = str(cnd.get('id_proveedor') or '').strip()
                        if cid_c:
                            unattributed_docs_by_prov_id.setdefault(cid_c, []).append(eid)
                    registros_ambiguos_all.append({
                        'origen': 'Egreso / Pago',
                        'id_doc': eid,
                        'fecha': str(self._get_row_prop(e, ['Fecha comprobante', 'Fecha']) or '')[:10],
                        'nombre_registrado': p_raw,
                        'monto': tot_e,
                        'saldo_pendiente': 0.0,
                        'atribuido_id': '',
                        'atribuido_a': 'Sin atribuir (requiere revisión)',
                        'candidatos': cands,
                        'motivo': attr.get('motivo') or ''
                    })

        provs_out = []
        total_a_pagar = 0.0
        total_sf_provs = 0.0
        for _, (pid_can, pname, cuit_fb) in sorted(canonical_provs.items(), key=lambda x: (x[1][1].lower(), x[1][0])):
            ps = self.get_proveedor_summary(pname, id_proveedor=(pid_can or None), _preloaded=preloaded_prov)
            sal = round(float(ps.get('saldo', 0.0) or 0.0), 2)
            if sal > 0.01:
                estado = 'Pendiente de pago'
                total_a_pagar = round(total_a_pagar + sal, 2)
            elif sal < -0.01:
                estado = 'Saldo a favor empresa'
                total_sf_provs = round(total_sf_provs + abs(sal), 2)
            else:
                estado = 'Al día'
            pinfo = ps.get('proveedor_info') or {}
            amb_p = ps.get('registros_ambiguos') or []
            for ra in amb_p:
                ak = (ra.get('origen'), ra.get('id_doc'))
                if ak not in seen_amb_keys:
                    seen_amb_keys.add(ak)
                    registros_ambiguos_all.append(ra)
            pid_eff = pid_can or pinfo.get('id_proveedor') or ''
            docs_sin_atrib = list(dict.fromkeys(unattributed_docs_by_prov_id.get(pid_eff, [])))
            provs_out.append({
                'id_proveedor': pid_eff,
                'nombre': pname,
                'cuit': pinfo.get('cuit') or cuit_fb or '-',
                'total_comprado': round(float(ps.get('total_comprado', 0.0) or 0.0), 2),
                'total_pagado': round(float(ps.get('total_pagado', 0.0) or 0.0), 2),
                'saldo': sal,
                'estado': estado,
                'requiere_revision': bool(amb_p) or bool(docs_sin_atrib),
                'cant_ambiguos': len(amb_p) + len(docs_sin_atrib),
                'cant_ambiguos_atribuidos': len(amb_p),
                'cant_ambiguos_sin_atribuir': len(docs_sin_atrib),
                'docs_sin_atribuir': docs_sin_atrib
            })

        total_a_pagar_con_amb = round(total_a_pagar + total_ambiguo_sin_atribuir, 2)
        return {
            'status': 'success',
            'fecha_consulta': datetime.now().strftime('%Y-%m-%d'),
            'clientes': clientes_out,
            'proveedores': provs_out,
            'total_a_cobrar_clientes': round(total_a_cobrar, 2),
            'total_saldo_favor_clientes': round(total_sf_clientes, 2),
            'total_a_pagar_proveedores': round(total_a_pagar, 2),
            'total_saldo_favor_proveedores': round(total_sf_provs, 2),
            'registros_ambiguos_proveedores': registros_ambiguos_all,
            'total_ambiguo_sin_atribuir': round(total_ambiguo_sin_atribuir, 2),
            'total_a_pagar_proveedores_con_ambiguos': total_a_pagar_con_amb
        }

    def update_saldos_iniciales_tesoreria(self, saldos_dict):
        """Updates opening initial balances for treasury accounts atomically in Supabase."""
        from sqlalchemy import text

        def _tx(conn):
            for cid, saldo in (saldos_dict or {}).items():
                conn.execute(
                    text("UPDATE tesoreria_cuentas SET saldo_inicial = :saldo WHERE id_cuenta = :cid"),
                    {'saldo': self._to_float(saldo), 'cid': str(cid).strip()}
                )
            return {"status": "success", "message": "Saldos iniciales actualizados correctamente."}

        return self._run_tx('update_saldos_iniciales_tesoreria', _tx)

    def update_saldo_real_tesoreria(self, account_id, saldo_real, fecha_cotejo=None):
        """Updates Home Banking / Cash count real balance atomically in Supabase."""
        from sqlalchemy import text
        f_str = sanitize_date_str(fecha_cotejo or datetime.now().strftime('%Y-%m-%d'))
        saldo_fl = self._to_float(saldo_real)
        aid_clean = str(account_id).strip()

        def _tx(conn):
            res = conn.execute(text("""
                UPDATE tesoreria_cuentas SET
                    saldo_real_cotejado = :saldo,
                    fecha_ultimo_cotejo = CAST(NULLIF(:f_str, '') AS date)
                WHERE id_cuenta = :cid
            """), {'saldo': saldo_fl, 'f_str': f_str, 'cid': aid_clean})
            if res.rowcount == 0:
                return {"status": "error", "message": f"Cuenta {aid_clean} no encontrada."}
            return {"status": "success", "account_id": aid_clean, "saldo_real": saldo_fl}

        return self._run_tx('update_saldo_real_tesoreria', _tx)

    def registrar_transferencia_tesoreria(self, origen, destino, monto, fecha=None, concepto=None, observaciones=None):
        """Registers an internal funds transfer between treasury accounts atomically in Supabase."""
        from sqlalchemy import text
        f_str = sanitize_date_str(fecha or datetime.now().strftime('%Y-%m-%d'))
        monto_fl = self._to_float(monto)
        origen_str = str(origen or 'Caja Chica Efectivo')
        destino_str = str(destino or 'Banco Galicia Cta Cte')
        concepto_str = str(concepto or 'Transferencia Interna / Ajuste de Fondos')
        obs_str = str(observaciones or '')

        def _tx(conn):
            m_id = self._db().next_id_in_tx(conn, 'tesoreria_movimientos', 'TRF', 'id_movimiento')
            conn.execute(text("""
                INSERT INTO tesoreria_movimientos (
                    id_movimiento, fecha, cuenta_origen, cuenta_destino, monto, concepto, observaciones, created_at
                ) VALUES (
                    :mid, CAST(:fecha AS date), :origen, :destino, :monto, :concepto, :obs, NOW()
                )
            """), {
                'mid': m_id,
                'fecha': f_str,
                'origen': origen_str,
                'destino': destino_str,
                'monto': monto_fl,
                'concepto': concepto_str,
                'obs': obs_str
            })
            return {"status": "success", "id": m_id, "monto": monto_fl}

        return self._run_tx('registrar_transferencia_tesoreria', _tx)

    def add_gasto_bancario_tesoreria(self, cuenta_nombre, monto, fecha=None, concepto=None, observaciones=None):
        """Batch/consolidated entry of bank commissions atomically into Supabase EGRESOS."""
        from sqlalchemy import text
        f_str = sanitize_date_str(fecha or datetime.now().strftime('%Y-%m-%d'))
        monto_fl = self._to_float(monto)
        det = concepto or f"Gastos Bancarios y Comisiones Mantenimiento - {cuenta_nombre}"
        obs = observaciones or f"Carga consolidada de comisiones bancarias para {cuenta_nombre}"
        cuenta_str = str(cuenta_nombre or 'Entidad Bancaria')
        medio_str = f"Transferencia - {cuenta_str}"

        def _tx(conn):
            egr_id = self._db().next_id_in_tx(conn, 'egresos', 'EGR', 'id_egreso')
            conn.execute(text("""
                INSERT INTO egresos (
                    id_egreso, fecha_comprobante, tipo_comprobante, nro_comprobante, categoria, subcategoria,
                    proveedor, descripcion, neto, total, estado_pago, importe_pagado, fecha_pago,
                    medio_pago, saldo, observaciones, created_at, updated_at
                ) VALUES (
                    :eid, CAST(:fecha AS date), 'Comprobante Bancario', 'GASTO-BANCARIO', 'Gastos Bancarios', 'Comisiones',
                    :cuenta, :det, :monto, :monto, 'Pagado', :monto, CAST(:fecha AS date),
                    :medio, 0, :obs, NOW(), NOW()
                )
            """), {
                'eid': egr_id,
                'fecha': f_str,
                'cuenta': cuenta_str,
                'det': det,
                'monto': monto_fl,
                'medio': medio_str,
                'obs': obs
            })
            return {"status": "success", "id": egr_id, "monto": monto_fl}

        return self._run_tx('add_gasto_bancario_tesoreria', _tx)

    def add_tesoreria_account(self, nombre, tipo='Banco', cbu='', saldo_inicial=0.0, observaciones=''):
        """Adds a new bank account, cash box, or digital wallet atomically in Supabase."""
        from sqlalchemy import text
        s_init = self._to_float(saldo_inicial)
        nom_str = str(nombre or 'Nueva Cuenta').strip()
        tipo_str = str(tipo or 'Banco').strip()
        cbu_str = str(cbu or '').strip()
        obs_str = str(observaciones or '').strip()

        def _tx(conn):
            acc_id = self._db().next_id_in_tx(conn, 'tesoreria_cuentas', 'CTA', 'id_cuenta')
            conn.execute(text("""
                INSERT INTO tesoreria_cuentas (
                    id_cuenta, nombre_cuenta, tipo, nro_cuenta_cbu_alias, saldo_inicial,
                    saldo_real_cotejado, fecha_ultimo_cotejo, observaciones, created_at
                ) VALUES (
                    :cid, :nombre, :tipo, :cbu, :s_init, 0.0, NULL, :obs, NOW()
                )
            """), {
                'cid': acc_id,
                'nombre': nom_str,
                'tipo': tipo_str,
                'cbu': cbu_str,
                's_init': s_init,
                'obs': obs_str
            })
            return {"status": "success", "id": acc_id, "nombre": nom_str, "saldo_inicial": s_init}

        return self._run_tx('add_tesoreria_account', _tx)

    def delete_tesoreria_account(self, account_id):
        """Deletes a user-created account atomically in Supabase (protects CTA-005 Cartera de Cheques)."""
        from sqlalchemy import text
        aid_clean = str(account_id).strip()
        if aid_clean == 'CTA-005':
            return {"status": "error", "message": "No se puede eliminar la Cartera de Cheques del sistema."}

        def _tx(conn):
            res = conn.execute(text("DELETE FROM tesoreria_cuentas WHERE id_cuenta = :cid"), {'cid': aid_clean})
            if res.rowcount == 0:
                return {"status": "error", "message": f"Cuenta {aid_clean} no encontrada."}
            return {"status": "success", "account_id": aid_clean, "message": "Cuenta eliminada correctamente."}

        return self._run_tx('delete_tesoreria_account', _tx)

    def add_cheque_propio(self, payload):
        """Issues a new own check (Cheque Propio / Chequera) atomically in Supabase."""
        from sqlalchemy import text
        fecha_emision = sanitize_date_str(payload.get('fecha_emision') or payload.get('fecha') or datetime.now().strftime('%Y-%m-%d'))
        fecha_cobro = sanitize_date_str(payload.get('fecha_cobro') or payload.get('vencimiento') or fecha_emision)
        monto_fl = self._to_float(payload.get('monto', 0))
        banco = payload.get('banco', 'Banco Galicia Cta Cte')
        beneficiario = payload.get('beneficiario') or 'En Chequera (Sin Asignar)'
        tipo_chq = payload.get('tipo', 'Cheque Físico')
        nro_chq = payload.get('nro_cheque', '')
        estado = payload.get('estado', 'Disponible')
        concepto = payload.get('concepto', 'Cheque Propio en Chequera')
        obs = payload.get('observaciones', '')
        cuit = payload.get('cuit', '')
        id_egreso = payload.get('id_egreso', '')
        obs_total = f"{concepto} | {obs}".strip(' |')

        def _tx(conn):
            chq_id = self._db().next_id_in_tx(conn, 'cheques', 'CHQP', 'id_cheque')
            conn.execute(text("""
                INSERT INTO cheques (
                    id_cheque, fecha_ingreso, tipo, monto, cliente_emisor, cuit_emisor,
                    banco, nro_cheque, fecha_cobro, endosado_tenedor, estado,
                    destino_usado_en, fecha_uso, id_egreso, id_ingreso_origen, observaciones,
                    created_at, updated_at
                ) VALUES (
                    :id_cheque, CAST(:fecha_ingreso AS date), :tipo, :monto, :cliente_emisor, :cuit_emisor,
                    :banco, :nro_cheque, CAST(:fecha_cobro AS date), :endosado_tenedor, :estado,
                    :destino_usado_en, CAST(:fecha_uso AS date), :id_egreso, :id_ingreso_origen, :observaciones,
                    NOW(), NOW()
                )
            """), {
                "id_cheque": chq_id,
                "fecha_ingreso": fecha_emision,
                "tipo": tipo_chq,
                "monto": monto_fl,
                "cliente_emisor": beneficiario,
                "cuit_emisor": cuit or None,
                "banco": banco,
                "nro_cheque": nro_chq,
                "fecha_cobro": fecha_cobro,
                "endosado_tenedor": beneficiario,
                "estado": estado,
                "destino_usado_en": f"Emisión Propia ({banco})",
                "fecha_uso": fecha_emision,
                "id_egreso": id_egreso or None,
                "id_ingreso_origen": '',
                "observaciones": obs_total
            })
            return {"status": "success", "id": chq_id, "monto": monto_fl, "banco": banco, "estado": estado}

        return self._run_tx('add_cheque_propio', _tx)

    def marcar_cheque_propio_debitado(self, cheque_id, fecha_debito=None):
        """Marks an own check as cleared/debited from bank account atomically in Supabase."""
        from sqlalchemy import text
        cid_clean = str(cheque_id).strip()
        f_str = sanitize_date_str(fecha_debito or datetime.now().strftime('%Y-%m-%d'))

        def _tx(conn):
            res = conn.execute(text("""
                UPDATE cheques
                SET estado = 'Debitado / Pagado',
                    fecha_uso = CAST(:fdeb AS date),
                    observaciones = CASE
                        WHEN observaciones IS NULL OR observaciones = '' THEN :obs_new
                        ELSE observaciones || ' | ' || :obs_new
                    END,
                    updated_at = NOW()
                WHERE TRIM(LOWER(id_cheque)) = TRIM(LOWER(:cid))
            """), {
                "fdeb": f_str,
                "obs_new": f"Debitado en banco ({f_str})",
                "cid": cid_clean
            })
            if res.rowcount == 0:
                return {"status": "error", "message": f"Cheque {cheque_id} no encontrado."}
            return {"status": "success", "id": cid_clean, "estado": "Debitado / Pagado"}

        return self._run_tx('marcar_cheque_propio_debitado', _tx)

    def add_egreso(self, payload):
        """
        Registers an expense (Egreso) atomically in Supabase, supporting:
        - Single or multiple payment methods (`pagos: [{medio, cuenta_tesoreria, cheque_id, monto}]`)
        - Supplier invoice number (`nro_comprobante`, preserving exact format)
        - Paying one or multiple Purchase Orders of the SAME supplier (`ordenes_compra: [{id_orden, monto_aplicado}]`)
        - Cheque endorsements (preventing double-use) and overpayment vueltos.
        """
        from sqlalchemy import text
        payload = payload or {}
        fecha_val = sanitize_date_str(payload.get('fecha') or datetime.now().strftime('%Y-%m-%d'))
        total_val = round(self._to_float(payload.get('total', 0)), 2)

        # Parse multi-OC imputations if provided
        raw_ocs = payload.get('ordenes_compra') or payload.get('ordenes_imputadas') or []
        if isinstance(raw_ocs, str):
            try:
                raw_ocs = json.loads(raw_ocs)
            except Exception:
                raw_ocs = []
        oc_imputations = []
        if isinstance(raw_ocs, list) and len(raw_ocs) > 0:
            seen_oids = set()
            for item in raw_ocs:
                if not isinstance(item, dict):
                    continue
                oid_i = str(item.get('id_orden') or item.get('id') or '').strip()
                m_ap = round(self._to_float(item.get('monto_aplicado') if item.get('monto_aplicado') is not None else item.get('monto')), 2)
                if not oid_i or m_ap <= 0:
                    return {"status": "error", "http_status": 400, "message": "Cada orden de compra seleccionada debe indicar un monto aplicado mayor a $0."}
                if oid_i in seen_oids:
                    return {"status": "error", "http_status": 400, "message": f"La orden de compra {oid_i} está duplicada en el pago."}
                seen_oids.add(oid_i)
                oc_imputations.append({'id_orden': oid_i, 'monto_aplicado': m_ap})
            oc_sum = round(sum(x['monto_aplicado'] for x in oc_imputations), 2)
            if total_val <= 0:
                total_val = oc_sum
            elif abs(oc_sum - total_val) > 0.01:
                return {
                    "status": "error",
                    "http_status": 400,
                    "message": f"La suma aplicada a las órdenes de compra (${oc_sum:,.2f}) debe coincidir con el total del pago (${total_val:,.2f})."
                }

        if total_val <= 0:
            return {"status": "error", "http_status": 400, "message": "El importe total del egreso debe ser mayor a 0."}

        litros_val = payload.get('cantidad_litros', '')
        litros_float_val = None
        if litros_val not in (None, ''):
            try:
                litros_float_val = float(str(litros_val).replace(',', '.'))
                if litros_float_val < 0:
                    return {"status": "error", "http_status": 400, "message": "La cantidad de litros no puede ser un valor negativo."}
            except ValueError:
                litros_float_val = None

        est_pago = str(payload.get('estado_pago') or 'Pagado')
        prov_val = str(payload.get('proveedor') or '').strip()
        nro_comprobante_in = str(payload.get('nro_comprobante') or '').strip()
        tipo_comprobante_in = str(payload.get('tipo_comprobante') or 'Factura / Comprobante').strip()

        # Parse multi-payment methods (`pagos`) vs legacy single-method fields
        raw_pagos = payload.get('pagos')
        if isinstance(raw_pagos, str):
            try:
                raw_pagos = json.loads(raw_pagos)
            except Exception:
                raw_pagos = None

        is_multi_pagos = isinstance(raw_pagos, list) and len(raw_pagos) > 0
        pagos_list = []
        saldo_favor_aplicado = self._to_float(payload.get('saldo_favor_aplicado', 0))

        if is_multi_pagos:
            seen_chqs = set()
            for idx, p in enumerate(raw_pagos, start=1):
                if not isinstance(p, dict):
                    continue
                m_p = round(self._to_float(p.get('monto')), 2)
                if m_p <= 0:
                    return {"status": "error", "http_status": 400, "message": f"El importe del medio de pago #{idx} debe ser mayor a $0."}
                medio_p = str(p.get('medio') or p.get('tipo') or '').strip()
                cta_p = str(p.get('cuenta_tesoreria') or p.get('cuenta') or '').strip()
                chq_p = str(p.get('cheque_id') or '').strip()

                if chq_p:
                    if chq_p.lower() in seen_chqs:
                        return {"status": "error", "http_status": 400, "message": f"El cheque {chq_p} no puede aplicarse más de una vez en el mismo egreso."}
                    seen_chqs.add(chq_p.lower())
                    medio_p = medio_p or 'Cheque'
                elif 'cheque' in medio_p.lower():
                    return {"status": "error", "http_status": 400, "message": f"Debe seleccionar un cheque disponible para el medio de pago #{idx}."}
                elif 'saldo a favor' in medio_p.lower() or 'saldo a favor' in cta_p.lower():
                    medio_p = 'Saldo a Favor C/C'
                    cta_p = 'Saldo a Favor C/C'
                else:
                    if not cta_p:
                        return {"status": "error", "http_status": 400, "message": f"Debe seleccionar la cuenta de Tesorería para el medio de pago #{idx}."}
                    medio_p = medio_p or cta_p

                pagos_list.append({
                    'medio': medio_p,
                    'cuenta_tesoreria': cta_p,
                    'cheque_id': chq_p,
                    'nro_cheque': str(p.get('nro_cheque') or '').strip(),
                    'banco': str(p.get('banco') or '').strip(),
                    'monto': m_p
                })

            if not pagos_list:
                return {"status": "error", "http_status": 400, "message": "Debe ingresar al menos un medio de pago."}

            sum_pagos = round(sum(x['monto'] for x in pagos_list), 2)
            has_any_cheque = any(bool(x['cheque_id']) for x in pagos_list)
            if abs(sum_pagos - total_val) > 0.01:
                if not (has_any_cheque and sum_pagos > total_val):
                    return {
                        "status": "error",
                        "http_status": 400,
                        "message": f"La suma de los medios de pago (${sum_pagos:,.2f}) debe coincidir con el importe del pago (${total_val:,.2f})."
                    }

            # Validate aggregated treasury availability per account
            per_account = {}
            for p in pagos_list:
                if p['cheque_id'] or p['medio'] == 'Saldo a Favor C/C':
                    continue
                cta_key = p['cuenta_tesoreria']
                per_account[cta_key] = round(per_account.get(cta_key, 0.0) + p['monto'], 2)
            for cta_name, req_amt in per_account.items():
                is_valid, disp_amt, acc_name, err_msg = self.validate_treasury_disponibilidad(cta_name, req_amt)
                if not is_valid:
                    return {"status": "error", "http_status": 400, "message": err_msg}

            imp_pagado = total_val if est_pago.lower() == 'pagado' else 0.0
            saldo_rem = 0.0 if est_pago.lower() == 'pagado' else max(0.0, total_val - imp_pagado)
        else:
            cheque_id = str(payload.get('cheque_id') or '').strip()
            cuenta_tes = str(payload.get('cuenta_tesoreria') or payload.get('medio_pago') or 'Efectivo')
            monto_neto_desembolso = self._to_float(payload.get('monto_neto_desembolso', total_val)) if cuenta_tes != 'Saldo a Favor C/C' else 0.0

            if saldo_favor_aplicado > 0:
                imp_pagado = round(monto_neto_desembolso, 2)
                if monto_neto_desembolso == 0:
                    cuenta_tes = 'Saldo a Favor C/C'
                elif 'Saldo a Favor' not in cuenta_tes:
                    cuenta_tes = f"{cuenta_tes} (Neto: ${monto_neto_desembolso:,.2f} | Saldo Favor C/C: ${saldo_favor_aplicado:,.2f})"
            else:
                imp_pagado = total_val if est_pago.lower() == 'pagado' else 0.0

            if imp_pagado > 0 and not cheque_id:
                is_valid, disp_amt, acc_name, err_msg = self.validate_treasury_disponibilidad(cuenta_tes, imp_pagado)
                if not is_valid:
                    return {"status": "error", "http_status": 400, "message": err_msg}

            saldo_rem = 0.0 if est_pago.lower() == 'pagado' else max(0.0, total_val - imp_pagado)

            if cheque_id:
                pagos_list = [{'medio': 'Cheque', 'cuenta_tesoreria': '', 'cheque_id': cheque_id, 'nro_cheque': '', 'banco': '', 'monto': total_val}]
            elif saldo_favor_aplicado > 0:
                if monto_neto_desembolso > 0:
                    raw_cta = str(payload.get('cuenta_tesoreria') or payload.get('medio_pago') or 'Efectivo')
                    pagos_list.append({'medio': raw_cta, 'cuenta_tesoreria': raw_cta, 'cheque_id': '', 'nro_cheque': '', 'banco': '', 'monto': round(monto_neto_desembolso, 2)})
                pagos_list.append({'medio': 'Saldo a Favor C/C', 'cuenta_tesoreria': 'Saldo a Favor C/C', 'cheque_id': '', 'nro_cheque': '', 'banco': '', 'monto': round(saldo_favor_aplicado, 2)})
            elif imp_pagado > 0:
                pagos_list = [{'medio': cuenta_tes, 'cuenta_tesoreria': cuenta_tes, 'cheque_id': '', 'nro_cheque': '', 'banco': '', 'monto': round(imp_pagado, 2)}]

        def _tx(conn):
            new_id = self._db().next_id_in_tx(conn, 'egresos', 'EGR', 'id_egreso')

            # 1. Lock and validate selected OCs in deterministic order (prevent deadlocks)
            oc_updates = []
            oc_invoice_nums = []
            oc_prov_resolved = prov_val
            if oc_imputations:
                sorted_oids = sorted(x['id_orden'] for x in oc_imputations)
                imp_map = {x['id_orden']: x['monto_aplicado'] for x in oc_imputations}
                locked_ocs = conn.execute(
                    text("SELECT * FROM ordenes_compra WHERE id_orden = ANY(:oids) ORDER BY id_orden FOR UPDATE"),
                    {'oids': sorted_oids}
                ).mappings().fetchall()
                locked_by_id = {str(r['id_orden']): dict(r) for r in locked_ocs}

                for oid_chk in sorted_oids:
                    oc_row = locked_by_id.get(oid_chk)
                    if not oc_row:
                        return {"status": "error", "http_status": 400, "message": f"Orden de Compra {oid_chk} no encontrada."}
                    if bool(oc_row.get('importe_pendiente')) or self._to_float(oc_row.get('total')) <= 0.01:
                        return {"status": "error", "http_status": 400, "message": f"La Orden de Compra {oid_chk} no tiene importe confirmado y no puede pagarse."}
                    oc_p = str(oc_row.get('proveedor') or '').strip()
                    if not oc_prov_resolved:
                        oc_prov_resolved = oc_p
                    elif oc_p.lower() != oc_prov_resolved.lower():
                        return {
                            "status": "error",
                            "http_status": 400,
                            "message": f"No se pueden combinar órdenes de compra de proveedores distintos ({oc_prov_resolved} vs {oc_p})."
                        }
                    tot_oc = round(self._to_float(oc_row.get('total')), 2)
                    pag_oc = round(self._to_float(oc_row.get('importe_pagado')), 2)
                    sal_oc = round(max(0.0, tot_oc - pag_oc), 2)
                    if str(oc_row.get('estado') or '').strip().lower() == 'pagado' or sal_oc <= 0.01:
                        return {"status": "error", "http_status": 400, "message": f"La Orden de Compra {oid_chk} ya está completamente pagada."}
                    m_ap = imp_map[oid_chk]
                    if m_ap > sal_oc + 0.01:
                        return {
                            "status": "error",
                            "http_status": 400,
                            "message": f"El importe aplicado a {oid_chk} (${m_ap:,.2f}) supera su saldo pendiente (${sal_oc:,.2f})."
                        }
                    new_pag = round(pag_oc + m_ap, 2)
                    new_sal = round(max(0.0, tot_oc - new_pag), 2)
                    new_st = 'Pagado' if new_sal <= 0.01 else 'Pagado Parcial'
                    oc_updates.append({
                        'id_orden': oid_chk,
                        'monto_aplicado': m_ap,
                        'saldo_anterior': sal_oc,
                        'saldo_restante': new_sal,
                        'importe_pagado_nuevo': new_pag,
                        'estado_nuevo': new_st
                    })
                    nfp = str(oc_row.get('nro_factura_proveedor') or '').strip()
                    if nfp and nfp not in oc_invoice_nums:
                        oc_invoice_nums.append(nfp)

            # 2. Lock and validate all cheques in deterministic order
            chq_ids = sorted(list({p['cheque_id'] for p in pagos_list if p.get('cheque_id')}))
            locked_cheques = {}
            total_cheques_monto = 0.0
            first_nro_cheque = ''
            if chq_ids:
                chq_rows = conn.execute(
                    text("SELECT id_cheque, nro_cheque, banco, monto, estado FROM cheques WHERE id_cheque = ANY(:cids) ORDER BY id_cheque FOR UPDATE"),
                    {'cids': chq_ids}
                ).mappings().fetchall()
                for cr in chq_rows:
                    locked_cheques[str(cr['id_cheque']).strip()] = dict(cr)

                for p in pagos_list:
                    cid = p.get('cheque_id')
                    if not cid:
                        continue
                    crow = locked_cheques.get(cid)
                    if not crow:
                        return {"status": "error", "http_status": 400, "message": f"Cheque {cid} no encontrado."}
                    st_c = str(crow.get('estado') or '').strip().lower()
                    if st_c not in ('disponible', 'en cartera'):
                        return {"status": "error", "http_status": 400, "message": f"El cheque {cid} (N° {crow.get('nro_cheque')}) ya fue utilizado (Estado: {crow.get('estado')})."}
                    c_monto = round(self._to_float(crow.get('monto')), 2)
                    p['nro_cheque'] = str(crow.get('nro_cheque') or '').strip()
                    p['banco'] = str(crow.get('banco') or '').strip()
                    if not is_multi_pagos:
                        p['monto'] = c_monto
                    elif abs(p['monto'] - c_monto) > 0.01:
                        return {
                            "status": "error",
                            "http_status": 400,
                            "message": f"El importe del cheque {cid} (${p['monto']:,.2f}) debe coincidir con su valor real (${c_monto:,.2f})."
                        }
                    total_cheques_monto = round(total_cheques_monto + c_monto, 2)
                    if not first_nro_cheque:
                        first_nro_cheque = p['nro_cheque'] or cid

            # Build readable medio_pago summary
            medio_parts = []
            for p in pagos_list:
                if p.get('cheque_id'):
                    lbl = f"Cheque N° {p['nro_cheque']}" if p.get('nro_cheque') else f"Cheque {p['cheque_id']}"
                elif p.get('medio') == 'Saldo a Favor C/C':
                    lbl = 'Saldo a Favor C/C'
                else:
                    cta_lbl = p.get('cuenta_tesoreria') or p.get('medio') or 'Efectivo'
                    med_lbl = p.get('medio') or ''
                    lbl = f"{med_lbl} - {cta_lbl}" if (med_lbl and med_lbl.lower() not in cta_lbl.lower() and cta_lbl.lower() not in med_lbl.lower()) else cta_lbl
                if len(pagos_list) > 1:
                    medio_parts.append(f"{lbl}: ${p['monto']:,.2f}")
                else:
                    medio_parts.append(lbl)
            medio_final = " | ".join(medio_parts) if medio_parts else (str(payload.get('cuenta_tesoreria') or payload.get('medio_pago') or 'Efectivo'))

            # Reuse supplier invoice number from linked OCs if not manually supplied
            nro_comp_final = nro_comprobante_in or (" / ".join(oc_invoice_nums) if oc_invoice_nums else '')

            desc_raw = str(payload.get('detalle', payload.get('observaciones', '')) or '').strip()
            if oc_updates:
                oc_ids_str = ", ".join(u['id_orden'] for u in oc_updates)
                prefix_oc = f"[ORDEN DE COMPRA {oc_ids_str}]"
                desc_final = f"{prefix_oc} {desc_raw}".strip() if desc_raw else f"{prefix_oc} Pago de órdenes de compra"
                cat_final = payload.get('categoria') or 'Órdenes de Compra'
                subcat_final = payload.get('subcategoria') or 'Órdenes de Compra'
            else:
                desc_final = desc_raw or 'Gasto operativo'
                cat_final = payload.get('categoria', 'Combustible')
                subcat_final = payload.get('subcategoria', '')

            cuit_final = str(payload.get('cuit') or '').strip()
            oc_id_prov_hint = ''
            if oc_updates:
                first_oc_row = conn.execute(
                    text("SELECT id_proveedor FROM ordenes_compra WHERE id_orden = :oid"),
                    {'oid': oc_updates[0]['id_orden']}
                ).fetchone()
                if first_oc_row and first_oc_row[0]:
                    oc_id_prov_hint = str(first_oc_row[0]).strip()
            id_prov_egr, cuit_resolved_egr = self._resolve_proveedor_id_in_tx(
                conn, oc_prov_resolved, cuit_final,
                explicit_id=(payload.get('id_proveedor') or oc_id_prov_hint)
            )
            if not cuit_final and cuit_resolved_egr:
                cuit_final = cuit_resolved_egr

            ordenes_json_str = json.dumps([
                {
                    'id_orden': u['id_orden'],
                    'monto_aplicado': u['monto_aplicado'],
                    'saldo_anterior': u['saldo_anterior'],
                    'saldo_restante': u['saldo_restante']
                } for u in oc_updates
            ], ensure_ascii=False)
            pagos_json_str = json.dumps(pagos_list, ensure_ascii=False)

            conn.execute(text("""
                INSERT INTO egresos (
                    id_egreso, fecha_comprobante, fecha_vencimiento, categoria, subcategoria,
                    id_proveedor, proveedor, cuit, tipo_comprobante, nro_comprobante, unidad,
                    empleado, descripcion, cantidad_litros, neto, iva,
                    total, estado_pago, importe_pagado, fecha_pago, medio_pago,
                    saldo, observaciones, pagos_json, ordenes_imputadas_json,
                    created_at, updated_at
                ) VALUES (
                    :id, CAST(:fecha AS date), CAST(:fecha AS date), :cat, :subcat,
                    :id_prov, :prov, :cuit, :tipo_comp, :nro_comp, :unidad,
                    :emp, :desc, :litros, :neto, :iva,
                    :total, :estado, :pagado, CAST(NULLIF(:fpago, '') AS date), :medio,
                    :saldo, :obs, CAST(:pagos_json AS jsonb), CAST(:ordenes_json AS jsonb),
                    NOW(), NOW()
                )
            """), {
                'id': new_id,
                'fecha': fecha_val,
                'cat': cat_final,
                'subcat': subcat_final,
                'id_prov': id_prov_egr,
                'prov': oc_prov_resolved,
                'cuit': cuit_final,
                'tipo_comp': tipo_comprobante_in,
                'nro_comp': nro_comp_final,
                'unidad': payload.get('unidad', ''),
                'emp': payload.get('empleado', payload.get('chofer', '')),
                'desc': desc_final,
                'litros': litros_float_val,
                'neto': total_val,
                'iva': 0.0,
                'total': total_val,
                'estado': est_pago,
                'pagado': imp_pagado,
                'fpago': fecha_val if imp_pagado > 0 else '',
                'medio': medio_final,
                'saldo': saldo_rem,
                'obs': payload.get('observaciones', ''),
                'pagos_json': pagos_json_str,
                'ordenes_json': ordenes_json_str
            })

            # 3. Update every selected cheque ONCE
            for cid in chq_ids:
                conn.execute(text("""
                    UPDATE cheques SET
                        endosado_tenedor = :prov,
                        estado = 'Entregado Proveedor',
                        destino_usado_en = :dest,
                        fecha_uso = CAST(:fuso AS date),
                        id_egreso = :eid,
                        updated_at = NOW()
                    WHERE id_cheque = :cid
                """), {
                    'prov': oc_prov_resolved,
                    'dest': f"Pago Egreso {new_id} - {oc_prov_resolved}",
                    'fuso': fecha_val,
                    'eid': new_id,
                    'cid': cid
                })

            # 4. Update every selected OC & insert join records
            for u in oc_updates:
                conn.execute(text("""
                    UPDATE ordenes_compra SET
                        importe_pagado = :pag,
                        saldo = :sal,
                        estado = :st,
                        fecha_pago = CAST(:fpago AS date),
                        id_egreso = :eid,
                        nro_factura_proveedor = COALESCE(NULLIF(:nfp, ''), nro_factura_proveedor),
                        updated_at = NOW()
                    WHERE id_orden = :oid
                """), {
                    'pag': u['importe_pagado_nuevo'],
                    'sal': u['saldo_restante'],
                    'st': u['estado_nuevo'],
                    'fpago': fecha_val,
                    'eid': new_id,
                    'nfp': nro_comprobante_in if len(oc_updates) == 1 else '',
                    'oid': u['id_orden']
                })
                conn.execute(text("""
                    INSERT INTO egreso_ordenes_compra (id_egreso, id_orden, monto_aplicado, created_at)
                    VALUES (:eid, :oid, :monto, NOW())
                """), {'eid': new_id, 'oid': u['id_orden'], 'monto': u['monto_aplicado']})

            vuelto_cheque_id = None
            vuelto_ingreso_id = None
            saldo_favor_egr_id = None

            total_tendered = round(sum(p['monto'] for p in pagos_list), 2)
            if chq_ids and total_tendered > total_val + 0.01 and oc_prov_resolved:
                diferencia = round(total_tendered - total_val, 2)
                opcion_sobrepago = str(payload.get('opcion_sobrepago') or payload.get('vuelto_opcion') or 'saldo_favor').lower()
                vuelto_monto = self._to_float(payload.get('vuelto_monto') or diferencia)

                if 'vuelto' in opcion_sobrepago and vuelto_monto > 0:
                    vuelto_cuenta = payload.get('vuelto_cuenta') or 'Caja Chica Efectivo'
                    vuelto_medio = str(payload.get('vuelto_medio') or 'efectivo').lower()

                    if vuelto_medio == 'cheque':
                        vuelto_cheque_id = self._db().next_id_in_tx(conn, 'cheques', 'CHQ', 'id_cheque')
                        v_banco = payload.get('vuelto_chq_banco') or 'A completar'
                        v_nro = payload.get('vuelto_chq_nro') or f"CHQ-{vuelto_monto:.0f}"
                        v_emisor = payload.get('vuelto_chq_emisor') or oc_prov_resolved
                        v_venc = sanitize_date_str(payload.get('vuelto_chq_vencimiento') or fecha_val)

                        conn.execute(text("""
                            INSERT INTO cheques (
                                id_cheque, fecha_ingreso, tipo, monto, cliente_emisor, cuit_emisor,
                                banco, nro_cheque, fecha_cobro, endosado_tenedor, estado,
                                id_ingreso_origen, observaciones, created_at, updated_at
                            ) VALUES (
                                :cid, CAST(:fecha AS date), 'Cheque Físico', :monto, :emisor, :cuit,
                                :banco, :nro, CAST(:venc AS date), 'ECONCATIVO S.A.S.', 'Disponible',
                                :orig, :obs, NOW(), NOW()
                            )
                        """), {
                            'cid': vuelto_cheque_id,
                            'fecha': fecha_val,
                            'monto': vuelto_monto,
                            'emisor': v_emisor,
                            'cuit': cuit_final or None,
                            'banco': v_banco,
                            'nro': v_nro,
                            'venc': v_venc,
                            'orig': new_id,
                            'obs': f"Vuelto de Cheque en Egreso {new_id} ({oc_prov_resolved})"
                        })
                        medio_str = f"Cheque de Terceros N° {v_nro} ({v_banco})"
                    else:
                        medio_str = f"{vuelto_cuenta} (Vuelto)"

                    vuelto_ingreso_id = f"ING-VUELTO-{new_id}"
                    conn.execute(text("""
                        INSERT INTO ingresos (
                            id_ingreso, fecha_emision, tipo_comprobante, cliente, actividad,
                            neto, iva_pct, iva, total, estado_cobro, importe_cobrado, fecha_cobro,
                            medio_cobro, saldo, observaciones, created_at, updated_at
                        ) VALUES (
                            :id, CAST(:fecha AS date), 'Vuelto Proveedor', :prov, 'Vuelto por diferencia de pago con cheque',
                            :neto, 0, 0, :total, 'COBRADO', :cobrado, CAST(:fcobro AS date),
                            :medio, 0.0, :obs, NOW(), NOW()
                        )
                        ON CONFLICT (id_ingreso) DO NOTHING
                    """), {
                        'id': vuelto_ingreso_id,
                        'fecha': fecha_val,
                        'prov': oc_prov_resolved,
                        'neto': vuelto_monto,
                        'total': vuelto_monto,
                        'cobrado': vuelto_monto,
                        'fcobro': fecha_val,
                        'medio': medio_str,
                        'obs': f"Vuelto por diferencia de cheque N° {first_nro_cheque} en Egreso {new_id} (${total_val:,.2f})"
                    })
                else:
                    saldo_favor_egr_id = self._db().next_id_in_tx(conn, 'egresos', 'EGR', 'id_egreso')
                    conn.execute(text("""
                        INSERT INTO egresos (
                            id_egreso, fecha_comprobante, fecha_vencimiento, categoria, subcategoria,
                            proveedor, cuit, tipo_comprobante, nro_comprobante, unidad,
                            empleado, descripcion, cantidad_litros, neto, iva,
                            total, estado_pago, importe_pagado, fecha_pago, medio_pago,
                            saldo, observaciones, created_at, updated_at
                        ) VALUES (
                            :id, CAST(:fecha AS date), CAST(:fecha AS date), :cat, :subcat,
                            :prov, :cuit, :tipo_comp, :nro_comp, '',
                            '', :desc, NULL, :neto, 0.0,
                            :total, 'Pagado', :pagado, CAST(:fecha AS date), :medio,
                            0.0, :obs, NOW(), NOW()
                        )
                    """), {
                        'id': saldo_favor_egr_id,
                        'fecha': fecha_val,
                        'cat': 'Entrega a Cuenta C/C',
                        'subcat': 'Saldo a Favor C/C',
                        'prov': oc_prov_resolved,
                        'cuit': cuit_final,
                        'tipo_comp': 'Comprobante Interno',
                        'nro_comp': f"CC-{new_id}",
                        'desc': f"Saldo a favor C/C generado por diferencia de cheque N° {first_nro_cheque} en Egreso {new_id} (${total_val:,.2f})",
                        'neto': diferencia,
                        'total': diferencia,
                        'pagado': diferencia,
                        'medio': f"Cheque N° {first_nro_cheque} (Diferencia sobrepago)",
                        'obs': f"Diferencia de pago ${total_tendered:,.2f} vs ${total_val:,.2f} egreso."
                    })

            return {
                "status": "success",
                "id": new_id,
                "total": total_val,
                "nro_comprobante": nro_comp_final,
                "pagos": pagos_list,
                "ordenes_actualizadas": oc_updates,
                "vuelto_cheque_id": vuelto_cheque_id,
                "vuelto_ingreso_id": vuelto_ingreso_id,
                "saldo_favor_egreso_id": saldo_favor_egr_id
            }

        return self._run_tx('add_egreso', _tx)

    def get_configuracion(self):
        """Returns key-value dictionary of configuration parameters exclusively from Supabase."""
        with self._read_conn() as conn:
            res = conn.execute(
                text("SELECT clave, valor, categoria FROM configuracion WHERE activo = true ORDER BY CASE WHEN categoria = 'general' THEN 1 ELSE 0 END ASC")
            )
            cfg = {}
            for row in res.fetchall():
                if row[0]:
                    cfg[str(row[0]).strip().lower()] = str(row[1] or '').strip()
            return cfg

    def save_configuracion(self, cfg_data):
        """Saves configuration key-values exclusively to Supabase configuracion table."""
        def _tx(conn):
            for key, value in (cfg_data or {}).items():
                k_clean = str(key).strip().lower()
                val_str = str(value).strip()
                conn.execute(text("DELETE FROM configuracion WHERE LOWER(clave) = :k AND categoria = 'general'"), {'k': k_clean})
                conn.execute(text("""
                    INSERT INTO configuracion (clave, valor, categoria, activo, created_at)
                    VALUES (:k, :v, 'general', true, NOW())
                """), {'k': k_clean, 'v': val_str})
            return {"status": "success", "message": "Configuración guardada exitosamente."}

        return self._run_tx("save_configuracion", _tx)




