-- =============================================================================
-- MIGRACIÓN 003: EMPLEADO AUTORIZADO EN ÓRDENES DE COMPRA
-- =============================================================================
-- Idempotente y 100% retrocompatible con órdenes existentes en Supabase/PostgreSQL.
-- Registra qué empleado del maestro (Personal / Choferes) concurre a realizar la
-- compra o retirar el insumo con la Orden de Compra.
-- =============================================================================

BEGIN;

ALTER TABLE ordenes_compra ADD COLUMN IF NOT EXISTS empleado_autorizado TEXT;

COMMIT;
