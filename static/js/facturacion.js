/**
 * ECONCATIVO - Facturación Tab Module
 */
// FACTURACIÓN TAB DATA & AUDIT TRAIL
function populateFacturacionMesAnioSelect() {
    // Reemplazado por selector de fecha Desde y Hasta
}

let facturacionFilterDebounceTimer = null;
let lastFacturacionQueryActive = false;

function showFacturacionLoader() {
    const tbody = document.getElementById('tbody-facturacion');
    const counter = document.getElementById('counter-facturacion');
    if (counter) counter.innerText = 'Cargando...';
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
                        Cargando facturas y comprobantes ARCA...
                    </div>
                </div>
            </td>
        </tr>
    `;
}

async function loadFacturacionData() {
    populateFacturacionMesAnioSelect();
    showFacturacionLoader();
    try {
        const res = await fetch(`/api/sheet/INGRESOS?_t=${Date.now()}`);
        const json = await res.json();

        const facturacionRows = (json.rows || []).filter(r => {
            const tipoComp = str(getRowProp(r, ['Tipo comprobante'])).trim().toLowerCase();
            const isVuelto = tipoComp.includes('vuelto');
            const isEntregaCC = tipoComp.includes('entrega cc') || tipoComp.includes('cuenta corriente');
            const isAdelantoSena = tipoComp.includes('adelanto') || tipoComp.includes('seña') || tipoComp.includes('sena');
            return !isVuelto && !isEntregaCC && !isAdelantoSena;
        });

        if (json.status !== 'success' || !facturacionRows.length) {
            document.getElementById('tbody-facturacion').innerHTML = `<tr><td colspan="9" class="text-center py-6 text-slate-400">No hay facturas registradas en el historial de Facturación.</td></tr>`;
            document.getElementById('counter-facturacion').innerText = '0 registros';
            renderPaginationBar('facturacion', 'pagination-facturacion', { totalItems: 0 });
            currentFacturacion = [];
            return;
        }

        currentFacturacion = facturacionRows;
        applyFacturacionFilter();

    } catch (err) {
        console.error("Error al cargar facturación:", err);
    }
}

function renderFacturacionTable(rows) {
    const tbody = document.getElementById('tbody-facturacion');
    const counter = document.getElementById('counter-facturacion');

    counter.innerText = `${rows.length} registros`;

    const sortedRows = sortRecordsMostRecent(rows, ['Fecha emisión', 'Fecha'], ['ID ingreso', 'ID']);

    if (!sortedRows.length) {
        tbody.innerHTML = `<tr><td colspan="9" class="text-center py-6 text-slate-400">No se encontraron registros con los filtros seleccionados.</td></tr>`;
        renderPaginationBar('facturacion', 'pagination-facturacion', { totalItems: 0 });
        return;
    }

    paginateAndRender('facturacion', 'pagination-facturacion', sortedRows, (pageRows) => {
        tbody.innerHTML = pageRows.map(r => {
        const iid = str(getRowProp(r, ['ID ingreso', 'ID'])).trim();
        const fecha = getRowProp(r, ['Fecha emisión', 'Fecha']) || '-';
        const nroFactura = str(getRowProp(r, ['N° factura ARCA', 'Factura'])).trim();
        const cliente = getRowProp(r, ['Cliente']) || '-';
        
        const chofer = getRowProp(r, ['Chofer']) || '';
        const unidad = getRowProp(r, ['Unidad']) || '';
        let choferUnidad = '-';
        if (chofer && unidad) choferUnidad = `${chofer} / ${unidad}`;
        else if (chofer) choferUnidad = chofer;
        else if (unidad) choferUnidad = unidad;

        const neto = parseFloat(getRowProp(r, ['Neto']) || 0);
        const total = parseFloat(getRowProp(r, ['Total']) || 0);
        const st = str(getRowProp(r, ['Estado cobro'])).trim().toUpperCase();

        const obs = str(getRowProp(r, ['Observaciones']) || '');
        const linkedOps = [];
        if (obs.includes('Operación origen:')) {
            const rawOps = obs.split('Operación origen:')[1].split('|')[0];
            const matches = rawOps.match(/(?:VIA|SRV)-\d+/g);
            if (matches) linkedOps.push(...matches);
        }
        const assocViajeId = linkedOps.find(op => op.startsWith('VIA-')) || linkedOps[0] || '';

        const tipoComp = str(getRowProp(r, ['Tipo comprobante'])).trim();
        const isNoFiscal = nroFactura.toUpperCase().includes('COMPROBANTE-INTERNO') || tipoComp.includes('No Fiscal') || st.includes('NO FISCAL');

        const isPendingBilling = !isNoFiscal && (!nroFactura || 
                                 nroFactura.toUpperCase().includes('PENDIENTE') || 
                                 st.includes('PENDIENTE DE FACTURA') || 
                                 st.includes('PENDIENTE FACTURA'));

        const isTransferredToIngresos = st === 'PENDIENTE MEDIO DE PAGO' || st === 'COBRADO' || st.includes('COBRADO') || st.includes('PARCIAL');

        const impCobrado = parseFloat(getRowProp(r, ['Importe cobrado', 'importe_cobrado']) || 0);
        const effCobrado = parseFloat(r['Cobrado efectivo'] || 0);
        const montoComp = parseFloat(getRowProp(r, ['Monto compensado', 'monto_compensado']) || 0);
        const idAcuerdo = str(getRowProp(r, ['ID acuerdo', 'id_acuerdo'])).trim().toUpperCase();
        const hasCobros = Boolean(
            r.tiene_cobros === true ||
            impCobrado > 0.01 ||
            effCobrado > 0.01 ||
            montoComp > 0.01 ||
            st.includes('COBRADO') ||
            st.includes('PARCIAL') ||
            idAcuerdo.startsWith('REC-')
        );

        let rawItems = r.items_json || r['Items JSON'] || [];
        if (typeof rawItems === 'string') {
            try { rawItems = JSON.parse(rawItems); } catch (_) { rawItems = []; }
        }
        const itemsCount = Array.isArray(rawItems) ? rawItems.length : 0;

        let rowBgClass = 'hover:bg-slate-50 border-slate-100';
        let nroDisplay = '';
        let statusBadge = '';
        let actionBtn = '';

        const detailBtn = `<button onclick="verDetalleFactura('${iid}')" class="inline-flex items-center gap-1 bg-slate-100 hover:bg-slate-200 text-slate-700 font-bold px-2 py-1 rounded text-[11px] border border-slate-200 shadow-sm transition-all cursor-pointer" title="Ver detalle${itemsCount > 1 ? ' (' + itemsCount + ' renglones)' : ''}"><i class="fa-solid fa-eye"></i>${itemsCount > 1 ? ` (${itemsCount})` : ''}</button>`;

        const editBtn = hasCobros
            ? `<button type="button" disabled class="inline-flex items-center gap-1 bg-slate-100 text-slate-400 font-bold px-2 py-1 rounded text-[11px] border border-slate-200 cursor-not-allowed" title="Edición bloqueada: esta factura ya registra cobros o imputaciones"><i class="fa-solid fa-lock"></i> Editar</button>`
            : `<button onclick="editarFactura('${iid}')" class="inline-flex items-center gap-1 bg-indigo-50 hover:bg-indigo-100 text-indigo-700 font-bold px-2 py-1 rounded text-[11px] border border-indigo-200 shadow-sm transition-all cursor-pointer" title="Editar factura impaga"><i class="fa-solid fa-pen-to-square"></i> Editar</button>`;

        let pdfResumenBtn = '';
        if (assocViajeId.startsWith('VIA-')) {
            pdfResumenBtn = `<a href="/api/viajes/${assocViajeId}/resumen_pdf" target="_blank" class="inline-flex items-center gap-1 bg-red-50 hover:bg-red-100 text-red-600 font-bold px-2 py-1 rounded text-[11px] border border-red-200 shadow-sm transition-all" title="Descargar PDF Resumen de Liquidación del Viaje (Base + Extras - Señas)"><i class="fa-solid fa-file-pdf"></i> PDF Resumen 📄</a>`;
        } else {
            pdfResumenBtn = `<a href="/api/ingresos/${iid}/recibo_pdf" target="_blank" class="inline-flex items-center gap-1 bg-slate-50 hover:bg-slate-100 text-slate-700 font-bold px-2 py-1 rounded text-[11px] border border-slate-200 shadow-sm transition-all" title="Descargar Comprobante / Recibo de Ingreso"><i class="fa-solid fa-file-invoice"></i> Recibo 📄</a>`;
        }

        const emailBtn = `<button onclick="openSendFacturaEmailModal('${iid}')" class="inline-flex items-center gap-1 bg-sky-600 hover:bg-sky-700 text-white font-bold px-2 py-1 rounded text-[11px] shadow-sm transition-all cursor-pointer" title="Enviar mail al cliente adjuntando la factura ARCA PDF desde tu computadora"><i class="fa-solid fa-envelope"></i> Email ✉️</button>`;
        const deleteBtn = `<button onclick="confirmarEliminarFactura('${iid}')" class="inline-flex items-center gap-1 bg-rose-50 hover:bg-rose-100 text-rose-600 font-bold px-2 py-1 rounded text-[11px] border border-rose-200 shadow-sm transition-all cursor-pointer ml-1" title="Eliminar factura y revertir movimientos"><i class="fa-solid fa-trash-can"></i></button>`;

        if (isNoFiscal && isTransferredToIngresos) {
            rowBgClass = 'bg-purple-50/60 hover:bg-purple-100/50 border-purple-200 opacity-90';
            nroDisplay = `<span class="bg-purple-100 text-purple-900 text-[10px] font-bold px-2 py-0.5 rounded border border-purple-200 uppercase"><i class="fa-solid fa-file-shield mr-1"></i>COMPROBANTE INTERNO</span>`;
            statusBadge = `<span class="bg-emerald-100 text-emerald-800 border border-emerald-300 text-[10px] font-bold px-2.5 py-1 rounded-full"><i class="fa-solid fa-circle-check text-emerald-600 mr-1"></i>No Fiscal (En Ingresos)</span>`;
            actionBtn = `
                ${detailBtn}
                ${editBtn}
                ${pdfResumenBtn}
                ${emailBtn}
                <span class="inline-flex items-center gap-1 text-[11px] font-bold text-emerald-700 bg-emerald-50 border border-emerald-200 px-2 py-1 rounded" title="Transferido a la pestaña Ingresos">
                    <i class="fa-solid fa-hand-holding-dollar"></i> En Ingresos
                </span>
                ${deleteBtn}
            `;
        } else if (isNoFiscal) {
            rowBgClass = 'bg-purple-50/60 hover:bg-purple-100/50 border-purple-200';
            nroDisplay = `<span class="bg-purple-100 text-purple-900 text-[10px] font-bold px-2 py-0.5 rounded border border-purple-200 uppercase"><i class="fa-solid fa-file-shield mr-1"></i>COMPROBANTE INTERNO</span>`;
            statusBadge = `<span class="bg-purple-600 text-white text-[9px] px-2 py-0.5 rounded font-bold uppercase shadow-sm"><i class="fa-solid fa-circle-check mr-1"></i>No Fiscal (Cobro Pendiente)</span>`;
            actionBtn = `
                ${detailBtn}
                ${editBtn}
                ${pdfResumenBtn}
                ${emailBtn}
                <button onclick="marcarComoCobrado('${iid}')" class="inline-flex items-center gap-1 bg-emerald-600 hover:bg-emerald-700 text-white font-bold px-2.5 py-1 rounded text-[11px] shadow-sm transition-all cursor-pointer" title="Registrar Medios de Pago (Efectivo, Transferencia, Cheques)">
                    <i class="fa-solid fa-money-bill-wave"></i> Cobrado 💰
                </button>
                ${deleteBtn}
            `;
        } else if (isPendingBilling) {
            rowBgClass = 'bg-amber-100/90 text-amber-900 border-amber-300 font-semibold';
            nroDisplay = `<span class="bg-amber-200 text-amber-950 text-[10px] font-bold px-2 py-0.5 rounded border border-amber-300 uppercase"><i class="fa-solid fa-clock mr-1"></i>PENDIENTE ARCA</span>`;
            statusBadge = `<span class="bg-amber-500 text-white text-[9px] px-2 py-0.5 rounded font-bold uppercase shadow-sm"><i class="fa-solid fa-triangle-exclamation mr-1"></i>Pendiente ARCA</span>`;
            actionBtn = `
                ${detailBtn}
                ${pdfResumenBtn}
                ${emailBtn}
                <button onclick="completarFacturacionData('${iid}')" class="inline-flex items-center gap-1 bg-amber hover:bg-amber-dark text-white font-bold px-2.5 py-1 rounded text-[11px] shadow transition-all cursor-pointer" title="Cargar Número de Factura ARCA y fecha de emisión">
                    <i class="fa-solid fa-file-invoice-dollar"></i> Completar ARCA ✍️
                </button>
                ${deleteBtn}
            `;
        } else if (isTransferredToIngresos) {
            rowBgClass = 'hover:bg-slate-50 border-slate-100 opacity-90';
            nroDisplay = `<span class="font-bold text-slate-800">${nroFactura}</span>`;
            statusBadge = `<span class="bg-emerald-100 text-emerald-800 border border-emerald-300 text-[10px] font-bold px-2.5 py-1 rounded-full"><i class="fa-solid fa-circle-check text-emerald-600 mr-1"></i>Facturado & Transferido</span>`;
            actionBtn = `
                ${detailBtn}
                ${editBtn}
                ${pdfResumenBtn}
                ${emailBtn}
                <span class="inline-flex items-center gap-1 text-[11px] font-bold text-emerald-700 bg-emerald-50 border border-emerald-200 px-2 py-1 rounded" title="Transferido a la pestaña Ingresos">
                    <i class="fa-solid fa-hand-holding-dollar"></i> En Ingresos
                </span>
                ${deleteBtn}
            `;
        } else {
            rowBgClass = 'hover:bg-slate-50 border-slate-100';
            nroDisplay = `<span class="font-bold text-slate-800">${nroFactura}</span>`;
            statusBadge = `<span class="bg-amber-100 text-amber-800 border border-amber-300 text-[10px] font-bold px-2.5 py-1 rounded-full"><i class="fa-solid fa-clock mr-1"></i>Factura Emitida</span>`;
            actionBtn = `
                ${detailBtn}
                ${editBtn}
                ${pdfResumenBtn}
                ${emailBtn}
                <button onclick="transferirAIngresos('${iid}')" class="inline-flex items-center gap-1 bg-emerald-600 hover:bg-emerald-700 text-white font-bold px-2.5 py-1 rounded text-[11px] shadow-sm transition-all cursor-pointer" title="Transferir a la pestaña Ingresos para registrar los medios de pago">
                    <i class="fa-solid fa-money-bill-wave"></i> Cobrado 💰
                </button>
                ${deleteBtn}
            `;
        }

        const tipoBadge = (tipoComp && !isNoFiscal) ? `<span class="block text-[10px] text-slate-500 font-semibold tracking-wide uppercase">${tipoComp}</span>` : '';
        const opsTag = linkedOps.length > 0 ? `<span class="block text-[10px] text-indigo-600 font-bold">${linkedOps.join(', ')}</span>` : '';

        return `
            <tr class="${rowBgClass} border-b transition-all text-xs">
                <td class="px-3 py-2.5 font-bold ${isPendingBilling ? 'text-amber-950' : 'text-navy'} whitespace-nowrap">${iid}${opsTag}</td>
                <td class="px-3 py-2.5 whitespace-nowrap text-slate-600">${formatDateAR(fecha)}</td>
                <td class="px-3 py-2.5 whitespace-nowrap">${nroDisplay}${tipoBadge}</td>
                <td class="px-3 py-2.5 font-semibold text-slate-800">${cliente}</td>
                <td class="px-3 py-2.5 text-slate-500 text-[11px]">${choferUnidad}</td>
                <td class="px-3 py-2.5 font-medium text-slate-700">${formatARS(neto)}</td>
                <td class="px-3 py-2.5 font-bold text-navy whitespace-nowrap">${formatARS(total)}</td>
                <td class="px-3 py-2.5 whitespace-nowrap">${statusBadge}</td>
                <td class="px-3 py-2.5 text-right whitespace-nowrap">${actionBtn}</td>
            </tr>
        `;
    }).join('');
    }, 10);
}

function clearFacturacionDateFilter() {
    resetTablePaginationPage('facturacion');
    const d = document.getElementById('filter-f-desde');
    const h = document.getElementById('filter-f-hasta');
    if (d) d.value = '';
    if (h) h.value = '';
    filterFacturacionTable();
}

function resetFacturacionFilters() {
    resetTablePaginationPage('facturacion');
    const s = document.getElementById('search-facturacion');
    const d = document.getElementById('filter-f-desde');
    const h = document.getElementById('filter-f-hasta');
    const e = document.getElementById('filter-f-estado');
    const t = document.getElementById('filter-f-tipo');
    if (s) s.value = '';
    if (d) d.value = '';
    if (h) h.value = '';
    if (e) e.value = '';
    if (t) t.value = '';
    lastFacturacionQueryActive = false;
    filterFacturacionTable(120, true);
}

function filterFacturacionTable(delay = 180, isDropdown = false) {
    resetTablePaginationPage('facturacion');
    const rawQuery = (document.getElementById('search-facturacion')?.value || '').trim();
    const isNowActive = rawQuery.length >= 3;

    if (!isDropdown && !isNowActive && !lastFacturacionQueryActive && rawQuery.length > 0) {
        return;
    }

    if (facturacionFilterDebounceTimer) {
        clearTimeout(facturacionFilterDebounceTimer);
    }

    if (delay > 0) {
        showFacturacionLoader();
    }
    lastFacturacionQueryActive = isNowActive;

    facturacionFilterDebounceTimer = setTimeout(() => {
        applyFacturacionFilter();
    }, delay);
}

function applyFacturacionFilter() {
    const rawQuery = (document.getElementById('search-facturacion')?.value || '').trim();
    const fQuery = rawQuery.length >= 3 ? rawQuery.toLowerCase() : '';
    const fEstado = document.getElementById('filter-f-estado')?.value || '';
    const fTipo = document.getElementById('filter-f-tipo')?.value || '';
    const fDesde = document.getElementById('filter-f-desde')?.value || '';
    const fHasta = document.getElementById('filter-f-hasta')?.value || '';

    const filtered = (currentFacturacion || []).filter(r => {
        const iid = str(getRowProp(r, ['ID ingreso', 'ID'])).toLowerCase();
        const cliente = str(getRowProp(r, ['Cliente'])).toLowerCase();
        const nroFactura = str(getRowProp(r, ['N° factura ARCA', 'Factura'])).toLowerCase();
        const st = str(getRowProp(r, ['Estado cobro'])).trim().toUpperCase();
        const tipoComp = str(getRowProp(r, ['Tipo comprobante', 'Tipo'])).trim();
        const tipoCompLower = tipoComp.toLowerCase();

        const fullText = `${iid} ${cliente} ${nroFactura} ${tipoCompLower}`;
        if (fQuery && !fullText.includes(fQuery)) return false;

        const isPendingBilling = !nroFactura || nroFactura.includes('pendiente') || st.includes('PENDIENTE DE FACTURA');
        const isTransferred = st === 'PENDIENTE MEDIO DE PAGO' || st === 'COBRADO';
        const isBilled = !isPendingBilling && !isTransferred;

        if (fEstado === 'pendiente_arca' && !isPendingBilling) return false;
        if (fEstado === 'factura_emitida' && !isBilled) return false;
        if (fEstado === 'enviado_ingresos' && !isTransferred) return false;

        // Filtro por Tipo de Comprobante / Factura
        if (fTipo) {
            const fTipoLower = fTipo.toLowerCase();
            const isNoFiscal = nroFactura.includes('comprobante-interno') || tipoCompLower.includes('no fiscal') || tipoCompLower.includes('interno') || st.includes('NO FISCAL');
            if (fTipoLower.includes('interno') || fTipoLower.includes('no fiscal')) {
                if (!isNoFiscal) return false;
            } else {
                if (!tipoCompLower.includes(fTipoLower)) return false;
            }
        }

        if (fDesde || fHasta) {
            const rawDate = getRowProp(r, ['Fecha emisión', 'Fecha cobro', 'Fecha']) || '';
            const dateStr = str(rawDate).split('T')[0].split(' ')[0];
            if (dateStr) {
                if (fDesde && dateStr < fDesde) return false;
                if (fHasta && dateStr > fHasta) return false;
            } else {
                return false;
            }
        }

        return true;
    });

    renderFacturacionTable(filtered);
}

// Transfer item from Facturación tab to Ingresos tab
async function transferirAIngresos(iid) {
    return await runGuardedAction(`pasar-ingresos-${iid}`, null, async (guard) => {
        try {
            const res = await fetch('/api/ingresos/pasar_a_ingresos', {
                method: 'POST',
                headers: guard.headers({ 'Content-Type': 'application/json' }),
                body: JSON.stringify({ id: iid })
            });
            const json = await res.json();
            if (res.ok && json.status === 'success') {
                markGuardOutcome(guard, 'success');
                await loadFacturacionData();
                await loadIngresosData();
                showToast(`Operación ${iid} transferida a la pestaña INGRESOS (Pendiente de Medio de Pago).`);
                switchTab('ingresos');
                marcarComoCobrado(iid);
            } else {
                if (!guard.outcome) markGuardOutcome(guard, res.status >= 500 ? 'unconfirmed' : 'rejected');
                showToast("Error: " + (json.message || 'Error desconocido'), "error");
            }
        } catch (err) {
            if (!guard.outcome) markGuardOutcome(guard, 'unconfirmed');
            showToast("Error al transferir a Ingresos.", "error");
        }
    });
}

// Delete invoice and reverse all associated financial/operational movements
async function confirmarEliminarFactura(iid) {
    if (!iid) return;
    const messageHtml = `
        <div class="space-y-3 text-left">
            <p class="text-sm text-slate-700">¿Estás seguro de que deseas eliminar la factura <b>${iid}</b>?</p>
            <div class="text-xs bg-amber-50 border border-amber-200 text-amber-900 p-3 rounded-lg space-y-1.5">
                <div class="flex items-start gap-1.5"><i class="fa-solid fa-circle-info text-amber-600 mt-0.5"></i> <span>Se revertirán automáticamente los cobros y movimientos en tesorería / bancos.</span></div>
                <div class="flex items-start gap-1.5"><i class="fa-solid fa-money-check text-amber-600 mt-0.5"></i> <span>Se eliminarán de cartera los cheques generados por esta factura.</span></div>
                <div class="flex items-start gap-1.5"><i class="fa-solid fa-rotate-left text-amber-600 mt-0.5"></i> <span>Por defecto, el viaje asociado volverá a <b>Pendiente de Facturar</b> para poder corregirlo y re-facturarlo.</span></div>
            </div>
            <label class="flex items-start gap-2.5 p-2.5 bg-slate-50 hover:bg-slate-100 border border-slate-200 rounded-lg text-slate-800 cursor-pointer transition text-xs select-none">
                <input type="checkbox" id="del-viaje-cascade-chk" class="w-4 h-4 text-rose-600 rounded border-slate-300 mt-0.5">
                <span><b>Eliminar también el Viaje y Presupuesto asociado</b></span>
            </label>
        </div>
    `;

    return await runConfirmedGuardedAction(`delete-factura-${iid}`, () => showConfirmModal(
        "Eliminar Factura",
        messageHtml,
        {
            iconClass: "fa-solid fa-trash-can text-rose-500 text-3xl",
            confirmText: "Sí, Eliminar Factura",
            confirmBtnClass: "px-5 py-2.5 rounded-xl text-white font-bold bg-rose-600 hover:bg-rose-700 shadow-md transition-all cursor-pointer text-sm"
        }
    ), async (guard) => {
        const deleteCascade = !!document.getElementById('del-viaje-cascade-chk')?.checked;

        showLoading("Eliminando Factura", `Eliminando ${iid} y revirtiendo movimientos...`);
        try {
            const res = await fetch('/api/ingresos/delete', {
                method: 'POST',
                headers: guard.headers({ 'Content-Type': 'application/json' }),
                body: JSON.stringify({ id: iid, delete_viaje_cascade: deleteCascade })
            });
            const json = await res.json();
            if (res.ok && json.status === 'success') {
                markGuardOutcome(guard, 'success');
                if (typeof loadFacturacionData === 'function') await loadFacturacionData();
                if (typeof loadIngresosData === 'function') await loadIngresosData();
                if (typeof loadViajesData === 'function') await loadViajesData();
                if (typeof loadPresupuestosData === 'function') await loadPresupuestosData();
                if (typeof loadChequesData === 'function') await loadChequesData();
                if (typeof loadTesoreriaData === 'function') await loadTesoreriaData();
                if (typeof loadCuentasCorrientesData === 'function') await loadCuentasCorrientesData();
                showToast(json.message || `Factura ${iid} eliminada correctamente.`);
            } else {
                if (!guard.outcome) markGuardOutcome(guard, res.status >= 500 ? 'unconfirmed' : 'rejected');
                showToast("Error al eliminar factura: " + (json.message || 'Error desconocido'), "error");
            }
        } catch (err) {
            if (!guard.outcome) markGuardOutcome(guard, 'unconfirmed');
            showToast("Error de conexión al eliminar la factura.", "error");
        } finally {
            hideLoading();
        }
    });
}

// ==================== DETALLE DE FACTURA (COMPATIBLE 1 O VARIOS RENGLONES) ====================
function verDetalleFactura(iid) {
    const target = (currentFacturacion || []).find(r => str(getRowProp(r, ['ID ingreso', 'ID'])).trim() === str(iid).trim())
        || (typeof currentIngresos !== 'undefined' ? currentIngresos.find(r => str(getRowProp(r, ['ID ingreso', 'ID'])).trim() === str(iid).trim()) : null);
    if (!target) return;

    const nro = str(getRowProp(target, ['N° factura ARCA', 'Factura']) || '-');
    const tipo = str(getRowProp(target, ['Tipo comprobante']) || '-');
    const fecha = getRowProp(target, ['Fecha emisión', 'Fecha']) || '-';
    const cliente = getRowProp(target, ['Cliente']) || '-';
    const actividad = getRowProp(target, ['Actividad']) || '-';
    const neto = parseFloat(getRowProp(target, ['Neto']) || 0);
    const ivaPctRaw = target['IVA %'] !== undefined && target['IVA %'] !== '' ? target['IVA %'] : (target['iva_pct'] !== undefined ? target['iva_pct'] : 0);
    const ivaPct = parseFloat(ivaPctRaw || 0);
    const iva = parseFloat(getRowProp(target, ['IVA', 'iva']) || 0);
    const total = parseFloat(getRowProp(target, ['Total']) || 0);
    const cobrado = parseFloat(getRowProp(target, ['Importe cobrado', 'importe_cobrado']) || 0);
    const compensado = parseFloat(getRowProp(target, ['Monto compensado', 'monto_compensado']) || 0);
    const saldo = parseFloat(getRowProp(target, ['Saldo', 'saldo']) || 0);
    const estado = getRowProp(target, ['Estado cobro']) || '-';
    const obs = getRowProp(target, ['Observaciones']) || '';

    let items = target.items_json || target['Items JSON'] || [];
    if (typeof items === 'string') {
        try { items = JSON.parse(items); } catch (_) { items = []; }
    }
    if (!Array.isArray(items) || !items.length) {
        items = [{ tipo: 'General', actividad, descripcion: actividad, neto }];
    }

    const rowsHtml = items.map((it, idx) => {
        const desc = it.descripcion || it.detalle_trabajo || it.actividad || '-';
        const tipoLbl = it.tipo || 'General';
        const opBadge = it.id_viaje ? `<span class="ml-1 bg-indigo-100 text-indigo-800 px-1.5 py-0.5 rounded font-bold text-[10px]">${it.id_viaje}</span>` : '';
        const extraInfo = [];
        if (it.origen || it.destino) extraInfo.push(`${it.origen || '-'} → ${it.destino || '-'}`);
        if (it.ubicacion) extraInfo.push(`Ubic: ${it.ubicacion}`);
        if (it.chofer) extraInfo.push(`Chofer: ${it.chofer}`);
        if (it.unidad) extraInfo.push(`Unidad: ${it.unidad}`);
        if (it.km) extraInfo.push(`Km: ${it.km}`);
        if (it.horas) extraInfo.push(`Hs: ${it.horas}`);
        if (it.toneladas) extraInfo.push(`Tn: ${it.toneladas}`);
        return `
            <tr class="border-b border-slate-100">
                <td class="px-2.5 py-2 text-slate-500 font-bold">#${idx + 1}</td>
                <td class="px-2.5 py-2"><span class="bg-slate-100 text-slate-700 px-1.5 py-0.5 rounded font-bold text-[10px]">${tipoLbl}</span>${opBadge}</td>
                <td class="px-2.5 py-2 font-semibold text-slate-800">${desc}${extraInfo.length ? `<div class="text-[10px] text-slate-500 mt-0.5">${extraInfo.join(' · ')}</div>` : ''}</td>
                <td class="px-2.5 py-2 text-right font-bold text-navy whitespace-nowrap">${formatARS(parseFloat(it.neto || 0))}</td>
            </tr>
        `;
    }).join('');

    document.getElementById('modal-df-title').innerHTML = `<i class="fa-solid fa-file-invoice text-amber"></i> Factura ${iid} · ${nro}`;
    document.getElementById('modal-df-body').innerHTML = `
        <div class="grid grid-cols-2 sm:grid-cols-3 gap-2.5 bg-slate-50 p-3 rounded-xl border border-slate-200">
            <div><span class="text-slate-500 block">Cliente</span><b class="text-slate-800">${cliente}</b></div>
            <div><span class="text-slate-500 block">Comprobante</span><b class="text-slate-800">${tipo} · ${nro}</b></div>
            <div><span class="text-slate-500 block">Fecha Emisión</span><b class="text-slate-800">${formatDateAR(fecha)}</b></div>
            <div><span class="text-slate-500 block">Estado</span><b class="text-navy">${estado}</b></div>
            <div><span class="text-slate-500 block">Cobrado / Compensado</span><b class="text-emerald-700">${formatARS(cobrado)}${compensado > 0 ? ` (+ ${formatARS(compensado)} comp.)` : ''}</b></div>
            <div><span class="text-slate-500 block">Saldo Pendiente</span><b class="${saldo > 0.01 ? 'text-rose-600' : 'text-emerald-700'}">${formatARS(saldo)}</b></div>
        </div>
        <div class="border border-slate-200 rounded-xl overflow-hidden">
            <table class="w-full text-left text-xs">
                <thead class="bg-slate-100 text-slate-600 text-[10px] uppercase">
                    <tr>
                        <th class="px-2.5 py-2">#</th>
                        <th class="px-2.5 py-2">Tipo</th>
                        <th class="px-2.5 py-2">Actividad / Descripción</th>
                        <th class="px-2.5 py-2 text-right">Neto ($)</th>
                    </tr>
                </thead>
                <tbody>${rowsHtml}</tbody>
            </table>
        </div>
        <div class="bg-navy/5 border border-navy/15 rounded-xl p-3 flex flex-wrap justify-between items-center gap-2">
            <div>Subtotal Neto: <b class="text-navy">${formatARS(neto)}</b></div>
            <div>IVA (${ivaPct}%): <b class="text-navy">${formatARS(iva)}</b></div>
            <div class="text-sm">Total Comprobante: <b class="text-navy">${formatARS(total)}</b></div>
        </div>
        ${obs ? `<div class="text-[11px] text-slate-600 bg-slate-50 p-2.5 rounded-lg border border-slate-200"><b>Observaciones:</b> ${obs}</div>` : ''}
    `;
    openModal('modal-detalle-factura');
}

// ==================== CARGAR FACTURA DIRECTA / HISTÓRICA (MULTI-ACTIVIDAD + VIAJES/SERVICIOS) ====================
let fdItems = [];
let _fdLastEdited = 'neto';

const FD_TRANSPORT_ACTIVITIES = (typeof TRANSPORT_ACTIVITIES !== 'undefined') ? TRANSPORT_ACTIVITIES : [
    '492229 - TRANSPORTE AUTOMOTOR DE CARGAS A GRANEL',
    '492290 - SERVICIO DE TRANSPORTE AUTOMOTOR DE CARGAS N.C.P.',
    '521010 - SERVICIOS DE MANIPULACIÓN DE CARGA EN EL ÁMBITO TERRESTRE'
];
const FD_SERVICE_ACTIVITIES = (typeof SERVICE_ACTIVITIES !== 'undefined') ? SERVICE_ACTIVITIES : [
    '452990 - MANTENIMIENTO Y REPARACIÓN DEL MOTOR N.C.P.; MECÁNICA INTEGRAL',
    '466940 - VENTA AL POR MAYOR DE PRODUCTOS INTERMEDIOS N.C.P.',
    '771190 - ALQUILER DE VEHÍCULOS AUTOMOTORES N.C.P. SIN CONDUCTOR NI OPERARIOS',
    '960990 - SERVICIOS PERSONALES N.C.P.'
];

function _fdMakeDefaultItem(tipo = 'General') {
    const isOp = !!document.getElementById('fd-crear-viaje')?.checked;
    const effTipo = isOp ? (tipo === 'Servicio' ? 'Servicio' : 'Viaje') : 'General';
    return {
        uid: Date.now() + Math.floor(Math.random() * 10000),
        tipo: effTipo,
        generar_operacion: isOp && effTipo !== 'General',
        actividad: effTipo === 'Viaje' ? FD_TRANSPORT_ACTIVITIES[0] : (effTipo === 'Servicio' ? FD_SERVICE_ACTIVITIES[0] : ''),
        descripcion: '',
        subtipo_granel: 'Cereales',
        toneladas: '',
        km: '',
        horas: '',
        origen: '',
        destino: '',
        ubicacion: '',
        detalle_trabajo: '',
        chofer: '',
        unidad: '',
        remito: '',
        cpe: '',
        neto: ''
    };
}

function openNuevaFacturaDirectaModal() {
    const form = document.getElementById('form-factura-directa');
    if (form) form.reset();

    const todayStr = new Date().toISOString().split('T')[0];
    const fFecha = document.getElementById('fd-fecha');
    if (fFecha) fFecha.value = todayStr;

    const fCobro = document.getElementById('fd-fecha-cobro');
    if (fCobro) fCobro.value = todayStr;

    const fTipo = document.getElementById('fd-tipo');
    if (fTipo) fTipo.value = 'Factura A';

    const fNro = document.getElementById('fd-nro');
    if (fNro) {
        fNro.disabled = false;
        fNro.required = true;
        fNro.value = '';
    }

    const fIvaPct = document.getElementById('fd-iva-pct');
    if (fIvaPct) fIvaPct.value = '21';

    const fEstadoCobro = document.getElementById('fd-estado-cobro');
    if (fEstadoCobro) fEstadoCobro.value = 'PENDIENTE';

    const fPreSaldo = document.getElementById('fd-pre-saldo-chk');
    if (fPreSaldo) fPreSaldo.checked = true;

    const fCrearViaje = document.getElementById('fd-crear-viaje');
    if (fCrearViaje) fCrearViaje.checked = false;

    // Populate dropdowns from masterLists
    if (window.masterLists && typeof populateSelect === 'function') {
        if (window.masterLists.clientes) populateSelect('fd-cliente', window.masterLists.clientes, 'Seleccionar Cliente...');
        const ctaSel = document.getElementById('fd-cuenta-cobro');
        if (ctaSel && window.masterLists.cuentas_tesoreria) {
            const liquidAccs = window.masterLists.cuentas_tesoreria.filter(a => a.tipo !== 'Cheques');
            ctaSel.innerHTML = liquidAccs.map(a => `<option value="${a.nombre}">${a.nombre} (${a.tipo})</option>`).join('');
        }
    }

    fdItems = [_fdMakeDefaultItem('General')];
    toggleFacturaDirectaCobroSection();
    renderFacturaDirectaItems();
    openModal('modal-factura-directa');
}

function onFacturaDirectaTipoChanged() {
    const tipo = document.getElementById('fd-tipo')?.value || 'Factura A';
    const nroEl = document.getElementById('fd-nro');
    const ivaEl = document.getElementById('fd-iva-pct');
    if (tipo.includes('No Fiscal') || tipo.includes('Sin Factura')) {
        if (nroEl) {
            nroEl.value = 'COMPROBANTE-INTERNO';
            nroEl.required = false;
        }
        if (ivaEl) ivaEl.value = '0';
    } else {
        if (nroEl && nroEl.value === 'COMPROBANTE-INTERNO') {
            nroEl.value = '';
        }
        if (nroEl) nroEl.required = true;
    }
    calcFacturaDirectaFromNeto();
}

function addFacturaDirectaItem(tipoDefault) {
    const isOp = !!document.getElementById('fd-crear-viaje')?.checked;
    fdItems.push(_fdMakeDefaultItem(isOp ? (tipoDefault || 'Viaje') : 'General'));
    renderFacturaDirectaItems();
}

function removeFacturaDirectaItem(idx) {
    if (fdItems.length <= 1) {
        showToast("La factura debe tener al menos un renglón.", "warning");
        return;
    }
    fdItems.splice(idx, 1);
    renderFacturaDirectaItems();
}

function updateFacturaDirectaItemField(idx, field, val) {
    if (!fdItems[idx]) return;
    fdItems[idx][field] = val;
    if (field === 'tipo') {
        if (val === 'Viaje') {
            fdItems[idx].generar_operacion = true;
            if (!FD_TRANSPORT_ACTIVITIES.includes(fdItems[idx].actividad)) {
                fdItems[idx].actividad = FD_TRANSPORT_ACTIVITIES[0];
            }
        } else if (val === 'Servicio') {
            fdItems[idx].generar_operacion = true;
            if (!FD_SERVICE_ACTIVITIES.includes(fdItems[idx].actividad)) {
                fdItems[idx].actividad = FD_SERVICE_ACTIVITIES[0];
            }
        } else {
            fdItems[idx].generar_operacion = false;
        }
        renderFacturaDirectaItems();
        return;
    }
    if (field === 'actividad' && fdItems[idx].tipo === 'Viaje') {
        renderFacturaDirectaItems();
        return;
    }
    if (field === 'neto') {
        calcFacturaDirectaFromNeto();
    }
}

function _buildOptionsHtml(list, selectedVal, placeholder) {
    let opts = `<option value="">${placeholder}</option>`;
    (list || []).forEach(v => {
        const val = typeof v === 'string' ? v : (v.nombre || v.razon_social || v.label || String(v));
        const sel = String(val) === String(selectedVal || '') ? 'selected' : '';
        opts += `<option value="${val.replace(/"/g, '&quot;')}" ${sel}>${val}</option>`;
    });
    return opts;
}

function renderFacturaDirectaItems() {
    const container = document.getElementById('fd-items-container');
    if (!container) return;
    const crearOp = !!document.getElementById('fd-crear-viaje')?.checked;
    const empleados = (window.masterLists && window.masterLists.empleados) || [];
    const unidades = (window.masterLists && window.masterLists.unidades) || [];

    container.innerHTML = fdItems.map((it, idx) => {
        const removeBtn = fdItems.length > 1
            ? `<button type="button" onclick="removeFacturaDirectaItem(${idx})" class="text-rose-500 hover:text-rose-700 font-bold text-xs cursor-pointer" title="Quitar renglón"><i class="fa-solid fa-trash-can"></i></button>`
            : '';

        if (!crearOp) {
            return `
                <div class="bg-white p-3 rounded-xl border border-slate-200 grid grid-cols-1 sm:grid-cols-12 gap-2.5 items-end">
                    <div class="sm:col-span-8">
                        <label class="font-semibold text-slate-700 text-[11px]">Renglón #${idx + 1} · Descripción / Actividad *</label>
                        <input type="text" value="${(it.descripcion || it.actividad || '').replace(/"/g, '&quot;')}"
                            oninput="updateFacturaDirectaItemField(${idx}, 'descripcion', this.value)"
                            placeholder="Ej: Transporte de Cereal / Servicio de Maquinaria"
                            required
                            class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg font-medium outline-none focus:ring-2 focus:ring-navy">
                    </div>
                    <div class="sm:col-span-3">
                        <label class="font-semibold text-slate-700 text-[11px]">Importe Neto ($) *</label>
                        <input type="number" step="0.01" min="0.01" value="${it.neto !== '' ? it.neto : ''}"
                            oninput="updateFacturaDirectaItemField(${idx}, 'neto', this.value)"
                            placeholder="0.00" required
                            class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg font-bold text-navy outline-none focus:ring-2 focus:ring-navy">
                    </div>
                    <div class="sm:col-span-1 flex justify-end pb-1.5">${removeBtn}</div>
                </div>
            `;
        }

        // Operational mode (Viaje / Servicio / Solo Factura) mirroring Presupuestos
        const isViaje = it.tipo === 'Viaje';
        const isServicio = it.tipo === 'Servicio';
        const isGranel = isViaje && String(it.actividad || '').includes('492229');
        const choferOpts = _buildOptionsHtml(empleados, it.chofer, 'Chofer (Opcional)...');
        const unidadList = ['Sin Unidad', ...unidades.filter(u => u !== 'Sin Unidad')];
        const unidadOpts = _buildOptionsHtml(unidadList, it.unidad, 'Unidad (Opcional)...');

        let specificFields = '';
        if (isViaje) {
            const actOpts = FD_TRANSPORT_ACTIVITIES.map(a => `<option value="${a}" ${it.actividad === a ? 'selected' : ''}>${a}</option>`).join('');
            specificFields = `
                <div class="sm:col-span-2">
                    <label class="font-semibold text-slate-700 text-[11px]">Actividad de Transporte *</label>
                    <select onchange="updateFacturaDirectaItemField(${idx}, 'actividad', this.value)" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg font-medium">
                        ${actOpts}
                    </select>
                </div>
                ${isGranel ? `
                <div>
                    <label class="font-semibold text-slate-700 text-[11px]">Subtipo Granel</label>
                    <select onchange="updateFacturaDirectaItemField(${idx}, 'subtipo_granel', this.value)" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg font-medium">
                        ${['Cereales', 'Bodoque', 'Basura', 'Otros', 'General'].map(s => `<option value="${s}" ${(it.subtipo_granel || 'Cereales') === s ? 'selected' : ''}>${s}</option>`).join('')}
                    </select>
                </div>` : ''}
                <div>
                    <label class="font-semibold text-slate-700 text-[11px]">Chofer</label>
                    <select onchange="updateFacturaDirectaItemField(${idx}, 'chofer', this.value)" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg font-medium">${choferOpts}</select>
                </div>
                <div>
                    <label class="font-semibold text-slate-700 text-[11px]">Unidad / Camión</label>
                    <select onchange="updateFacturaDirectaItemField(${idx}, 'unidad', this.value)" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg font-medium">${unidadOpts}</select>
                </div>
                <div>
                    <label class="font-semibold text-slate-700 text-[11px]">Origen</label>
                    <input type="text" value="${(it.origen || '').replace(/"/g, '&quot;')}" oninput="updateFacturaDirectaItemField(${idx}, 'origen', this.value)" placeholder="Ej: Oncativo" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg">
                </div>
                <div>
                    <label class="font-semibold text-slate-700 text-[11px]">Destino</label>
                    <input type="text" value="${(it.destino || '').replace(/"/g, '&quot;')}" oninput="updateFacturaDirectaItemField(${idx}, 'destino', this.value)" placeholder="Ej: Rosario" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg">
                </div>
                <div>
                    <label class="font-semibold text-slate-700 text-[11px]">Km Recorridos</label>
                    <input type="text" value="${(it.km || '').replace(/"/g, '&quot;')}" oninput="updateFacturaDirectaItemField(${idx}, 'km', this.value)" placeholder="Ej: 420" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg">
                </div>
                <div>
                    <label class="font-semibold text-slate-700 text-[11px]">Toneladas</label>
                    <input type="text" value="${(it.toneladas || '').replace(/"/g, '&quot;')}" oninput="updateFacturaDirectaItemField(${idx}, 'toneladas', this.value)" placeholder="Ej: 30" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg">
                </div>
                <div>
                    <label class="font-semibold text-slate-700 text-[11px]">N° Remito / CPE</label>
                    <input type="text" value="${(it.remito || '').replace(/"/g, '&quot;')}" oninput="updateFacturaDirectaItemField(${idx}, 'remito', this.value)" placeholder="Ej: 0001-00123" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg">
                </div>
                <div class="${isGranel ? 'sm:col-span-2' : 'sm:col-span-1'}">
                    <label class="font-semibold text-slate-700 text-[11px]">Descripción / Carga</label>
                    <input type="text" value="${(it.descripcion || '').replace(/"/g, '&quot;')}" oninput="updateFacturaDirectaItemField(${idx}, 'descripcion', this.value)" placeholder="Detalle del viaje / carga" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg">
                </div>
            `;
        } else if (isServicio) {
            const actOpts = FD_SERVICE_ACTIVITIES.map(a => `<option value="${a}" ${it.actividad === a ? 'selected' : ''}>${a}</option>`).join('');
            specificFields = `
                <div class="sm:col-span-2">
                    <label class="font-semibold text-slate-700 text-[11px]">Actividad de Servicio *</label>
                    <select onchange="updateFacturaDirectaItemField(${idx}, 'actividad', this.value)" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg font-medium">
                        ${actOpts}
                    </select>
                </div>
                <div class="sm:col-span-2">
                    <label class="font-semibold text-slate-700 text-[11px]">Detalle del Trabajo *</label>
                    <input type="text" value="${(it.detalle_trabajo || it.descripcion || '').replace(/"/g, '&quot;')}" oninput="updateFacturaDirectaItemField(${idx}, 'detalle_trabajo', this.value)" placeholder="Ej: Alquiler pala mecánica / Reparación motor" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg">
                </div>
                <div>
                    <label class="font-semibold text-slate-700 text-[11px]">Ubicación / Obra</label>
                    <input type="text" value="${(it.ubicacion || '').replace(/"/g, '&quot;')}" oninput="updateFacturaDirectaItemField(${idx}, 'ubicacion', this.value)" placeholder="Ej: Planta Oncativo" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg">
                </div>
                <div>
                    <label class="font-semibold text-slate-700 text-[11px]">Horas / Cantidad</label>
                    <input type="text" value="${(it.horas || '').replace(/"/g, '&quot;')}" oninput="updateFacturaDirectaItemField(${idx}, 'horas', this.value)" placeholder="Ej: 8 hs" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg">
                </div>
                <div>
                    <label class="font-semibold text-slate-700 text-[11px]">Operario / Chofer</label>
                    <select onchange="updateFacturaDirectaItemField(${idx}, 'chofer', this.value)" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg font-medium">${choferOpts}</select>
                </div>
                <div>
                    <label class="font-semibold text-slate-700 text-[11px]">Unidad / Maquinaria</label>
                    <select onchange="updateFacturaDirectaItemField(${idx}, 'unidad', this.value)" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg font-medium">${unidadOpts}</select>
                </div>
            `;
        } else {
            specificFields = `
                <div class="sm:col-span-2">
                    <label class="font-semibold text-slate-700 text-[11px]">Concepto (Solo Factura, sin registro operativo) *</label>
                    <input type="text" value="${(it.descripcion || it.actividad || '').replace(/"/g, '&quot;')}" oninput="updateFacturaDirectaItemField(${idx}, 'descripcion', this.value)" placeholder="Descripción del concepto facturado" class="w-full mt-1 p-2 bg-slate-50 border border-slate-200 rounded-lg">
                </div>
            `;
        }

        const badgeColor = isViaje ? 'bg-blue-100 text-blue-800 border-blue-200' : (isServicio ? 'bg-purple-100 text-purple-800 border-purple-200' : 'bg-slate-100 text-slate-700 border-slate-200');
        return `
            <div class="bg-white p-3.5 rounded-xl border border-slate-200 space-y-2.5 shadow-sm">
                <div class="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-slate-100">
                    <div class="flex items-center gap-2">
                        <span class="px-2 py-0.5 rounded-full text-[10px] font-bold border ${badgeColor}">Renglón #${idx + 1}</span>
                        <select onchange="updateFacturaDirectaItemField(${idx}, 'tipo', this.value)" class="p-1.5 bg-slate-50 border border-slate-200 rounded-lg font-bold text-navy text-xs">
                            <option value="Viaje" ${isViaje ? 'selected' : ''}>🚛 Viaje (crea VIA)</option>
                            <option value="Servicio" ${isServicio ? 'selected' : ''}>🛠️ Servicio (crea SRV)</option>
                            <option value="General" ${!isViaje && !isServicio ? 'selected' : ''}>📄 Solo Factura</option>
                        </select>
                    </div>
                    <div class="flex items-center gap-2">
                        <label class="font-bold text-slate-600 text-[11px]">Neto ($):</label>
                        <input type="number" step="0.01" min="0.01" value="${it.neto !== '' ? it.neto : ''}"
                            oninput="updateFacturaDirectaItemField(${idx}, 'neto', this.value)"
                            placeholder="0.00" required
                            class="w-32 p-1.5 bg-emerald-50 border border-emerald-300 rounded-lg font-black text-navy text-right outline-none focus:ring-2 focus:ring-emerald-500">
                        ${removeBtn}
                    </div>
                </div>
                <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                    ${specificFields}
                </div>
            </div>
        `;
    }).join('');

    // Update operational summary badge
    const opsBadge = document.getElementById('fd-ops-summary-badge');
    if (opsBadge) {
        if (crearOp) {
            const nViajes = fdItems.filter(i => i.tipo === 'Viaje').length;
            const nSrvs = fdItems.filter(i => i.tipo === 'Servicio').length;
            const parts = [];
            if (nViajes) parts.push(`${nViajes} Viaje${nViajes > 1 ? 's' : ''} (VIA)`);
            if (nSrvs) parts.push(`${nSrvs} Servicio${nSrvs > 1 ? 's' : ''} (SRV)`);
            opsBadge.innerHTML = parts.length
                ? `<i class="fa-solid fa-link mr-1"></i> Se generarán vinculados como Facturados: ${parts.join(' + ')}`
                : `<i class="fa-solid fa-info-circle mr-1"></i> Ningún renglón marcado como Viaje o Servicio.`;
            opsBadge.classList.remove('hidden');
        } else {
            opsBadge.classList.add('hidden');
        }
    }

    const totInput = document.getElementById('fd-total');
    const totHint = document.getElementById('fd-total-hint');
    if (totInput) {
        totInput.readOnly = fdItems.length > 1;
        totInput.classList.toggle('bg-slate-100', fdItems.length > 1);
        totInput.classList.toggle('bg-white', fdItems.length <= 1);
    }
    if (totHint) {
        totHint.innerText = fdItems.length > 1
            ? `Suma automática de ${fdItems.length} renglones + IVA`
            : 'Calcula automáticamente en ambas direcciones';
    }

    calcFacturaDirectaFromNeto();
}

function calcFacturaDirectaFromNeto() {
    _fdLastEdited = 'neto';
    const netoInput = document.getElementById('fd-neto');
    const totInput = document.getElementById('fd-total');
    const ivaEl = document.getElementById('fd-iva-calc');
    const rawPct = document.getElementById('fd-iva-pct')?.value;
    const pct = parseFloat(rawPct) || 0.0;

    const neto = Math.round(fdItems.reduce((acc, it) => acc + (parseFloat(it.neto) || 0), 0) * 100) / 100;
    if (netoInput) netoInput.value = neto.toFixed(2);

    if (neto <= 0) {
        if (totInput) totInput.value = '';
        if (ivaEl) ivaEl.innerText = '$0.00';
        return;
    }

    const ivaAmt = pct === 0 ? 0.0 : Math.round(neto * (pct / 100.0) * 100) / 100;
    const total = Math.round((neto + ivaAmt) * 100) / 100;

    if (totInput) totInput.value = total.toFixed(2);
    if (ivaEl) ivaEl.innerText = typeof formatARS === 'function' ? formatARS(ivaAmt) : `$${ivaAmt.toFixed(2)}`;
}

function calcFacturaDirectaFromTotal() {
    if (fdItems.length > 1) return;
    _fdLastEdited = 'total';
    const netoInput = document.getElementById('fd-neto');
    const totInput = document.getElementById('fd-total');
    const ivaEl = document.getElementById('fd-iva-calc');
    const pct = parseFloat(document.getElementById('fd-iva-pct')?.value) || 0.0;

    const total = parseFloat(totInput?.value) || 0.0;
    if (total <= 0) {
        if (netoInput) netoInput.value = '0.00';
        if (ivaEl) ivaEl.innerText = '$0.00';
        if (fdItems[0]) fdItems[0].neto = '';
        return;
    }

    let neto = total;
    let ivaAmt = 0.0;
    if (pct > 0) {
        neto = Math.round((total / (1.0 + pct / 100.0)) * 100) / 100;
        ivaAmt = Math.round((total - neto) * 100) / 100;
    }

    if (netoInput) netoInput.value = neto.toFixed(2);
    if (fdItems[0]) {
        fdItems[0].neto = neto.toFixed(2);
        const firstNetoEl = document.querySelector('#fd-items-container input[type="number"]');
        if (firstNetoEl) firstNetoEl.value = neto.toFixed(2);
    }
    if (ivaEl) ivaEl.innerText = typeof formatARS === 'function' ? formatARS(ivaAmt) : `$${ivaAmt.toFixed(2)}`;
}

function onFacturaDirectaIvaChanged() {
    if (_fdLastEdited === 'total' && fdItems.length === 1) {
        calcFacturaDirectaFromTotal();
    } else {
        calcFacturaDirectaFromNeto();
    }
}

function calcFacturaDirectaTotal() {
    calcFacturaDirectaFromNeto();
}

function toggleFacturaDirectaViajeSection() {
    const isOp = !!document.getElementById('fd-crear-viaje')?.checked;
    fdItems = fdItems.map(it => {
        if (isOp) {
            const t = (it.tipo === 'Viaje' || it.tipo === 'Servicio') ? it.tipo : 'Viaje';
            return {
                ...it,
                tipo: t,
                generar_operacion: true,
                actividad: it.actividad || (t === 'Servicio' ? FD_SERVICE_ACTIVITIES[0] : FD_TRANSPORT_ACTIVITIES[0])
            };
        }
        return { ...it, tipo: 'General', generar_operacion: false };
    });
    renderFacturaDirectaItems();
}

function toggleFacturaDirectaCobroSection() {
    const est = document.getElementById('fd-estado-cobro')?.value;
    const sec = document.getElementById('fd-cobro-section');
    if (!sec) return;
    if (est === 'COBRADO') {
        sec.classList.remove('hidden');
    } else {
        sec.classList.add('hidden');
    }
}

async function submitNuevaFacturaDirecta(e) {
    e.preventDefault();
    if (typeof isFormSubmitting === 'function' && isFormSubmitting(e)) return;

    const cliente = (document.getElementById('fd-cliente')?.value || '').trim();
    const tipo = (document.getElementById('fd-tipo')?.value || 'Factura A').trim();
    const isNoFiscal = tipo.includes('No Fiscal') || tipo.includes('Sin Factura');
    const nro = isNoFiscal ? 'COMPROBANTE-INTERNO' : (document.getElementById('fd-nro')?.value || '').trim().toUpperCase();
    const fecha = document.getElementById('fd-fecha')?.value || '';
    const rawIvaPct = document.getElementById('fd-iva-pct')?.value;
    const iva_pct = parseFloat(rawIvaPct) || 0.0;
    const isExplicitZeroIva = rawIvaPct !== undefined && rawIvaPct !== null && String(rawIvaPct).trim() !== '' && Number(rawIvaPct) === 0;
    const obs = (document.getElementById('fd-obs')?.value || '').trim();
    const crearViaje = !!document.getElementById('fd-crear-viaje')?.checked;

    if (!cliente) { showToast("Por favor seleccione un cliente.", "error"); return; }
    if (!isNoFiscal && !nro) { showToast("Por favor ingrese el N° de factura ARCA.", "error"); return; }
    if (!fecha) { showToast("Por favor ingrese la fecha de emisión.", "error"); return; }
    const fechaYear = parseInt(fecha.split("-")[0], 10);
    if (isNaN(fechaYear) || fechaYear < 1950 || fechaYear > 2099) {
        showToast("Año de fecha inválido. Ingrese un año entre 1950 y 2099.", "error");
        return;
    }

    const itemsPayload = [];
    for (let i = 0; i < fdItems.length; i++) {
        const it = fdItems[i];
        const netoItem = Math.round((parseFloat(it.neto) || 0) * 100) / 100;
        const desc = (it.descripcion || it.detalle_trabajo || it.actividad || '').trim();
        if (!desc) {
            showToast(`Completá la descripción o actividad del renglón #${i + 1}.`, "error");
            return;
        }
        if (netoItem <= 0) {
            showToast(`El importe neto del renglón #${i + 1} debe ser mayor a $0.`, "error");
            return;
        }
        itemsPayload.push({
            tipo: crearViaje ? (it.tipo || 'Viaje') : 'General',
            generar_operacion: crearViaje && (it.tipo === 'Viaje' || it.tipo === 'Servicio'),
            actividad: (it.actividad || desc).trim(),
            descripcion: desc,
            detalle_trabajo: (it.detalle_trabajo || '').trim(),
            subtipo_granel: (it.subtipo_granel || '').trim(),
            toneladas: (it.toneladas || '').trim(),
            km: (it.km || '').trim(),
            horas: (it.horas || '').trim(),
            origen: (it.origen || '').trim(),
            destino: (it.destino || '').trim(),
            ubicacion: (it.ubicacion || '').trim(),
            chofer: (it.chofer || '').trim(),
            unidad: (it.unidad || '').trim(),
            remito: (it.remito || '').trim(),
            cpe: (it.cpe || '').trim(),
            neto: netoItem
        });
    }

    const neto = Math.round(itemsPayload.reduce((acc, it) => acc + it.neto, 0) * 100) / 100;
    const total_input = parseFloat(document.getElementById('fd-total')?.value) || 0.0;
    const total_payload = isExplicitZeroIva
        ? neto
        : (itemsPayload.length === 1 && total_input > 0 ? total_input : undefined);

    const yaCobrado = document.getElementById('fd-estado-cobro')?.value === 'COBRADO';
    const fechaCobro = document.getElementById('fd-fecha-cobro')?.value || fecha;
    if (yaCobrado && fechaCobro) {
        const fcYear = parseInt(fechaCobro.split("-")[0], 10);
        if (isNaN(fcYear) || fcYear < 1950 || fcYear > 2099) {
            showToast("Año de fecha de cobro inválido. Ingrese un año entre 1950 y 2099.", "error");
            return;
        }
    }
    const medioCobro = document.getElementById('fd-cuenta-cobro')?.value || 'Banco Córdoba';
    const preSaldoChecked = !!document.getElementById('fd-pre-saldo-chk')?.checked;
    const impactaTesoreria = yaCobrado ? !preSaldoChecked : false;

    const payload = {
        cliente: cliente,
        tipo_comprobante: tipo,
        nro_factura: nro,
        fecha_emision: fecha,
        items: itemsPayload,
        actividad: itemsPayload.length === 1 ? itemsPayload[0].descripcion : `Multi-Actividad (${itemsPayload.length} ítems)`,
        neto: neto,
        total: total_payload,
        iva_pct: iva_pct,
        sin_iva_explicito: isExplicitZeroIva,
        observaciones: obs,
        crear_viaje: crearViaje && itemsPayload.some(it => it.generar_operacion),
        ya_cobrado: yaCobrado,
        estado_cobro: yaCobrado ? 'COBRADO' : 'Pendiente de Cobro',
        fecha_cobro: yaCobrado ? fechaCobro : '',
        medio_cobro: yaCobrado ? medioCobro : '',
        impacta_tesoreria: impactaTesoreria
    };

    const guard = typeof beginFormSubmitGuard === 'function' ? beginFormSubmitGuard(e, { label: 'Guardando…' }) : null;
    if (typeof beginFormSubmitGuard === 'function' && !guard) return;

    showLoading("Guardando Factura", "Registrando comprobante y sincronizando datos...");
    try {
        const res = await fetch('/api/ingresos/factura/add', {
            method: 'POST',
            headers: guard ? guard.headers({ 'Content-Type': 'application/json' }) : { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const json = await res.json();
        if (res.ok && json.status === 'success') {
            if (guard) markGuardOutcome(guard, 'success');
            closeModal('modal-factura-directa');
            if (typeof loadFacturacionData === 'function') await loadFacturacionData();
            if (typeof loadIngresosData === 'function') await loadIngresosData();
            if (payload.crear_viaje && typeof loadViajesData === 'function') await loadViajesData();
            if (typeof loadTesoreriaData === 'function') await loadTesoreriaData();
            if (typeof loadCuentasCorrientesData === 'function') await loadCuentasCorrientesData();
            const opsMsg = (json.viaje_ids && json.viaje_ids.length) ? ` | Operaciones vinculadas: ${json.viaje_ids.join(', ')}` : '';
            showToast((json.message || `Factura ${nro} registrada exitosamente.`) + opsMsg);
        } else {
            if (guard && !guard.outcome) markGuardOutcome(guard, res.status >= 500 ? 'unconfirmed' : 'rejected');
            showToast("Error al guardar factura: " + (json.message || 'Error desconocido'), "error");
        }
    } catch (err) {
        if (guard && !guard.outcome) markGuardOutcome(guard, 'unconfirmed');
        showToast("Error de conexión al guardar la factura.", "error");
    } finally {
        hideLoading();
        if (guard) endFormSubmitGuard(guard);
    }
}




// ============================================================================
// COBRANZA MÚLTIPLE DE FACTURAS (Pestaña Facturación)
// ============================================================================

let cobranzaMultipleFacturasList = [];

async function openCobranzaMultipleModal() {
    // Reset Form
    const cliSelect = document.getElementById('cm-cliente');
    if (cliSelect) {
        cliSelect.innerHTML = '<option value="">-- Cargando clientes con deuda... --</option>';
    }
    const infoDiv = document.getElementById('cm-cliente-info');
    if (infoDiv) infoDiv.classList.add('hidden');

    const fTbody = document.getElementById('cm-facturas-tbody');
    if (fTbody) {
        fTbody.innerHTML = `<tr><td colspan="7" class="p-6 text-center text-slate-400">Seleccioná un cliente arriba para ver sus facturas pendientes.</td></tr>`;
    }

    const selectAll = document.getElementById('cm-select-all');
    if (selectAll) selectAll.checked = false;

    // Reset date to today
    const fDate = document.getElementById('cm-fecha-cobro');
    if (fDate) fDate.value = new Date().toISOString().split('T')[0];

    // Reset amounts
    ['cm-monto-transferencia', 'cm-monto-efectivo', 'cm-monto-ret-ganancias', 'cm-monto-ret-iva', 'cm-monto-ret-iibb', 'cm-monto-tarjeta'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.value = '';
    });

    const chqContainer = document.getElementById('cm-cheques-container');
    if (chqContainer) chqContainer.innerHTML = '';
    const chqEmpty = document.getElementById('cm-cheques-empty');
    if (chqEmpty) chqEmpty.classList.remove('hidden');
    const chqBadge = document.getElementById('cm-total-cheques-badge');
    if (chqBadge) chqBadge.classList.add('hidden');

    const obs = document.getElementById('cm-observaciones');
    if (obs) obs.value = '';

    const boxAcreedor = document.getElementById('cm-box-saldo-acreedor');
    if (boxAcreedor) boxAcreedor.classList.add('hidden');
    const sfContainer = document.getElementById('container-cm-saldo-favor');
    if (sfContainer) sfContainer.classList.add('hidden');
    const sfCheck = document.getElementById('cm-check-saldo-favor');
    if (sfCheck) sfCheck.checked = false;
    const sfWrapper = document.getElementById('wrapper-cm-saldo-favor-input');
    if (sfWrapper) sfWrapper.classList.add('hidden');
    const sfInput = document.getElementById('cm-monto-saldo-favor');
    if (sfInput) {
        sfInput.value = '';
        sfInput.dataset.maxSaldo = '0';
    }

    // Ensure accounts are populated and NEVER reuse previous transfer account selection
    if (typeof populateTreasurySelectsFromMaster === 'function' && typeof masterLists !== 'undefined' && masterLists?.cuentas_tesoreria?.length) {
        populateTreasurySelectsFromMaster(masterLists.cuentas_tesoreria);
    }
    const elBanco = document.getElementById('cm-cuenta-banco');
    if (elBanco) {
        elBanco.value = '';
        elBanco.classList.remove('border-rose-500', 'ring-2', 'ring-rose-500');
    }

    calcCobranzaMultipleTotales();
    openModal('modal-cobranza-multiple');

    // Fetch clients with pending invoices
    try {
        const res = await fetch('/api/facturacion/clientes_pendientes');
        const json = await res.json();
        if (json.status === 'success') {
            const clientes = json.clientes || [];
            if (!clientes.length) {
                cliSelect.innerHTML = '<option value="">(No hay clientes con facturas pendientes)</option>';
            } else {
                let opts = '<option value="">-- Seleccionar Cliente --</option>';
                clientes.forEach(c => {
                    opts += `<option value="${c.cliente}" data-cant="${c.cant_facturas}" data-deuda="${c.total_deuda}">${c.cliente} (${c.cant_facturas} fact. - Saldo: ${typeof formatARS === 'function' ? formatARS(c.total_deuda) : '$' + c.total_deuda})</option>`;
                });
                cliSelect.innerHTML = opts;
            }
        } else {
            showToast("Error al cargar clientes: " + (json.message || ''), "error");
        }
    } catch (err) {
        console.error(err);
        showToast("Error de conexión al cargar clientes pendientes.", "error");
    }
}

async function onCobranzaMultipleClienteSelected() {
    const cliSelect = document.getElementById('cm-cliente');
    const cliente = cliSelect ? cliSelect.value.trim() : '';
    const infoDiv = document.getElementById('cm-cliente-info');
    const fTbody = document.getElementById('cm-facturas-tbody');
    const selectAll = document.getElementById('cm-select-all');
    if (selectAll) selectAll.checked = false;

    if (!cliente) {
        if (infoDiv) infoDiv.classList.add('hidden');
        if (fTbody) fTbody.innerHTML = `<tr><td colspan="7" class="p-6 text-center text-slate-400">Seleccioná un cliente arriba para ver sus facturas pendientes.</td></tr>`;
        cobranzaMultipleFacturasList = [];
        calcCobranzaMultipleTotales();
        return;
    }

    const opt = cliSelect.options[cliSelect.selectedIndex];
    const cant = opt?.dataset?.cant || '0';
    const deuda = parseFloat(opt?.dataset?.deuda || 0);

    if (infoDiv) {
        infoDiv.classList.remove('hidden');
        const cantEl = document.getElementById('cm-disp-cant-facturas');
        const deudaEl = document.getElementById('cm-disp-total-deuda');
        if (cantEl) cantEl.innerText = cant;
        if (deudaEl) deudaEl.innerText = typeof formatARS === 'function' ? formatARS(deuda) : '$' + deuda.toFixed(2);
    }

    // Check client existing Saldo Acreedor (Saldo a Favor in C/C)
    const boxAcreedor = document.getElementById('cm-box-saldo-acreedor');
    const dispAcreedor = document.getElementById('cm-disp-saldo-acreedor');
    const sfContainer = document.getElementById('container-cm-saldo-favor');
    const sfCheck = document.getElementById('cm-check-saldo-favor');
    const sfWrapper = document.getElementById('wrapper-cm-saldo-favor-input');
    const sfInput = document.getElementById('cm-monto-saldo-favor');
    const sfDisp = document.getElementById('cm-disp-sf-disp');

    if (boxAcreedor) boxAcreedor.classList.add('hidden');
    if (sfContainer) sfContainer.classList.add('hidden');
    if (sfCheck) sfCheck.checked = false;
    if (sfWrapper) sfWrapper.classList.add('hidden');
    if (sfInput) {
        sfInput.value = '';
        sfInput.dataset.maxSaldo = '0';
    }

    try {
        const ccRes = await fetch(`/api/cuentas_corrientes/${encodeURIComponent(cliente)}`);
        const ccJson = await ccRes.json();
        if (ccJson.status === 'success') {
            const sFinal = parseFloat(ccJson.saldo_final) || 0;
            // Negative balance in C/C means creditor balance (a favor del cliente)
            if (sFinal < -0.01) {
                const creditAvail = Math.abs(sFinal);
                if (boxAcreedor && dispAcreedor) {
                    dispAcreedor.innerText = typeof formatARS === 'function' ? formatARS(creditAvail) : '$' + creditAvail.toFixed(2);
                    boxAcreedor.classList.remove('hidden');
                }
                if (sfContainer && sfInput) {
                    sfContainer.classList.remove('hidden');
                    sfInput.dataset.maxSaldo = creditAvail;
                    if (sfDisp) sfDisp.innerText = typeof formatARS === 'function' ? formatARS(creditAvail) : '$' + creditAvail.toFixed(2);
                }
            }
        }
    } catch (ccErr) {
        console.error("Error al consultar cuenta corriente de cliente:", ccErr);
    }

    if (fTbody) {
        fTbody.innerHTML = `<tr><td colspan="7" class="p-6 text-center text-slate-400"><i class="fa-solid fa-spinner fa-spin mr-2"></i> Cargando facturas pendientes de ${cliente}...</td></tr>`;
    }

    try {
        const res = await fetch(`/api/facturacion/facturas_pendientes?cliente=${encodeURIComponent(cliente)}`);
        const json = await res.json();
        if (json.status === 'success') {
            cobranzaMultipleFacturasList = json.facturas || [];
            if (!cobranzaMultipleFacturasList.length) {
                fTbody.innerHTML = `<tr><td colspan="7" class="p-6 text-center text-slate-400">Este cliente no posee facturas pendientes de cobro.</td></tr>`;
                calcCobranzaMultipleTotales();
                return;
            }

            // Set CUIT if available
            const cuitEl = document.getElementById('cm-disp-cuit');
            if (cuitEl) {
                const foundCuit = cobranzaMultipleFacturasList.find(f => f.cuit)?.cuit || '-';
                cuitEl.innerText = foundCuit;
            }

            // Render table
            let rowsHtml = '';
            cobranzaMultipleFacturasList.forEach(f => {
                const fId = f.id_ingreso;
                const saldo = parseFloat(f.saldo || 0);
                const total = parseFloat(f.total || 0);
                const nroFact = f.nro_factura_arca || fId;
                const tipo = f.tipo_comprobante || 'Factura';
                const fecha = f.fecha_emision ? (typeof formatDateAR === 'function' ? formatDateAR(f.fecha_emision) : f.fecha_emision) : '-';

                rowsHtml += `
                    <tr class="hover:bg-slate-50 transition" id="cm-row-${fId}">
                        <td class="p-2.5 text-center">
                            <input type="checkbox" class="cm-factura-check w-4 h-4 rounded text-navy focus:ring-navy cursor-pointer"
                                data-id="${fId}"
                                data-saldo="${saldo}"
                                data-total="${total}"
                                onchange="onCobranzaMultipleRowCheck(this, '${fId}')">
                        </td>
                        <td class="p-2.5 font-bold text-slate-800">
                            ${nroFact}
                            <div class="text-[10px] text-slate-400 font-normal">${fId}</div>
                        </td>
                        <td class="p-2.5 text-slate-600">${fecha}</td>
                        <td class="p-2.5"><span class="px-2 py-0.5 rounded text-[10px] font-bold bg-slate-100 text-slate-700">${tipo}</span></td>
                        <td class="p-2.5 text-right font-medium text-slate-600">${typeof formatARS === 'function' ? formatARS(total) : '$' + total.toFixed(2)}</td>
                        <td class="p-2.5 text-right font-bold text-rose-600">${typeof formatARS === 'function' ? formatARS(saldo) : '$' + saldo.toFixed(2)}</td>
                        <td class="p-2.5 text-right">
                            <input type="number" step="0.01" min="0" max="${saldo}"
                                id="cm-imp-${fId}"
                                disabled
                                data-saldo="${saldo}"
                                oninput="calcCobranzaMultipleTotales()"
                                value="0"
                                class="cm-monto-imp-input w-32 p-1.5 text-right bg-slate-100 border border-slate-200 rounded font-bold text-slate-800 text-xs outline-none focus:ring-1 focus:ring-navy">
                        </td>
                    </tr>
                `;
            });
            fTbody.innerHTML = rowsHtml;
            calcCobranzaMultipleTotales();
        } else {
            showToast("Error al cargar facturas: " + (json.message || ''), "error");
        }
    } catch (err) {
        console.error(err);
        showToast("Error al consultar facturas pendientes.", "error");
    }
}

function onCobranzaMultipleRowCheck(chk, fId) {
    const input = document.getElementById(`cm-imp-${fId}`);
    if (input) {
        input.disabled = !chk.checked;
        if (chk.checked) {
            input.value = parseFloat(chk.dataset.saldo || 0).toFixed(2);
            input.classList.remove('bg-slate-100');
            input.classList.add('bg-white');
        } else {
            input.value = '0';
            input.classList.remove('bg-white');
            input.classList.add('bg-slate-100');
        }
    }
    calcCobranzaMultipleTotales();
}

function toggleAllCobranzaMultipleFacturas(checked) {
    const checks = document.querySelectorAll('.cm-factura-check');
    checks.forEach(chk => {
        chk.checked = checked;
        const fId = chk.dataset.id;
        const input = document.getElementById(`cm-imp-${fId}`);
        if (input) {
            input.disabled = !checked;
            if (checked) {
                input.value = parseFloat(chk.dataset.saldo || 0).toFixed(2);
                input.classList.remove('bg-slate-100');
                input.classList.add('bg-white');
            } else {
                input.value = '0';
                input.classList.remove('bg-white');
                input.classList.add('bg-slate-100');
            }
        }
    });
    calcCobranzaMultipleTotales();
}

function agregarFilaChequeCobranzaMultiple() {
    const container = document.getElementById('cm-cheques-container');
    const emptyMsg = document.getElementById('cm-cheques-empty');
    if (emptyMsg) emptyMsg.classList.add('hidden');

    const rowId = 'cm-chq-' + Date.now();
    const today = new Date().toISOString().split('T')[0];

    const rowHtml = `
        <div id="${rowId}" class="cm-cheque-row bg-white p-3 rounded-xl border border-amber-200/80 shadow-xs grid grid-cols-1 sm:grid-cols-12 gap-2 items-center text-xs">
            <div class="sm:col-span-3">
                <label class="font-semibold text-slate-600 text-[10px] block">Tipo</label>
                <select class="cm-chq-tipo w-full p-1.5 bg-slate-50 border border-slate-200 rounded font-medium text-xs outline-none focus:ring-1 focus:ring-amber-500">
                    <option value="Cheque Físico">Cheque Físico</option>
                    <option value="E-Cheq">E-Cheq</option>
                </select>
            </div>
            <div class="sm:col-span-3">
                <label class="font-semibold text-slate-600 text-[10px] block">Banco Emisor</label>
                <input type="text" placeholder="Ej: BANCOR, Galicia" class="cm-chq-banco w-full p-1.5 bg-slate-50 border border-slate-200 rounded text-xs outline-none focus:ring-1 focus:ring-amber-500">
            </div>
            <div class="sm:col-span-2">
                <label class="font-semibold text-slate-600 text-[10px] block">N° Cheque</label>
                <input type="text" placeholder="00012345" class="cm-chq-nro w-full p-1.5 bg-slate-50 border border-slate-200 rounded text-xs outline-none focus:ring-1 focus:ring-amber-500">
            </div>
            <div class="sm:col-span-2">
                <label class="font-semibold text-slate-600 text-[10px] block">Vencimiento</label>
                <input type="date" value="${today}" class="cm-chq-venc w-full p-1.5 bg-slate-50 border border-slate-200 rounded text-xs outline-none focus:ring-1 focus:ring-amber-500">
            </div>
            <div class="sm:col-span-2 flex items-center gap-1.5 pt-3 sm:pt-0">
                <div class="flex-1">
                    <label class="font-semibold text-slate-600 text-[10px] block">Monto ($) *</label>
                    <input type="number" step="0.01" placeholder="0.00" oninput="calcCobranzaMultipleTotales()" class="cm-chq-monto w-full p-1.5 bg-amber-50/50 border border-amber-300 rounded font-bold text-amber-950 text-xs text-right outline-none focus:ring-1 focus:ring-amber-500">
                </div>
                <button type="button" onclick="eliminarFilaChequeCobranzaMultiple('${rowId}')" title="Eliminar Cheque" class="mt-3 text-slate-400 hover:text-rose-600 p-1.5 rounded transition cursor-pointer">
                    <i class="fa-solid fa-trash-can text-sm"></i>
                </button>
            </div>
        </div>
    `;

    if (container) {
        container.insertAdjacentHTML('beforeend', rowHtml);
    }
    calcCobranzaMultipleTotales();
}

function eliminarFilaChequeCobranzaMultiple(rowId) {
    const row = document.getElementById(rowId);
    if (row) row.remove();
    const container = document.getElementById('cm-cheques-container');
    const emptyMsg = document.getElementById('cm-cheques-empty');
    if (container && !container.children.length && emptyMsg) {
        emptyMsg.classList.remove('hidden');
    }
    calcCobranzaMultipleTotales();
}

function toggleCobranzaMultipleSaldoFavor(isChecked) {
    const wrapper = document.getElementById('wrapper-cm-saldo-favor-input');
    const input = document.getElementById('cm-monto-saldo-favor');
    if (wrapper) wrapper.classList.toggle('hidden', !isChecked);
    if (input) {
        if (isChecked) {
            let totalImputar = 0.0;
            document.querySelectorAll('.cm-monto-imp-input').forEach(inp => {
                if (!inp.disabled) totalImputar += parseFloat(inp.value || 0);
            });
            const maxAvail = parseFloat(input.dataset.maxSaldo || 0);
            const toApply = totalImputar > 0 ? Math.min(maxAvail, totalImputar) : maxAvail;
            input.value = toApply > 0 ? toApply.toFixed(2) : '';
        } else {
            input.value = '';
        }
    }
    calcCobranzaMultipleTotales();
}

function usarMaximoCobranzaMultipleSaldoFavor() {
    const input = document.getElementById('cm-monto-saldo-favor');
    if (input) {
        let totalImputar = 0.0;
        document.querySelectorAll('.cm-monto-imp-input').forEach(inp => {
            if (!inp.disabled) totalImputar += parseFloat(inp.value || 0);
        });
        const maxAvail = parseFloat(input.dataset.maxSaldo || 0);
        const toApply = totalImputar > 0 ? Math.min(maxAvail, totalImputar) : maxAvail;
        input.value = toApply > 0 ? toApply.toFixed(2) : maxAvail.toFixed(2);
        calcCobranzaMultipleTotales();
    }
}

function calcCobranzaMultipleTotales() {
    // 1. Total imputado en facturas
    let totalImputar = 0.0;
    const impInputs = document.querySelectorAll('.cm-monto-imp-input');
    impInputs.forEach(inp => {
        if (!inp.disabled) {
            const v = parseFloat(inp.value || 0);
            if (v > 0) totalImputar += v;
        }
    });

    // 2. Total medios de pago
    const transf = parseFloat(document.getElementById('cm-monto-transferencia')?.value || 0);
    const efectivo = parseFloat(document.getElementById('cm-monto-efectivo')?.value || 0);
    const retGan = parseFloat(document.getElementById('cm-monto-ret-ganancias')?.value || 0);
    const retIva = parseFloat(document.getElementById('cm-monto-ret-iva')?.value || 0);
    const retIibb = parseFloat(document.getElementById('cm-monto-ret-iibb')?.value || 0);
    const tarjeta = parseFloat(document.getElementById('cm-monto-tarjeta')?.value || 0);
    const sfVal = parseFloat(document.getElementById('cm-monto-saldo-favor')?.value || 0);

    let totalCheques = 0.0;
    const chqInputs = document.querySelectorAll('.cm-chq-monto');
    chqInputs.forEach(ci => {
        const cv = parseFloat(ci.value || 0);
        if (cv > 0) totalCheques += cv;
    });

    const chqBadge = document.getElementById('cm-total-cheques-badge');
    if (chqBadge) {
        if (totalCheques > 0) {
            chqBadge.classList.remove('hidden');
            chqBadge.innerText = `Subtotal Cheques: ${typeof formatARS === 'function' ? formatARS(totalCheques) : '$' + totalCheques.toFixed(2)}`;
        } else {
            chqBadge.classList.add('hidden');
        }
    }

    const totalMedios = transf + efectivo + retGan + retIva + retIibb + tarjeta + totalCheques + sfVal;
    const diff = totalMedios - totalImputar;

    // 3. Update displays
    const dispImputar = document.getElementById('cm-total-imputar-disp');
    const sumImputar = document.getElementById('cm-sum-imputar');
    const sumMedios = document.getElementById('cm-sum-medios');
    const sumDiff = document.getElementById('cm-sum-diferencia');
    const lblDiff = document.getElementById('cm-lbl-diferencia');
    const statusBadge = document.getElementById('cm-status-badge');
    const submitBtn = document.getElementById('cm-btn-submit');

    const fStr = (n) => typeof formatARS === 'function' ? formatARS(n) : '$' + n.toFixed(2);

    if (dispImputar) dispImputar.innerText = fStr(totalImputar);
    if (sumImputar) sumImputar.innerText = fStr(totalImputar);
    if (sumMedios) sumMedios.innerText = fStr(totalMedios);

    const elBanco = document.getElementById('cm-cuenta-banco');
    const cuentaBancoVal = (elBanco?.value || '').trim();
    const cuentaBancoTipo = elBanco?.selectedOptions?.[0]?.dataset?.tipo || '';
    const missingTransferAccount = transf > 0.001 && (!cuentaBancoVal || (cuentaBancoTipo && !['Banco', 'Billetera'].includes(cuentaBancoTipo)));
    if (elBanco && !missingTransferAccount) {
        elBanco.classList.remove('border-rose-500', 'ring-2', 'ring-rose-500');
    }

    if (totalImputar <= 0) {
        if (lblDiff) lblDiff.innerText = 'Diferencia / Excedente:';
        if (sumDiff) {
            sumDiff.innerText = fStr(0);
            sumDiff.className = 'text-sm font-bold text-slate-500';
        }
        if (statusBadge) {
            statusBadge.className = 'inline-block px-3 py-1 rounded-full text-xs font-bold bg-slate-200 text-slate-600';
            statusBadge.innerText = 'Seleccioná e imputá al menos una factura';
        }
        if (submitBtn) submitBtn.disabled = true;
    } else if (diff >= -0.10 && diff <= 0.05) {
        if (lblDiff) lblDiff.innerText = 'Diferencia:';
        if (sumDiff) {
            sumDiff.innerText = fStr(0);
            sumDiff.className = 'text-sm font-bold text-emerald-600';
        }
        if (statusBadge) {
            if (missingTransferAccount) {
                statusBadge.className = 'inline-block px-3 py-1 rounded-full text-xs font-bold bg-amber-100 text-amber-900 border border-amber-300';
                statusBadge.innerHTML = '<i class="fa-solid fa-triangle-exclamation text-amber-600 mr-1"></i> Elegí una cuenta de Tesorería válida para la transferencia bancaria antes de guardar.';
            } else {
                statusBadge.className = 'inline-block px-3 py-1 rounded-full text-xs font-bold bg-emerald-100 text-emerald-800 border border-emerald-300';
                statusBadge.innerHTML = '<i class="fa-solid fa-circle-check text-emerald-600 mr-1"></i> Medios de pago conciliados exactamente ($0,00 de diferencia)';
            }
        }
        if (submitBtn) submitBtn.disabled = false;
    } else if (diff > 0.05) {
        // Excess payment -> automatic Saldo a Favor in C/C!
        if (lblDiff) lblDiff.innerText = 'Excedente a Favor en C/C:';
        if (sumDiff) {
            sumDiff.innerText = '+' + fStr(diff);
            sumDiff.className = 'text-sm font-black text-emerald-600';
        }
        if (statusBadge) {
            if (missingTransferAccount) {
                statusBadge.className = 'inline-block px-3 py-1 rounded-full text-xs font-bold bg-amber-100 text-amber-900 border border-amber-300';
                statusBadge.innerHTML = '<i class="fa-solid fa-triangle-exclamation text-amber-600 mr-1"></i> Elegí una cuenta de Tesorería válida para la transferencia bancaria antes de guardar.';
            } else {
                statusBadge.className = 'inline-block px-3 py-1 rounded-full text-xs font-bold bg-emerald-50 text-emerald-900 border border-emerald-400';
                statusBadge.innerHTML = `<i class="fa-solid fa-circle-plus text-emerald-600 mr-1"></i> El pago cubre el 100% de las facturas seleccionadas y acredita <b>+${fStr(diff)}</b> como Saldo a Favor en la Cuenta Corriente del cliente.`;
            }
        }
        if (submitBtn) submitBtn.disabled = false;
    } else {
        // Insufficient payment
        const faltante = Math.abs(diff);
        if (lblDiff) lblDiff.innerText = 'Faltante a Cubrir:';
        if (sumDiff) {
            sumDiff.innerText = '-' + fStr(faltante);
            sumDiff.className = 'text-sm font-black text-rose-600';
        }
        if (statusBadge) {
            statusBadge.className = 'inline-block px-3 py-1 rounded-full text-xs font-bold bg-rose-50 text-rose-800 border border-rose-300';
            statusBadge.innerText = `Faltan cubrir ${fStr(faltante)} en los medios de pago para cancelar las facturas seleccionadas.`;
        }
        if (submitBtn) submitBtn.disabled = true;
    }
}

async function submitCobranzaMultiple() {
    const cliSelect = document.getElementById('cm-cliente');
    const cliente = cliSelect ? cliSelect.value.trim() : '';
    if (!cliente) {
        showToast("Por favor seleccioná el cliente.", "error");
        return;
    }

    // Gather invoices
    const facturas = [];
    const impInputs = document.querySelectorAll('.cm-monto-imp-input');
    impInputs.forEach(inp => {
        if (!inp.disabled) {
            const v = parseFloat(inp.value || 0);
            if (v > 0) {
                const fId = inp.id.replace('cm-imp-', '');
                facturas.push({ id_ingreso: fId, monto_imputar: v });
            }
        }
    });

    if (!facturas.length) {
        showToast("Debés seleccionar e imputar al menos una factura.", "error");
        return;
    }

    // Gather cheques
    const cheques = [];
    const chqRows = document.querySelectorAll('.cm-cheque-row');
    chqRows.forEach(row => {
        const monto = parseFloat(row.querySelector('.cm-chq-monto')?.value || 0);
        if (monto > 0) {
            cheques.push({
                tipo: row.querySelector('.cm-chq-tipo')?.value || 'Cheque Físico',
                banco: row.querySelector('.cm-chq-banco')?.value?.trim() || '',
                nro: row.querySelector('.cm-chq-nro')?.value?.trim() || '',
                fecha_venc: row.querySelector('.cm-chq-venc')?.value || '',
                monto: monto
            });
        }
    });

    const montoTransf = parseFloat(document.getElementById('cm-monto-transferencia')?.value || 0);
    const elBanco = document.getElementById('cm-cuenta-banco');
    const cuentaBanco = (elBanco?.value || '').trim();
    const cuentaBancoTipo = elBanco?.selectedOptions?.[0]?.dataset?.tipo || '';
    if (montoTransf > 0.001) {
        if (!cuentaBanco) {
            if (elBanco) {
                elBanco.classList.add('border-rose-500', 'ring-2', 'ring-rose-500');
                elBanco.focus();
            }
            showToast("Debés seleccionar una cuenta de Tesorería válida para la transferencia.", "error");
            return;
        }
        if (cuentaBancoTipo && !['Banco', 'Billetera'].includes(cuentaBancoTipo)) {
            if (elBanco) {
                elBanco.classList.add('border-rose-500', 'ring-2', 'ring-rose-500');
                elBanco.focus();
            }
            showToast("La cuenta seleccionada no es válida para transferencias. Elegí una cuenta bancaria o billetera habilitada.", "error");
            return;
        }
    }
    if (elBanco) {
        elBanco.classList.remove('border-rose-500', 'ring-2', 'ring-rose-500');
    }

    const payload = {
        cliente: cliente,
        cuit: document.getElementById('cm-disp-cuit')?.innerText?.trim() || '',
        fecha_cobro: document.getElementById('cm-fecha-cobro')?.value || new Date().toISOString().split('T')[0],
        cuenta_destino: cuentaBanco,
        cuenta_banco: cuentaBanco,
        cuenta_efectivo: document.getElementById('cm-cuenta-efectivo')?.value || '',
        cuenta_tarjeta: document.getElementById('cm-cuenta-tarjeta')?.value || '',
        monto_transferencia: montoTransf,
        monto_efectivo: parseFloat(document.getElementById('cm-monto-efectivo')?.value || 0),
        monto_ret_ganancias: parseFloat(document.getElementById('cm-monto-ret-ganancias')?.value || 0),
        monto_ret_iva: parseFloat(document.getElementById('cm-monto-ret-iva')?.value || 0),
        monto_ret_iibb: parseFloat(document.getElementById('cm-monto-ret-iibb')?.value || 0),
        monto_tarjeta: parseFloat(document.getElementById('cm-monto-tarjeta')?.value || 0),
        monto_saldo_favor: parseFloat(document.getElementById('cm-monto-saldo-favor')?.value || 0),
        cheques: cheques,
        facturas: facturas,
        observaciones: document.getElementById('cm-observaciones')?.value?.trim() || ''
    };

    const submitBtn = document.getElementById('cm-btn-submit');
    return await runGuardedAction('cobranza-multiple', submitBtn, async (guard) => {
        if (typeof showLoading === 'function') {
            showLoading("Registrando Cobranza Múltiple", "Imputando pagos en facturas y generando recibo oficial...");
        }

        try {
            const res = await fetch('/api/facturacion/cobranza_multiple', {
                method: 'POST',
                headers: guard.headers({ 'Content-Type': 'application/json' }),
                body: JSON.stringify(payload)
            });
            const json = await res.json();
            if (res.ok && json.status === 'success') {
                markGuardOutcome(guard, 'success');
                closeModal('modal-cobranza-multiple');

                // Refresh relevant grids
                if (typeof loadFacturacionData === 'function') await loadFacturacionData();
                if (typeof loadIngresosData === 'function') await loadIngresosData();
                if (typeof loadChequesData === 'function') await loadChequesData();
                if (typeof loadTesoreriaData === 'function') await loadTesoreriaData();
                if (typeof loadDashboardData === 'function') await loadDashboardData();

                const recId = json.recibo_id || 'REC-XXXX';
                const totCobradoStr = typeof formatARS === 'function' ? formatARS(json.total_cobrado) : '$' + json.total_cobrado;

                // Prompt user with success notification & PDF download
                let successMsg = `Se cancelaron exitosamente <b>${json.facturas_count} factura(s)</b> de <b>${json.cliente}</b> por un total de <b>${totCobradoStr}</b>.<br/><br/>Recibo Oficial: <strong class="text-emerald-700">${recId}</strong>`;
                if (json.excedente_saldo_favor && json.excedente_saldo_favor > 0.05) {
                    const excStr = typeof formatARS === 'function' ? formatARS(json.excedente_saldo_favor) : '$' + json.excedente_saldo_favor.toFixed(2);
                    successMsg += `<br/><br/><div class="p-2.5 bg-emerald-50 rounded-xl border border-emerald-300 text-emerald-950 font-bold text-xs"><i class="fa-solid fa-circle-check text-emerald-600 mr-1"></i> Se acreditó un Saldo a Favor de <b>${excStr}</b> en la Cuenta Corriente del cliente.</div>`;
                }

                if (window.Swal) {
                    Swal.fire({
                        title: '¡Cobranza Múltiple Registrada!',
                        html: successMsg,
                        icon: 'success',
                        showCancelButton: true,
                        confirmButtonColor: '#002B5C',
                        cancelButtonColor: '#64748B',
                        confirmButtonText: '<i class="fa-solid fa-file-pdf mr-1 text-rose-400"></i> Descargar Recibo PDF',
                        cancelButtonText: 'Cerrar'
                    }).then((result) => {
                        if (result.isConfirmed) {
                            window.open(`/api/ingresos/${recId}/recibo_pdf`, '_blank');
                        }
                    });
                } else {
                    showToast(`¡Cobranza registrada exitosamente (${recId})!`);
                    window.open(`/api/ingresos/${recId}/recibo_pdf`, '_blank');
                }
            } else {
                if (!guard.outcome) markGuardOutcome(guard, res.status >= 500 ? 'unconfirmed' : 'rejected');
                showToast("Error al procesar cobranza múltiple: " + (json.message || 'Error desconocido'), "error");
            }
        } catch (err) {
            if (!guard.outcome) markGuardOutcome(guard, 'unconfirmed');
            console.error(err);
            showToast("Error de conexión al procesar la cobranza múltiple.", "error");
        } finally {
            if (typeof hideLoading === 'function') hideLoading();
        }
    }, { label: 'Guardando…' });
}
