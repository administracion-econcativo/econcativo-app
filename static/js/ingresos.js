/**
 * ECONCATIVO - Ingresos, Cobranzas & Comprobantes Module
 */


// INGRESOS TAB DATA & AUDIT TRAIL
function populateIngresosMesAnioSelect() {
    // Reemplazado por selector de fecha Desde y Hasta
}

let ingresosFilterDebounceTimer = null;
let lastIngresosQueryActive = false;

function showIngresosLoader() {
    const tbody = document.getElementById('tbody-ingresos');
    const counter = document.getElementById('counter-ingresos');
    if (counter) counter.innerText = 'Cargando...';
    if (!tbody) return;
    tbody.innerHTML = `
        <tr>
            <td colspan="8" class="py-24 text-center">
                <div class="flex flex-col items-center justify-center gap-3">
                    <div class="relative w-10 h-10">
                        <div class="w-10 h-10 rounded-full border-4 border-slate-200"></div>
                        <div class="w-10 h-10 rounded-full border-4 border-navy border-t-transparent animate-spin absolute top-0 left-0"></div>
                    </div>
                    <div class="text-xs font-semibold text-slate-500 animate-pulse tracking-wide">
                        Cargando cobranzas e ingresos...
                    </div>
                </div>
            </td>
        </tr>
    `;
}

async function loadIngresosData() {
    populateIngresosMesAnioSelect();
    showIngresosLoader();
    try {
        const res = await fetch(`/api/sheet/INGRESOS?_t=${Date.now()}`);
        const json = await res.json();

        if (json.status !== 'success' || !json.rows.length) {
            document.getElementById('tbody-ingresos').innerHTML = `<tr><td colspan="8" class="text-center py-6 text-slate-400">No hay cobros registrados en Ingresos.</td></tr>`;
            document.getElementById('counter-ingresos').innerText = '0 registros';
            const sumTotalEl = document.getElementById('ingresos-sum-total');
            if (sumTotalEl) sumTotalEl.innerText = formatARS(0);
            renderPaginationBar('ingresos', 'pagination-ingresos', { totalItems: 0 });
            currentIngresos = [];
            return;
        }

        const ingresosRows = json.rows.filter(r => {
            const st = str(getRowProp(r, ['Estado cobro'])).trim().toUpperCase();
            return st === 'COBRADO' || st === 'PENDIENTE MEDIO DE PAGO' || st.includes('PARCIAL');
        });

        currentIngresos = ingresosRows;
        applyIngresosFilter();

    } catch (err) {
        console.error("Error al cargar ingresos:", err);
    }
}

function getEffectiveCobradoForPeriod(r, fDesde = '', fHasta = '') {
    const det = r && Array.isArray(r['Cobros efectivos detalle']) ? r['Cobros efectivos detalle'] : null;
    if (det !== null && (fDesde || fHasta)) {
        let sumEv = 0;
        det.forEach(ev => {
            const evDate = str(ev && ev.fecha).split('T')[0].split(' ')[0];
            const evAmt = Number(ev && ev.monto);
            if (isNaN(evAmt) || evAmt <= 0) return;
            if (evDate) {
                if (fDesde && evDate < fDesde) return;
                if (fHasta && evDate > fHasta) return;
                sumEv += evAmt;
            }
        });
        return sumEv;
    }
    const hasEff = r && Object.prototype.hasOwnProperty.call(r, 'Cobrado efectivo')
        && r['Cobrado efectivo'] !== undefined
        && r['Cobrado efectivo'] !== null
        && r['Cobrado efectivo'] !== '';
    if (hasEff) {
        const effNum = Number(r['Cobrado efectivo']);
        if (!isNaN(effNum)) return effNum;
    }
    const total = parseFloat(getRowProp(r, ['Total']) || 0);
    return parseFloat(getRowProp(r, ['Importe cobrado']) || total);
}

function renderIngresosTable(rows) {
    const tbody = document.getElementById('tbody-ingresos');
    const counter = document.getElementById('counter-ingresos');
    const sumTotalEl = document.getElementById('ingresos-sum-total');
    const fDesde = document.getElementById('filter-i-desde')?.value || '';
    const fHasta = document.getElementById('filter-i-hasta')?.value || '';

    if (counter) counter.innerText = `${rows.length} registros`;

    let totalIngresado = 0;
    rows.forEach(r => {
        const st = str(getRowProp(r, ['Estado cobro'])).trim().toUpperCase();
        if (st === 'COBRADO' || st.includes('PARCIAL')) {
            totalIngresado += getEffectiveCobradoForPeriod(r, fDesde, fHasta);
        }
    });
    totalIngresado = Math.round(totalIngresado * 100) / 100;

    if (sumTotalEl) {
        sumTotalEl.innerText = formatARS(totalIngresado);
    }

    const sortedRows = sortRecordsMostRecent(rows, ['Fecha cobro', 'Fecha emisión', 'Fecha'], ['ID ingreso', 'ID']);

    if (!sortedRows.length) {
        tbody.innerHTML = `<tr><td colspan="8" class="text-center py-6 text-slate-400">No hay cobros registrados en Ingresos. Transfiere una factura desde Facturación al tocar 'Cobrado 💰'.</td></tr>`;
        renderPaginationBar('ingresos', 'pagination-ingresos', { totalItems: 0 });
        return;
    }

    paginateAndRender('ingresos', 'pagination-ingresos', sortedRows, (pageRows) => {
        tbody.innerHTML = pageRows.map(r => {
        const iid = str(getRowProp(r, ['ID ingreso', 'ID'])).trim();
        const reciboId = str(getRowProp(r, ['ID acuerdo', 'ID recibo', 'Recibo'])).trim();

        const fechaCobro = getRowProp(r, ['Fecha cobro', 'Fecha emisión', 'Fecha']) || '-';
        const nroFactura = str(getRowProp(r, ['N° factura ARCA', 'Factura'])).trim();
        const cliente = getRowProp(r, ['Cliente']) || '-';
        const medioCobro = getRowProp(r, ['Medio cobro', 'Medio de cobro']) || 'Por registrar';
        
        const total = parseFloat(getRowProp(r, ['Total']) || 0);
        const directCob = (r['Importe cobrado'] !== undefined && r['Importe cobrado'] !== null && r['Importe cobrado'] !== '')
            ? r['Importe cobrado']
            : ((r['importe_cobrado'] !== undefined && r['importe_cobrado'] !== null && r['importe_cobrado'] !== '') ? r['importe_cobrado'] : null);
        const cobradoAmt = directCob !== null ? (parseFloat(directCob) || 0) : 0;
        const directComp = (r['Monto compensado'] !== undefined && r['Monto compensado'] !== null && r['Monto compensado'] !== '')
            ? r['Monto compensado']
            : ((r['monto_compensado'] !== undefined && r['monto_compensado'] !== null && r['monto_compensado'] !== '') ? r['monto_compensado'] : 0);
        const montoComp = parseFloat(directComp) || 0;
        const directSaldo = (r['Saldo'] !== undefined && r['Saldo'] !== null && r['Saldo'] !== '')
            ? r['Saldo']
            : ((r['saldo'] !== undefined && r['saldo'] !== null && r['saldo'] !== '') ? r['saldo'] : null);
        const saldoRem = directSaldo !== null
            ? Math.max(0, parseFloat(directSaldo) || 0)
            : Math.max(0, total - cobradoAmt - montoComp);
        const st = str(getRowProp(r, ['Estado cobro'])).trim().toUpperCase();
        const displayMedio = (medioCobro === 'Por registrar' && montoComp > 0.01 && cobradoAmt <= 0.01)
            ? 'Compensación C/C (Sin mov. Tesorería)'
            : medioCobro;

        const isCobrado = st === 'COBRADO';
        const isParcial = st.includes('PARCIAL');

        let rowBgClass = '';
        let statusBadge = '';
        let actionBtn = '';

        const deleteBtn = `<button onclick="confirmarEliminarFactura('${iid}')" class="inline-flex items-center gap-1 bg-rose-50 hover:bg-rose-100 text-rose-600 font-bold px-2 py-1.5 rounded-lg text-xs border border-rose-200 shadow-sm transition-all cursor-pointer ml-1" title="Eliminar factura y revertir movimientos"><i class="fa-solid fa-trash-can"></i></button>`;

        // Extraer todos los IDs de recibo (REC-...) asociados a esta factura (incluye cobros parciales encadenados)
        const recMatches = [...String(medioCobro || '').matchAll(/\[Recibo\s+(REC-[^\]]+)\]/gi)].map(m => m[1].trim());
        const recIds = [];
        recMatches.forEach(rid => { if (rid && !recIds.includes(rid)) recIds.push(rid); });
        if (reciboId && String(reciboId).startsWith('REC-') && !recIds.includes(reciboId)) {
            recIds.push(reciboId);
        }

        const buildPdfLinksHtml = () => {
            if (recIds.length > 1) {
                return recIds.map((rid, idx) => `
                    <a href="/api/ingresos/${rid}/recibo_pdf" target="_blank" class="inline-flex items-center gap-1 bg-red-50 hover:bg-red-100 text-red-600 font-bold px-2.5 py-1.5 rounded-lg text-[11px] border border-red-200 shadow-sm transition-all mr-1" title="Descargar Recibo Oficial ${rid} (Pago #${idx + 1})">
                        <i class="fa-solid fa-file-pdf"></i> ${rid}
                    </a>
                `).join('');
            }
            const targetPdfId = recIds.length === 1 ? recIds[0] : iid;
            return `
                <a href="/api/ingresos/${targetPdfId}/recibo_pdf" target="_blank" class="inline-flex items-center gap-1 bg-red-50 hover:bg-red-100 text-red-600 font-bold px-3 py-1.5 rounded-lg text-xs border border-red-200 shadow-sm transition-all" title="Ver / Descargar Recibo Oficial de Cobro (PDF)">
                    <i class="fa-solid fa-file-pdf"></i> PDF Recibo 📄
                </a>
            `;
        };

        if (isParcial) {
            rowBgClass = 'bg-sky-50/90 border-sky-200 font-semibold';
            const recBadge = recIds.length > 0 ? recIds.map(rid => ` <span class="bg-sky-700 text-white px-1.5 py-0.5 rounded text-[9px] font-black">${rid}</span>`).join('') : '';
            statusBadge = `<span class="bg-sky-100 text-sky-800 border border-sky-300 text-[10px] font-bold px-2.5 py-1 rounded-full inline-flex items-center gap-1"><i class="fa-solid fa-hourglass-half text-sky-600"></i> COBRADO PARCIAL (Saldo: ${formatARS(saldoRem)}) ${recBadge}</span>`;
            const partialPdfBtns = recIds.length > 0 ? buildPdfLinksHtml() : '';
            actionBtn = `
                ${partialPdfBtns}
                <button onclick="marcarComoCobrado('${iid}')" class="inline-flex items-center gap-1 bg-sky-600 hover:bg-sky-700 text-white font-bold px-3 py-1.5 rounded-lg text-xs shadow transition-all cursor-pointer ml-1" title="Ingresar cobro del saldo restante (${formatARS(saldoRem)})">
                    <i class="fa-solid fa-hand-holding-dollar"></i> 💰 Cobrar Saldo
                </button>
                ${deleteBtn}
            `;
        } else if (!isCobrado) {
            rowBgClass = 'bg-amber-50/90 border-amber-200 font-semibold';
            statusBadge = `<span class="bg-amber-500 text-white text-[10px] font-bold px-2.5 py-1 rounded shadow-sm inline-flex items-center gap-1 uppercase"><i class="fa-solid fa-clock"></i> Pendiente Medio de Pago</span>`;
            actionBtn = `
                <button onclick="marcarComoCobrado('${iid}')" class="inline-flex items-center gap-1 bg-amber hover:bg-amber-dark text-white font-bold px-3 py-1.5 rounded-lg text-xs shadow transition-all cursor-pointer" title="Ingresar importes y combinación de medios de pago">
                    <i class="fa-solid fa-pen-to-square"></i> ✍️ Cargar Medios de Pago
                </button>
                ${deleteBtn}
            `;
        } else {
            rowBgClass = 'bg-emerald-50/60 border-emerald-200';
            const recBadge = recIds.length > 0 ? recIds.map(rid => ` <span class="bg-emerald-700 text-white px-1.5 py-0.5 rounded text-[9px] font-black">${rid}</span>`).join('') : '';
            statusBadge = `<span class="bg-emerald-100 text-emerald-800 border border-emerald-300 text-[10px] font-bold px-2.5 py-1 rounded-full inline-flex items-center gap-1"><i class="fa-solid fa-circle-check text-emerald-600"></i> COBRADO 🟢${recBadge}</span>`;
            actionBtn = `
                ${buildPdfLinksHtml()}
                ${deleteBtn}
            `;
        }

        return `
            <tr class="${rowBgClass} border-b transition-all text-xs">
                <td class="px-3 py-2.5 font-bold text-navy whitespace-nowrap">${iid}</td>
                <td class="px-3 py-2.5 whitespace-nowrap text-slate-600">${(isCobrado || isParcial) ? formatDateAR(fechaCobro) : '-'}</td>
                <td class="px-3 py-2.5 font-bold text-slate-800 whitespace-nowrap">${nroFactura}</td>
                <td class="px-3 py-2.5 font-semibold text-slate-800">${cliente}</td>
                <td class="px-3 py-2.5 text-slate-600 text-[11px] font-medium max-w-xs truncate" title="${displayMedio}">${displayMedio}</td>
                <td class="px-3 py-2.5 font-bold text-emerald-700 whitespace-nowrap">
                    ${formatARS(cobradoAmt)}
                    ${montoComp > 0.01 ? `<span class="block text-[10px] font-bold text-indigo-700">Comp. C/C: ${formatARS(montoComp)}</span>` : ''}
                </td>
                <td class="px-3 py-2.5 whitespace-nowrap">${statusBadge}</td>
                <td class="px-3 py-2.5 text-right whitespace-nowrap">${actionBtn}</td>
            </tr>
        `;
    }).join('');
    }, 10);
}

function clearIngresosDateFilter() {
    resetTablePaginationPage('ingresos');
    const d = document.getElementById('filter-i-desde');
    const h = document.getElementById('filter-i-hasta');
    if (d) d.value = '';
    if (h) h.value = '';
    filterIngresosTable();
}

function resetIngresosFilters() {
    resetTablePaginationPage('ingresos');
    const s = document.getElementById('search-ingresos');
    const d = document.getElementById('filter-i-desde');
    const h = document.getElementById('filter-i-hasta');
    const est = document.getElementById('filter-i-estado');
    const med = document.getElementById('filter-i-medio');
    if (s) s.value = '';
    if (d) d.value = '';
    if (h) h.value = '';
    if (est) est.value = '';
    if (med) med.value = '';
    lastIngresosQueryActive = false;
    filterIngresosTable(120, true);
}

function filterIngresosTable(delay = 180, isDropdown = false) {
    resetTablePaginationPage('ingresos');
    const rawQuery = (document.getElementById('search-ingresos')?.value || '').trim();
    const isNowActive = rawQuery.length >= 3;

    if (!isDropdown && !isNowActive && !lastIngresosQueryActive && rawQuery.length > 0) {
        return;
    }

    if (ingresosFilterDebounceTimer) {
        clearTimeout(ingresosFilterDebounceTimer);
    }

    if (delay > 0) {
        showIngresosLoader();
    }
    lastIngresosQueryActive = isNowActive;

    ingresosFilterDebounceTimer = setTimeout(() => {
        applyIngresosFilter();
    }, delay);
}

function applyIngresosFilter() {
    const rawQuery = (document.getElementById('search-ingresos')?.value || '').trim();
    const fQuery = rawQuery.length >= 3 ? rawQuery.toLowerCase() : '';
    const fEstado = document.getElementById('filter-i-estado')?.value || '';
    const fMedio = (document.getElementById('filter-i-medio')?.value || '').toLowerCase().trim();
    const fDesde = document.getElementById('filter-i-desde')?.value || '';
    const fHasta = document.getElementById('filter-i-hasta')?.value || '';

    const filtered = currentIngresos.filter(r => {
        const iid = str(getRowProp(r, ['ID ingreso', 'ID'])).toLowerCase();
        const cliente = str(getRowProp(r, ['Cliente'])).toLowerCase();
        const nroFactura = str(getRowProp(r, ['N° factura ARCA', 'Factura'])).toLowerCase();
        const medio = str(getRowProp(r, ['Medio cobro', 'Forma de Pago', 'Medio de Pago', 'Medio'])).toLowerCase();
        const obs = str(getRowProp(r, ['Observaciones'])).toLowerCase();
        const st = str(getRowProp(r, ['Estado cobro'])).trim().toUpperCase();

        const fullText = `${iid} ${cliente} ${nroFactura} ${medio} ${obs}`;
        if (fQuery && !fullText.includes(fQuery)) return false;

        const isCobrado = st === 'COBRADO';
        const isParcial = st.includes('PARCIAL');

        if (fEstado === 'pendiente_medio' && (isCobrado || isParcial)) return false;
        if (fEstado === 'cobrado' && (!isCobrado && !isParcial)) return false;

        if (fMedio && fMedio !== '') {
            if (fMedio === 'caja chica efectivo' || fMedio === 'efectivo') {
                if (!fullText.includes('efectivo') && !fullText.includes('caja chica')) return false;
            } else if (!fullText.includes(fMedio)) {
                return false;
            }
        }

        if (fDesde || fHasta) {
            const det = r && Array.isArray(r['Cobros efectivos detalle']) ? r['Cobros efectivos detalle'] : null;
            if (det && det.length > 0) {
                const anyEventInPeriod = det.some(ev => {
                    const evDate = str(ev && ev.fecha).split('T')[0].split(' ')[0];
                    if (!evDate) return false;
                    if (fDesde && evDate < fDesde) return false;
                    if (fHasta && evDate > fHasta) return false;
                    return true;
                });
                if (!anyEventInPeriod) return false;
            } else {
                const rawDate = getRowProp(r, ['Fecha cobro', 'Fecha emisión', 'Fecha']) || '';
                const dateStr = str(rawDate).split('T')[0].split(' ')[0];
                if (dateStr) {
                    if (fDesde && dateStr < fDesde) return false;
                    if (fHasta && dateStr > fHasta) return false;
                } else {
                    return false;
                }
            }
        }

        return true;
    });

    renderIngresosTable(filtered);
}

function onTipoComprobanteIngresoChanged() {
    const tipo = document.getElementById('i-tipo').value;
    const nroInput = document.getElementById('i-nro');
    const ivapctSel = document.getElementById('i-ivapct');

    if (tipo === 'Comprobante Interno (No Fiscal)' || tipo.includes('No Fiscal')) {
        nroInput.value = 'COMPROBANTE-INTERNO';
        nroInput.readOnly = true;
        nroInput.removeAttribute('required');
        nroInput.classList.add('bg-slate-100', 'cursor-not-allowed');
        ivapctSel.value = '0';
    } else {
        if (nroInput.value === 'COMPROBANTE-INTERNO') {
            nroInput.value = '';
        }
        nroInput.readOnly = false;
        nroInput.setAttribute('required', 'required');
        nroInput.classList.remove('bg-slate-100', 'cursor-not-allowed');
    }
    calcIngresoTotal();
}

function openNuevoIngresoModal() {
    const editId = document.getElementById('i-id-edit');
    if (editId) editId.value = '';
    const form = document.getElementById('form-ingreso');
    if (form) form.reset();
    const title = document.getElementById('modal-i-title');
    if (title) title.innerHTML = `<i class="fa-solid fa-file-invoice-dollar text-amber"></i> Registrar Ingreso Manual / Factura`;

    const clienteSel = document.getElementById('i-cliente');
    if (clienteSel) {
        clienteSel.disabled = false;
        clienteSel.classList.remove('bg-slate-100', 'cursor-not-allowed');
        clienteSel.classList.add('bg-slate-50');
        if (window.masterLists && window.masterLists.clientes && typeof populateSelect === 'function') {
            populateSelect('i-cliente', window.masterLists.clientes, 'Seleccionar Cliente...');
        }
        clienteSel.value = '';
    }
    const tag = document.getElementById('label-i-cliente-tag');
    if (tag) tag.classList.add('hidden');
    const btnNewCli = document.getElementById('btn-nuevo-cliente-ingreso');
    if (btnNewCli) btnNewCli.classList.remove('hidden');

    if (document.getElementById('i-fecha')) document.getElementById('i-fecha').value = new Date().toISOString().split('T')[0];
    if (document.getElementById('i-tipo')) document.getElementById('i-tipo').value = 'Factura A';
    if (document.getElementById('i-ivapct')) document.getElementById('i-ivapct').value = '21';
    if (document.getElementById('i-neto')) document.getElementById('i-neto').value = '';
    if (document.getElementById('i-obs')) document.getElementById('i-obs').value = '';
    ingresoEditItems = [{ tipo: 'General', actividad: '', descripcion: '', neto: '' }];
    renderIngresoEditItems();
    onTipoComprobanteIngresoChanged();
    calcIngresoTotal();
    openModal('modal-ingreso');
}

let ingresoEditItems = [];

function renderIngresoEditItems() {
    const container = document.getElementById('i-items-container');
    if (!container) return;
    container.innerHTML = ingresoEditItems.map((it, idx) => `
        <div class="grid grid-cols-12 gap-2 items-center bg-white p-2 rounded-lg border border-slate-200">
            <div class="col-span-7">
                <input type="text" value="${(it.descripcion || it.actividad || '').replace(/"/g, '&quot;')}"
                    oninput="updateIngresoEditItem(${idx}, 'descripcion', this.value)"
                    placeholder="Descripción / Actividad del renglón #${idx + 1}"
                    required
                    class="w-full p-1.5 bg-slate-50 border border-slate-200 rounded text-xs font-medium outline-none focus:ring-2 focus:ring-navy">
            </div>
            <div class="col-span-4">
                <input type="number" step="0.01" min="0.01" value="${it.neto !== '' && it.neto !== undefined ? it.neto : ''}"
                    oninput="updateIngresoEditItem(${idx}, 'neto', this.value)"
                    placeholder="Importe neto"
                    required
                    class="w-full p-1.5 bg-slate-50 border border-slate-200 rounded text-xs font-bold text-navy text-right outline-none focus:ring-2 focus:ring-navy">
            </div>
            <div class="col-span-1 text-right">
                ${ingresoEditItems.length > 1 ? `<button type="button" onclick="removeIngresoEditItem(${idx})" class="text-rose-500 hover:text-rose-700 cursor-pointer"><i class="fa-solid fa-trash-can"></i></button>` : ''}
            </div>
        </div>
    `).join('');

    const netoEl = document.getElementById('i-neto');
    if (netoEl) {
        const sumNeto = Math.round(ingresoEditItems.reduce((acc, it) => acc + (parseFloat(it.neto) || 0), 0) * 100) / 100;
        netoEl.value = sumNeto > 0 ? sumNeto.toFixed(2) : '';
        netoEl.readOnly = ingresoEditItems.length > 1;
        netoEl.classList.toggle('bg-slate-100', ingresoEditItems.length > 1);
    }
    calcIngresoTotal();
}

function addIngresoEditItemRow() {
    ingresoEditItems.push({ tipo: 'General', actividad: '', descripcion: '', neto: '' });
    renderIngresoEditItems();
}

function removeIngresoEditItem(idx) {
    if (ingresoEditItems.length <= 1) return;
    ingresoEditItems.splice(idx, 1);
    renderIngresoEditItems();
}

function updateIngresoEditItem(idx, field, val) {
    if (!ingresoEditItems[idx]) return;
    ingresoEditItems[idx][field] = val;
    if (field === 'descripcion') ingresoEditItems[idx].actividad = val;
    if (field === 'neto') {
        const sumNeto = Math.round(ingresoEditItems.reduce((acc, it) => acc + (parseFloat(it.neto) || 0), 0) * 100) / 100;
        const netoEl = document.getElementById('i-neto');
        if (netoEl) netoEl.value = sumNeto > 0 ? sumNeto.toFixed(2) : '';
        calcIngresoTotal();
    }
}

function onIngresoEditNetoManual() {
    const val = document.getElementById('i-neto')?.value || '';
    if (ingresoEditItems.length === 1) {
        ingresoEditItems[0].neto = val;
        const inp = document.querySelector('#i-items-container input[type="number"]');
        if (inp) inp.value = val;
    }
    calcIngresoTotal();
}

function editarFactura(iid) {
    const target = (currentFacturacion || []).find(r => str(getRowProp(r, ['ID ingreso', 'ID'])).trim() === str(iid).trim())
        || (currentIngresos || []).find(r => str(getRowProp(r, ['ID ingreso', 'ID'])).trim() === str(iid).trim());
    if (!target) return;

    const st = str(getRowProp(target, ['Estado cobro'])).trim().toUpperCase();
    const impCob = parseFloat(getRowProp(target, ['Importe cobrado', 'importe_cobrado']) || 0);
    const effCob = parseFloat(target['Cobrado efectivo'] || 0);
    const mComp = parseFloat(getRowProp(target, ['Monto compensado', 'monto_compensado']) || 0);
    const idAc = str(getRowProp(target, ['ID acuerdo', 'id_acuerdo'])).trim().toUpperCase();
    if (target.tiene_cobros === true || impCob > 0.01 || effCob > 0.01 || mComp > 0.01 || st.includes('COBRADO') || st.includes('PARCIAL') || idAc.startsWith('REC-')) {
        showToast("No se puede editar esta factura porque ya registra cobros o imputaciones.", "warning");
        return;
    }
    completarFacturacionData(iid, true);
}

function completarFacturacionData(iid, isFullEdit = false) {
    const target = (currentFacturacion || []).find(r => str(getRowProp(r, ['ID ingreso', 'ID'])).trim() === str(iid).trim())
        || (currentIngresos || []).find(r => str(getRowProp(r, ['ID ingreso', 'ID'])).trim() === str(iid).trim());
    if (!target) return;

    document.getElementById('modal-i-title').innerHTML = isFullEdit
        ? `<i class="fa-solid fa-pen-to-square text-indigo-600"></i> Editar Factura (${iid})`
        : `<i class="fa-solid fa-file-invoice-dollar text-amber"></i> Datos de Facturación / Modalidad (${iid})`;
    document.getElementById('i-id-edit').value = iid;

    const clienteVal = getRowProp(target, ['Cliente']) || 'Cliente';
    const clienteSel = document.getElementById('i-cliente');
    if (clienteSel) {
        if (window.masterLists && window.masterLists.clientes && typeof populateSelect === 'function') {
            populateSelect('i-cliente', window.masterLists.clientes, 'Seleccionar Cliente...');
        }
        if (!Array.from(clienteSel.options).some(o => o.value === clienteVal)) {
            clienteSel.appendChild(new Option(clienteVal, clienteVal));
        }
        clienteSel.value = clienteVal;
        clienteSel.disabled = !isFullEdit;
        clienteSel.classList.toggle('bg-slate-100', !isFullEdit);
        clienteSel.classList.toggle('cursor-not-allowed', !isFullEdit);
        clienteSel.classList.toggle('bg-slate-50', isFullEdit);
    }
    const tag = document.getElementById('label-i-cliente-tag');
    if (tag) tag.classList.toggle('hidden', isFullEdit);
    const btnNewCli = document.getElementById('btn-nuevo-cliente-ingreso');
    if (btnNewCli) btnNewCli.classList.toggle('hidden', !isFullEdit);

    const nroVal = getRowProp(target, ['N° factura ARCA', 'Factura']);
    document.getElementById('i-nro').value = (nroVal && !nroVal.includes('PENDIENTE')) ? nroVal : '';

    const fechaVal = getRowProp(target, ['Fecha emisión', 'Fecha']);
    document.getElementById('i-fecha').value = fechaVal || new Date().toISOString().split('T')[0];
    document.getElementById('i-tipo').value = getRowProp(target, ['Tipo comprobante']) || 'Factura A';

    const obsEl = document.getElementById('i-obs');
    if (obsEl) obsEl.value = getRowProp(target, ['Observaciones']) || '';

    const netoVal = parseFloat(getRowProp(target, ['Neto']) || 0);
    const actVal = getRowProp(target, ['Actividad']) || 'Facturación Directa';
    let parsedItems = target.items_json || target['Items JSON'] || [];
    if (typeof parsedItems === 'string') {
        try { parsedItems = JSON.parse(parsedItems); } catch (_) { parsedItems = []; }
    }
    if (Array.isArray(parsedItems) && parsedItems.length > 0) {
        ingresoEditItems = parsedItems.map(it => ({
            ...it,
            descripcion: it.descripcion || it.detalle_trabajo || it.actividad || '',
            actividad: it.actividad || it.descripcion || '',
            neto: it.neto !== undefined ? it.neto : ''
        }));
    } else {
        ingresoEditItems = [{ tipo: 'General', actividad: actVal, descripcion: actVal, neto: netoVal > 0 ? netoVal.toFixed(2) : '' }];
    }

    const isZeroIva = (v) => v !== undefined && v !== null && String(v).trim() !== '' && Number(v) === 0;
    const rawIvaIngreso = (isZeroIva(target['IVA %']) || isZeroIva(target['iva_pct']))
        ? 0
        : getRowProp(target, ['IVA %', 'IVA', 'iva_pct']);
    const parsedIvaIngreso = parseFloat(rawIvaIngreso);
    document.getElementById('i-ivapct').value = !isNaN(parsedIvaIngreso) ? String(parsedIvaIngreso) : '21';

    renderIngresoEditItems();
    onTipoComprobanteIngresoChanged();
    calcIngresoTotal();
    openModal('modal-ingreso');
}

function calcCobroTotal() {
    const transf = parseFloat(document.getElementById('ic-monto-transferencia')?.value) || 0;
    const efectivo = parseFloat(document.getElementById('ic-monto-efectivo')?.value) || 0;
    const tarjeta = parseFloat(document.getElementById('ic-monto-tarjeta')?.value) || 0;
    const retGanancias = parseFloat(document.getElementById('ic-monto-ret-ganancias')?.value) || 0;
    const retIva = parseFloat(document.getElementById('ic-monto-ret-iva')?.value) || 0;
    const retLegacy = parseFloat(document.getElementById('ic-monto-retenciones')?.value) || 0;
    const retenciones = retGanancias + retIva + (retGanancias === 0 && retIva === 0 ? retLegacy : 0);

    // Calcular suma de todos los cheques agregados dinámicamente
    let totalCheques = 0;
    let cantCheques = 0;
    const chqRows = document.querySelectorAll('#ic-cheques-container .ic-cheque-row');
    chqRows.forEach(row => {
        const m = parseFloat(row.querySelector('.ic-chq-monto')?.value) || 0;
        if (m > 0) {
            totalCheques += m;
            cantCheques++;
        }
    });

    // Actualizar badge de subtotal de cheques
    const chqBadge = document.getElementById('ic-total-cheques-badge');
    if (chqBadge) {
        if (chqRows.length > 0) {
            chqBadge.classList.remove('hidden');
            chqBadge.innerText = `Subtotal Cheques: ${formatARS(totalCheques)} (${chqRows.length} ${chqRows.length === 1 ? 'cheque' : 'cheques'})`;
        } else {
            chqBadge.classList.add('hidden');
        }
    }

    const sfCheck = document.getElementById('ic-check-saldo-favor');
    const sfInput = document.getElementById('ic-monto-saldo-favor');
    const saldoFavor = (sfCheck && sfCheck.checked && sfInput) ? (parseFloat(sfInput.value) || 0) : 0;

    const totalSum = transf + totalCheques + efectivo + tarjeta + saldoFavor + retenciones;
    const sumEl = document.getElementById('ic-sum-calc');
    if (sumEl) sumEl.innerText = formatARS(totalSum);

    const elDest = document.getElementById('ic-cuenta-destino');
    const cuentaDestVal = (elDest?.value || '').trim();
    const cuentaDestTipo = elDest?.selectedOptions?.[0]?.dataset?.tipo || '';
    const invalidTransferAccount = transf > 0.001 && (!cuentaDestVal || (cuentaDestTipo && !['Banco', 'Billetera'].includes(cuentaDestTipo)));
    if (elDest && !invalidTransferAccount) {
        elDest.classList.remove('border-rose-500', 'ring-2', 'ring-rose-500');
    }

    const targetAmt = parseFloat(sfInput?.dataset?.targetAmt || 0);
    const feedbackEl = document.getElementById('ic-feedback-calc');
    if (feedbackEl && targetAmt > 0) {
        const diff = Math.round((totalSum - targetAmt) * 100) / 100;
        let baseHtml = '';
        if (diff > 0.01) {
            feedbackEl.className = "text-[11px] text-rose-700 font-bold mt-1 flex flex-col gap-0.5";
            baseHtml = `<span class="flex items-center gap-1"><i class="fa-solid fa-triangle-exclamation text-rose-600"></i> Atención: La suma ingresada (${formatARS(totalSum)}) supera el saldo a cobrar (${formatARS(targetAmt)}) por ${formatARS(diff)}.</span>`;
        } else if (diff < -0.01) {
            feedbackEl.className = "text-[11px] text-amber-800 font-semibold mt-1 flex flex-col gap-0.5";
            baseHtml = `<span class="flex items-center gap-1"><i class="fa-solid fa-circle-info text-amber-600"></i> Cobro parcial: Quedará un saldo pendiente de ${formatARS(Math.abs(diff))}.</span>`;
        } else {
            feedbackEl.className = "text-[11px] text-emerald-800 font-semibold mt-1 flex flex-col gap-0.5";
            baseHtml = `<span class="flex items-center gap-1"><i class="fa-solid fa-circle-check text-emerald-600"></i> Monto exacto a cobrar (${formatARS(totalSum)}).</span>`;
        }
        if (invalidTransferAccount) {
            const warnTxt = !cuentaDestVal
                ? 'Seleccioná una cuenta de Tesorería válida para la transferencia.'
                : 'La cuenta elegida no es válida para transferencias (elegí un banco o billetera habilitada).';
            baseHtml += `<span class="flex items-center gap-1 text-amber-800 font-bold"><i class="fa-solid fa-triangle-exclamation text-amber-600"></i> ${warnTxt}</span>`;
        }
        feedbackEl.innerHTML = baseHtml;
    } else if (feedbackEl) {
        feedbackEl.innerHTML = '';
    }
}

function agregarFilaChequeCobro(chqData = null) {
    const container = document.getElementById('ic-cheques-container');
    const emptyMsg = document.getElementById('ic-cheques-empty');
    if (!container) return;
    if (emptyMsg) emptyMsg.classList.add('hidden');

    const defaultFecha = document.getElementById('ic-fecha')?.value || new Date().toISOString().split('T')[0];
    const tipo = chqData?.tipo || 'Cheque Físico';
    const monto = chqData?.monto || '';
    const nro = chqData?.nro || '';
    const banco = chqData?.banco || '';
    const fechaVenc = chqData?.fecha_venc || defaultFecha;

    const rowDiv = document.createElement('div');
    rowDiv.className = 'ic-cheque-row bg-white p-3 rounded-xl border border-amber-200/90 shadow-sm space-y-2 transition-all';
    rowDiv.innerHTML = `
        <div class="flex items-center justify-between border-b border-amber-100 pb-2">
            <div class="flex items-center gap-2">
                <span class="ic-chq-badge text-[11px] font-bold px-2 py-0.5 rounded-full ${tipo === 'E-Cheq' ? 'bg-purple-100 text-purple-800 border border-purple-300' : 'bg-amber-100 text-amber-800 border border-amber-300'}">
                    Cheque #<span class="ic-chq-index">1</span>
                </span>
                <select class="ic-chq-tipo text-xs font-bold bg-slate-50 border border-slate-300 rounded-lg px-2 py-1 outline-none focus:ring-2 focus:ring-amber-500 cursor-pointer" onchange="onChequeTipoChange(this)">
                    <option value="Cheque Físico" ${tipo === 'Cheque Físico' ? 'selected' : ''}>Cheque Físico</option>
                    <option value="E-Cheq" ${tipo === 'E-Cheq' ? 'selected' : ''}>E-Cheq</option>
                </select>
                <span class="text-[10px] bg-emerald-100 text-emerald-800 font-bold px-2 py-0.5 rounded-full border border-emerald-200 hidden sm:inline-block">Cartera: Disponible</span>
            </div>
            <button type="button" onclick="eliminarFilaChequeCobro(this)" class="text-rose-500 hover:text-rose-700 hover:bg-rose-50 px-2 py-1 rounded-lg text-xs font-bold transition flex items-center gap-1 cursor-pointer">
                <i class="fa-solid fa-trash-can"></i> Eliminar
            </button>
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-4 gap-2">
            <div>
                <label class="block text-[10px] font-bold text-slate-600 mb-0.5">Monto ($) *</label>
                <input type="number" step="0.01" class="ic-chq-monto w-full p-2 bg-slate-50 border border-slate-200 rounded-lg text-xs font-black text-slate-800 outline-none focus:ring-2 focus:ring-amber-500" placeholder="0.00" value="${monto}" oninput="calcCobroTotal()" required>
            </div>
            <div>
                <label class="block text-[10px] font-bold text-slate-600 mb-0.5">N° de Cheque *</label>
                <input type="text" class="ic-chq-nro w-full p-2 bg-slate-50 border border-slate-200 rounded-lg text-xs font-semibold text-slate-800 outline-none focus:ring-2 focus:ring-amber-500" placeholder="Ej. 18273645" value="${nro}" required>
            </div>
            <div>
                <label class="block text-[10px] font-bold text-slate-600 mb-0.5">Banco Emisor *</label>
                <input type="text" class="ic-chq-banco w-full p-2 bg-slate-50 border border-slate-200 rounded-lg text-xs font-semibold text-slate-800 outline-none focus:ring-2 focus:ring-amber-500" placeholder="Ej. Galicia, Macro" value="${banco}" required>
            </div>
            <div>
                <label class="block text-[10px] font-bold text-slate-600 mb-0.5">Fecha Cobro / Vto *</label>
                <input type="date" class="ic-chq-venc w-full p-2 bg-slate-50 border border-slate-200 rounded-lg text-xs font-semibold text-slate-800 outline-none focus:ring-2 focus:ring-amber-500" value="${fechaVenc}" required>
            </div>
        </div>
    `;
    container.appendChild(rowDiv);
    renumerarFilasCheques();
    calcCobroTotal();
}

function onChequeTipoChange(selectEl) {
    const row = selectEl.closest('.ic-cheque-row');
    if (!row) return;
    const badge = row.querySelector('.ic-chq-badge');
    if (selectEl.value === 'E-Cheq') {
        if (badge) {
            badge.className = 'ic-chq-badge text-[11px] font-bold px-2 py-0.5 rounded-full bg-purple-100 text-purple-800 border border-purple-300';
        }
    } else {
        if (badge) {
            badge.className = 'ic-chq-badge text-[11px] font-bold px-2 py-0.5 rounded-full bg-amber-100 text-amber-800 border border-amber-300';
        }
    }
}

function eliminarFilaChequeCobro(btn) {
    const row = btn.closest('.ic-cheque-row');
    if (row) {
        row.remove();
        renumerarFilasCheques();
        calcCobroTotal();
    }
}

function renumerarFilasCheques() {
    const container = document.getElementById('ic-cheques-container');
    const emptyMsg = document.getElementById('ic-cheques-empty');
    if (!container) return;
    const rows = container.querySelectorAll('.ic-cheque-row');
    if (rows.length === 0) {
        if (emptyMsg) emptyMsg.classList.remove('hidden');
    } else {
        if (emptyMsg) emptyMsg.classList.add('hidden');
        rows.forEach((r, idx) => {
            const idxSpan = r.querySelector('.ic-chq-index');
            if (idxSpan) idxSpan.innerText = String(idx + 1);
        });
    }
}

function toggleSaldoFavor(isChecked) {
    const sfWrapper = document.getElementById('wrapper-ic-saldo-favor-input');
    const sfInput = document.getElementById('ic-monto-saldo-favor');
    if (!sfInput) return;

    const maxSaldo = parseFloat(sfInput.dataset.maxSaldo || 0);
    const targetAmt = parseFloat(sfInput.dataset.targetAmt || 0);

    if (isChecked) {
        if (sfWrapper) sfWrapper.classList.remove('hidden');
        const sugerido = Math.min(maxSaldo, targetAmt > 0 ? targetAmt : maxSaldo);
        sfInput.value = sugerido > 0 ? sugerido : '';

        // Si transferencia tenía todo el saldo, sugerir el remanente
        const remanente = Math.max(0, targetAmt - sugerido);
        const curTransf = parseFloat(document.getElementById('ic-monto-transferencia').value) || 0;
        if (curTransf === targetAmt || curTransf === 0) {
            document.getElementById('ic-monto-transferencia').value = remanente > 0 ? remanente : '';
        }
    } else {
        if (sfWrapper) sfWrapper.classList.add('hidden');
        sfInput.value = '';
        // Restaurar saldo completo en transferencia si tenía el remanente
        const curTransf = parseFloat(document.getElementById('ic-monto-transferencia').value) || 0;
        if (curTransf < targetAmt) {
            document.getElementById('ic-monto-transferencia').value = targetAmt > 0 ? targetAmt : '';
        }
    }
    calcCobroTotal();
}

function onMontoSaldoFavorInput() {
    const sfInput = document.getElementById('ic-monto-saldo-favor');
    if (!sfInput) return;
    const maxSaldo = parseFloat(sfInput.dataset.maxSaldo || 0);
    const targetAmt = parseFloat(sfInput.dataset.targetAmt || 0);
    let val = parseFloat(sfInput.value) || 0;

    if (val < 0) {
        sfInput.value = 0;
    } else if (maxSaldo > 0 && val > maxSaldo) {
        sfInput.value = maxSaldo;
    } else if (targetAmt > 0 && val > targetAmt) {
        sfInput.value = targetAmt;
    }
    calcCobroTotal();
}

function usarMaximoSaldoFavor() {
    const sfCheck = document.getElementById('ic-check-saldo-favor');
    if (sfCheck && !sfCheck.checked) {
        sfCheck.checked = true;
        toggleSaldoFavor(true);
        return;
    }
    const sfInput = document.getElementById('ic-monto-saldo-favor');
    if (!sfInput) return;
    const maxSaldo = parseFloat(sfInput.dataset.maxSaldo || 0);
    const targetAmt = parseFloat(sfInput.dataset.targetAmt || 0);
    const aAplicar = Math.min(maxSaldo, targetAmt > 0 ? targetAmt : maxSaldo);

    sfInput.value = aAplicar > 0 ? aAplicar : '';

    const remanente = Math.max(0, targetAmt - aAplicar);
    document.getElementById('ic-monto-transferencia').value = remanente > 0 ? remanente : '';

    calcCobroTotal();
}

function parseCurrencyStr(strVal) {
    if (!strVal) return 0;
    let s = String(strVal).replace(/[$ ]/g, '').trim();
    if (!s) return 0;
    if (s.includes(',') && s.includes('.')) {
        if (s.lastIndexOf('.') > s.lastIndexOf(',')) {
            s = s.replace(/,/g, '');
        } else {
            s = s.replace(/\./g, '').replace(',', '.');
        }
    } else if (s.includes(',')) {
        s = s.replace(',', '.');
    } else if (s.includes('.')) {
        const parts = s.split('.');
        if (parts.length > 2 || (parts.length === 2 && parts[1].length === 3)) {
            s = s.replace(/\./g, '');
        }
    }
    const val = parseFloat(s);
    return !isNaN(val) ? val : 0;
}

async function marcarComoCobrado(iid) {
    let target = currentIngresos.find(r => str(getRowProp(r, ['ID ingreso', 'ID'])).trim() === str(iid).trim());
    if (!target) {
        target = currentFacturacion.find(r => str(getRowProp(r, ['ID ingreso', 'ID'])).trim() === str(iid).trim());
    }
    if (!target) return;

    const obs = str(getRowProp(target, ['Observaciones']) || '');
    let assocViajeId = '';
    const origMatch = obs.match(/Operaci[óo]n origen:\s*([A-Za-z0-9\-]+)/i);
    if (origMatch) {
        assocViajeId = origMatch[1].trim();
    }

    const totalVal = parseFloat(getRowProp(target, ['Total']) || 0);
    let totAdelantos = 0;

    if (obs.includes('Señas/Adelantos cobrados previamente:')) {
        const match = obs.match(/Señas\/Adelantos cobrados previamente:\s*\$?([\d\.,]+)/i);
        if (match) {
            totAdelantos = parseCurrencyStr(match[1]);
        }
    }

    if (assocViajeId && !totAdelantos) {
        try {
            const res = await fetch(`/api/viajes/${encodeURIComponent(assocViajeId)}/summary`);
            if (res.ok) {
                const sjson = await res.json();
                if (sjson.status === 'success' && sjson.summary) {
                    totAdelantos = parseFloat(sjson.summary.tot_adelantos || 0);
                }
            }
        } catch (e) {}
    }

    const directSaldoM = (target['Saldo'] !== undefined && target['Saldo'] !== null && target['Saldo'] !== '')
        ? target['Saldo']
        : ((target['saldo'] !== undefined && target['saldo'] !== null && target['saldo'] !== '') ? target['saldo'] : null);
    const rawSaldo = directSaldoM !== null ? parseFloat(directSaldoM) : NaN;
    const directCobM = (target['Importe cobrado'] !== undefined && target['Importe cobrado'] !== null && target['Importe cobrado'] !== '')
        ? target['Importe cobrado']
        : (target['importe_cobrado'] ?? 0);
    const directCompM = (target['Monto compensado'] !== undefined && target['Monto compensado'] !== null && target['Monto compensado'] !== '')
        ? target['Monto compensado']
        : (target['monto_compensado'] ?? 0);
    const cobPrev = parseFloat(directCobM) || 0;
    const compPrev = parseFloat(directCompM) || 0;
    const calcSaldo = Math.max(0, Math.round((totalVal - cobPrev - compPrev - totAdelantos) * 100) / 100);
    let saldoACobrar = (!isNaN(rawSaldo) && rawSaldo >= 0) ? Math.min(rawSaldo, calcSaldo) : calcSaldo;
    if (totAdelantos > 0 && (isNaN(rawSaldo) || Math.abs(rawSaldo - totalVal) < 0.01)) {
        saldoACobrar = calcSaldo;
    }

    document.getElementById('modal-ic-title').innerHTML = `<i class="fa-solid fa-money-bill-wave text-emerald-600"></i> Registrar Medios de Pago (${getRowProp(target, ['N° factura ARCA']) || iid})`;
    document.getElementById('ic-id-edit').value = iid;
    const clienteName = getRowProp(target, ['Cliente']) || '-';
    document.getElementById('ic-disp-cliente').innerText = clienteName;
    if (document.getElementById('ic-cliente-hidden')) document.getElementById('ic-cliente-hidden').value = clienteName;
    if (document.getElementById('ic-cuit-hidden')) document.getElementById('ic-cuit-hidden').value = getRowProp(target, ['CUIT/CUIL', 'CUIT']) || '';

    // Reset Saldo a Favor C/C Container
    const sfContainer = document.getElementById('container-ic-saldo-favor');
    const sfCheck = document.getElementById('ic-check-saldo-favor');
    const sfWrapper = document.getElementById('wrapper-ic-saldo-favor-input');
    const sfInput = document.getElementById('ic-monto-saldo-favor');
    if (sfContainer) sfContainer.classList.add('hidden');
    if (sfWrapper) sfWrapper.classList.add('hidden');
    if (sfCheck) sfCheck.checked = false;
    if (sfInput) {
        sfInput.value = '';
        sfInput.dataset.maxSaldo = '0';
        sfInput.dataset.targetAmt = saldoACobrar;
    }

    // Check client credit balance (Saldo a Favor) in C/C
    let creditAvail = 0;
    if (clienteName && clienteName !== '-') {
        try {
            const ccRes = await fetch(`/api/cuentas_corrientes/${encodeURIComponent(clienteName)}`);
            const ccJson = await ccRes.json();
            if (ccJson.status === 'success') {
                const sFinal = parseFloat(ccJson.saldo_final) || 0;
                // En cuenta corriente, saldo negativo = saldo acreedor (a favor del cliente)
                if (sFinal < -0.01) {
                    creditAvail = Math.abs(sFinal);
                } else {
                    creditAvail = 0;
                }

                if (creditAvail > 0.01 && sfContainer && sfInput) {
                    sfContainer.classList.remove('hidden');
                    document.getElementById('ic-disp-saldo-favor-amt').innerText = formatARS(creditAvail);
                    sfInput.dataset.maxSaldo = creditAvail;
                }
            }
        } catch (e) {
            console.error("Error al verificar saldo a favor de cliente:", e);
            creditAvail = 0;
        }
    }
    
    let dispFacturaHtml = `${getRowProp(target, ['N° factura ARCA']) || iid} (${getRowProp(target, ['Tipo comprobante']) || 'Comprobante'})`;
    if (totAdelantos > 0) {
        dispFacturaHtml += ` <span class="bg-amber-100 text-amber-900 border border-amber-300 text-[10px] font-bold px-2 py-0.5 rounded ml-2"><i class="fa-solid fa-hand-holding-dollar"></i> ${formatARS(totAdelantos)} en Adelantos Previos</span>`;
    }
    document.getElementById('ic-disp-factura').innerHTML = dispFacturaHtml;

    let dispTotalHtml = `
        <div class="text-right">
            <div class="text-xs text-slate-500">Total Factura ARCA: <span class="font-bold text-slate-700">${formatARS(totalVal)}</span></div>
            ${cobPrev > 0.01 ? `<div class="text-xs text-emerald-700 font-semibold">(-) Cobrado Monetario: <span class="font-bold">-${formatARS(cobPrev)}</span></div>` : ''}
            ${compPrev > 0.01 ? `<div class="text-xs text-indigo-700 font-semibold">(-) Compensado C/C: <span class="font-bold">-${formatARS(compPrev)}</span></div>` : ''}
            ${totAdelantos > 0 ? `<div class="text-xs text-amber-700 font-semibold">(-) Adelantos Cobrados: <span class="font-bold">-${formatARS(totAdelantos)}</span></div>` : ''}
            <div class="text-sm font-black text-emerald-700">Saldo a Cobrar Hoy: ${formatARS(saldoACobrar)}</div>
        </div>
    `;
    document.getElementById('ic-disp-total').innerHTML = dispTotalHtml;
    
    // Reset Cheques Dinámicos
    const chqContainer = document.getElementById('ic-cheques-container');
    if (chqContainer) chqContainer.innerHTML = '';
    renumerarFilasCheques();

    // Refresh accounts and ALWAYS reset transfer/destination account to placeholder (never reuse previous selection)
    if (typeof populateTreasurySelectsFromMaster === 'function' && typeof masterLists !== 'undefined' && masterLists?.cuentas_tesoreria?.length) {
        populateTreasurySelectsFromMaster(masterLists.cuentas_tesoreria);
    }
    const elDest = document.getElementById('ic-cuenta-destino');
    if (elDest) {
        elDest.value = '';
        elDest.classList.remove('border-rose-500', 'ring-2', 'ring-rose-500');
    }

    // Auto fill cash/transfer with remaining balance to collect
    document.getElementById('ic-monto-transferencia').value = saldoACobrar > 0 ? saldoACobrar : '';
    document.getElementById('ic-monto-efectivo').value = '';
    document.getElementById('ic-monto-tarjeta').value = '';
    if (document.getElementById('ic-monto-ret-ganancias')) document.getElementById('ic-monto-ret-ganancias').value = '';
    if (document.getElementById('ic-monto-ret-iva')) document.getElementById('ic-monto-ret-iva').value = '';
    if (document.getElementById('ic-monto-retenciones')) document.getElementById('ic-monto-retenciones').value = '';
    calcCobroTotal();

    document.getElementById('ic-fecha').value = new Date().toISOString().split('T')[0];
    let defaultObs = '';
    if (totAdelantos > 0) {
        defaultObs = `Cobro de saldo restante (Descontado adelanto previo de ${formatARS(totAdelantos)})`;
    }
    document.getElementById('ic-observaciones').value = defaultObs;

    openModal('modal-cobro');
}

async function submitIngreso(e) {
    e.preventDefault();
    if (typeof isFormSubmitting === 'function' && isFormSubmitting(e)) return;
    const i_id = document.getElementById('i-id-edit').value;
    const clienteVal = (document.getElementById('i-cliente')?.value || '').trim();
    if (!clienteVal || clienteVal.toLowerCase().includes('seleccionar')) {
        showToast("Por favor selecciona un cliente para la factura.", "error");
        return;
    }
    const tipoVal = document.getElementById('i-tipo').value;
    let nroVal = (document.getElementById('i-nro').value || '').trim();
    if (tipoVal.includes('No Fiscal') || tipoVal.includes('Sin Factura')) {
        nroVal = 'COMPROBANTE-INTERNO';
    } else if (!nroVal) {
        showToast("El N° de factura ARCA es obligatorio.", "error");
        return;
    }

    const rawIvaPct = document.getElementById('i-ivapct').value;
    const isExplicitZeroIva = rawIvaPct !== undefined && rawIvaPct !== null && String(rawIvaPct).trim() !== '' && Number(rawIvaPct) === 0;

    let itemsPayload = [];
    if (Array.isArray(ingresoEditItems) && ingresoEditItems.length > 0) {
        for (let idx = 0; idx < ingresoEditItems.length; idx++) {
            const it = ingresoEditItems[idx];
            const desc = (it.descripcion || it.actividad || '').trim();
            const nVal = Math.round((parseFloat(it.neto) || 0) * 100) / 100;
            if (!desc) { showToast(`Completá la descripción del renglón #${idx + 1}.`, "error"); return; }
            if (nVal <= 0) { showToast(`El importe del renglón #${idx + 1} debe ser mayor a $0.`, "error"); return; }
            itemsPayload.push({ ...it, descripcion: desc, actividad: desc, neto: nVal });
        }
    }
    const netoTotal = itemsPayload.length
        ? Math.round(itemsPayload.reduce((a, b) => a + b.neto, 0) * 100) / 100
        : (parseFloat(document.getElementById('i-neto').value) || 0);
    if (netoTotal <= 0) {
        showToast("El importe neto debe ser mayor a $0.", "error");
        return;
    }

    const payload = {
        cliente: clienteVal,
        tipo_comprobante: tipoVal,
        nro_factura: nroVal,
        fecha_emision: document.getElementById('i-fecha').value,
        neto: netoTotal,
        iva_pct: rawIvaPct,
        sin_iva_explicito: isExplicitZeroIva,
        observaciones: (document.getElementById('i-obs')?.value || '').trim(),
        items: itemsPayload
    };

    if (i_id) payload.id = i_id;

    const guard = typeof beginFormSubmitGuard === 'function' ? beginFormSubmitGuard(e, { label: 'Guardando…' }) : null;
    if (typeof beginFormSubmitGuard === 'function' && !guard) return;

    try {
        const res = await fetch('/api/ingresos/factura/update', {
            method: 'POST',
            headers: guard ? guard.headers({ 'Content-Type': 'application/json' }) : { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const json = await res.json();
        if (res.ok && json.status === 'success') {
            if (guard) markGuardOutcome(guard, 'success');
            closeModal('modal-ingreso');
            await loadFacturacionData();
            if (typeof loadIngresosData === 'function') await loadIngresosData();
            if (typeof loadCuentasCorrientesData === 'function') await loadCuentasCorrientesData();
            await loadDashboardData();
            showToast(json.message || (i_id ? `Factura ${i_id} actualizada correctamente.` : `Factura guardada con éxito.`));
        } else {
            if (guard && !guard.outcome) markGuardOutcome(guard, res.status >= 500 ? 'unconfirmed' : 'rejected');
            if (res.status === 409 || json.error_code === 'INVOICE_HAS_PAYMENTS') {
                closeModal('modal-ingreso');
                await loadFacturacionData();
                if (typeof loadIngresosData === 'function') await loadIngresosData();
            }
            showToast("Error: " + (json.message || 'Error desconocido'), "error");
        }
    } catch (err) {
        if (guard && !guard.outcome) markGuardOutcome(guard, 'unconfirmed');
        showToast("Error al guardar la factura.", "error");
    } finally {
        if (guard) endFormSubmitGuard(guard);
    }
}

async function submitCobro(e) {
    e.preventDefault();
    const i_id = document.getElementById('ic-id-edit').value;
    const sfCheck = document.getElementById('ic-check-saldo-favor');
    const sfInput = document.getElementById('ic-monto-saldo-favor');
    const sfVal = (sfCheck && sfCheck.checked && sfInput) ? (parseFloat(sfInput.value) || 0) : 0;

    const transf = parseFloat(document.getElementById('ic-monto-transferencia')?.value) || 0;
    const efectivo = parseFloat(document.getElementById('ic-monto-efectivo')?.value) || 0;
    const tarjeta = parseFloat(document.getElementById('ic-monto-tarjeta')?.value) || 0;
    const retGanancias = parseFloat(document.getElementById('ic-monto-ret-ganancias')?.value) || 0;
    const retIva = parseFloat(document.getElementById('ic-monto-ret-iva')?.value) || 0;
    const retLegacy = parseFloat(document.getElementById('ic-monto-retenciones')?.value) || 0;
    const retenciones = retGanancias + retIva + (retGanancias === 0 && retIva === 0 ? retLegacy : 0);

    // Recolectar cheques dinámicos
    const chequesList = [];
    const chqRows = document.querySelectorAll('#ic-cheques-container .ic-cheque-row');
    let validationError = null;

    chqRows.forEach((row, idx) => {
        if (validationError) return;
        const tipo = row.querySelector('.ic-chq-tipo')?.value || 'Cheque Físico';
        const monto = parseFloat(row.querySelector('.ic-chq-monto')?.value) || 0;
        const nro = row.querySelector('.ic-chq-nro')?.value?.trim() || '';
        const banco = row.querySelector('.ic-chq-banco')?.value?.trim() || '';
        const venc = row.querySelector('.ic-chq-venc')?.value || document.getElementById('ic-fecha')?.value;

        if (monto <= 0) {
            validationError = `El Cheque #${idx + 1} tiene un monto inválido o en $0.`;
            return;
        }
        if (!nro) {
            validationError = `Por favor ingresá el Nº de cheque para el Cheque #${idx + 1}.`;
            return;
        }
        if (!banco) {
            validationError = `Por favor ingresá el banco emisor para el Cheque #${idx + 1}.`;
            return;
        }

        chequesList.push({
            tipo: tipo,
            monto: monto,
            nro: nro,
            banco: banco,
            fecha_venc: venc
        });
    });

    if (validationError) {
        showToast(validationError, "error");
        return;
    }

    const totalCheques = chequesList.reduce((acc, c) => acc + c.monto, 0);
    const totalCobro = transf + totalCheques + efectivo + tarjeta + sfVal + retenciones;
    if (totalCobro <= 0) {
        showToast("Debes ingresar un importe mayor a 0 en al menos un medio de pago.", "error");
        return;
    }

    const targetAmt = parseFloat(sfInput?.dataset?.targetAmt || 0);
    if (targetAmt > 0 && totalCobro > (targetAmt + 0.05)) {
        showToast(`La suma de medios (${formatARS(totalCobro)}) supera el saldo a cobrar (${formatARS(targetAmt)}). Ajustá los importes antes de continuar.`, "error");
        return;
    }

    const elDest = document.getElementById('ic-cuenta-destino');
    const cuentaDest = (elDest?.value || '').trim();
    const cuentaDestTipo = elDest?.selectedOptions?.[0]?.dataset?.tipo || '';
    if (transf > 0.001) {
        if (!cuentaDest) {
            if (elDest) {
                elDest.classList.add('border-rose-500', 'ring-2', 'ring-rose-500');
                elDest.focus();
            }
            showToast("Debés seleccionar una cuenta de Tesorería válida para la transferencia.", "error");
            return;
        }
        if (cuentaDestTipo && !['Banco', 'Billetera'].includes(cuentaDestTipo)) {
            if (elDest) {
                elDest.classList.add('border-rose-500', 'ring-2', 'ring-rose-500');
                elDest.focus();
            }
            showToast("La cuenta seleccionada no es válida para transferencias. Elegí una cuenta bancaria o billetera habilitada.", "error");
            return;
        }
    }
    if (elDest) {
        elDest.classList.remove('border-rose-500', 'ring-2', 'ring-rose-500');
    }

    const payload = {
        id: i_id,
        cliente: document.getElementById('ic-cliente-hidden')?.value?.trim() || '',
        cuit: document.getElementById('ic-cuit-hidden')?.value?.trim() || '',
        fecha_cobro: document.getElementById('ic-fecha').value,
        monto_transferencia: transf,
        monto_efectivo: efectivo,
        monto_tarjeta: tarjeta,
        monto_ret_ganancias: retGanancias,
        monto_ret_iva: retIva,
        monto_retenciones: retenciones,
        monto_saldo_favor: sfVal,
        cheques: chequesList,
        cuenta_destino: cuentaDest,
        observaciones: document.getElementById('ic-observaciones').value
    };

    const guard = typeof beginFormSubmitGuard === 'function' ? beginFormSubmitGuard(e, { label: 'Guardando…' }) : null;
    if (typeof beginFormSubmitGuard === 'function' && !guard) return;
    showLoading("Registrando Cobro", "Guardando medios de pago y actualizando comprobante...");

    try {
        const res = await fetch('/api/ingresos/cobro/add', {
            method: 'POST',
            headers: guard ? guard.headers({ 'Content-Type': 'application/json' }) : { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const json = await res.json();
        if (res.ok && json.status === 'success') {
            if (guard) markGuardOutcome(guard, 'success');
            closeModal('modal-cobro');
            await loadFacturacionData();
            await loadIngresosData();
            await loadDashboardData();
            await loadChequesData();
            if (typeof loadTesoreriaData === 'function') await loadTesoreriaData();
            showToast(`¡Cobro registrado definitivamente (${json.recibo_id || i_id})! Se habilitó la descarga del PDF Recibo.`);
        } else {
            if (guard && !guard.outcome) markGuardOutcome(guard, res.status >= 500 ? 'unconfirmed' : 'rejected');
            showToast("Error: " + (json.message || 'Error desconocido'), "error");
        }
    } catch (err) {
        if (guard && !guard.outcome) markGuardOutcome(guard, 'unconfirmed');
        showToast("Error al registrar el cobro.", "error");
    } finally {
        hideLoading();
        if (guard) endFormSubmitGuard(guard);
    }
}

// EMAIL FACTURACION & SMTP CONFIGURATION HANDLERS
let _facturaEmailPreviewReqSeq = 0;

async function openSendFacturaEmailModal(iid) {
    const target = (currentFacturacion || []).find(r => str(getRowProp(r, ['ID ingreso', 'ID'])).trim() === str(iid).trim());
    if (!target) {
        showToast("No se encontró el registro de facturación seleccionado.", "error");
        return;
    }

    const reqSeq = ++_facturaEmailPreviewReqSeq;
    const nroFactura = str(getRowProp(target, ['N° factura ARCA', 'Factura'])).trim();
    const clienteNombre = str(getRowProp(target, ['Cliente'])).trim();

    const idEl = document.getElementById('mfe-id');
    const subjectEl = document.getElementById('mfe-subject');
    const messageEl = document.getElementById('mfe-message');
    const pdfEl = document.getElementById('mfe-pdf');
    const statusEl = document.getElementById('mfe-email-status');
    const emailEl = document.getElementById('mfe-email');

    // Reiniciar siempre el formulario para garantizar que cada nuevo envío parta de la plantilla predeterminada
    if (idEl) idEl.value = iid;
    if (subjectEl) subjectEl.value = `Factura de Venta / Comprobante - ECONCATIVO S.A.S. (${nroFactura || iid})`;
    if (pdfEl) pdfEl.value = '';
    if (emailEl) emailEl.value = '';
    if (messageEl) {
        messageEl.value = '';
        messageEl.placeholder = 'Cargando plantilla predeterminada...';
    }
    if (statusEl) {
        statusEl.classList.add('hidden');
        statusEl.innerHTML = '';
    }

    // Fetch dynamic preview with client email lookup and fresh default template from backend
    try {
        const res = await fetch(`/api/facturacion/${encodeURIComponent(iid)}/email_preview?_t=${Date.now()}`);
        const json = await res.json();
        if (reqSeq !== _facturaEmailPreviewReqSeq) return;
        if (json.status === 'success') {
            if (json.subject && subjectEl) {
                subjectEl.value = json.subject;
            }
            if (messageEl) {
                messageEl.value = json.message || '';
                messageEl.placeholder = '';
            }

            if (json.to_email) {
                if (emailEl) emailEl.value = json.to_email;
                if (statusEl) {
                    statusEl.classList.remove('hidden');
                    statusEl.innerHTML = `<span class="text-emerald-700 font-semibold"><i class="fa-solid fa-circle-check text-emerald-600 mr-1"></i> Correo obtenido automáticamente del maestro de clientes (${json.to_email}).</span>`;
                }
            } else {
                if (emailEl) emailEl.value = '';
                if (statusEl) {
                    statusEl.classList.remove('hidden');
                    statusEl.innerHTML = `<span class="text-amber-800 bg-amber-50 border border-amber-200 px-2 py-1 rounded inline-block font-semibold"><i class="fa-solid fa-triangle-exclamation text-amber-600 mr-1"></i> El cliente "${clienteNombre || 'seleccionado'}" no tiene un correo registrado en Maestros. Podés ingresarlo manualmente a continuación.</span>`;
                }
            }
        }
    } catch (e) {
        console.error("Error al cargar vista previa del email:", e);
        if (messageEl) messageEl.placeholder = 'Escribí el mensaje para el cliente...';
    }

    openModal('modal-send-factura-email');
}

async function submitSendFacturaEmail(e) {
    e.preventDefault();
    const btnSubmit = document.getElementById('mfe-btn-submit');
    if (btnSubmit && btnSubmit.disabled) return;

    const toEmailVal = (document.getElementById('mfe-email')?.value || '').trim();
    const subjectVal = (document.getElementById('mfe-subject')?.value || '').trim();
    const messageVal = document.getElementById('mfe-message')?.value ?? '';

    if (!toEmailVal) {
        showToast("Debe ingresar el correo electrónico del destinatario.", "error");
        return;
    }
    if (!messageVal.trim()) {
        showToast("El cuerpo del correo electrónico no puede estar vacío.", "error");
        return;
    }

    if (btnSubmit) {
        btnSubmit.disabled = true;
        btnSubmit.innerHTML = `<i class="fa-solid fa-spinner fa-spin mr-1"></i> Enviando Correo...`;
    }

    try {
        const formData = new FormData();
        formData.append('ingreso_id', document.getElementById('mfe-id') ? document.getElementById('mfe-id').value : '');
        formData.append('to_email', toEmailVal);
        formData.append('subject', subjectVal);
        formData.append('message', messageVal);

        const pdfFileInput = document.getElementById('mfe-pdf');
        if (pdfFileInput && pdfFileInput.files && pdfFileInput.files[0]) {
            formData.append('pdf_file', pdfFileInput.files[0]);
        }

        const res = await fetch('/api/facturacion/send_email', {
            method: 'POST',
            body: formData
        });

        const json = await res.json();
        if (res.ok && json.status === 'success') {
            showToast(json.message || "¡Email enviado exitosamente!", "success");
            closeModal('modal-send-factura-email');
        } else {
            showToast(json.message || "Error al enviar el email.", "error");
        }
    } catch (err) {
        console.error("Error al enviar el email:", err);
        showToast("Error de conexión al intentar enviar el email.", "error");
    } finally {
        if (btnSubmit) {
            btnSubmit.disabled = false;
            btnSubmit.innerHTML = `<i class="fa-solid fa-paper-plane mr-1"></i> Enviar Factura por Email`;
        }
    }
}

async function openConfigSMTPModal() {
    if (window.CURRENT_USER_ROLE && window.CURRENT_USER_ROLE !== 'Administrador') {
        showToast("Acceso restringido únicamente a usuarios con rol Administrador.", "error");
        return;
    }
    try {
        const res = await fetch('/api/config/smtp');
        const json = await res.json();
        if (!res.ok || json.status !== 'success') {
            showToast(json.message || "Acceso restringido a administradores.", "error");
            return;
        }
        if (json.data) {
            if (document.getElementById('cfg-smtp-email')) document.getElementById('cfg-smtp-email').value = json.data.smtp_email || '';
            if (document.getElementById('cfg-smtp-password')) document.getElementById('cfg-smtp-password').value = json.data.smtp_password || '';
            if (document.getElementById('cfg-admin-phone')) document.getElementById('cfg-admin-phone').value = json.data.telefono_administracion || '';
            if (document.getElementById('cfg-brevo-key')) document.getElementById('cfg-brevo-key').value = json.data.brevo_api_key || '';
        }
    } catch (e) {
        console.error("Error al cargar configuración SMTP:", e);
        showToast("Error de conexión al cargar la configuración.", "error");
        return;
    }
    openModal('modal-config-smtp');
}

async function submitConfigSMTP(e) {
    e.preventDefault();
    try {
        const payload = {
            smtp_email: document.getElementById('cfg-smtp-email').value,
            smtp_password: document.getElementById('cfg-smtp-password').value,
            telefono_administracion: document.getElementById('cfg-admin-phone').value,
            brevo_api_key: document.getElementById('cfg-brevo-key') ? document.getElementById('cfg-brevo-key').value.trim() : ''
        };

        const res = await fetch('/api/config/smtp', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });

        const json = await res.json();
        if (json.status === 'success') {
            showToast("Configuración de correo guardada exitosamente.", "success");
            closeModal('modal-config-smtp');
        } else {
            showToast(json.message || "Error al guardar la configuración.", "error");
        }
    } catch (err) {
        console.error("Error al guardar la configuración SMTP:", err);
        showToast("Error de conexión al guardar la configuración.", "error");
    }
}


function calcIngresoTotal() {
    const neto = parseFloat(document.getElementById('i-neto')?.value) || 0;
    const pctVal = document.getElementById('i-ivapct') ? document.getElementById('i-ivapct').value : '21';
    const pctParsed = parseFloat(pctVal);
    const pct = !isNaN(pctParsed) ? pctParsed : 21;
    const iva = Math.round(neto * (pct / 100) * 100) / 100;
    const total = Math.round((neto + iva) * 100) / 100;
    const ivaEl = document.getElementById('i-iva-calc');
    if (ivaEl) ivaEl.innerText = formatARS(iva);
    const totEl = document.getElementById('i-total-calc');
    if (totEl) totEl.innerText = formatARS(total);
}

