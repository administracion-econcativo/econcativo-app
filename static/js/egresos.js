/**
 * ECONCATIVO - Egresos & Gastos Operativos Module
 */

let egresosFilterDebounceTimer = null;

function showEgresosLoader() {
    const tbody = document.getElementById('tbody-egresos');
    if (!tbody) return;
    tbody.innerHTML = `
        <tr>
            <td colspan="9" class="py-24 text-center">
                <div class="flex flex-col items-center justify-center gap-3">
                    <div class="relative w-10 h-10">
                        <div class="w-10 h-10 rounded-full border-4 border-slate-200"></div>
                        <div class="w-10 h-10 rounded-full border-4 border-navy border-t-transparent animate-spin absolute top-0 left-0"></div>
                    </div>
                    <div class="text-xs font-semibold text-slate-500 animate-pulse tracking-wide">
                        Cargando egresos y gastos...
                    </div>
                </div>
            </td>
        </tr>
    `;
}

async function loadEgresosData() {
    const tbody = document.getElementById('tbody-egresos');
    const counter = document.getElementById('counter-egresos');
    if (counter) counter.innerText = 'Cargando...';

    showEgresosLoader();

    try {
        const res = await fetch(`/api/sheet/EGRESOS?_t=${Date.now()}`);
        const json = await res.json();

        if (json.status !== 'success' || !json.rows.length) {
            currentEgresosData = [];
            renderEgresosTable([]);
            return;
        }

        currentEgresosData = json.rows;
        updateEgresosCategoriaFilter(currentEgresosData);
        applyEgresosFilter();
    } catch (err) {
        console.error("Error al cargar egresos:", err);
        if (tbody) {
            tbody.innerHTML = `<tr><td colspan="9" class="text-center py-6 text-rose-500 font-medium">Error al cargar la lista de egresos.</td></tr>`;
        }
        if (counter) counter.innerText = '0 egresos';
    }
}

function getUnifiedCategoriasList(extraCats = []) {
    try { localStorage.removeItem('custom_egreso_categories'); } catch (e) {}

    const mCats = (window.masterLists && window.masterLists.categorias) || (typeof masterLists !== 'undefined' && masterLists.categorias) || [];
    const dataCats = (typeof currentEgresosData !== 'undefined' && Array.isArray(currentEgresosData))
        ? currentEgresosData.map(r => str(getRowProp(r, ['Categoría'])).trim()).filter(Boolean)
        : [];

    const extra = Array.isArray(extraCats) ? extraCats : [extraCats];
    const unified = [...new Set([...mCats, ...dataCats, ...extra])]
        .filter(Boolean)
        .sort((a, b) => a.localeCompare(b, 'es', { sensitivity: 'base' }));

    if (window.masterLists) {
        window.masterLists.categorias = unified;
    }
    if (typeof masterLists !== 'undefined' && masterLists) {
        masterLists.categorias = unified;
    }

    return unified;
}

function updateEgresosCategoriaFilter(rows) {
    const catsFromData = (rows || []).map(r => str(getRowProp(r, ['Categoría'])).trim()).filter(Boolean);
    const allCats = getUnifiedCategoriasList(catsFromData);
    
    // 1. Dropdown filtro en pestaña Egresos
    const filterSel = document.getElementById('filter-egresos-categoria');
    if (filterSel) {
        const currVal = filterSel.value;
        filterSel.innerHTML = `<option value="">Todos los Rubros / Categorías</option>` +
            allCats.map(c => `<option value="${c}">${c}</option>`).join('');
        if (currVal && Array.from(filterSel.options).some(o => o.value.toLowerCase() === currVal.toLowerCase())) {
            filterSel.value = currVal;
        }
    }

    // 2. Select en modal de creación de Egreso (e-categoria) - Sincronizado 100%
    const modalSel = document.getElementById('e-categoria');
    if (modalSel) {
        const currModalVal = modalSel.value;
        modalSel.innerHTML = `<option value="">Seleccionar Categoría...</option>` +
            allCats.map(c => `<option value="${c}">${c}</option>`).join('');
        if (currModalVal && Array.from(modalSel.options).some(o => o.value.toLowerCase() === currModalVal.toLowerCase())) {
            modalSel.value = currModalVal;
        }
    }
}

function clearEgresosDateFilter() {
    resetTablePaginationPage('egresos');
    const d = document.getElementById('filter-egresos-desde');
    const h = document.getElementById('filter-egresos-hasta');
    if (d) d.value = '';
    if (h) h.value = '';
    filterEgresosTable(180);
}

function resetEgresosFilters() {
    resetTablePaginationPage('egresos');
    const s = document.getElementById('search-egresos');
    const cat = document.getElementById('filter-egresos-categoria');
    const d = document.getElementById('filter-egresos-desde');
    const h = document.getElementById('filter-egresos-hasta');
    const med = document.getElementById('filter-egresos-medio');
    if (s) s.value = '';
    if (cat) cat.value = '';
    if (d) d.value = '';
    if (h) h.value = '';
    if (med) med.value = '';
    filterEgresosTable(180);
}

function filterEgresosTable(delay = 180) {
    resetTablePaginationPage('egresos');
    if (egresosFilterDebounceTimer) {
        clearTimeout(egresosFilterDebounceTimer);
    }

    showEgresosLoader();

    egresosFilterDebounceTimer = setTimeout(() => {
        applyEgresosFilter();
    }, delay);
}

function applyEgresosFilter() {
    const rawSearch = (document.getElementById('search-egresos')?.value || '').trim();
    const qSearch = rawSearch.length >= 3 ? rawSearch.toLowerCase() : '';
    const catVal = document.getElementById('filter-egresos-categoria')?.value || '';
    const fDesde = document.getElementById('filter-egresos-desde')?.value || '';
    const fHasta = document.getElementById('filter-egresos-hasta')?.value || '';
    const medioVal = (document.getElementById('filter-egresos-medio')?.value || '').toLowerCase().trim();

    const filtered = (currentEgresosData || []).filter(r => {
        // 1. General Text Search
        if (qSearch) {
            const rowText = `${getRowProp(r, ['ID egreso', 'ID'])} ${getRowProp(r, ['Categoría'])} ${getRowProp(r, ['Proveedor'])} ${getRowProp(r, ['Nº comprobante', 'N° comprobante', 'nro_comprobante'])} ${getRowProp(r, ['Unidad'])} ${getRowProp(r, ['Empleado'])} ${getRowProp(r, ['Descripción'])} ${getRowProp(r, ['Observaciones'])} ${getRowProp(r, ['Forma de Pago', 'Medio de Pago', 'Medio Pago', 'Cuenta Tesorería'])}`.toLowerCase();
            if (!rowText.includes(qSearch)) return false;
        }

        // 2. Category / Rubro Filter
        const rowCat = getRowProp(r, ['Categoría']) || '';
        if (catVal && catVal !== '') {
            if (catVal.toLowerCase() === 'otros') {
                const knownCats = ['combustible', 'reparaciones', 'repuestos', 'seguros', 'telepase', 'cadman', 'comisión a centro de camioneros', 'liquidación de sueldos'];
                if (knownCats.some(k => rowCat.toLowerCase().includes(k))) return false;
            } else {
                if (!rowCat.toLowerCase().includes(catVal.toLowerCase())) return false;
            }
        }

        // 3. Payment Method / Treasury Account Filter
        if (medioVal && medioVal !== '') {
            const rowMedio = str(getRowProp(r, ['Forma de Pago', 'Medio de Pago', 'Medio Pago', 'Cuenta Tesorería'])).toLowerCase();
            const rowObs = str(getRowProp(r, ['Observaciones'])).toLowerCase();
            const fullMedioText = `${rowMedio} ${rowObs}`;
            if (medioVal === 'caja chica efectivo' || medioVal === 'efectivo') {
                if (!fullMedioText.includes('efectivo') && !fullMedioText.includes('caja chica')) return false;
            } else if (!fullMedioText.includes(medioVal)) {
                return false;
            }
        }

        // Parse date for Date Range filtering
        const dateStr = getRowProp(r, ['Fecha comprobante', 'Fecha pago', 'Fecha']) || '';
        let day = null, monthStr = null, yearStr = null;

        if (dateStr) {
            const parts = str(dateStr).split(/[-/]/);
            if (parts.length === 3) {
                if (parts[0].length === 4) {
                    // YYYY-MM-DD format
                    yearStr = parts[0];
                    monthStr = parts[1].padStart(2, '0');
                    day = parseInt(parts[2], 10);
                } else if (parts[2].length === 4) {
                    // DD-MM-YYYY format
                    day = parseInt(parts[0], 10);
                    monthStr = parts[1].padStart(2, '0');
                    yearStr = parts[2];
                }
            }
        }

        // 4. Date Range Filter
        if (fDesde || fHasta) {
            let isoDate = '';
            if (yearStr && monthStr && day !== null) {
                isoDate = `${yearStr}-${monthStr}-${String(day).padStart(2, '0')}`;
            } else if (dateStr) {
                isoDate = str(dateStr).split('T')[0].split(' ')[0];
            }
            if (!isoDate) return false;
            if (fDesde && isoDate < fDesde) return false;
            if (fHasta && isoDate > fHasta) return false;
        }

        return true;
    });

    renderEgresosTable(filtered);
}

function renderEgresosTable(rows) {
    const tbody = document.getElementById('tbody-egresos');
    const counter = document.getElementById('counter-egresos');
    const sumTotalEl = document.getElementById('egresos-sum-total');
    const sumPagadoEl = document.getElementById('egresos-sum-pagado');
    const sumSaldoFavorEl = document.getElementById('egresos-sum-saldo-favor');
    const containerSf = document.getElementById('container-egresos-sum-sf');
    const sumLitrosEl = document.getElementById('egresos-sum-litros');

    const totalComprado = rows.reduce((acc, r) => {
        const val = parseFloat(getRowProp(r, ['Total', 'Importe total', 'Importe'])) || 0;
        return acc + (val > 0 ? val : 0);
    }, 0);

    const totalPagadoReal = rows.reduce((acc, r) => {
        const p = parseFloat(getRowProp(r, ['Importe pagado', 'Pagado']));
        const t = parseFloat(getRowProp(r, ['Total']));
        const m = str(getRowProp(r, ['Forma de Pago', 'Medio de Pago'])).toLowerCase();
        if (!isNaN(p) && p > 0 && (!m.includes('saldo a favor') || m.includes('neto'))) return acc + p;
        if (m.includes('saldo a favor') && !m.includes('neto')) return acc;
        return acc + (t > 0 ? t : 0);
    }, 0);

    const totalSaldoFavorImputado = Math.max(0, totalComprado - totalPagadoReal);
    const totalLitros = rows.reduce((acc, r) => {
        const l = parseFloat(getRowProp(r, ['Cantidad/Litros', 'Litros', 'Cantidad'])) || 0;
        return acc + (l > 0 ? l : 0);
    }, 0);

    if (counter) counter.innerText = `${rows.length} egresos`;
    if (sumTotalEl) sumTotalEl.innerText = formatARS(totalComprado);
    if (sumPagadoEl) sumPagadoEl.innerText = formatARS(totalPagadoReal);
    
    if (sumSaldoFavorEl && containerSf) {
        if (totalSaldoFavorImputado > 0) {
            sumSaldoFavorEl.innerText = formatARS(totalSaldoFavorImputado);
            containerSf.classList.remove('hidden');
        } else {
            containerSf.classList.add('hidden');
        }
    }

    if (sumLitrosEl) sumLitrosEl.innerText = `${totalLitros.toLocaleString('es-AR')} L`;

    if (!tbody) return;

    const sortedRows = sortRecordsMostRecent(rows, ['Fecha comprobante', 'Fecha pago', 'Fecha'], ['ID egreso', 'ID']);

    if (!sortedRows.length) {
        tbody.innerHTML = `<tr><td colspan="10" class="text-center py-6 text-slate-400 font-medium">No se encontraron egresos con los filtros seleccionados.</td></tr>`;
        renderPaginationBar('egresos', 'pagination-egresos', { totalItems: 0 });
        return;
    }

    paginateAndRender('egresos', 'pagination-egresos', sortedRows, (pageRows) => {
        tbody.innerHTML = pageRows.map(r => {
        const eid = getRowProp(r, ['ID egreso', 'ID']) || '-';
        const nroComp = str(getRowProp(r, ['Nº comprobante', 'N° comprobante', 'nro_comprobante']) || '').trim();
        const medioPago = getRowProp(r, ['Medio pago', 'Medio de pago', 'Cuenta tesoreria', 'Cuenta']) || '-';
        let medioIcon = 'fa-building-columns text-slate-500';
        if (medioPago.toLowerCase().includes('efectivo') || medioPago.toLowerCase().includes('caja')) {
            medioIcon = 'fa-money-bill-wave text-emerald-600';
        } else if (medioPago.toLowerCase().includes('cheque')) {
            medioIcon = 'fa-money-check-dollar text-amber-600';
        } else if (medioPago.toLowerCase().includes('banco') || medioPago.toLowerCase().includes('cta')) {
            medioIcon = 'fa-building-columns text-sky-600';
        }

        return `
        <tr class="hover:bg-slate-50 border-b border-slate-100 text-xs transition-all">
            <td class="px-4 py-3 font-bold text-rose-600 whitespace-nowrap">${eid}</td>
            <td class="px-4 py-3 text-slate-600 whitespace-nowrap">${formatDateAR(getRowProp(r, ['Fecha comprobante', 'Fecha pago', 'Fecha']))}</td>
            <td class="px-4 py-3 font-semibold text-slate-800"><i class="fa-solid fa-tag text-amber mr-1"></i>${getRowProp(r, ['Categoría']) || '-'}</td>
            <td class="px-4 py-3 text-slate-700 font-medium">${getRowProp(r, ['Proveedor']) || '-'}</td>
            <td class="px-4 py-3 font-mono text-[11px] font-semibold text-slate-700 whitespace-nowrap">${nroComp || '<span class="text-slate-300">-</span>'}</td>
            <td class="px-4 py-3 text-slate-500">${getRowProp(r, ['Unidad']) || getRowProp(r, ['Empleado']) || '-'}</td>
            <td class="px-4 py-3 font-medium text-slate-700">
                <span class="inline-flex items-center gap-1.5 bg-slate-100/90 text-slate-800 px-2.5 py-1 rounded-lg text-[11px] font-semibold border border-slate-200 shadow-sm">
                    <i class="fa-solid ${medioIcon}"></i> ${medioPago}
                </span>
            </td>
            <td class="px-4 py-3 font-medium text-slate-700 whitespace-nowrap">${getRowProp(r, ['Cantidad/Litros']) ? getRowProp(r, ['Cantidad/Litros']) + ' L' : '-'}</td>
            <td class="px-4 py-3 font-bold text-rose-600 whitespace-nowrap">${formatARS(getRowProp(r, ['Total', 'Importe pagado']))}</td>
            <td class="px-4 py-3 whitespace-nowrap">
                <div class="inline-flex items-center gap-1.5">
                    <span class="px-2 py-0.5 rounded-full text-[10px] font-bold ${strStatusClass(getRowProp(r, ['Estado pago']))}">
                        ${getRowProp(r, ['Estado pago']) || 'Pagado'}
                    </span>
                    <button type="button" onclick="verDetalleEgreso('${eid}')" class="bg-slate-100 hover:bg-slate-200 text-slate-700 font-bold px-2 py-1 rounded text-[11px] border border-slate-200 cursor-pointer" title="Ver detalle del egreso (factura, medios y órdenes)">
                        <i class="fa-solid fa-eye"></i>
                    </button>
                </div>
            </td>
        </tr>
    `}).join('');
    }, 10);
}

function verDetalleEgreso(eid) {
    const r = (currentEgresosData || []).find(x => str(getRowProp(x, ['ID egreso', 'ID'])).trim() === str(eid).trim());
    if (!r) return;
    const nroComp = str(getRowProp(r, ['Nº comprobante', 'N° comprobante', 'nro_comprobante']) || '').trim();
    const prov = getRowProp(r, ['Proveedor']) || '-';
    const cat = getRowProp(r, ['Categoría']) || '-';
    const fecha = getRowProp(r, ['Fecha comprobante', 'Fecha pago', 'Fecha']) || '-';
    const total = parseFloat(getRowProp(r, ['Total', 'Importe pagado']) || 0);
    const medio = getRowProp(r, ['Medio pago', 'Medio de pago']) || '-';
    const desc = getRowProp(r, ['Descripción']) || '-';
    const obs = getRowProp(r, ['Observaciones']) || '';

    let pagos = r.pagos_json || r['Pagos JSON'] || [];
    if (typeof pagos === 'string') { try { pagos = JSON.parse(pagos); } catch (_) { pagos = []; } }
    let ocs = r.ordenes_imputadas_json || r['Órdenes imputadas JSON'] || [];
    if (typeof ocs === 'string') { try { ocs = JSON.parse(ocs); } catch (_) { ocs = []; } }

    const pagosHtml = (Array.isArray(pagos) && pagos.length > 0)
        ? `<div class="border border-slate-200 rounded-xl overflow-hidden">
            <div class="bg-slate-100 px-3 py-1.5 font-bold text-slate-700 text-[11px] uppercase">Desglose de Medios de Pago</div>
            <table class="w-full text-xs">
                <tbody>${pagos.map(p => `<tr class="border-t border-slate-100"><td class="px-3 py-2 font-semibold">${p.cheque_id ? `Cheque ${p.nro_cheque ? 'N° ' + p.nro_cheque : p.cheque_id}${p.banco ? ' (' + p.banco + ')' : ''}` : (p.cuenta_tesoreria || p.medio || '-')}</td><td class="px-3 py-2 text-right font-bold text-rose-700">${formatARS(p.monto || 0)}</td></tr>`).join('')}</tbody>
            </table>
           </div>`
        : `<div class="bg-slate-50 p-2.5 rounded-lg border border-slate-200"><b>Medio de pago:</b> ${medio}</div>`;

    const ocsHtml = (Array.isArray(ocs) && ocs.length > 0)
        ? `<div class="border border-indigo-200 rounded-xl overflow-hidden">
            <div class="bg-indigo-50 px-3 py-1.5 font-bold text-indigo-900 text-[11px] uppercase">Órdenes de Compra Imputadas</div>
            <table class="w-full text-xs">
                <thead class="bg-slate-50 text-[10px] text-slate-500"><tr><th class="px-3 py-1.5 text-left">Orden</th><th class="px-3 py-1.5 text-right">Aplicado</th><th class="px-3 py-1.5 text-right">Remanente</th></tr></thead>
                <tbody>${ocs.map(o => `<tr class="border-t border-slate-100"><td class="px-3 py-2 font-bold text-navy">${o.id_orden}</td><td class="px-3 py-2 text-right font-bold text-emerald-700">${formatARS(o.monto_aplicado || 0)}</td><td class="px-3 py-2 text-right text-slate-600">${formatARS(o.saldo_restante || 0)}</td></tr>`).join('')}</tbody>
            </table>
           </div>`
        : '';

    document.getElementById('modal-de-title').innerHTML = `<i class="fa-solid fa-receipt"></i> Detalle Egreso ${eid}`;
    document.getElementById('modal-de-body').innerHTML = `
        <div class="grid grid-cols-2 sm:grid-cols-3 gap-2.5 bg-slate-50 p-3 rounded-xl border border-slate-200">
            <div><span class="text-slate-500 block">Proveedor</span><b class="text-slate-800">${prov}</b></div>
            <div><span class="text-slate-500 block">N° Factura Proveedor</span><b class="font-mono text-navy">${nroComp || 'Sin especificar'}</b></div>
            <div><span class="text-slate-500 block">Fecha</span><b class="text-slate-800">${formatDateAR(fecha)}</b></div>
            <div><span class="text-slate-500 block">Categoría</span><b class="text-slate-800">${cat}</b></div>
            <div><span class="text-slate-500 block">Total Pagado</span><b class="text-rose-700 text-sm">${formatARS(total)}</b></div>
            <div><span class="text-slate-500 block">Estado</span><b class="text-emerald-700">${getRowProp(r, ['Estado pago']) || 'Pagado'}</b></div>
        </div>
        <div class="bg-slate-50 p-2.5 rounded-lg border border-slate-200"><b>Descripción:</b> ${desc}${obs ? `<div class="mt-1 text-slate-600"><b>Obs:</b> ${obs}</div>` : ''}</div>
        ${pagosHtml}
        ${ocsHtml}
    `;
    openModal('modal-detalle-egreso');
}


// Form Submissions

let currentEgresoSaldoFavorInfo = { saldoFavor: 0, absorvido: 0, neto: 0 };
let egresoMultiPagoActive = false;
let egresoPagosRows = [];
let egresoAvailableChequesCache = [];
let egresoPendingOcs = [];
let egresoSelectedOcsMap = {}; // { oid: monto_aplicado }

async function onEgresoProveedorChanged() {
    egresoSelectedOcsMap = {};
    egresoPendingOcs = [];
    await Promise.all([
        checkEgresoProveedorSaldoFavor(),
        loadEgresoOrdenesPendientes()
    ]);
}

async function loadEgresoOrdenesPendientes() {
    const prov = (document.getElementById('e-proveedor')?.value || '').trim();
    const sec = document.getElementById('e-ocs-section');
    const listEl = document.getElementById('e-ocs-list');
    const sumEl = document.getElementById('e-ocs-summary');
    if (!sec || !listEl) return;

    if (!prov) {
        sec.classList.add('hidden');
        egresoPendingOcs = [];
        egresoSelectedOcsMap = {};
        return;
    }

    try {
        const res = await fetch(`/api/egresos/ordenes_pendientes?proveedor=${encodeURIComponent(prov)}&_t=${Date.now()}`);
        const json = await res.json();
        egresoPendingOcs = (json.status === 'success' && Array.isArray(json.ordenes)) ? json.ordenes : [];
        if (egresoPendingOcs.length === 0) {
            sec.classList.add('hidden');
            if (sumEl) sumEl.classList.add('hidden');
            return;
        }
        sec.classList.remove('hidden');
        renderEgresoOcsList();
    } catch (err) {
        console.error("Error cargando OCs pendientes:", err);
        sec.classList.add('hidden');
    }
}

function renderEgresoOcsList() {
    const listEl = document.getElementById('e-ocs-list');
    const sumEl = document.getElementById('e-ocs-summary');
    if (!listEl) return;

    listEl.innerHTML = egresoPendingOcs.map(oc => {
        const oid = oc.id_orden;
        const checked = Object.prototype.hasOwnProperty.call(egresoSelectedOcsMap, oid);
        const applied = checked ? egresoSelectedOcsMap[oid] : oc.saldo;
        const factTag = oc.nro_factura_proveedor ? ` · Fact: <span class="font-mono">${oc.nro_factura_proveedor}</span>` : '';
        return `
            <div class="bg-white p-2.5 rounded-lg border ${checked ? 'border-indigo-400 ring-1 ring-indigo-300' : 'border-slate-200'} flex flex-wrap items-center justify-between gap-2">
                <label class="flex items-center gap-2 cursor-pointer flex-1 min-w-[200px]">
                    <input type="checkbox" ${checked ? 'checked' : ''} onchange="toggleEgresoOcSelection('${oid}')" class="w-4 h-4 rounded text-indigo-600">
                    <div>
                        <span class="font-bold text-navy">${oid}</span>
                        <span class="text-slate-500 text-[11px] ml-1">${formatDateAR(oc.fecha)}${factTag}</span>
                        <div class="text-[11px] text-slate-600 truncate max-w-xs">${oc.detalle || oc.tipo_insumo || '-'}</div>
                    </div>
                </label>
                <div class="flex items-center gap-2">
                    <div class="text-right text-[11px]">
                        <span class="text-slate-500 block">Pendiente</span>
                        <b class="text-rose-700">${formatARS(oc.saldo)}</b>
                    </div>
                    ${checked ? `
                    <div class="w-28">
                        <span class="text-[10px] font-bold text-indigo-700 block">A aplicar ($)</span>
                        <input type="number" step="0.01" min="0.01" max="${oc.saldo}" value="${Number(applied).toFixed(2)}"
                            oninput="updateEgresoOcMonto('${oid}', this.value)"
                            class="w-full p-1 bg-indigo-50 border border-indigo-300 rounded font-bold text-navy text-right text-xs">
                    </div>` : ''}
                </div>
            </div>
        `;
    }).join('');

    const selectedEntries = Object.entries(egresoSelectedOcsMap);
    const totalEl = document.getElementById('e-total');
    if (selectedEntries.length > 0) {
        const sumApplied = Math.round(selectedEntries.reduce((acc, [, v]) => acc + (parseFloat(v) || 0), 0) * 100) / 100;
        if (totalEl) {
            totalEl.value = sumApplied.toFixed(2);
            totalEl.readOnly = true;
            totalEl.classList.add('bg-indigo-50');
        }
        // Auto-fill supplier invoice number if empty and linked OC has one
        const nroEl = document.getElementById('e-nro-comprobante');
        if (nroEl && !nroEl.value.trim()) {
            const invNums = selectedEntries.map(([oid]) => {
                const oc = egresoPendingOcs.find(x => x.id_orden === oid);
                return oc && oc.nro_factura_proveedor ? oc.nro_factura_proveedor : '';
            }).filter(Boolean);
            const uniqueInvs = [...new Set(invNums)];
            if (uniqueInvs.length) nroEl.value = uniqueInvs.join(' / ');
        }
        if (sumEl) {
            const parts = selectedEntries.map(([oid, v]) => {
                const oc = egresoPendingOcs.find(x => x.id_orden === oid);
                const rem = oc ? Math.max(0, Math.round((oc.saldo - (parseFloat(v) || 0)) * 100) / 100) : 0;
                return `${oid}: ${formatARS(v)}${rem > 0.01 ? ` (queda ${formatARS(rem)})` : ' (salda)'}`;
            });
            sumEl.innerHTML = `<span>${selectedEntries.length} OC seleccionada(s): ${parts.join(' · ')}</span><span class="text-indigo-700 text-sm">Total: ${formatARS(sumApplied)}</span>`;
            sumEl.classList.remove('hidden');
        }
        updateEgresoMultiPagosSummary();
        checkEgresoTreasuryFundsRealtime();
    } else {
        if (totalEl) {
            totalEl.readOnly = false;
            totalEl.classList.remove('bg-indigo-50');
        }
        if (sumEl) sumEl.classList.add('hidden');
    }
}

function toggleEgresoOcSelection(oid) {
    const oc = egresoPendingOcs.find(x => x.id_orden === oid);
    if (!oc) return;
    if (Object.prototype.hasOwnProperty.call(egresoSelectedOcsMap, oid)) {
        delete egresoSelectedOcsMap[oid];
    } else {
        egresoSelectedOcsMap[oid] = oc.saldo;
    }
    renderEgresoOcsList();
}

function updateEgresoOcMonto(oid, val) {
    const oc = egresoPendingOcs.find(x => x.id_orden === oid);
    if (!oc) return;
    let num = parseFloat(val) || 0;
    if (num > oc.saldo) num = oc.saldo;
    egresoSelectedOcsMap[oid] = Math.max(0, num);
    const totalEl = document.getElementById('e-total');
    const sumApplied = Math.round(Object.values(egresoSelectedOcsMap).reduce((a, b) => a + (parseFloat(b) || 0), 0) * 100) / 100;
    if (totalEl) totalEl.value = sumApplied.toFixed(2);
    const sumEl = document.getElementById('e-ocs-summary');
    if (sumEl) {
        const parts = Object.entries(egresoSelectedOcsMap).map(([id, v]) => {
            const o = egresoPendingOcs.find(x => x.id_orden === id);
            const rem = o ? Math.max(0, Math.round((o.saldo - (parseFloat(v) || 0)) * 100) / 100) : 0;
            return `${id}: ${formatARS(v)}${rem > 0.01 ? ` (queda ${formatARS(rem)})` : ' (salda)'}`;
        });
        sumEl.innerHTML = `<span>${Object.keys(egresoSelectedOcsMap).length} OC seleccionada(s): ${parts.join(' · ')}</span><span class="text-indigo-700 text-sm">Total: ${formatARS(sumApplied)}</span>`;
    }
    updateEgresoMultiPagosSummary();
    checkEgresoTreasuryFundsRealtime();
}

async function _ensureEgresoAvailableCheques() {
    try {
        const res = await fetch(`/api/cheques/disponibles?_t=${Date.now()}`);
        const json = await res.json();
        egresoAvailableChequesCache = (json.status === 'success' && Array.isArray(json.data)) ? json.data : [];
    } catch (_) {
        egresoAvailableChequesCache = [];
    }
}

async function toggleEgresoMultiPagoMode(forceMulti = null) {
    egresoMultiPagoActive = forceMulti !== null ? Boolean(forceMulti) : !egresoMultiPagoActive;
    const singleWrap = document.getElementById('e-single-pago-wrapper');
    const multiWrap = document.getElementById('e-multi-pago-wrapper');
    const btn = document.getElementById('btn-toggle-e-multipago');
    const singleSel = document.getElementById('e-cuenta-tesoreria');
    const singleChqSel = document.getElementById('e-cheque-id');

    if (egresoMultiPagoActive) {
        if (singleWrap) singleWrap.classList.add('hidden');
        if (multiWrap) multiWrap.classList.remove('hidden');
        if (singleSel) singleSel.required = false;
        if (singleChqSel) singleChqSel.required = false;
        if (btn) btn.innerHTML = `<i class="fa-solid fa-rotate-left mr-1"></i> Volver a un solo medio`;
        await _ensureEgresoAvailableCheques();
        if (egresoPagosRows.length < 2) {
            const liquidAccs = (window.masterLists && window.masterLists.cuentas_tesoreria || []).filter(a => a.tipo !== 'Cheques');
            const defAcc = liquidAccs[0] ? liquidAccs[0].nombre : 'Caja Chica Efectivo';
            const tot = parseFloat(document.getElementById('e-total')?.value || 0);
            egresoPagosRows = [
                { tipo: 'cuenta', cuenta_tesoreria: defAcc, cheque_id: '', monto: tot > 0 ? tot.toFixed(2) : '' },
                { tipo: 'cheque', cuenta_tesoreria: '', cheque_id: '', monto: '' }
            ];
        }
        renderEgresoPagosRows();
    } else {
        if (singleWrap) singleWrap.classList.remove('hidden');
        if (multiWrap) multiWrap.classList.add('hidden');
        if (singleSel) singleSel.required = true;
        if (typeof checkEgresoMedioPago === 'function') checkEgresoMedioPago();
        if (btn) btn.innerHTML = `<i class="fa-solid fa-plus mr-1"></i> Combinar varios medios`;
        egresoPagosRows = [];
        checkEgresoTreasuryFundsRealtime();
    }
}

function addEgresoPagoRow() {
    const liquidAccs = (window.masterLists && window.masterLists.cuentas_tesoreria || []).filter(a => a.tipo !== 'Cheques');
    const defAcc = liquidAccs[0] ? liquidAccs[0].nombre : 'Caja Chica Efectivo';
    egresoPagosRows.push({ tipo: 'cuenta', cuenta_tesoreria: defAcc, cheque_id: '', monto: '' });
    renderEgresoPagosRows();
}

function removeEgresoPagoRow(idx) {
    if (egresoPagosRows.length <= 1) return;
    egresoPagosRows.splice(idx, 1);
    renderEgresoPagosRows();
}

function updateEgresoPagoRowField(idx, field, val) {
    if (!egresoPagosRows[idx]) return;
    egresoPagosRows[idx][field] = val;
    if (field === 'tipo') {
        if (val === 'cheque') {
            egresoPagosRows[idx].cuenta_tesoreria = '';
            egresoPagosRows[idx].cheque_id = '';
            egresoPagosRows[idx].monto = '';
        } else if (val === 'saldo_favor') {
            egresoPagosRows[idx].cuenta_tesoreria = 'Saldo a Favor C/C';
            egresoPagosRows[idx].cheque_id = '';
        } else {
            const liquidAccs = (window.masterLists && window.masterLists.cuentas_tesoreria || []).filter(a => a.tipo !== 'Cheques');
            egresoPagosRows[idx].cuenta_tesoreria = liquidAccs[0] ? liquidAccs[0].nombre : 'Caja Chica Efectivo';
            egresoPagosRows[idx].cheque_id = '';
        }
        renderEgresoPagosRows();
        return;
    }
    if (field === 'cheque_id') {
        const chq = egresoAvailableChequesCache.find(c => String(c.id || c['ID cheque'] || c.ID) === String(val));
        if (chq) {
            const m = parseFloat(chq.monto !== undefined ? chq.monto : (chq['Monto'] || 0));
            egresoPagosRows[idx].monto = m > 0 ? m.toFixed(2) : '';
        }
        renderEgresoPagosRows();
        return;
    }
    updateEgresoMultiPagosSummary();
    checkEgresoTreasuryFundsRealtime();
}

function renderEgresoPagosRows() {
    const container = document.getElementById('e-pagos-rows');
    if (!container) return;
    const liquidAccs = (window.masterLists && window.masterLists.cuentas_tesoreria || []).filter(a => a.tipo !== 'Cheques');
    const selectedChqIds = new Set(egresoPagosRows.map(r => r.cheque_id).filter(Boolean));

    container.innerHTML = egresoPagosRows.map((row, idx) => {
        const accOpts = liquidAccs.map(a => `<option value="${a.nombre}" ${row.cuenta_tesoreria === a.nombre ? 'selected' : ''}>${a.nombre} (${a.tipo})</option>`).join('');
        const chqOpts = `<option value="">Seleccionar cheque disponible...</option>` + egresoAvailableChequesCache.map(c => {
            const cid = String(c.id || c['ID cheque'] || c.ID || '');
            const usedElsewhere = selectedChqIds.has(cid) && row.cheque_id !== cid;
            const m = parseFloat(c.monto !== undefined ? c.monto : (c['Monto'] || 0));
            const nro = c.nro_cheque || c['N° cheque'] || '';
            const bco = c.banco || c['Banco'] || '';
            return `<option value="${cid}" ${row.cheque_id === cid ? 'selected' : ''} ${usedElsewhere ? 'disabled' : ''}>${cid} · ${bco} N° ${nro} (${formatARS(m)})${usedElsewhere ? ' [Ya elegido]' : ''}</option>`;
        }).join('');

        let detailSelector = '';
        if (row.tipo === 'cheque') {
            detailSelector = `<select onchange="updateEgresoPagoRowField(${idx}, 'cheque_id', this.value)" class="w-full p-2 bg-amber-50 border border-amber-300 rounded-lg font-bold text-amber-950 text-xs">${chqOpts}</select>`;
        } else if (row.tipo === 'saldo_favor') {
            detailSelector = `<div class="p-2 bg-emerald-50 border border-emerald-200 rounded-lg font-bold text-emerald-800 text-xs">Saldo a Favor C/C</div>`;
        } else {
            detailSelector = `<select onchange="updateEgresoPagoRowField(${idx}, 'cuenta_tesoreria', this.value)" class="w-full p-2 bg-white border border-slate-200 rounded-lg font-bold text-slate-800 text-xs">${accOpts}</select>`;
        }

        return `
            <div class="bg-white p-2.5 rounded-xl border border-slate-200 grid grid-cols-12 gap-2 items-center">
                <div class="col-span-3">
                    <select onchange="updateEgresoPagoRowField(${idx}, 'tipo', this.value)" class="w-full p-2 bg-slate-50 border border-slate-200 rounded-lg font-bold text-xs">
                        <option value="cuenta" ${row.tipo === 'cuenta' ? 'selected' : ''}>Cuenta / Transf. / Efec.</option>
                        <option value="cheque" ${row.tipo === 'cheque' ? 'selected' : ''}>Cheque Cartera / Propio</option>
                        <option value="saldo_favor" ${row.tipo === 'saldo_favor' ? 'selected' : ''}>Saldo a Favor C/C</option>
                    </select>
                </div>
                <div class="col-span-5">${detailSelector}</div>
                <div class="col-span-3">
                    <input type="number" step="0.01" min="0.01" value="${row.monto !== '' ? row.monto : ''}"
                        ${row.tipo === 'cheque' ? 'readonly' : ''}
                        oninput="updateEgresoPagoRowField(${idx}, 'monto', this.value)"
                        placeholder="Importe $"
                        class="w-full p-2 ${row.tipo === 'cheque' ? 'bg-slate-100' : 'bg-white'} border border-slate-200 rounded-lg font-bold text-navy text-right text-xs">
                </div>
                <div class="col-span-1 text-right">
                    ${egresoPagosRows.length > 1 ? `<button type="button" onclick="removeEgresoPagoRow(${idx})" class="text-rose-500 hover:text-rose-700 cursor-pointer"><i class="fa-solid fa-trash-can"></i></button>` : ''}
                </div>
            </div>
        `;
    }).join('');
    updateEgresoMultiPagosSummary();
}

function updateEgresoMultiPagosSummary() {
    if (!egresoMultiPagoActive) return;
    const lbl = document.getElementById('e-pagos-balance-lbl');
    if (!lbl) return;
    const total = parseFloat(document.getElementById('e-total')?.value || 0);
    const sum = Math.round(egresoPagosRows.reduce((a, r) => a + (parseFloat(r.monto) || 0), 0) * 100) / 100;
    const diff = Math.round((total - sum) * 100) / 100;
    if (Math.abs(diff) <= 0.01 && total > 0) {
        lbl.innerHTML = `<span class="text-emerald-700"><i class="fa-solid fa-circle-check mr-1"></i>Medios: ${formatARS(sum)} = Total ${formatARS(total)}</span>`;
    } else if (diff > 0.01) {
        lbl.innerHTML = `<span class="text-amber-700">Medios: ${formatARS(sum)} · Falta cubrir: ${formatARS(diff)}</span>`;
    } else {
        lbl.innerHTML = `<span class="text-rose-700">Medios: ${formatARS(sum)} · Excede por: ${formatARS(Math.abs(diff))}</span>`;
    }
}

function onEgresoTotalInput() {
    const totalInput = document.getElementById('e-total');
    if (totalInput && totalInput.value !== '') {
        const val = parseFloat(totalInput.value);
        if (isNaN(val) || val < 0) {
            totalInput.value = '';
        }
    }
    updateEgresoMultiPagosSummary();
    checkEgresoProveedorSaldoFavor();
    checkEgresoOverpayment();
    checkEgresoTreasuryFundsRealtime();
}

async function checkEgresoProveedorSaldoFavor() {
    const provSelect = document.getElementById('e-proveedor');
    const totalInput = document.getElementById('e-total');
    const sfBox = document.getElementById('container-e-saldo-favor');
    const sfAmtLbl = document.getElementById('e-disp-saldo-favor-amt');
    const breakdownBox = document.getElementById('e-saldo-favor-breakdown');
    const lblTotal = document.getElementById('e-sf-lbl-total');
    const lblAbsorvido = document.getElementById('e-sf-lbl-absorvido');
    const lblNeto = document.getElementById('e-sf-lbl-neto');
    const msgGuidance = document.getElementById('e-sf-msg-guidance');
    const labelCuentaTesoreria = document.getElementById('label-e-cuenta-tesoreria');

    if (!provSelect || !sfBox || !sfAmtLbl) return;

    const provName = provSelect.value || '';
    if (!provName || provName === '') {
        sfBox.classList.add('hidden');
        currentEgresoSaldoFavorInfo = { saldoFavor: 0, absorvido: 0, neto: 0 };
        if (labelCuentaTesoreria) labelCuentaTesoreria.innerHTML = `<i class="fa-solid fa-building-columns text-rose-600 mr-1"></i>Cuenta de Tesorería / Medio de Pago *`;
        return;
    }

    try {
        const res = await fetch(`/api/proveedores/saldo/${encodeURIComponent(provName)}`);
        const json = await res.json();
        if (json.status === 'success' && json.saldo_favor > 0.01) {
            const saldoFavor = json.saldo_favor;
            sfAmtLbl.innerText = formatARS(saldoFavor);
            sfBox.classList.remove('hidden');

            const totalEgreso = parseFloat(totalInput?.value || 0);
            if (totalEgreso > 0) {
                const absorvido = Math.min(totalEgreso, saldoFavor);
                const neto = Math.max(0, totalEgreso - absorvido);
                currentEgresoSaldoFavorInfo = { saldoFavor, absorvido, neto };

                lblTotal.innerText = formatARS(totalEgreso);
                lblAbsorvido.innerText = `-${formatARS(absorvido)}`;
                lblNeto.innerText = formatARS(neto);
                breakdownBox.classList.remove('hidden');

                if (neto === 0) {
                    msgGuidance.innerHTML = `🟢 <strong>Tu Saldo a Favor cubre el 100% de este egreso (${formatARS(totalEgreso)}).</strong> No tenés que ingresar nuevo dinero de Tesorería.`;
                    if (labelCuentaTesoreria) labelCuentaTesoreria.innerHTML = `<i class="fa-solid fa-building-columns text-rose-600 mr-1"></i>Cuenta de Tesorería / Medio de Pago (Cubierto con Saldo a Favor) *`;
                    const eCuentaSelect = document.getElementById('e-cuenta-tesoreria');
                    if (eCuentaSelect && (!eCuentaSelect.value || eCuentaSelect.value === 'Efectivo')) {
                        usarSaldoFavorEgresoDirecto();
                    }
                } else {
                    msgGuidance.innerHTML = `💡 <strong>Tu Saldo a Favor absorbe ${formatARS(absorvido)}.</strong> Únicamente debes desembolsar el remanente de <strong>${formatARS(neto)}</strong> hoy.`;
                    if (labelCuentaTesoreria) labelCuentaTesoreria.innerHTML = `<i class="fa-solid fa-building-columns text-rose-600 mr-1"></i>Cuenta de Tesorería / Medio de Pago (para abonar el remanente de ${formatARS(neto)}) *`;
                }
            } else {
                breakdownBox.classList.add('hidden');
                currentEgresoSaldoFavorInfo = { saldoFavor, absorvido: 0, neto: 0 };
                msgGuidance.innerText = 'Podés usar este crédito previo para abonar este egreso sin ingresar dinero de Tesorería.';
                if (labelCuentaTesoreria) labelCuentaTesoreria.innerHTML = `<i class="fa-solid fa-building-columns text-rose-600 mr-1"></i>Cuenta de Tesorería / Medio de Pago *`;
            }
        } else {
            sfBox.classList.add('hidden');
            currentEgresoSaldoFavorInfo = { saldoFavor: 0, absorvido: 0, neto: 0 };
            if (labelCuentaTesoreria) labelCuentaTesoreria.innerHTML = `<i class="fa-solid fa-building-columns text-rose-600 mr-1"></i>Cuenta de Tesorería / Medio de Pago *`;
        }
    } catch (e) {
        console.error("Error al verificar saldo a favor del proveedor en egresos:", e);
        sfBox.classList.add('hidden');
        currentEgresoSaldoFavorInfo = { saldoFavor: 0, absorvido: 0, neto: 0 };
    }
    checkEgresoTreasuryFundsRealtime();
}

function usarSaldoFavorEgresoDirecto() {
    const sel = document.getElementById('e-cuenta-tesoreria');
    if (!sel) return;

    let sfOpt = Array.from(sel.options).find(o => o.value === 'Saldo a Favor C/C');
    if (!sfOpt) {
        sfOpt = document.createElement('option');
        sfOpt.value = 'Saldo a Favor C/C';
        sfOpt.innerText = '🟢 Saldo a Favor C/C (Crédito Proveedor)';
        sel.appendChild(sfOpt);
    }
    sel.value = 'Saldo a Favor C/C';
    toggleMedioPagoEgresoDirecto();
    showToast("¡Medio de pago asignado como Saldo a Favor C/C!");
}

async function toggleMedioPagoEgresoDirecto() {
    const sel = document.getElementById('e-cuenta-tesoreria');
    const container = document.getElementById('e-cheque-container');
    const chequeSel = document.getElementById('e-cheque-id');
    if (!sel || !container || !chequeSel) return;

    const val = sel.value || '';
    const isCheque = val.toLowerCase().includes('cheque');

    if (isCheque) {
        container.classList.remove('hidden');
        chequeSel.required = true;
        chequeSel.innerHTML = `<option value="">Cargando cheques disponibles...</option>`;
        try {
            const res = await fetch(`/api/cheques/disponibles?_t=${Date.now()}`);
            const json = await res.json();
            if (json.status === 'success' && json.data.length > 0) {
                chequeSel.innerHTML = `<option value="">Seleccionar Cheque de Cartera / Propio...</option>` +
                    json.data.map(c => {
                        const chqId = c.id || c['ID cheque'] || c.ID || '';
                        const banco = c.banco || c['Banco'] || '';
                        const nro = c.nro_cheque || c['N° cheque'] || c['Nro cheque'] || c.nro || '';
                        const monto = c.monto !== undefined ? c.monto : (c['Monto'] || 0);
                        const emisor = c.emisor || c['Emisor/Cliente'] || c['Emisor'] || c.cliente || '';
                        return `<option value="${chqId}" data-monto="${monto}">${chqId} | ${banco} N° ${nro} (${formatARS(monto)}) - Emisor: ${emisor}</option>`;
                    }).join('');
            } else {
                chequeSel.innerHTML = `<option value="">No hay cheques disponibles en cartera</option>`;
            }
        } catch (err) {
            console.error("Error al cargar cheques para egreso directo:", err);
            chequeSel.innerHTML = `<option value="">Error al cargar cheques</option>`;
        }
    } else {
        container.classList.add('hidden');
        chequeSel.required = false;
        chequeSel.value = '';
        checkEgresoOverpayment();
    }

    // Re-evaluar en tiempo real la disponibilidad de fondos para la cuenta seleccionada
    checkEgresoTreasuryFundsRealtime();
}

function checkEgresoOverpayment() {
    const chequeSel = document.getElementById('e-cheque-id');
    const totalInput = document.getElementById('e-total');
    const overpayBox = document.getElementById('e-overpay-box');
    if (!chequeSel || !totalInput || !overpayBox) return;

    const opt = chequeSel.options[chequeSel.selectedIndex];
    const chequeMonto = opt ? parseFloat(opt.getAttribute('data-monto') || 0) : 0;
    const totalEgreso = parseFloat(totalInput.value || 0);

    const targetAmount = (currentEgresoSaldoFavorInfo && currentEgresoSaldoFavorInfo.absorvido > 0)
        ? currentEgresoSaldoFavorInfo.neto
        : totalEgreso;

    const radioSaldoFavor = document.querySelector('input[name="e_vuelto_opcion"][value="saldo_favor"]');
    if (radioSaldoFavor && !document.querySelector('input[name="e_vuelto_opcion"]:checked')) {
        radioSaldoFavor.checked = true;
    }

    toggleEgresoVueltoAccountSelector();

    if (chequeMonto > targetAmount && targetAmount >= 0 && chequeMonto > 0) {
        const dif = chequeMonto - targetAmount;
        document.getElementById('e-monto-cheque-lbl').innerText = formatARS(chequeMonto);
        document.getElementById('e-monto-egreso-lbl').innerText = formatARS(targetAmount);
        document.getElementById('e-monto-excedente-lbl').innerText = formatARS(dif);
        document.getElementById('e-vuelto-monto').value = dif.toFixed(2);

        const vCuentaSelect = document.getElementById('e-vuelto-cuenta');
        if (vCuentaSelect && typeof currentTesoreriaAccounts !== 'undefined') {
            const accs = currentTesoreriaAccounts.filter(a => a.tipo !== 'Cheques');
            vCuentaSelect.innerHTML = accs.map(a => `<option value="${a.nombre}">${a.nombre}</option>`).join('');
        }

        overpayBox.classList.remove('hidden');
    } else {
        overpayBox.classList.add('hidden');
    }
}

function toggleEgresoVueltoAccountSelector() {
    const radioVuelto = document.querySelector('input[name="e_vuelto_opcion"]:checked');
    const isVuelto = radioVuelto && radioVuelto.value === 'vuelto_recibido';
    const detailsBox = document.getElementById('e-vuelto-details');
    if (detailsBox) {
        if (isVuelto) detailsBox.classList.remove('hidden');
        else detailsBox.classList.add('hidden');
    }
}

function toggleEgresoVueltoMedioFields() {
    const radioMedio = document.querySelector('input[name="e_vuelto_medio"]:checked');
    const isCheque = radioMedio && radioMedio.value === 'cheque';
    const chqFields = document.getElementById('e-vuelto-cheque-fields');
    const cuentaContainer = document.getElementById('e-vuelto-cuenta-container');

    if (chqFields) {
        if (isCheque) chqFields.classList.remove('hidden');
        else chqFields.classList.add('hidden');
    }
    if (cuentaContainer) {
        if (isCheque) cuentaContainer.classList.add('hidden');
        else cuentaContainer.classList.remove('hidden');
    }
}

function loadCustomEgresoCategorias() {
    try { localStorage.removeItem('custom_egreso_categories'); } catch (e) {}
    const allCats = getUnifiedCategoriasList();
    
    const targetSelectIds = ['e-categoria', 'filter-egresos-categoria', 'o-tipo-insumo', 'filter-ord-tipo', 'mp-rubro'];
    targetSelectIds.forEach(sId => {
        const sel = document.getElementById(sId);
        if (!sel) return;
        const currVal = sel.value;
        const isFilterEgresos = (sId === 'filter-egresos-categoria');
        const isFilterOrd = (sId === 'filter-ord-tipo');
        const isMpRubro = (sId === 'mp-rubro');
        const placeholder = isFilterEgresos ? 'Todos los Rubros / Categorías' :
                           isFilterOrd ? 'Todos los Insumos / Rubros' :
                           isMpRubro ? 'Seleccione Tipo de Proveedor...' :
                           (sId === 'o-tipo-insumo') ? 'Seleccionar Tipo de Insumo / Rubro...' :
                           'Seleccionar Categoría...';
        const defaultVal = '';
        
        sel.innerHTML = `<option value="${defaultVal}">${placeholder}</option>` +
            allCats.map(c => `<option value="${c}">${c}</option>`).join('');
        if (currVal && Array.from(sel.options).some(o => o.value.toLowerCase() === currVal.toLowerCase())) {
            sel.value = currVal;
        }
    });
}

async function promptAgregarCategoriaEgreso() {
    let nombreCat = '';
    return runConfirmedGuardedAction(
        'add-categoria-egreso',
        async () => {
            const nuevaCat = await showPromptModal({
                title: "Nueva Categoría de Gasto",
                message: "Crea una categoría personalizada para clasificar los egresos de la empresa.",
                label: "Nombre de la Categoría *",
                placeholder: "Ej: Alquiler Oficina, Impuestos Municipales, Servicios...",
                iconClass: "fa-solid fa-tags text-rose-600 text-xl",
                confirmText: "Agregar Categoría",
                errorMessage: "Por favor, ingresa el nombre de la categoría."
            });
            if (!nuevaCat || !nuevaCat.trim()) return false;
            nombreCat = nuevaCat.trim();
            return true;
        },
        async (guard) => {
            try {
                const res = await fetch('/api/categorias/add', {
                    method: 'POST',
                    headers: guard.headers({ 'Content-Type': 'application/json' }),
                    body: JSON.stringify({ categoria: nombreCat })
                });
                const json = await res.json();
                if (json.status === 'success') {
                    guard.outcome = 'success';
                } else {
                    guard.outcome = 'rejected';
                    showToast("Advertencia: No se pudo guardar en base de datos: " + (json.message || ''), "warning");
                }
            } catch (err) {
                guard.outcome = (err && err.unconfirmed) ? 'unconfirmed' : 'rejected';
                console.error("Error al persistir categoría en backend:", err);
                if (err && err.unconfirmed) return;
            }

            // Recargar maestros desde la base de datos para sincronizar todos los selects de inmediato
            if (typeof loadMasterLists === 'function') {
                await loadMasterLists();
            } else {
                const allCats = getUnifiedCategoriasList([nombreCat]);
                const targetSelectIds = ['e-categoria', 'filter-egresos-categoria', 'o-tipo-insumo', 'filter-ord-tipo', 'mp-rubro'];
                targetSelectIds.forEach(sId => {
                    const el = document.getElementById(sId);
                    if (el) {
                        const placeholder = (sId === 'filter-egresos-categoria') ? 'Todos los Rubros / Categorías' :
                                           (sId === 'filter-ord-tipo') ? 'Todos los Insumos / Rubros' :
                                           (sId === 'mp-rubro') ? 'Seleccione Tipo de Proveedor...' :
                                           (sId === 'o-tipo-insumo') ? 'Seleccionar Tipo de Insumo / Rubro...' :
                                           'Seleccionar Categoría...';

                        el.innerHTML = `<option value="">${placeholder}</option>` +
                            allCats.map(c => `<option value="${c}">${c}</option>`).join('');
                    }
                });
            }

            const sel = document.getElementById('e-categoria');
            if (sel) {
                sel.value = nombreCat;
                if (typeof onEgresoCategoriaChanged === 'function') onEgresoCategoriaChanged();
            }

            showToast(`¡Categoría "${nombreCat}" guardada en la base de datos y disponible en todos los selectores!`);
        },
        { label: 'Guardando…' }
    );
}

function onEgresoCategoriaChanged() {
    const catEl = document.getElementById('e-categoria');
    if (!catEl) return;
    const cat = catEl.value;

    const titleTextEl = document.getElementById('modal-e-title-text');
    const iconEl = document.getElementById('modal-e-icon');
    const containerLitros = document.getElementById('container-e-litros');
    const litrosInput = document.getElementById('e-litros');
    const unidadSel = document.getElementById('e-unidad');

    if (titleTextEl) {
        titleTextEl.textContent = `Registrar Egreso: ${cat}`;
    }

    if (iconEl) {
        let iconClass = "fa-solid fa-receipt text-rose-600";
        if (cat === "Combustible") iconClass = "fa-solid fa-gas-pump text-rose-600";
        else if (cat === "Reparaciones") iconClass = "fa-solid fa-wrench text-rose-600";
        else if (cat === "Repuestos") iconClass = "fa-solid fa-gears text-rose-600";
        else if (cat === "Seguros") iconClass = "fa-solid fa-shield-halved text-rose-600";
        else if (cat === "Telepase") iconClass = "fa-solid fa-road text-rose-600";
        else if (cat.includes("Luz")) iconClass = "fa-solid fa-bolt text-rose-600";
        else if (cat.includes("Internet") || cat.includes("Telefonía")) iconClass = "fa-solid fa-wifi text-rose-600";
        else if (cat === "CADMAN") iconClass = "fa-solid fa-building-columns text-rose-600";
        else if (cat.includes("Comisión")) iconClass = "fa-solid fa-handshake text-rose-600";
        iconEl.className = iconClass;
    }

    if (containerLitros) {
        if (cat === "Combustible") {
            containerLitros.classList.remove('hidden');
        } else {
            containerLitros.classList.add('hidden');
            if (litrosInput) litrosInput.value = '';
        }
    }

    const vehicleCategories = ['Combustible', 'Reparaciones', 'Repuestos', 'Seguros', 'Telepase'];
    if (unidadSel) {
        let sinUnidadOpt = Array.from(unidadSel.options).find(opt => opt.value === 'Sin Unidad / Oficina General');
        if (!sinUnidadOpt) {
            const opt = document.createElement('option');
            opt.value = 'Sin Unidad / Oficina General';
            opt.textContent = 'Sin Unidad / Oficina General';
            unidadSel.insertBefore(opt, unidadSel.options[1] || null);
        }

        if (!vehicleCategories.includes(cat)) {
            unidadSel.value = 'Sin Unidad / Oficina General';
        }
    }
}

let cachedTreasuryAccounts = [];

async function checkTreasuryDisponibilidadClientSide(cuentaVal, montoVal, alertId, btnId) {
    const alertEl = document.getElementById(alertId);
    if (!alertEl) return true;

    const monto = parseFloat(montoVal) || 0;
    const cuentaStr = String(cuentaVal || '').trim().toLowerCase();

    if (monto <= 0.01 || !cuentaStr || cuentaStr.includes('saldo a favor') || cuentaStr.includes('cheque')) {
        alertEl.classList.add('hidden');
        alertEl.innerHTML = '';
        if (btnId) {
            const btn = document.getElementById(btnId);
            if (btn) btn.disabled = false;
        }
        return true;
    }

    try {
        if (!cachedTreasuryAccounts || cachedTreasuryAccounts.length === 0) {
            const res = await fetch('/api/tesoreria/summary');
            const data = await res.json();
            if (data.status === 'success' && data.accounts) {
                cachedTreasuryAccounts = data.accounts;
            }
        }
    } catch(e) {}

    let matchedAcc = cachedTreasuryAccounts.find(a => 
        (a.nombre || '').toLowerCase() === cuentaStr || (a.id || '').toLowerCase() === cuentaStr
    );

    if (!matchedAcc) {
        matchedAcc = cachedTreasuryAccounts.find(a => {
            const nombL = (a.nombre || '').toLowerCase();
            return nombL.includes(cuentaStr) || cuentaStr.includes(nombL) ||
                ((cuentaStr.includes('efectivo') || cuentaStr.includes('caja')) && (a.tipo === 'Efectivo' || nombL.includes('caja'))) ||
                (cuentaStr.includes('cordoba') && nombL.includes('cordoba')) ||
                (cuentaStr.includes('galicia') && nombL.includes('galicia')) ||
                (cuentaStr.includes('macro') && nombL.includes('macro')) ||
                (cuentaStr.includes('mercado') && nombL.includes('mercado'));
        });
    }

    if (matchedAcc) {
        const saldoDisp = parseFloat(matchedAcc.saldo_calculado || 0);
        if (monto > saldoDisp) {
            const accName = matchedAcc.nombre || cuentaVal;
            alertEl.classList.remove('hidden');
            alertEl.innerHTML = `
                <div class="flex items-start gap-2.5">
                    <i class="fa-solid fa-triangle-exclamation text-rose-600 text-lg shrink-0 mt-0.5 animate-pulse"></i>
                    <div>
                        <div class="font-black text-rose-900 text-xs uppercase tracking-wide">⛔ FONDOS INSUFICIENTES EN ${accName.toUpperCase()}</div>
                        <div class="text-[11.5px] font-semibold text-rose-800 mt-0.5">
                            La cuenta <strong>"${accName}"</strong> dispone únicamente de <strong class="text-rose-950 font-black">${formatARS(saldoDisp)}</strong>.<br>
                            No puedes realizar un pago/desembolso de <strong class="text-rose-950 font-black">${formatARS(monto)}</strong> porque dejaría la caja/cuenta con saldo negativo en la realidad.
                        </div>
                        <div class="text-[10.5px] font-medium text-rose-700 mt-1">
                            💡 <strong>¿Cómo solucionarlo?</strong> Reduce el monto en efectivo, repón fondos en la caja o selecciona otro medio de pago / cuenta de tesorería.
                        </div>
                    </div>
                </div>
            `;
            if (btnId) {
                const btn = document.getElementById(btnId);
                if (btn) btn.disabled = true;
            }
            return false;
        }
    }

    alertEl.classList.add('hidden');
    alertEl.innerHTML = '';
    if (btnId) {
        const btn = document.getElementById(btnId);
        if (btn) btn.disabled = false;
    }
    return true;
}

async function checkEgresoTreasuryFundsRealtime() {
    if (egresoMultiPagoActive) {
        const alertEl = document.getElementById('alert-e-fondos');
        const btn = document.getElementById('btn-submit-egreso');
        const perAcc = {};
        for (const r of (egresoPagosRows || [])) {
            if (r.tipo === 'cuenta' && r.cuenta_tesoreria) {
                perAcc[r.cuenta_tesoreria] = (perAcc[r.cuenta_tesoreria] || 0) + (parseFloat(r.monto) || 0);
            }
        }
        for (const [cta, amt] of Object.entries(perAcc)) {
            if (amt > 0.01) {
                const ok = await checkTreasuryDisponibilidadClientSide(cta, amt, 'alert-e-fondos', 'btn-submit-egreso');
                if (!ok) return;
            }
        }
        if (alertEl) { alertEl.classList.add('hidden'); alertEl.innerHTML = ''; }
        if (btn) btn.disabled = false;
        return;
    }
    const cuentaVal = document.getElementById('e-cuenta-tesoreria')?.value || '';
    const totalVal = parseFloat(document.getElementById('e-total')?.value || 0);
    const sfAbsorvido = (currentEgresoSaldoFavorInfo && currentEgresoSaldoFavorInfo.absorvido > 0) ? currentEgresoSaldoFavorInfo.absorvido : 0;
    const netoDesembolso = Math.max(0, totalVal - sfAbsorvido);

    checkTreasuryDisponibilidadClientSide(cuentaVal, netoDesembolso, 'alert-e-fondos', 'btn-submit-egreso');
}

function openNuevoEgresoModal() {
    const form = document.getElementById('form-egreso');
    if (form) form.reset();
    if (document.getElementById('e-fecha')) document.getElementById('e-fecha').value = new Date().toISOString().split('T')[0];
    if (document.getElementById('e-nro-comprobante')) document.getElementById('e-nro-comprobante').value = '';
    if (document.getElementById('e-detalle')) document.getElementById('e-detalle').value = '';
    if (document.getElementById('e-ivapct')) document.getElementById('e-ivapct').value = '21';

    egresoSelectedOcsMap = {};
    egresoPendingOcs = [];
    const ocsSec = document.getElementById('e-ocs-section');
    if (ocsSec) ocsSec.classList.add('hidden');
    const totalEl = document.getElementById('e-total');
    if (totalEl) { totalEl.readOnly = false; totalEl.classList.remove('bg-indigo-50'); }

    toggleEgresoMultiPagoMode(false);

    // Limpiar alertas de fondos previas y re-habilitar botón de envío
    const alertEl = document.getElementById('alert-e-fondos');
    if (alertEl) {
        alertEl.classList.add('hidden');
        alertEl.innerHTML = '';
    }
    const btnSubmit = document.getElementById('btn-submit-egreso');
    if (btnSubmit) btnSubmit.disabled = false;

    currentEgresoSaldoFavorInfo = { saldoFavor: 0, absorvido: 0, neto: 0 };
    loadCustomEgresoCategorias();
    updateEgresosCategoriaFilter(currentEgresosData);
    onEgresoCategoriaChanged();
    checkEgresoProveedorSaldoFavor();
    toggleMedioPagoEgresoDirecto();
    openModal('modal-egreso');
}

async function submitEgreso(e) {
    e.preventDefault();
    if (typeof isFormSubmitting === 'function' && isFormSubmitting(e)) return;
    const cuentaTesoreria = document.getElementById('e-cuenta-tesoreria')?.value || '';
    const chequeId = document.getElementById('e-cheque-id')?.value || '';
    const fechaVal = document.getElementById('e-fecha')?.value || new Date().toISOString().split('T')[0];
    const nroComprobante = (document.getElementById('e-nro-comprobante')?.value || '').trim();
    const detalleTxt = (document.getElementById('e-detalle')?.value || '').trim();

    const radioVuelto = document.querySelector('input[name="e_vuelto_opcion"]:checked');
    const vueltoOpcion = radioVuelto ? radioVuelto.value : 'saldo_favor';
    const vueltoMonto = parseFloat(document.getElementById('e-vuelto-monto')?.value || 0);
    const vueltoCuenta = document.getElementById('e-vuelto-cuenta')?.value || 'Caja Chica Efectivo';

    const radioMedio = document.querySelector('input[name="e_vuelto_medio"]:checked');
    const vueltoMedio = radioMedio ? radioMedio.value : 'efectivo';

    const vueltoChqBanco = document.getElementById('e-vuelto-chq-banco')?.value || '';
    const vueltoChqNro = document.getElementById('e-vuelto-chq-nro')?.value || '';
    const vueltoChqEmisor = document.getElementById('e-vuelto-chq-emisor')?.value || '';
    const vueltoChqVencimiento = document.getElementById('e-vuelto-chq-vencimiento')?.value || '';

    const totalVal = parseFloat(document.getElementById('e-total')?.value) || 0;
    if (totalVal <= 0) {
        showToast('El importe total del egreso debe ser mayor a 0.', 'error');
        return;
    }

    const litrosRaw = document.getElementById('e-litros')?.value;
    if (litrosRaw !== undefined && litrosRaw !== null && litrosRaw !== '') {
        const litrosVal = parseFloat(litrosRaw);
        if (isNaN(litrosVal) || litrosVal < 0) {
            showToast('La cantidad de litros no puede ser un valor negativo.', 'error');
            return;
        }
    }

    // Build multi-OC imputations if any selected
    const ordenesCompraPayload = Object.entries(egresoSelectedOcsMap)
        .filter(([, m]) => parseFloat(m) > 0)
        .map(([oid, m]) => ({ id_orden: oid, monto_aplicado: Math.round(parseFloat(m) * 100) / 100 }));

    // Build multi-payment methods if active
    let pagosPayload = undefined;
    if (egresoMultiPagoActive) {
        pagosPayload = [];
        for (let i = 0; i < egresoPagosRows.length; i++) {
            const r = egresoPagosRows[i];
            const m = Math.round((parseFloat(r.monto) || 0) * 100) / 100;
            if (m <= 0) {
                showToast(`El importe del medio de pago #${i + 1} debe ser mayor a $0.`, 'error');
                return;
            }
            if (r.tipo === 'cheque') {
                if (!r.cheque_id) { showToast(`Seleccioná un cheque en el medio #${i + 1}.`, 'error'); return; }
                pagosPayload.push({ medio: 'Cheque', cheque_id: r.cheque_id, monto: m });
            } else if (r.tipo === 'saldo_favor') {
                pagosPayload.push({ medio: 'Saldo a Favor C/C', cuenta_tesoreria: 'Saldo a Favor C/C', monto: m });
            } else {
                if (!r.cuenta_tesoreria) { showToast(`Seleccioná la cuenta de Tesorería en el medio #${i + 1}.`, 'error'); return; }
                pagosPayload.push({ medio: r.cuenta_tesoreria, cuenta_tesoreria: r.cuenta_tesoreria, monto: m });
            }
        }
        const sumP = Math.round(pagosPayload.reduce((a, b) => a + b.monto, 0) * 100) / 100;
        if (Math.abs(sumP - totalVal) > 0.01) {
            showToast(`La suma de los medios de pago (${formatARS(sumP)}) debe coincidir con el total (${formatARS(totalVal)}).`, 'error');
            return;
        }
    }

    const sfAbsorvido = (!egresoMultiPagoActive && currentEgresoSaldoFavorInfo && currentEgresoSaldoFavorInfo.absorvido > 0) ? currentEgresoSaldoFavorInfo.absorvido : 0;
    const sfNeto = (!egresoMultiPagoActive && currentEgresoSaldoFavorInfo && currentEgresoSaldoFavorInfo.absorvido > 0) ? currentEgresoSaldoFavorInfo.neto : totalVal;

    const payload = {
        fecha: fechaVal,
        categoria: document.getElementById('e-categoria').value,
        proveedor: document.getElementById('e-proveedor').value,
        nro_comprobante: nroComprobante,
        detalle: detalleTxt || undefined,
        observaciones: detalleTxt,
        unidad: document.getElementById('e-unidad').value,
        cantidad_litros: document.getElementById('e-litros').value,
        total: totalVal,
        cuenta_tesoreria: egresoMultiPagoActive ? '' : cuentaTesoreria,
        cheque_id: egresoMultiPagoActive ? '' : chequeId,
        pagos: pagosPayload,
        ordenes_compra: ordenesCompraPayload.length ? ordenesCompraPayload : undefined,
        saldo_favor_aplicado: sfAbsorvido,
        monto_neto_desembolso: sfNeto,
        opcion_sobrepago: vueltoOpcion,
        vuelto_opcion: vueltoOpcion,
        vuelto_monto: vueltoMonto,
        vuelto_cuenta: vueltoCuenta,
        vuelto_medio: vueltoMedio,
        vuelto_chq_banco: vueltoChqBanco,
        vuelto_chq_nro: vueltoChqNro,
        vuelto_chq_emisor: vueltoChqEmisor,
        vuelto_chq_vencimiento: vueltoChqVencimiento
    };

    const btnSubmit = document.getElementById('btn-submit-egreso');
    const guard = typeof beginFormSubmitGuard === 'function' ? beginFormSubmitGuard(e, { button: btnSubmit, label: 'Guardando…' }) : null;
    if (typeof beginFormSubmitGuard === 'function' && !guard) return;

    try {
        const res = await fetch('/api/egresos/add', {
            method: 'POST',
            headers: guard ? guard.headers({ 'Content-Type': 'application/json' }) : { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const json = await res.json();
        if (res.ok && json.status === 'success') {
            if (guard) markGuardOutcome(guard, 'success');
            closeModal('modal-egreso');
            cachedTreasuryAccounts = [];

            const searchInput = document.getElementById('search-egresos');
            if (searchInput) searchInput.value = '';
            const catFilter = document.getElementById('filter-egresos-categoria');
            if (catFilter) catFilter.value = '';
            const mesFilter = document.getElementById('filter-egresos-mes');
            if (mesFilter) mesFilter.value = '';
            const qncFilter = document.getElementById('filter-egresos-quincena');
            if (qncFilter) qncFilter.value = '';
            const medioFilter = document.getElementById('filter-egresos-medio');
            if (medioFilter) medioFilter.value = '';

            await Promise.all([
                loadEgresosData(),
                loadChequesData(),
                typeof loadOrdenesCompraData === 'function' ? loadOrdenesCompraData() : Promise.resolve(),
                typeof loadTesoreriaData === 'function' ? loadTesoreriaData() : Promise.resolve(),
                loadDashboardData()
            ]);
            showToast(`Egreso guardado correctamente (${json.id}).`);
        } else {
            const alertEl = document.getElementById('alert-e-fondos');
            if (alertEl) {
                alertEl.classList.remove('hidden');
                alertEl.innerHTML = `
                    <div class="flex items-start gap-2.5">
                        <i class="fa-solid fa-circle-exclamation text-rose-600 text-lg shrink-0 mt-0.5 animate-bounce"></i>
                        <div>
                            <div class="font-black text-rose-900 text-xs uppercase tracking-wide">${(json.db_unavailable || json.unconfirmed) ? '🚨 SIN CONEXIÓN CON LA BASE DE DATOS (SUPABASE)' : ((json.message || '').toLowerCase().includes('fondos insuficientes') ? '⛔ OPERACIÓN BLOQUEADA POR FONDOS INSUFICIENTES' : '⛔ NO SE PUDO GUARDAR EL EGRESO')}</div>
                            <div class="text-[11.5px] font-bold text-rose-900 mt-0.5">${json.message || 'Error al guardar el egreso.'}</div>
                            <div class="text-[10.5px] font-medium text-rose-700 mt-1">
                                ${(json.db_unavailable || json.unconfirmed) ? 'No se guardaron datos locales. Reintentá cuando vuelva la conexión.' : '💡 Revisá los datos ingresados o el medio de pago para continuar.'}
                            </div>
                        </div>
                    </div>
                `;
            }
            if (guard && !guard.outcome) markGuardOutcome(guard, res.status >= 500 ? 'unconfirmed' : 'rejected');
            showToast("Error: " + (json.message || ''), "error");
        }
    } catch (err) {
        if (guard && !guard.outcome) markGuardOutcome(guard, 'unconfirmed');
        showToast("Error al guardar egreso.", "error");
    } finally {
        if (guard) endFormSubmitGuard(guard);
    }
}

