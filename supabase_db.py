"""
=============================================================================
MODULO DE ACCESO A BASE DE DATOS SUPABASE / POSTGRESQL (ECONCATIVO)
=============================================================================
Este módulo gestiona la conexión con la base de datos PostgreSQL de Supabase
y proporciona operaciones optimizadas mediante SQLAlchemy y psycopg2.
"""

import os
import json
import time
import uuid
from datetime import datetime, date
from decimal import Decimal
from dotenv import load_dotenv
from sqlalchemy import create_engine, text, event
from sqlalchemy.exc import OperationalError, InterfaceError, DisconnectionError, TimeoutError as SATimeoutError, DBAPIError
from sqlalchemy.pool import QueuePool

load_dotenv()


class DatabaseUnavailableError(RuntimeError):
    """Raised when Supabase/PostgreSQL is not configured, unreachable, or fails before a write."""
    def __init__(self, message="Sin conexión con la base de datos Supabase. La operación no se realizó y no se guardó en archivos locales."):
        super().__init__(message)
        self.error_code = "DB_UNAVAILABLE"


class WriteUnconfirmedError(RuntimeError):
    """Raised when connection drops mid-write/commit and the server cannot confirm whether it persisted."""
    def __init__(self, message=None, operacion=None, idempotency_key=None):
        default_msg = (
            "Se perdió la conexión con la base de datos durante el guardado y no se pudo confirmar el resultado. "
            "Verificá el estado de la operación antes de reintentar para evitar duplicados."
        )
        super().__init__(message or default_msg)
        self.error_code = "WRITE_UNCONFIRMED"
        self.operacion = operacion
        self.idempotency_key = idempotency_key


def is_connection_error(exc):
    """Returns True if an exception indicates a lost/unavailable PostgreSQL connection."""
    if isinstance(exc, (DatabaseUnavailableError, OperationalError, InterfaceError, DisconnectionError, SATimeoutError)):
        return True
    if isinstance(exc, DBAPIError) and getattr(exc, 'connection_invalidated', False):
        return True
    msg = str(exc).lower()
    keywords = (
        'connection refused', 'could not connect', 'server closed the connection',
        'terminating connection', 'connection timed out', 'network is unreachable',
        'ssl connection has been closed', 'connection already closed', 'cursor already closed',
        'broken pipe', 'cannot connect', 'no connection to the server', 'admin shutdown',
        'the database system is shutting down', 'connection reset'
    )
    return any(k in msg for k in keywords)

# Column mapping: Database Table -> { DB Column: Excel/Frontend Header }
TABLE_MAPPINGS = {
    'clientes': {
        'table': 'clientes',
        'pk': 'id_cliente',
        'prefix': 'CLI',
        'headers': ['ID cliente', 'Razón social / Nombre', 'CUIT/CUIL', 'Tipo de cliente', 'Condición IVA', 'Teléfono', 'Correo', 'Domicilio', 'Estado', 'Observaciones'],
        'col_map': {
            'id_cliente': 'ID cliente',
            'razon_social': 'Razón social / Nombre',
            'cuit_cuil': 'CUIT/CUIL',
            'tipo_cliente': 'Tipo de cliente',
            'condicion_iva': 'Condición IVA',
            'telefono': 'Teléfono',
            'correo': 'Correo',
            'domicilio': 'Domicilio',
            'estado': 'Estado',
            'observaciones': 'Observaciones'
        }
    },
    'unidades': {
        'table': 'unidades',
        'pk': 'id_unidad',
        'prefix': 'UNI',
        'headers': ['ID unidad', 'Tipo', 'Descripción', 'Dominio/Patente', 'Marca', 'Modelo', 'Año', 'Estado', 'Seguro vence', 'RTO/ITV vence', 'Enlace documentación', 'Observaciones'],
        'col_map': {
            'id_unidad': 'ID unidad',
            'tipo': 'Tipo',
            'descripcion': 'Descripción',
            'dominio_patente': 'Dominio/Patente',
            'marca': 'Marca',
            'modelo': 'Modelo',
            'anio': 'Año',
            'estado': 'Estado',
            'seguro_vence': 'Seguro vence',
            'rto_itv_vence': 'RTO/ITV vence',
            'enlace_documentacion': 'Enlace documentación',
            'observaciones': 'Observaciones'
        }
    },
    'empleados': {
        'table': 'empleados',
        'pk': 'id_empleado',
        'prefix': 'EMP',
        'headers': [
            'ID empleado', 'Apellido y nombre', 'DNI', 'CUIL', 'Fecha de nacimiento',
            'Estado civil', 'Domicilio real actual', 'Barrio / Zona', 'Localidad',
            'Teléfono', 'Email', 'Contacto de emergencia', 'Vínculo / Parentesco',
            'Domicilio contacto', 'Localidad contacto', 'Teléfono contacto',
            'Entidad bancaria', 'Titularidad cuenta', 'CBU', 'Alias CBU',
            'Fecha inicio actividad', 'Cargo / Puesto', 'Jornada laboral',
            'Modalidad de trabajo', 'Remuneración', 'Modalidad de pago', 'Seguro personal / ART',
            'Tipo de licencia', 'Licencia vence', 'Talle remera',
            'Talle campera / buzo', 'Talle pantalón', 'N° calzado de seguridad',
            'Estado', 'Observaciones', 'Sueldo fijo', 'Porcentaje comisión (%)'
        ],
        'col_map': {
            'id_empleado': 'ID empleado',
            'apellido_nombre': 'Apellido y nombre',
            'dni': 'DNI',
            'cuil': 'CUIL',
            'fecha_nacimiento': 'Fecha de nacimiento',
            'estado_civil': 'Estado civil',
            'domicilio_real_actual': 'Domicilio real actual',
            'barrio_zona': 'Barrio / Zona',
            'localidad': 'Localidad',
            'telefono': 'Teléfono',
            'email': 'Email',
            'contacto_emergencia': 'Contacto de emergencia',
            'vinculo_parentesco': 'Vínculo / Parentesco',
            'domicilio_contacto': 'Domicilio contacto',
            'localidad_contacto': 'Localidad contacto',
            'telefono_contacto': 'Teléfono contacto',
            'banco': 'Entidad bancaria',
            'titular_cuenta': 'Titularidad cuenta',
            'cbu': 'CBU',
            'alias_cbu': 'Alias CBU',
            'fecha_inicio': 'Fecha inicio actividad',
            'puesto': 'Cargo / Puesto',
            'jornada': 'Jornada laboral',
            'modalidad_trabajo': 'Modalidad de trabajo',
            'remuneracion': 'Remuneración',
            'modalidad_pago': 'Modalidad de pago',
            'seguro_art': 'Seguro personal / ART',
            'tipo_licencia': 'Tipo de licencia',
            'licencia_vence': 'Licencia vence',
            'talle_remera': 'Talle remera',
            'talle_campera': 'Talle campera / buzo',
            'talle_pantalon': 'Talle pantalón',
            'calzado': 'N° calzado de seguridad',
            'estado': 'Estado',
            'observaciones': 'Observaciones',
            'sueldo_fijo': 'Sueldo fijo',
            'comision_pct': 'Porcentaje comisión (%)'
        }
    },
    'proveedores': {
        'table': 'proveedores',
        'pk': 'id_proveedor',
        'prefix': 'PROV',
        'headers': ['ID proveedor', 'Razón social', 'Nombre comercial', 'CUIT', 'Rubro', 'Condición IVA', 'Teléfono', 'Correo', 'Condición de pago', 'Saldo inicial', 'Fecha saldo inicial', 'Estado', 'Observaciones', 'CBU / ALIAS'],
        'col_map': {
            'id_proveedor': 'ID proveedor',
            'razon_social': 'Razón social',
            'nombre_comercial': 'Nombre comercial',
            'cuit': 'CUIT',
            'rubro': 'Rubro',
            'condicion_iva': 'Condición IVA',
            'telefono': 'Teléfono',
            'correo': 'Correo',
            'condicion_pago': 'Condición de pago',
            'saldo_inicial': 'Saldo inicial',
            'fecha_saldo_inicial': 'Fecha saldo inicial',
            'estado': 'Estado',
            'observaciones': 'Observaciones',
            'cbu_alias': 'CBU / ALIAS'
        }
    },
    'actividades': {
        'table': 'actividades',
        'pk': 'id_actividad',
        'prefix': 'ACT',
        'headers': ['ID actividad', 'Actividad', 'Descripción', 'Estado'],
        'col_map': {
            'id_actividad': 'ID actividad',
            'actividad': 'Actividad',
            'descripcion': 'Descripción',
            'estado': 'Estado'
        }
    },
    'presupuestos': {
        'table': 'presupuestos',
        'pk': 'id_presupuesto',
        'prefix': 'PRE',
        'headers': ['ID presupuesto', 'Fecha', 'Cliente', 'CUIT', 'Tipo servicio', 'Detalle/Concepto', 'Total', 'IVA %', 'Validez', 'Forma pago', 'Estado', 'ID viaje asociado', 'Observaciones', 'Items JSON'],
        'col_map': {
            'id_presupuesto': 'ID presupuesto',
            'fecha': 'Fecha',
            'cliente': 'Cliente',
            'cuit': 'CUIT',
            'tipo_servicio': 'Tipo servicio',
            'detalle_concepto': 'Detalle/Concepto',
            'total': 'Total',
            'iva_pct': 'IVA %',
            'validez': 'Validez',
            'forma_pago': 'Forma pago',
            'estado': 'Estado',
            'id_viaje_asociado': 'ID viaje asociado',
            'observaciones': 'Observaciones',
            'items_json': 'Items JSON'
        }
    },
    'viajes': {
        'table': 'viajes',
        'pk': 'id_viaje',
        'prefix': 'VIA',
        'headers': ['ID viaje', 'Fecha salida', 'Fecha regreso', 'Chofer', 'Unidad', 'Origen', 'Destino', 'Cliente', 'Actividad', 'Carga', 'Nº remito', 'CPE', 'Km inicial', 'Km final', 'Km recorridos', 'Toneladas', 'Combustible litros', 'Gastos viaje', 'Adelanto', 'Valor servicio', 'Estado facturación', 'ID ingreso/factura', 'Observaciones'],
        'col_map': {
            'id_viaje': 'ID viaje',
            'fecha_salida': 'Fecha salida',
            'fecha_regreso': 'Fecha regreso',
            'chofer': 'Chofer',
            'unidad': 'Unidad',
            'origen': 'Origen',
            'destino': 'Destino',
            'cliente': 'Cliente',
            'actividad': 'Actividad',
            'carga': 'Carga',
            'nro_remito': 'Nº remito',
            'cpe': 'CPE',
            'km_inicial': 'Km inicial',
            'km_final': 'Km final',
            'km_recorridos': 'Km recorridos',
            'toneladas': 'Toneladas',
            'combustible_litros': 'Combustible litros',
            'gastos_viaje': 'Gastos viaje',
            'adelanto': 'Adelanto',
            'valor_servicio': 'Valor servicio',
            'estado_facturacion': 'Estado facturación',
            'id_ingreso_factura': 'ID ingreso/factura',
            'observaciones': 'Observaciones'
        }
    },
    'ingresos': {
        'table': 'ingresos',
        'pk': 'id_ingreso',
        'prefix': 'ING',
        'headers': ['ID ingreso', 'Fecha emisión', 'Tipo comprobante', 'Punto venta', 'Nº factura ARCA', 'Cliente', 'CUIT/CUIL', 'Actividad', 'Chofer', 'Unidad', 'Km', 'Toneladas', 'Neto', 'IVA %', 'IVA', 'Total', 'Estado cobro', 'Importe cobrado', 'Fecha cobro', 'Medio cobro', 'Saldo', 'ID acuerdo', 'Modalidad aplicada', 'Tarifa aplicada', 'Remuneración', 'Estado remuneración', 'Enlace factura', 'Observaciones', 'Items JSON', 'Monto compensado'],
        'col_map': {
            'id_ingreso': 'ID ingreso',
            'fecha_emision': 'Fecha emisión',
            'tipo_comprobante': 'Tipo comprobante',
            'punto_venta': 'Punto venta',
            'nro_factura_arca': 'Nº factura ARCA',
            'cliente': 'Cliente',
            'cuit_cuil': 'CUIT/CUIL',
            'actividad': 'Actividad',
            'chofer': 'Chofer',
            'unidad': 'Unidad',
            'km': 'Km',
            'toneladas': 'Toneladas',
            'neto': 'Neto',
            'iva_pct': 'IVA %',
            'iva': 'IVA',
            'total': 'Total',
            'estado_cobro': 'Estado cobro',
            'importe_cobrado': 'Importe cobrado',
            'fecha_cobro': 'Fecha cobro',
            'medio_cobro': 'Medio cobro',
            'saldo': 'Saldo',
            'id_acuerdo': 'ID acuerdo',
            'modalidad_aplicada': 'Modalidad aplicada',
            'tarifa_aplicada': 'Tarifa aplicada',
            'remuneracion': 'Remuneración',
            'estado_remuneracion': 'Estado remuneración',
            'enlace_factura': 'Enlace factura',
            'observaciones': 'Observaciones',
            'items_json': 'Items JSON',
            'monto_compensado': 'Monto compensado'
        }
    },
    'facturacion': {
        'table': 'ingresos', # Facturación queries the ingresos table
        'pk': 'id_ingreso',
        'prefix': 'ING',
        'headers': ['ID ingreso', 'Fecha emisión', 'Tipo comprobante', 'Punto venta', 'Nº factura ARCA', 'Cliente', 'CUIT/CUIL', 'Actividad', 'Chofer', 'Unidad', 'Km', 'Toneladas', 'Neto', 'IVA %', 'IVA', 'Total', 'Estado cobro', 'Importe cobrado', 'Fecha cobro', 'Medio cobro', 'Saldo', 'ID acuerdo', 'Modalidad aplicada', 'Tarifa aplicada', 'Remuneración', 'Estado remuneración', 'Enlace factura', 'Observaciones', 'Items JSON', 'Monto compensado'],
        'col_map': {
            'id_ingreso': 'ID ingreso',
            'fecha_emision': 'Fecha emisión',
            'tipo_comprobante': 'Tipo comprobante',
            'punto_venta': 'Punto venta',
            'nro_factura_arca': 'Nº factura ARCA',
            'cliente': 'Cliente',
            'cuit_cuil': 'CUIT/CUIL',
            'actividad': 'Actividad',
            'chofer': 'Chofer',
            'unidad': 'Unidad',
            'km': 'Km',
            'toneladas': 'Toneladas',
            'neto': 'Neto',
            'iva_pct': 'IVA %',
            'iva': 'IVA',
            'total': 'Total',
            'estado_cobro': 'Estado cobro',
            'importe_cobrado': 'Importe cobrado',
            'fecha_cobro': 'Fecha cobro',
            'medio_cobro': 'Medio cobro',
            'saldo': 'Saldo',
            'id_acuerdo': 'ID acuerdo',
            'modalidad_aplicada': 'Modalidad aplicada',
            'tarifa_aplicada': 'Tarifa aplicada',
            'remuneracion': 'Remuneración',
            'estado_remuneracion': 'Estado remuneración',
            'enlace_factura': 'Enlace factura',
            'observaciones': 'Observaciones',
            'items_json': 'Items JSON',
            'monto_compensado': 'Monto compensado'
        }
    },
    'egresos': {
        'table': 'egresos',
        'pk': 'id_egreso',
        'prefix': 'EGR',
        'headers': ['ID egreso', 'Fecha comprobante', 'Fecha vencimiento', 'Categoría', 'Subcategoría', 'ID proveedor', 'Proveedor', 'CUIT', 'Tipo comprobante', 'Nº comprobante', 'Unidad', 'Empleado', 'Descripción', 'Cantidad/Litros', 'Neto', 'IVA', 'Total', 'Estado pago', 'Importe pagado', 'Fecha pago', 'Medio pago', 'Saldo', 'Enlace comprobante', 'ID liquidación', 'Observaciones', 'Pagos JSON', 'Órdenes imputadas JSON'],
        'col_map': {
            'id_egreso': 'ID egreso',
            'fecha_comprobante': 'Fecha comprobante',
            'fecha_vencimiento': 'Fecha vencimiento',
            'categoria': 'Categoría',
            'subcategoria': 'Subcategoría',
            'id_proveedor': 'ID proveedor',
            'proveedor': 'Proveedor',
            'cuit': 'CUIT',
            'tipo_comprobante': 'Tipo comprobante',
            'nro_comprobante': 'Nº comprobante',
            'unidad': 'Unidad',
            'empleado': 'Empleado',
            'descripcion': 'Descripción',
            'cantidad_litros': 'Cantidad/Litros',
            'neto': 'Neto',
            'iva': 'IVA',
            'total': 'Total',
            'estado_pago': 'Estado pago',
            'importe_pagado': 'Importe pagado',
            'fecha_pago': 'Fecha pago',
            'medio_pago': 'Medio pago',
            'saldo': 'Saldo',
            'enlace_comprobante': 'Enlace comprobante',
            'id_liquidacion': 'ID liquidación',
            'observaciones': 'Observaciones',
            'pagos_json': 'Pagos JSON',
            'ordenes_imputadas_json': 'Órdenes imputadas JSON'
        }
    },
    'cheques': {
        'table': 'cheques',
        'pk': 'id_cheque',
        'prefix': 'CHQ',
        'headers': ['ID cheque', 'Fecha ingreso', 'Tipo', 'Monto', 'Cliente / Emisor', 'CUIT emisor', 'Banco', 'Nº Cheque', 'Fecha cobro', 'Endosado / Tenedor', 'Estado', 'Destino / Usado en', 'Fecha uso', 'ID egreso', 'ID ingreso origen', 'Observaciones'],
        'col_map': {
            'id_cheque': 'ID cheque',
            'fecha_ingreso': 'Fecha ingreso',
            'tipo': 'Tipo',
            'monto': 'Monto',
            'cliente_emisor': 'Cliente / Emisor',
            'cuit_emisor': 'CUIT emisor',
            'banco': 'Banco',
            'nro_cheque': 'Nº Cheque',
            'fecha_cobro': 'Fecha cobro',
            'endosado_tenedor': 'Endosado / Tenedor',
            'estado': 'Estado',
            'destino_usado_en': 'Destino / Usado en',
            'fecha_uso': 'Fecha uso',
            'id_egreso': 'ID egreso',
            'id_ingreso_origen': 'ID ingreso origen',
            'observaciones': 'Observaciones'
        }
    },
    'ordenes_compra': {
        'table': 'ordenes_compra',
        'pk': 'id_orden',
        'prefix': 'ORD',
        'headers': ['ID orden', 'Fecha', 'ID proveedor', 'Proveedor', 'CUIT proveedor', 'Tipo insumo', 'Unidad', 'Empleado autorizado', 'Detalle', 'Neto', 'IVA %', 'Total', 'Forma pago', 'Estado', 'Fecha pago', 'ID egreso', 'Observaciones', 'Cantidad/Litros', 'ID cheque', 'Nº cheque', 'Importe pagado', 'Saldo', 'Importe pendiente', 'Nº factura proveedor'],
        'col_map': {
            'id_orden': 'ID orden',
            'fecha': 'Fecha',
            'id_proveedor': 'ID proveedor',
            'proveedor': 'Proveedor',
            'cuit_proveedor': 'CUIT proveedor',
            'tipo_insumo': 'Tipo insumo',
            'unidad': 'Unidad',
            'empleado_autorizado': 'Empleado autorizado',
            'detalle': 'Detalle',
            'neto': 'Neto',
            'iva_pct': 'IVA %',
            'total': 'Total',
            'forma_pago': 'Forma pago',
            'estado': 'Estado',
            'fecha_pago': 'Fecha pago',
            'id_egreso': 'ID egreso',
            'observaciones': 'Observaciones',
            'cantidad_litros': 'Cantidad/Litros',
            'id_cheque': 'ID cheque',
            'nro_cheque': 'Nº cheque',
            'importe_pagado': 'Importe pagado',
            'saldo': 'Saldo',
            'importe_pendiente': 'Importe pendiente',
            'nro_factura_proveedor': 'Nº factura proveedor'
        }
    },
    'liquidaciones': {
        'table': 'liquidaciones',
        'pk': 'id_liquidacion',
        'prefix': 'LIQ',
        'headers': ['ID liquidación', 'Fecha confirmación', 'Período quincena', 'ID empleado', 'Empleado', 'Puesto', 'DNI', 'CUIL', 'Entidad bancaria', 'CBU', 'Alias CBU', 'Sueldo fijo base', 'Comisión pct', 'Cant viajes', 'Total comisiones', 'Sueldo final', 'Estado', 'Desglose JSON', 'Tipo liquidación', 'Período clave', 'Fecha desde', 'Fecha hasta'],
        'col_map': {
            'id_liquidacion': 'ID liquidación',
            'fecha_confirmacion': 'Fecha confirmación',
            'periodo_quincena': 'Período quincena',
            'id_empleado': 'ID empleado',
            'empleado': 'Empleado',
            'puesto': 'Puesto',
            'dni': 'DNI',
            'cuil': 'CUIL',
            'entidad_bancaria': 'Entidad bancaria',
            'cbu': 'CBU',
            'alias_cbu': 'Alias CBU',
            'sueldo_fijo_base': 'Sueldo fijo base',
            'comision_pct': 'Comisión pct',
            'cant_viajes': 'Cant viajes',
            'total_comisiones': 'Total comisiones',
            'sueldo_final': 'Sueldo final',
            'estado': 'Estado',
            'desglose_json': 'Desglose JSON',
            'tipo_liquidacion': 'Tipo liquidación',
            'periodo_clave': 'Período clave',
            'fecha_desde': 'Fecha desde',
            'fecha_hasta': 'Fecha hasta'
        }
    },
    'cuentas_corrientes': {
        'table': 'cuentas_corrientes',
        'pk': 'id_movimiento',
        'prefix': 'CC',
        'headers': ['ID movimiento', 'Fecha', 'Fecha vencimiento', 'Cliente', 'CUIT', 'Tipo comprobante', 'Referencia ID', 'Concepto', 'Debe', 'Haber', 'Observaciones'],
        'col_map': {
            'id_movimiento': 'ID movimiento',
            'fecha': 'Fecha',
            'fecha_vencimiento': 'Fecha vencimiento',
            'cliente': 'Cliente',
            'cuit': 'CUIT',
            'tipo_comprobante': 'Tipo comprobante',
            'referencia_id': 'Referencia ID',
            'concepto': 'Concepto',
            'debe': 'Debe',
            'haber': 'Haber',
            'observaciones': 'Observaciones'
        }
    },
    'novedades_personal': {
        'table': 'novedades_personal',
        'pk': 'id_novedad',
        'prefix': 'NOV',
        'headers': ['ID novedad', 'Fecha', 'ID empleado', 'Empleado', 'Tipo', 'Concepto', 'Monto', 'Medio pago', 'ID cheque', 'Nº cheque', 'ID liquidacion', 'Estado', 'Observaciones'],
        'col_map': {
            'id_novedad': 'ID novedad',
            'fecha': 'Fecha',
            'id_empleado': 'ID empleado',
            'empleado': 'Empleado',
            'tipo': 'Tipo',
            'concepto': 'Concepto',
            'monto': 'Monto',
            'medio_pago': 'Medio pago',
            'id_cheque': 'ID cheque',
            'nro_cheque': 'Nº cheque',
            'id_liquidacion': 'ID liquidacion',
            'estado': 'Estado',
            'observaciones': 'Observaciones'
        }
    },
    'tesoreria': {
        'table': 'tesoreria_cuentas',
        'pk': 'id_cuenta',
        'prefix': 'CTA',
        'headers': ['ID cuenta', 'Nombre cuenta', 'Tipo', 'Nº Cuenta / CBU / Alias', 'Saldo inicial', 'Saldo real cotejado', 'Fecha ultimo cotejo', 'Observaciones'],
        'col_map': {
            'id_cuenta': 'ID cuenta',
            'nombre_cuenta': 'Nombre cuenta',
            'tipo': 'Tipo',
            'nro_cuenta_cbu_alias': 'Nº Cuenta / CBU / Alias',
            'saldo_inicial': 'Saldo inicial',
            'saldo_real_cotejado': 'Saldo real cotejado',
            'fecha_ultimo_cotejo': 'Fecha ultimo cotejo',
            'observaciones': 'Observaciones'
        }
    },
    'movimientos_tesoreria': {
        'table': 'tesoreria_movimientos',
        'pk': 'id_movimiento',
        'prefix': 'TRF',
        'headers': ['ID movimiento', 'Fecha', 'Cuenta origen', 'Cuenta destino', 'Monto', 'Concepto', 'Observaciones'],
        'col_map': {
            'id_movimiento': 'ID movimiento',
            'fecha': 'Fecha',
            'cuenta_origen': 'Cuenta origen',
            'cuenta_destino': 'Cuenta destino',
            'monto': 'Monto',
            'concepto': 'Concepto',
            'observaciones': 'Observaciones'
        }
    },
    'remuneraciones': {
        'table': 'remuneraciones',
        'pk': 'id_remuneracion',
        'prefix': 'REM',
        'headers': ['ID remuneración', 'ID ingreso', 'Fecha factura', 'Empleado', 'Actividad', 'Nº factura', 'Neto factura', 'ID acuerdo', 'Modalidad', 'Base cálculo', 'Tarifa', 'Importe remuneración', 'Frecuencia', 'Período sugerido', 'Estado', 'ID liquidación', 'Fecha pago', 'Observaciones'],
        'col_map': {
            'id_remuneracion': 'ID remuneración',
            'id_ingreso': 'ID ingreso',
            'fecha_factura': 'Fecha factura',
            'empleado': 'Empleado',
            'actividad': 'Actividad',
            'nro_factura': 'Nº factura',
            'neto_factura': 'Neto factura',
            'id_acuerdo': 'ID acuerdo',
            'modalidad': 'Modalidad',
            'base_calculo': 'Base cálculo',
            'tarifa': 'Tarifa',
            'importe_remuneracion': 'Importe remuneración',
            'frecuencia': 'Frecuencia',
            'periodo_sugerido': 'Período sugerido',
            'estado': 'Estado',
            'id_liquidacion': 'ID liquidación',
            'fecha_pago': 'Fecha pago',
            'observaciones': 'Observaciones'
        }
    },
    'usuarios': {
        'table': 'usuarios',
        'pk': 'id_usuario',
        'prefix': 'USR',
        'headers': ['ID usuario', 'Nombre completo', 'Usuario', 'Password Hash', 'Rol', 'Estado', 'Último acceso'],
        'col_map': {
            'id_usuario': 'ID usuario',
            'nombre_completo': 'Nombre completo',
            'usuario': 'Usuario',
            'password_hash': 'Password Hash',
            'rol': 'Rol',
            'estado': 'Estado',
            'ultimo_acceso': 'Último acceso'
        }
    }
}

class SupabaseService:
    def __init__(self, database_url=None):
        self.db_url = database_url or os.environ.get("DATABASE_URL")
        self.engine = None
        if self.db_url:
            self._init_engine()

    def _init_engine(self):
        url = self.db_url
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql+psycopg2://", 1)
        elif url.startswith("postgresql://") and not url.startswith("postgresql+psycopg2://"):
            url = url.replace("postgresql://", "postgresql+psycopg2://", 1)
        self.engine = create_engine(
            url,
            poolclass=QueuePool,
            pool_size=10,
            max_overflow=20,
            pool_pre_ping=True
        )
        pg_schema = str(os.environ.get("ECONCATIVO_PG_SCHEMA") or "").strip()
        if pg_schema:
            import re
            if not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", pg_schema):
                raise ValueError(f"ECONCATIVO_PG_SCHEMA inválido: {pg_schema}")
            @event.listens_for(self.engine, "begin")
            def _set_local_search_path(conn):
                conn.execute(text(f'SET LOCAL search_path TO "{pg_schema}"'))

    def is_connected(self):
        if not self.engine:
            return False
        try:
            with self.engine.connect() as conn:
                res = conn.execute(text("SELECT 1")).scalar()
                return res == 1
        except Exception as e:
            print(f"[SUPABASE CONNECTION ERROR] {e}")
            return False

    def require_engine(self):
        if not self.engine:
            raise DatabaseUnavailableError(
                "DATABASE_URL no está configurada. La aplicación requiere conexión activa con Supabase/PostgreSQL."
            )
        return self.engine

    def require_connected(self):
        engine = self.require_engine()
        try:
            with engine.connect() as conn:
                res = conn.execute(text("SELECT 1")).scalar()
                if res != 1:
                    raise DatabaseUnavailableError()
        except DatabaseUnavailableError:
            raise
        except Exception as e:
            raise DatabaseUnavailableError(
                f"Sin conexión con Supabase/PostgreSQL: {e}"
            ) from e
        return engine

    def _format_val(self, val):
        if val is None:
            return ""
        if isinstance(val, (datetime, date)):
            return val.strftime('%Y-%m-%d')
        if isinstance(val, Decimal):
            return float(val)
        return val

    def get_sheet_data(self, sheet_name):
        key = str(sheet_name).lower().strip()
        mapping = TABLE_MAPPINGS.get(key)
        if not mapping:
            return [], []

        engine = self.require_engine()
        table = mapping['table']
        pk = mapping['pk']
        headers = mapping['headers']
        col_map = mapping['col_map']

        query = text(f"SELECT * FROM {table} ORDER BY {pk} ASC")
        rows = []

        try:
            with engine.connect() as conn:
                result = conn.execute(query)
                for row in result.mappings():
                    row_dict = {}
                    for k, v in row.items():
                        row_dict[k] = self._format_val(v)
                    for col_name, header_name in col_map.items():
                        val = row.get(col_name)
                        if (val is None or val == '' or val == 0) and col_name == 'sueldo_fijo':
                            val = row.get('sueldo_basico') or val
                        if (val is None or val == '') and col_name == 'fecha_inicio':
                            val = row.get('fecha_ingreso') or val
                        row_dict[header_name] = self._format_val(val)
                    rows.append(row_dict)
        except Exception as e:
            if is_connection_error(e):
                raise DatabaseUnavailableError(f"Error de conexión al consultar {table}: {e}") from e
            raise

        return headers, rows

    def next_id_in_tx(self, conn, table_name, prefix, pk_col):
        """
        Generates the next sequential ID (`PREFIX-000001`) safely inside an active
        PostgreSQL transaction using a transaction-scoped advisory lock.
        Ignores legacy 12-digit timestamp IDs (>= 100_000_000) so sequential IDs remain clean.
        """
        lock_key = f"econcativo_seq:{table_name}:{prefix}"
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:lk))"), {"lk": lock_key})
        query = text(f"SELECT {pk_col} FROM {table_name} WHERE {pk_col} LIKE :prefix")
        all_ids = [r[0] for r in conn.execute(query, {"prefix": f"{prefix}-%"}).fetchall() if r[0]]
        max_num = 0
        for item in all_ids:
            val = str(item).strip()
            if val.startswith(f"{prefix}-"):
                last_part = val.split('-')[-1]
                if last_part.isdigit() and len(last_part) < 12:
                    try:
                        num = int(last_part)
                        if num < 100_000_000 and num > max_num:
                            max_num = num
                    except Exception:
                        pass
        return f"{prefix}-{max_num + 1:06d}"

    def get_next_id(self, table_name, prefix, pk_col, conn=None):
        if conn is not None:
            return self.next_id_in_tx(conn, table_name, prefix, pk_col)
        engine = self.require_engine()
        try:
            with engine.begin() as c:
                return self.next_id_in_tx(c, table_name, prefix, pk_col)
        except Exception as e:
            if is_connection_error(e):
                raise DatabaseUnavailableError(f"Sin conexión al generar ID para {table_name}: {e}") from e
            raise

    @staticmethod
    def _unwrap_idem_payload(raw_json):
        """Unwraps optional internal `_idem_meta` envelope while staying backwards-compatible with plain response dicts."""
        parsed = raw_json
        if isinstance(parsed, str):
            try:
                parsed = json.loads(parsed)
            except Exception:
                parsed = None
        if isinstance(parsed, dict) and '_idem_meta' in parsed:
            meta = parsed.get('_idem_meta') if isinstance(parsed.get('_idem_meta'), dict) else {}
            resp = parsed.get('response')
            return meta, resp
        return {}, parsed

    @staticmethod
    def _wrap_idem_payload(response_dict, meta=None):
        """Wraps response payload together with ownership/scope/payload metadata inside response_json."""
        if meta and isinstance(meta, dict):
            meta_clean = {
                "user_id": str(meta.get("user_id") or "").strip(),
                "op_scope": str(meta.get("op_scope") or "").strip(),
                "payload_hash": str(meta.get("payload_hash") or "").strip(),
            }
            if meta.get("claim_token"):
                meta_clean["claim_token"] = str(meta.get("claim_token")).strip()
            return {
                "_idem_meta": meta_clean,
                "response": response_dict,
            }
        return response_dict

    @staticmethod
    def _get_processing_ttl():
        try:
            val = float(os.environ.get("IDEMPOTENCY_PROCESSING_TTL_SECONDS", "10.0"))
        except Exception:
            val = 10.0
        return max(1.0, min(val, 300.0))

    def claim_idempotency_key(self, idempotency_key, user_id="", op_scope="", payload_hash="", wait_timeout=15.0):
        """
        Multi-process, PgBouncer-safe idempotency claim using `operaciones_idempotencia`.
        - Winner atomically inserts status='processing' with `_idem_meta` (user_id, op_scope, payload_hash, claim_token).
        - Followers verify user/operation/payload binding:
          * Different user -> {'state': 'forbidden_user'}
          * Different operation or payload -> {'state': 'conflict_mismatch'}
          * Same attempt & completed -> {'state': 'replay', 'response': ..., 'entidad_id': ...}
          * Same attempt & processing -> polls until winner commits, releases claim, or processing lease expires
            (atomic UPDATE takeover so an abandoned process crash never blocks retries indefinitely).
        """
        key = str(idempotency_key or '').strip()[:120]
        if not key:
            return {"state": "skip"}
        u_id = str(user_id or '').strip()
        op_s = str(op_scope or '').strip()[:100]
        p_hash = str(payload_hash or '').strip()
        claim_token = str(uuid.uuid4())
        stale_ttl = self._get_processing_ttl()
        meta_doc = self._wrap_idem_payload(
            None,
            {"user_id": u_id, "op_scope": op_s, "payload_hash": p_hash, "claim_token": claim_token}
        )
        meta_json = json.dumps(meta_doc, ensure_ascii=False, default=str)

        engine = self.require_engine()
        effective_wait = max(float(wait_timeout or 15.0), stale_ttl + 3.0)
        deadline = time.time() + effective_wait

        try:
            while True:
                with engine.begin() as conn:
                    res = conn.execute(text("""
                        INSERT INTO operaciones_idempotencia (idempotency_key, operacion, entidad_id, status, response_json, created_at)
                        VALUES (:k, :op, NULL, 'processing', CAST(:rj AS jsonb), NOW())
                        ON CONFLICT (idempotency_key) DO NOTHING
                    """), {"k": key, "op": op_s or "operacion", "rj": meta_json})
                    if res.rowcount and res.rowcount > 0:
                        return {"state": "claimed", "claim_token": claim_token}

                    row = conn.execute(text("""
                        SELECT operacion, entidad_id, status, response_json, created_at,
                               EXTRACT(EPOCH FROM (NOW() - created_at)) AS age_secs
                        FROM operaciones_idempotencia
                        WHERE idempotency_key = :k
                    """), {"k": key}).mappings().fetchone()

                    if not row:
                        # Winner released a failed 'processing' claim; loop to re-claim
                        if time.time() < deadline:
                            continue
                        return {"state": "in_progress_timeout"}

                    status = str(row.get("status") or "completed").strip().lower()
                    meta, resp = self._unwrap_idem_payload(row.get("response_json"))

                    stored_user = str(meta.get("user_id") or "").strip()
                    stored_op = str(meta.get("op_scope") or "").strip()
                    stored_hash = str(meta.get("payload_hash") or "").strip()

                    if stored_user and u_id and stored_user != u_id:
                        return {"state": "forbidden_user"}
                    if (stored_op and op_s and stored_op != op_s) or (stored_hash and p_hash and stored_hash != p_hash):
                        return {"state": "conflict_mismatch"}

                    if status == "completed":
                        if isinstance(resp, dict):
                            out = dict(resp)
                            out["idempotent_replay"] = True
                        else:
                            out = {"status": "success", "id": row.get("entidad_id"), "idempotent_replay": True}
                        return {"state": "replay", "response": out, "entidad_id": row.get("entidad_id")}

                    # Still 'processing': if lease expired (e.g., original worker crashed before commit),
                    # atomically take over ownership with a fresh claim_token & timestamp.
                    age_secs = float(row.get("age_secs") or 0.0)
                    if status == "processing" and age_secs >= stale_ttl:
                        takeover = conn.execute(text("""
                            UPDATE operaciones_idempotencia
                            SET created_at = NOW(),
                                operacion = :op,
                                response_json = CAST(:rj AS jsonb)
                            WHERE idempotency_key = :k
                              AND status = 'processing'
                              AND created_at <= NOW() - (:ttl * INTERVAL '1 second')
                        """), {"k": key, "op": op_s or "operacion", "rj": meta_json, "ttl": stale_ttl})
                        if takeover.rowcount and takeover.rowcount > 0:
                            return {"state": "claimed", "claim_token": claim_token, "recovered_stale": True}
                        continue

                if time.time() >= deadline:
                    return {"state": "in_progress_timeout"}
                time.sleep(0.06)
        except Exception as e:
            if is_connection_error(e):
                raise DatabaseUnavailableError(f"Sin conexión al validar idempotencia: {e}") from e
            raise

    def release_processing_claim(self, idempotency_key, claim_token=None):
        """Releases an uncommitted 'processing' claim owned by this worker; never touches 'completed' or another worker's claim."""
        key = str(idempotency_key or '').strip()[:120]
        if not key:
            return
        tok = str(claim_token or '').strip()
        try:
            engine = self.require_engine()
            with engine.begin() as conn:
                if tok:
                    conn.execute(
                        text("""
                            DELETE FROM operaciones_idempotencia
                            WHERE idempotency_key = :k
                              AND status = 'processing'
                              AND response_json->'_idem_meta'->>'claim_token' = :tok
                        """),
                        {"k": key, "tok": tok}
                    )
                else:
                    conn.execute(
                        text("DELETE FROM operaciones_idempotencia WHERE idempotency_key = :k AND status = 'processing'"),
                        {"k": key}
                    )
        except Exception:
            pass

    def check_idempotency_in_tx(self, conn, idempotency_key):
        if not idempotency_key:
            return None
        key = str(idempotency_key).strip()[:120]
        if not key:
            return None
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:lk))"), {"lk": f"idem:{key}"})
        row = conn.execute(
            text("SELECT status, entidad_id, response_json FROM operaciones_idempotencia WHERE idempotency_key = :k"),
            {"k": key}
        ).mappings().fetchone()
        if not row:
            return None
        st = str(row.get('status') or 'completed').strip().lower()
        if st != 'completed':
            return None
        _, resp = self._unwrap_idem_payload(row.get('response_json'))
        if isinstance(resp, dict):
            out = dict(resp)
            out["idempotent_replay"] = True
            return out
        return {"status": "success", "id": row.get("entidad_id"), "idempotent_replay": True}

    def record_idempotency_in_tx(self, conn, idempotency_key, operacion, entidad_id, response_dict, meta=None):
        if not idempotency_key:
            return
        key = str(idempotency_key).strip()[:120]
        if not key:
            return
        wrapped = self._wrap_idem_payload(response_dict or {"status": "success"}, meta=meta)
        payload_json = json.dumps(wrapped, ensure_ascii=False, default=str)
        conn.execute(text("""
            INSERT INTO operaciones_idempotencia (idempotency_key, operacion, entidad_id, status, response_json, created_at)
            VALUES (:k, :op, :eid, 'completed', CAST(:rj AS jsonb), NOW())
            ON CONFLICT (idempotency_key) DO UPDATE SET
                operacion = EXCLUDED.operacion,
                entidad_id = EXCLUDED.entidad_id,
                status = 'completed',
                response_json = EXCLUDED.response_json
        """), {
            "k": key,
            "op": str(operacion or 'operacion')[:100],
            "eid": str(entidad_id or '')[:100] or None,
            "rj": payload_json
        })

    def get_idempotency_status(self, idempotency_key, user_id=None, op_scope=None):
        key = str(idempotency_key or '').strip()[:120]
        if not key:
            return {"found": False, "status": "not_found"}
        engine = self.require_engine()
        try:
            with engine.connect() as conn:
                row = conn.execute(
                    text("""
                        SELECT operacion, entidad_id, status, response_json, created_at,
                               EXTRACT(EPOCH FROM (NOW() - created_at)) AS age_secs
                        FROM operaciones_idempotencia
                        WHERE idempotency_key = :k
                    """),
                    {"k": key}
                ).mappings().fetchone()
                if not row:
                    return {"found": False, "status": "not_found"}
                st = str(row.get('status') or 'completed').strip().lower()
                meta, resp = self._unwrap_idem_payload(row.get('response_json'))

                stored_user = str(meta.get('user_id') or '').strip()
                stored_op = str(meta.get('op_scope') or '').strip()
                if user_id and stored_user and stored_user != str(user_id).strip():
                    return {"found": False, "status": "forbidden", "forbidden": True}
                if op_scope and stored_op and stored_op != str(op_scope).strip():
                    return {"found": False, "status": "operation_mismatch", "mismatch": True}
                if st == 'processing':
                    age_secs = float(row.get('age_secs') or 0.0)
                    if age_secs >= self._get_processing_ttl():
                        return {
                            "found": False,
                            "status": "stale_processing",
                            "in_progress": False,
                            "recoverable": True,
                            "operacion": row.get('operacion'),
                            "op_scope": stored_op or None,
                        }
                    return {
                        "found": False,
                        "status": "processing",
                        "in_progress": True,
                        "operacion": row.get('operacion'),
                        "op_scope": stored_op or None,
                    }
                return {
                    "found": True,
                    "status": st,
                    "operacion": row.get('operacion'),
                    "op_scope": stored_op or None,
                    "entidad_id": row.get('entidad_id'),
                    "response": resp,
                    "created_at": self._format_val(row.get('created_at'))
                }
        except Exception as e:
            if is_connection_error(e):
                raise DatabaseUnavailableError(f"Sin conexión al verificar estado de operación: {e}") from e
            raise

    def run_write_tx(self, fn, operacion="operacion", idempotency_key=None, idempotency_meta=None):
        """
        Executes `fn(conn)` inside a PostgreSQL transaction with optional idempotency.
        - Pre-write connection failures raise DatabaseUnavailableError (confirmed NOT written).
        - Connection drops during execution/commit raise WriteUnconfirmedError so the
          caller/UI warns the user and checks `get_idempotency_status` before retrying.
        """
        engine = self.require_engine()
        try:
            conn = engine.connect()
        except Exception as e:
            raise DatabaseUnavailableError(f"Sin conexión con Supabase/PostgreSQL: {e}") from e

        started_write = False
        try:
            trans = conn.begin()
            try:
                if idempotency_key:
                    existing = self.check_idempotency_in_tx(conn, idempotency_key)
                    if existing is not None:
                        trans.commit()
                        return existing

                started_write = True
                result = fn(conn)

                if idempotency_key and isinstance(result, dict) and result.get("status") == "success":
                    ent_id = (
                        result.get("id")
                        or result.get("ingreso_id")
                        or result.get("recibo_id")
                        or result.get("viaje_id")
                        or result.get("id_viaje")
                        or result.get("id_egreso")
                        or result.get("id_cheque")
                        or result.get("cheque_id")
                        or result.get("account_id")
                        or result.get("id_movimiento")
                        or ""
                    )
                    self.record_idempotency_in_tx(conn, idempotency_key, operacion, ent_id, result, meta=idempotency_meta)

                trans.commit()
                return result
            except Exception as exc:
                try:
                    trans.rollback()
                except Exception:
                    pass
                if is_connection_error(exc):
                    if started_write:
                        raise WriteUnconfirmedError(operacion=operacion, idempotency_key=idempotency_key) from exc
                    raise DatabaseUnavailableError(f"Sin conexión con Supabase/PostgreSQL: {exc}") from exc
                raise
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def execute_query(self, sql_str, params=None):
        engine = self.require_engine()
        try:
            with engine.connect() as conn:
                result = conn.execute(text(sql_str), params or {})
                if result.returns_rows:
                    return [dict(r) for r in result.mappings()]
                conn.commit()
                return []
        except Exception as e:
            if is_connection_error(e):
                raise DatabaseUnavailableError(f"Sin conexión con Supabase/PostgreSQL: {e}") from e
            raise
