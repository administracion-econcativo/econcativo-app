-- =============================================================================
-- MIGRACIÓN 002: MEJORAS INTEGRALES ECONCATIVO
-- =============================================================================
-- Idempotente y compatible con registros existentes en Supabase/PostgreSQL.
-- Cubre:
--   - Facturación multi-actividad (items_json + actividad TEXT + monto_compensado)
--   - Egresos multi-medio de pago y pago múltiple de OC (medio_pago TEXT, pagos_json,
--     ordenes_imputadas_json, tabla egreso_ordenes_compra)
--   - Órdenes de Compra sin monto y pagos parciales (importe_pagado, saldo,
--     importe_pendiente, nro_factura_proveedor)
--   - Compensaciones Cliente <-> Proveedor sin movimiento de Tesorería (compensaciones_cc)
--   - Sueldos / Liquidaciones separadas por concepto y período (tipo_liquidacion,
--     periodo_clave, fecha_desde, fecha_hasta)
-- =============================================================================

BEGIN;

-- 1. INGRESOS (Facturas directas multi-renglón y compensaciones C/C)
ALTER TABLE ingresos ALTER COLUMN actividad TYPE TEXT;
ALTER TABLE ingresos ADD COLUMN IF NOT EXISTS items_json JSONB DEFAULT '[]'::jsonb;
ALTER TABLE ingresos ADD COLUMN IF NOT EXISTS monto_compensado NUMERIC(24, 2) DEFAULT 0;

-- 2. EGRESOS (Múltiples medios de pago, ID proveedor y múltiples Órdenes de Compra)
ALTER TABLE egresos ALTER COLUMN medio_pago TYPE TEXT;
ALTER TABLE egresos ADD COLUMN IF NOT EXISTS id_proveedor TEXT;
ALTER TABLE egresos ADD COLUMN IF NOT EXISTS pagos_json JSONB DEFAULT '[]'::jsonb;
ALTER TABLE egresos ADD COLUMN IF NOT EXISTS ordenes_imputadas_json JSONB DEFAULT '[]'::jsonb;

-- 3. ORDENES_COMPRA (ID proveedor, sin monto, pagos parciales y nro factura proveedor)
ALTER TABLE ordenes_compra ADD COLUMN IF NOT EXISTS id_proveedor TEXT;
ALTER TABLE ordenes_compra ADD COLUMN IF NOT EXISTS importe_pagado NUMERIC(24, 2) DEFAULT 0;
ALTER TABLE ordenes_compra ADD COLUMN IF NOT EXISTS saldo NUMERIC(24, 2) DEFAULT 0;
ALTER TABLE ordenes_compra ADD COLUMN IF NOT EXISTS importe_pendiente BOOLEAN DEFAULT FALSE;
ALTER TABLE ordenes_compra ADD COLUMN IF NOT EXISTS nro_factura_proveedor TEXT;

-- Backfill seguro para órdenes existentes
-- 3a. Órdenes ya pagadas: importe_pagado = total, saldo = 0
UPDATE ordenes_compra
SET importe_pagado = COALESCE(total, 0),
    saldo = 0
WHERE LOWER(TRIM(COALESCE(estado, ''))) IN ('pagado', 'pagada')
  AND COALESCE(importe_pagado, 0) = 0
  AND COALESCE(total, 0) > 0;

-- 3b. Órdenes no saldadas pero con un egreso previo vinculado (pago parcial histórico):
--     recupera el monto efectivamente abonado sin exceder el total de la orden
UPDATE ordenes_compra oc
SET importe_pagado = LEAST(COALESCE(oc.total, 0), COALESCE(e.importe_pagado, e.total, 0)),
    saldo = GREATEST(0, COALESCE(oc.total, 0) - LEAST(COALESCE(oc.total, 0), COALESCE(e.importe_pagado, e.total, 0)))
FROM egresos e
WHERE oc.id_egreso IS NOT NULL
  AND TRIM(oc.id_egreso) <> ''
  AND e.id_egreso = oc.id_egreso
  AND LOWER(TRIM(COALESCE(oc.estado, ''))) NOT IN ('pagado', 'pagada')
  AND COALESCE(oc.importe_pagado, 0) = 0
  AND COALESCE(oc.total, 0) > 0
  AND LOWER(TRIM(COALESCE(e.estado_pago, ''))) NOT IN ('revertido', 'rechazado', 'anulado');

-- 3c. Órdenes pendientes con importe definido y sin pagos previos: saldo = total - importe_pagado
UPDATE ordenes_compra
SET saldo = GREATEST(0, COALESCE(total, 0) - COALESCE(importe_pagado, 0))
WHERE LOWER(TRIM(COALESCE(estado, ''))) NOT IN ('pagado', 'pagada')
  AND COALESCE(importe_pendiente, FALSE) = FALSE
  AND COALESCE(saldo, 0) = 0
  AND COALESCE(total, 0) > COALESCE(importe_pagado, 0);

-- 3d. Órdenes pendientes sin importe cargado (total <= 0 y neto <= 0): marcar importe_pendiente = TRUE
UPDATE ordenes_compra
SET importe_pendiente = TRUE,
    saldo = 0
WHERE LOWER(TRIM(COALESCE(estado, ''))) NOT IN ('pagado', 'pagada')
  AND COALESCE(importe_pendiente, FALSE) = FALSE
  AND COALESCE(total, 0) <= 0
  AND COALESCE(neto, 0) <= 0;

-- 3e. Backfill seguro de id_proveedor SOLO en casos inequívocos (CUIT único o nombre exacto sin solapamiento).
--     Los registros antiguos con nombre solapado sin CUIT (ej. 'YPF' vs 'YPF Distribuidora S.A.') permanecen
--     con id_proveedor = NULL para quedar marcados para revisión sin duplicar deuda.
WITH prov_norm AS (
    SELECT id_proveedor,
           LOWER(TRIM(COALESCE(razon_social, ''))) AS rn,
           regexp_replace(COALESCE(cuit, ''), '\D', '', 'g') AS cn
    FROM proveedores
    WHERE TRIM(COALESCE(razon_social, '')) <> ''
),
unique_cuit AS (
    SELECT cn, MIN(id_proveedor) AS id_proveedor
    FROM prov_norm
    WHERE LENGTH(cn) = 11
    GROUP BY cn
    HAVING COUNT(*) = 1
),
unambiguous_name AS (
    SELECT a.rn, a.id_proveedor
    FROM prov_norm a
    WHERE NOT EXISTS (
        SELECT 1 FROM prov_norm b
        WHERE b.id_proveedor <> a.id_proveedor
          AND (b.rn = a.rn OR b.rn LIKE '%' || a.rn || '%' OR a.rn LIKE '%' || b.rn || '%')
    )
)
UPDATE ordenes_compra oc
SET id_proveedor = COALESCE(
    (SELECT uc.id_proveedor FROM unique_cuit uc WHERE uc.cn = regexp_replace(COALESCE(oc.cuit_proveedor, ''), '\D', '', 'g') LIMIT 1),
    (SELECT un.id_proveedor FROM unambiguous_name un WHERE un.rn = LOWER(TRIM(COALESCE(oc.proveedor, ''))) LIMIT 1)
)
WHERE oc.id_proveedor IS NULL;

WITH prov_norm AS (
    SELECT id_proveedor,
           LOWER(TRIM(COALESCE(razon_social, ''))) AS rn,
           regexp_replace(COALESCE(cuit, ''), '\D', '', 'g') AS cn
    FROM proveedores
    WHERE TRIM(COALESCE(razon_social, '')) <> ''
),
unique_cuit AS (
    SELECT cn, MIN(id_proveedor) AS id_proveedor
    FROM prov_norm
    WHERE LENGTH(cn) = 11
    GROUP BY cn
    HAVING COUNT(*) = 1
),
unambiguous_name AS (
    SELECT a.rn, a.id_proveedor
    FROM prov_norm a
    WHERE NOT EXISTS (
        SELECT 1 FROM prov_norm b
        WHERE b.id_proveedor <> a.id_proveedor
          AND (b.rn = a.rn OR b.rn LIKE '%' || a.rn || '%' OR a.rn LIKE '%' || b.rn || '%')
    )
)
UPDATE egresos e
SET id_proveedor = COALESCE(
    (SELECT oc.id_proveedor FROM ordenes_compra oc WHERE oc.id_egreso = e.id_egreso AND oc.id_proveedor IS NOT NULL LIMIT 1),
    (SELECT uc.id_proveedor FROM unique_cuit uc WHERE uc.cn = regexp_replace(COALESCE(e.cuit, ''), '\D', '', 'g') LIMIT 1),
    (SELECT un.id_proveedor FROM unambiguous_name un WHERE un.rn = LOWER(TRIM(COALESCE(e.proveedor, ''))) LIMIT 1)
)
WHERE e.id_proveedor IS NULL
  AND TRIM(COALESCE(e.proveedor, '')) <> '';

CREATE INDEX IF NOT EXISTS idx_ordenes_compra_id_proveedor ON ordenes_compra(id_proveedor);
CREATE INDEX IF NOT EXISTS idx_egresos_id_proveedor ON egresos(id_proveedor);

-- 4. TABLA DE IMPUTACIÓN EGRESO <-> ORDENES DE COMPRA (N:M para pagos múltiples/parciales)
CREATE TABLE IF NOT EXISTS egreso_ordenes_compra (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_egreso TEXT NOT NULL,
    id_orden TEXT NOT NULL,
    monto_aplicado NUMERIC(24, 2) NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_egreso_oc_egreso ON egreso_ordenes_compra(id_egreso);
CREATE INDEX IF NOT EXISTS idx_egreso_oc_orden ON egreso_ordenes_compra(id_orden);

-- 5. TABLA DE COMPENSACIONES CUENTA CORRIENTE (Sin movimiento de Tesorería)
CREATE TABLE IF NOT EXISTS compensaciones_cc (
    id_compensacion TEXT PRIMARY KEY,
    fecha DATE NOT NULL,
    cliente TEXT NOT NULL,
    cuit_cliente TEXT,
    id_proveedor TEXT,
    proveedor TEXT NOT NULL,
    cuit_proveedor TEXT,
    id_ingreso TEXT NOT NULL,
    tipo_deuda_proveedor TEXT NOT NULL,
    id_deuda_proveedor TEXT NOT NULL,
    monto NUMERIC(24, 2) NOT NULL,
    pendiente_cliente_antes NUMERIC(24, 2) DEFAULT 0,
    pendiente_cliente_despues NUMERIC(24, 2) DEFAULT 0,
    pendiente_proveedor_antes NUMERIC(24, 2) DEFAULT 0,
    pendiente_proveedor_despues NUMERIC(24, 2) DEFAULT 0,
    id_movimiento_cc TEXT,
    observaciones TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_comp_cc_cliente ON compensaciones_cc(cliente);
CREATE INDEX IF NOT EXISTS idx_comp_cc_proveedor ON compensaciones_cc(proveedor);
CREATE INDEX IF NOT EXISTS idx_comp_cc_ingreso ON compensaciones_cc(id_ingreso);
CREATE INDEX IF NOT EXISTS idx_comp_cc_deuda_prov ON compensaciones_cc(id_deuda_proveedor);
CREATE INDEX IF NOT EXISTS idx_comp_cc_fecha ON compensaciones_cc(fecha);

-- 6. LIQUIDACIONES / SUELDOS (Separación Fijo / Comisiones y bloqueo por período/superposición)
ALTER TABLE liquidaciones ADD COLUMN IF NOT EXISTS tipo_liquidacion TEXT DEFAULT 'ambos';
ALTER TABLE liquidaciones ADD COLUMN IF NOT EXISTS periodo_clave TEXT;
ALTER TABLE liquidaciones ADD COLUMN IF NOT EXISTS fecha_desde DATE;
ALTER TABLE liquidaciones ADD COLUMN IF NOT EXISTS fecha_hasta DATE;

CREATE INDEX IF NOT EXISTS idx_liquidaciones_emp_periodo ON liquidaciones(id_empleado, periodo_clave);
CREATE INDEX IF NOT EXISTS idx_liquidaciones_emp_fechas ON liquidaciones(id_empleado, fecha_desde, fecha_hasta);

-- 7. ÍNDICES ADICIONALES PARA CONSULTAS DE VÍNCULOS
CREATE INDEX IF NOT EXISTS idx_viajes_id_ingreso ON viajes(id_ingreso_factura);
CREATE INDEX IF NOT EXISTS idx_cheques_id_egreso ON cheques(id_egreso);
CREATE INDEX IF NOT EXISTS idx_cheques_id_ingreso ON cheques(id_ingreso_origen);

COMMIT;
