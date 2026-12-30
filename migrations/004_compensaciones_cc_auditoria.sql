-- =============================================================================
-- MIGRACIÓN 004: Auditoría, Trazabilidad Multi-CUIT y Anulación Segura de Compensaciones C/C
-- Totalmente aditiva e idempotente (compatible con registros anteriores).
-- =============================================================================

ALTER TABLE compensaciones_cc ADD COLUMN IF NOT EXISTS id_cliente TEXT;
ALTER TABLE compensaciones_cc ADD COLUMN IF NOT EXISTS usuario TEXT;
ALTER TABLE compensaciones_cc ADD COLUMN IF NOT EXISTS distinto_cuit BOOLEAN DEFAULT FALSE;
ALTER TABLE compensaciones_cc ADD COLUMN IF NOT EXISTS estado TEXT DEFAULT 'Activa';
ALTER TABLE compensaciones_cc ADD COLUMN IF NOT EXISTS fecha_anulacion DATE;
ALTER TABLE compensaciones_cc ADD COLUMN IF NOT EXISTS usuario_anulacion TEXT;
ALTER TABLE compensaciones_cc ADD COLUMN IF NOT EXISTS motivo_anulacion TEXT;
ALTER TABLE compensaciones_cc ADD COLUMN IF NOT EXISTS id_movimiento_cc_anulacion TEXT;

UPDATE compensaciones_cc
SET estado = 'Activa'
WHERE estado IS NULL OR TRIM(estado) = '';

CREATE INDEX IF NOT EXISTS idx_comp_cc_estado ON compensaciones_cc(estado);
CREATE INDEX IF NOT EXISTS idx_comp_cc_id_cliente ON compensaciones_cc(id_cliente);
