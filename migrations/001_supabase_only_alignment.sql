-- =============================================================================
-- MIGRACIÓN 001: ALINEACIÓN SUPABASE-ONLY PARA ECONCATIVO
-- =============================================================================
-- Idempotente y no destructiva. Pensada para alinear una base PostgreSQL/Supabase
-- ya existente con las columnas que el código vigente requiere sin depender de Excel.
-- IMPORTANTE: Verificar primero en modo solo lectura las columnas existentes en
-- producción antes de ejecutar en el entorno real.
-- =============================================================================

BEGIN;

-- 1. UNIDADES: permitir maquinaria sin dominio/patente
ALTER TABLE unidades ALTER COLUMN dominio_patente DROP NOT NULL;

-- 2. EMPLEADOS: columnas utilizadas por la ficha completa en data_manager.py / supabase_db.py
ALTER TABLE empleados ADD COLUMN IF NOT EXISTS telefono_contacto VARCHAR(100);
ALTER TABLE empleados ADD COLUMN IF NOT EXISTS titular_cuenta VARCHAR(255);
ALTER TABLE empleados ADD COLUMN IF NOT EXISTS fecha_inicio DATE;
ALTER TABLE empleados ADD COLUMN IF NOT EXISTS jornada VARCHAR(100);
ALTER TABLE empleados ADD COLUMN IF NOT EXISTS modalidad_trabajo VARCHAR(100);
ALTER TABLE empleados ADD COLUMN IF NOT EXISTS remuneracion VARCHAR(255);
ALTER TABLE empleados ADD COLUMN IF NOT EXISTS modalidad_pago VARCHAR(100);
ALTER TABLE empleados ADD COLUMN IF NOT EXISTS seguro_art VARCHAR(255);
ALTER TABLE empleados ADD COLUMN IF NOT EXISTS tipo_licencia VARCHAR(255);
ALTER TABLE empleados ADD COLUMN IF NOT EXISTS licencia_vence VARCHAR(255);
ALTER TABLE empleados ADD COLUMN IF NOT EXISTS talle_remera VARCHAR(50);
ALTER TABLE empleados ADD COLUMN IF NOT EXISTS talle_campera VARCHAR(50);
ALTER TABLE empleados ADD COLUMN IF NOT EXISTS talle_pantalon VARCHAR(50);
ALTER TABLE empleados ADD COLUMN IF NOT EXISTS calzado VARCHAR(50);
ALTER TABLE empleados ADD COLUMN IF NOT EXISTS sueldo_fijo NUMERIC(24, 2) DEFAULT 0;

-- Sincronizar sueldo_fijo / fecha_inicio desde columnas heredadas solo cuando falten
UPDATE empleados
SET sueldo_fijo = COALESCE(sueldo_basico, 0)
WHERE COALESCE(sueldo_fijo, 0) = 0 AND COALESCE(sueldo_basico, 0) > 0;

UPDATE empleados
SET fecha_inicio = fecha_ingreso
WHERE fecha_inicio IS NULL AND fecha_ingreso IS NOT NULL;

-- 3. PROVEEDORES: condición frente al IVA para Resumen Proveedor PDF
ALTER TABLE proveedores ADD COLUMN IF NOT EXISTS condicion_iva VARCHAR(100);

-- 4. PRESUPUESTOS: ítems detallados JSON (confirmado en código; faltaba en schema.sql)
ALTER TABLE presupuestos ADD COLUMN IF NOT EXISTS items_json TEXT;

-- 5. VIAJES: extras estructurados y texto libre de km/horas que antes vivían solo en Excel
ALTER TABLE viajes ADD COLUMN IF NOT EXISTS adicionales_json JSONB DEFAULT '[]'::jsonb;
ALTER TABLE viajes ADD COLUMN IF NOT EXISTS km_hs_texto VARCHAR(100);

-- 6. CONFIGURACION: realinear secuencia SERIAL por si hubo inserciones manuales MAX(id)+1
SELECT setval(
    pg_get_serial_sequence('configuracion', 'id'),
    GREATEST(COALESCE((SELECT MAX(id) FROM configuracion), 1), 1),
    (SELECT COUNT(*) > 0 FROM configuracion)
);

-- 7. OPERACIONES_IDEMPOTENCIA: verificación de estado y prevención de duplicados tras cortes
CREATE TABLE IF NOT EXISTS operaciones_idempotencia (
    idempotency_key VARCHAR(120) PRIMARY KEY,
    operacion VARCHAR(100) NOT NULL,
    entidad_id VARCHAR(100),
    status VARCHAR(30) DEFAULT 'completed',
    response_json JSONB,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_idempotencia_created ON operaciones_idempotencia(created_at);

COMMIT;
