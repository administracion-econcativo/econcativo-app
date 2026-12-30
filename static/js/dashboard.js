/**
 * ECONCATIVO - Dashboard & Charts Module
 */
// Dynamically populate Dashboard Year Select (No hardcoding)
function populateDashboardYearSelect() {
    const select = document.getElementById('filter-year');
    if (!select) return;
    if (select.children.length > 0 && select.dataset.populated) return;

    const currentYear = new Date().getFullYear();
    const prevVal = select.value;
    let html = '';
    
    // Año base del sistema: 2026. No muestra años anteriores a este.
    // Muestra dinámicamente desde el año actual + 1 hasta 2026 cada vez que pasemos de año.
    const baseYear = Math.min(2026, currentYear);
    const maxYear = Math.max(currentYear + 1, baseYear + 1);

    for (let y = maxYear; y >= baseYear; y--) {
        const isSelected = (!prevVal && y === currentYear) || (prevVal === String(y));
        html += `<option value="${y}" ${isSelected ? 'selected' : ''}>Año ${y}</option>`;
    }
    html += `<option value="todos" ${prevVal === 'todos' ? 'selected' : ''}>Todos los Años (Histórico)</option>`;
    
    select.innerHTML = html;
    select.dataset.populated = 'true';
}

function showDashboardLoader() {
    const loader = document.getElementById('dashboard-loader');
    if (loader) {
        loader.classList.remove('hidden');
        loader.classList.add('flex');
    }
}

function hideDashboardLoader() {
    const loader = document.getElementById('dashboard-loader');
    if (loader) {
        loader.classList.add('hidden');
        loader.classList.remove('flex');
    }
}

// Dashboard Data
async function loadDashboardData() {
    populateDashboardYearSelect();
    showDashboardLoader();

    try {
        const anio = document.getElementById('filter-year')?.value || new Date().getFullYear();
        
        // Transición suave con loader (mínimo 200ms para feedback visual fluido al cambiar filtro)
        const fetchPromise = fetch(`/api/dashboard?anio=${anio}&_t=${Date.now()}`).then(res => res.json());
        const minTimerPromise = new Promise(resolve => setTimeout(resolve, 200));

        const [json] = await Promise.all([fetchPromise, minTimerPromise]);

        if (json.status !== 'success') return;

        const { kpis, monthly, egresos_por_categoria, medios_pago, actividades } = json.data;

        document.getElementById('kpi-facturado').innerText = formatARS(kpis.facturado_neto);
        const facturasCount = kpis.total_facturas !== undefined ? kpis.total_facturas : (kpis.facturas_count || 0);
        document.getElementById('kpi-facturas-count').innerText = facturasCount;
        if (document.getElementById('kpi-iva-facturado')) {
            document.getElementById('kpi-iva-facturado').innerText = formatARS(kpis.iva_facturado || 0);
        }
        if (document.getElementById('kpi-facturado-bruto')) {
            document.getElementById('kpi-facturado-bruto').innerText = formatARS(kpis.facturado_bruto || (kpis.facturado_neto + (kpis.iva_facturado || 0)));
        }
        document.getElementById('kpi-cobrado').innerText = formatARS(kpis.cobrado);
        document.getElementById('kpi-egresos').innerText = formatARS(kpis.egresos_pagados);
        if (kpis.saldo_favor_compensado > 0) {
            const subtextEl = document.getElementById('kpi-egresos-subtext');
            const compLbl = document.getElementById('kpi-total-comprado-lbl');
            if (subtextEl && compLbl) {
                compLbl.innerText = `${formatARS(kpis.total_gastos_comprados)} (${formatARS(kpis.saldo_favor_compensado)} Saldo a Favor C/C)`;
                subtextEl.classList.remove('hidden');
            }
        }
        document.getElementById('kpi-resultado').innerText = formatARS(kpis.resultado_caja);

        // Indicadores No Monetarios y Devengados (separados estrictamente de Caja)
        const elTotComp = document.getElementById('kpi-total-compensado');
        if (elTotComp) elTotComp.innerText = formatARS(kpis.total_compensado || 0);
        const elCompCnt = document.getElementById('kpi-compensaciones-count');
        if (elCompCnt) elCompCnt.innerText = String(kpis.compensaciones_activas_count || 0);

        const elGastosDev = document.getElementById('kpi-gastos-devengados');
        if (elGastosDev) elGastosDev.innerText = formatARS(kpis.gastos_devengados_total || 0);
        const elDevCaja = document.getElementById('kpi-dev-pagado-caja');
        if (elDevCaja) elDevCaja.innerText = formatARS(kpis.egresos_pagados || 0);
        const elDevComp = document.getElementById('kpi-dev-compensado');
        if (elDevComp) elDevComp.innerText = formatARS(kpis.total_compensado || 0);
        const elDevPend = document.getElementById('kpi-dev-pendiente');
        if (elDevPend) elDevPend.innerText = formatARS(kpis.gastos_devengados_pendientes || 0);
        const elOrdNoDev = document.getElementById('kpi-ord-no-devengadas');
        if (elOrdNoDev) {
            const cntNd = Number(kpis.ordenes_no_devengadas_count || 0);
            const totNd = Number(kpis.ordenes_no_devengadas_total || 0);
            if (cntNd > 0) {
                elOrdNoDev.innerText = `OC emitidas aún no devengadas (sin factura/pago): ${cntNd}${totNd > 0 ? ' · ' + formatARS(totNd) : ''}`;
                elOrdNoDev.classList.remove('hidden');
            } else {
                elOrdNoDev.classList.add('hidden');
            }
        }

        const elSaldo = document.getElementById('kpi-saldo-cobrar');
        if (elSaldo) elSaldo.innerText = formatARS(kpis.saldo_por_cobrar);
        const elRemu = document.getElementById('kpi-remuneracion');
        if (elRemu) elRemu.innerText = formatARS(kpis.remuneracion_generada);
        const elViajes = document.getElementById('kpi-total-viajes');
        if (elViajes) elViajes.innerText = `${kpis.total_viajes} registros`;

        renderMonthlyChart(monthly);
        renderExpensesChart(egresos_por_categoria);
        renderPaymentsChart(medios_pago);
        renderActivitiesChart(actividades);
        renderTopClientsChart(json.data.top_clientes);
        if (fuelFilterState.mode === 'default') {
            renderUnitFuelChart(json.data.combustible_por_unidad || json.data.consumo_unidades);
        } else {
            loadUnitFuelChartData();
        }
        renderChequesStatusChart(json.data.estado_cheques);
        renderRetencionesChart(json.data.retenciones_fiscales);

    } catch (err) {
        console.error("Error al cargar el dashboard:", err);
    } finally {
        hideDashboardLoader();
    }
}

function renderMonthlyChart(monthlyData) {
    const ctxElement = document.getElementById('chart-monthly');
    if (!ctxElement) return;
    const ctx = ctxElement.getContext('2d');
    const months = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"];
    const mData = monthlyData || {};
    const facturadoNeto = months.map(m => mData[m] ? (mData[m].facturado_neto !== undefined ? mData[m].facturado_neto : (mData[m].facturado || 0)) : 0);
    const ivaFacturado = months.map(m => mData[m] ? (mData[m].iva || 0) : 0);
    const cobrado = months.map(m => mData[m] ? (mData[m].cobrado || 0) : 0);
    const egresos = months.map(m => mData[m] ? (mData[m].egresos || 0) : 0);

    if (chartMonthly) chartMonthly.destroy();

    chartMonthly = new Chart(ctx, {
        type: 'bar',
        data: {
            labels: months,
            datasets: [
                { 
                    label: 'Facturado Neto', 
                    data: facturadoNeto, 
                    backgroundColor: '#002B5C', 
                    stack: 'facturado',
                    borderRadius: { topLeft: 0, topRight: 0, bottomLeft: 4, bottomRight: 4 }
                },
                { 
                    label: 'IVA Facturado', 
                    data: ivaFacturado, 
                    backgroundColor: '#EAA225', 
                    stack: 'facturado',
                    borderRadius: { topLeft: 4, topRight: 4, bottomLeft: 0, bottomRight: 0 }
                },
                { 
                    label: 'Cobrado Real', 
                    data: cobrado, 
                    backgroundColor: '#10B981', 
                    stack: 'cobrado',
                    borderRadius: 4 
                },
                { 
                    label: 'Egresos Pagados', 
                    data: egresos, 
                    backgroundColor: '#EF4444', 
                    stack: 'egresos',
                    borderRadius: 4 
                }
            ]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: { 
                legend: { position: 'top', labels: { boxWidth: 12, font: { size: 11 } } },
                tooltip: {
                    callbacks: {
                        label: function(context) {
                            let label = context.dataset.label || '';
                            if (label) label += ': ';
                            if (context.parsed.y !== null) {
                                label += formatARS(context.parsed.y);
                            }
                            return label;
                        }
                    }
                }
            },
            scales: { 
                x: { stacked: false },
                y: { 
                    beginAtZero: true, 
                    ticks: { callback: v => '$' + v.toLocaleString('es-AR') } 
                } 
            }
        }
    });
}

function renderDoughnutLegend(containerId, items, unit = '$') {
    const container = document.getElementById(containerId);
    if (!container) return;

    if (!items || items.length === 0) {
        container.innerHTML = '<p class="text-xs text-slate-400 text-center py-2 font-medium">Sin datos registrados</p>';
        return;
    }

    const total = items.reduce((sum, item) => sum + (Number(item.value) || 0), 0);
    if (total <= 0) {
        container.innerHTML = '<p class="text-xs text-slate-400 text-center py-2 font-medium">Sin operaciones en este período</p>';
        return;
    }

    let html = '<div class="space-y-1.5">';
    items.forEach(item => {
        const val = Number(item.value) || 0;
        const pct = ((val / total) * 100).toFixed(1);
        let valFormatted = '';
        if (unit === '$') {
            valFormatted = formatARS(val);
        } else if (unit === 'viajes') {
            valFormatted = `${val.toLocaleString('es-AR')} ${val === 1 ? 'viaje' : 'viajes'}`;
        } else {
            valFormatted = `${val.toLocaleString('es-AR')} ${unit}`;
        }

        html += `
            <div class="flex items-center justify-between text-xs py-1.5 px-2 rounded-lg bg-slate-50/80 hover:bg-slate-100/90 transition-colors">
                <div class="flex items-center gap-2 min-w-0 pr-2">
                    <span class="w-2.5 h-2.5 rounded-full flex-shrink-0 shadow-sm" style="background-color: ${item.color};"></span>
                    <span class="text-slate-700 font-medium truncate" title="${item.label}">${item.label}</span>
                </div>
                <div class="flex items-center gap-1.5 flex-shrink-0 text-right">
                    <span class="font-bold text-navy text-[11px] font-mono">${valFormatted}</span>
                    <span class="text-[10px] font-semibold text-slate-400 min-w-[40px] text-right">(${pct}%)</span>
                </div>
            </div>
        `;
    });
    html += '</div>';
    container.innerHTML = html;
}

function renderExpensesChart(catData) {
    const ctxElement = document.getElementById('chart-expenses');
    if (!ctxElement) return;
    const ctx = ctxElement.getContext('2d');
    
    const entries = Object.entries(catData || {}).filter(([_, v]) => Number(v) > 0);
    entries.sort((a, b) => b[1] - a[1]);

    const labels = entries.map(e => e[0]);
    const values = entries.map(e => e[1]);
    const palette = ['#D48806', '#002B5C', '#10B981', '#3B82F6', '#8B5CF6', '#EC4899', '#F97316', '#64748B'];
    const colors = labels.map((_, i) => palette[i % palette.length]);

    if (chartExpenses) chartExpenses.destroy();

    const hasData = values.length > 0 && values.some(v => v > 0);

    chartExpenses = new Chart(ctx, {
        type: 'doughnut',
        data: {
            labels: hasData ? labels : ['Sin datos'],
            datasets: [{
                data: hasData ? values : [1],
                backgroundColor: hasData ? colors : ['#E2E8F0'],
                borderWidth: 2,
                borderColor: '#FFFFFF'
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            cutout: '65%',
            plugins: {
                legend: { display: false },
                tooltip: {
                    enabled: hasData,
                    callbacks: {
                        label: function(context) {
                            return ` ${context.label}: ${formatARS(context.raw)}`;
                        }
                    }
                }
            }
        }
    });

    const legendItems = labels.map((label, idx) => ({
        label,
        value: values[idx],
        color: colors[idx]
    }));
    renderDoughnutLegend('legend-expenses', legendItems, '$');
}

function renderPaymentsChart(mediosData) {
    const ctxElement = document.getElementById('chart-payments');
    if (!ctxElement) return;
    const ctx = ctxElement.getContext('2d');
    
    const entries = Object.entries(mediosData || {}).filter(([_, v]) => Number(v) > 0);
    entries.sort((a, b) => b[1] - a[1]);

    const labels = entries.map(e => e[0]);
    const values = entries.map(e => e[1]);
    const palette = ['#10B981', '#3B82F6', '#D48806', '#F59E0B', '#8B5CF6', '#64748B'];
    const colors = labels.map((_, i) => palette[i % palette.length]);

    if (chartPayments) chartPayments.destroy();

    const hasData = values.length > 0 && values.some(v => v > 0);

    chartPayments = new Chart(ctx, {
        type: 'doughnut',
        data: {
            labels: hasData ? labels : ['Sin datos'],
            datasets: [{
                data: hasData ? values : [1],
                backgroundColor: hasData ? colors : ['#E2E8F0'],
                borderWidth: 2,
                borderColor: '#FFFFFF'
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            cutout: '65%',
            plugins: {
                legend: { display: false },
                tooltip: {
                    enabled: hasData,
                    callbacks: {
                        label: function(context) {
                            return ` ${context.label}: ${formatARS(context.raw)}`;
                        }
                    }
                }
            }
        }
    });

    const legendItems = labels.map((label, idx) => ({
        label,
        value: values[idx],
        color: colors[idx]
    }));
    renderDoughnutLegend('legend-payments', legendItems, '$');
}

function renderActivitiesChart(actividadesData) {
    const ctxElement = document.getElementById('chart-activities');
    if (!ctxElement) return;
    const ctx = ctxElement.getContext('2d');
    
    const entries = Object.entries(actividadesData || {});
    const positiveEntries = entries.filter(([_, v]) => Number(v) > 0);
    const activeEntries = positiveEntries.length > 0 ? positiveEntries : entries;

    const labels = activeEntries.map(e => e[0]);
    const values = activeEntries.map(e => e[1]);
    const palette = ['#002B5C', '#D48806', '#10B981', '#3B82F6'];
    const colors = labels.map((_, i) => palette[i % palette.length]);

    if (chartActivities) chartActivities.destroy();

    const hasData = values.length > 0 && values.some(v => v > 0);

    chartActivities = new Chart(ctx, {
        type: 'doughnut',
        data: {
            labels: hasData ? labels : ['Sin datos'],
            datasets: [{
                data: hasData ? values : [1],
                backgroundColor: hasData ? colors : ['#E2E8F0'],
                borderWidth: 2,
                borderColor: '#FFFFFF'
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            cutout: '65%',
            plugins: {
                legend: { display: false },
                tooltip: {
                    enabled: hasData,
                    callbacks: {
                        label: function(context) {
                            const val = context.raw;
                            return ` ${context.label}: ${val} ${val === 1 ? 'viaje / operación' : 'viajes / operaciones'}`;
                        }
                    }
                }
            }
        }
    });

    const legendItems = labels.map((label, idx) => ({
        label,
        value: values[idx],
        color: colors[idx]
    }));
    renderDoughnutLegend('legend-activities', legendItems, 'viajes');
}

function renderTopClientsChart(topClientsData) {
    const ctxElement = document.getElementById('chart-top-clients');
    if (!ctxElement) return;
    const ctx = ctxElement.getContext('2d');
    const labels = Object.keys(topClientsData || {});
    const values = Object.values(topClientsData || {});

    if (chartTopClients) chartTopClients.destroy();

    chartTopClients = new Chart(ctx, {
        type: 'bar',
        data: {
            labels: labels.length ? labels : ['Sin datos'],
            datasets: [{
                label: 'Facturado Neto ($)',
                data: values.length ? values : [0],
                backgroundColor: '#002B5C',
                borderRadius: 6
            }]
        },
        options: {
            indexAxis: 'y',
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { display: false },
                tooltip: {
                    callbacks: {
                        label: (ctx) => `Facturado: ${formatARS(ctx.parsed.x)}`
                    }
                }
            },
            scales: {
                x: {
                    beginAtZero: true,
                    ticks: { callback: v => '$' + (v >= 1000000 ? (v/1000000).toFixed(1) + 'M' : v.toLocaleString('es-AR')) }
                }
            }
        }
    });
}

// ==================== GASTOS DE COMBUSTIBLE POR UNIDAD (FILTROS DE FECHA) ====================
const fuelFilterState = {
    mode: 'default',       // 'default' | 'mes' | 'anio' | 'todos' | 'custom'
    fecha_desde: '',
    fecha_hasta: '',
    metric: 'importe',     // 'importe' | 'litros'
    lastData: null,
    reqSeq: 0
};

function _pad2(n) {
    return String(n).padStart(2, '0');
}

function _formatISODateAR(isoStr) {
    if (!isoStr || typeof isoStr !== 'string') return '';
    const parts = isoStr.slice(0, 10).split('-');
    if (parts.length !== 3) return isoStr;
    return `${parts[2]}/${parts[1]}/${parts[0]}`;
}

function _escapeHtmlFuel(strVal) {
    return String(strVal || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function _setFuelValidationError(msg) {
    const box = document.getElementById('fuel-filter-error');
    const txt = document.getElementById('fuel-filter-error-text');
    if (!box) return;
    if (msg) {
        if (txt) txt.innerText = msg;
        box.classList.remove('hidden');
    } else {
        box.classList.add('hidden');
    }
}

function _updateFuelQuickButtonsUI() {
    const map = [
        { id: 'btn-fuel-quick-mes', active: fuelFilterState.mode === 'mes', activeCls: 'bg-rose-600 text-white border-rose-600', inactiveCls: 'bg-white text-slate-700 border-slate-200 hover:bg-rose-50 hover:border-rose-300 hover:text-rose-700' },
        { id: 'btn-fuel-quick-anio', active: fuelFilterState.mode === 'anio', activeCls: 'bg-rose-600 text-white border-rose-600', inactiveCls: 'bg-white text-slate-700 border-slate-200 hover:bg-rose-50 hover:border-rose-300 hover:text-rose-700' },
        { id: 'btn-fuel-quick-todos', active: fuelFilterState.mode === 'todos', activeCls: 'bg-navy text-white border-navy', inactiveCls: 'bg-white text-slate-700 border-slate-200 hover:bg-navy hover:border-navy hover:text-white' }
    ];
    map.forEach(item => {
        const el = document.getElementById(item.id);
        if (!el) return;
        const base = 'px-2.5 py-1 rounded-lg border text-[11px] font-bold transition-all cursor-pointer ';
        el.className = base + (item.active ? item.activeCls : item.inactiveCls);
    });

    const btnImp = document.getElementById('btn-fuel-metric-importe');
    const btnLit = document.getElementById('btn-fuel-metric-litros');
    if (btnImp && btnLit) {
        const activeM = 'px-2.5 py-1 rounded-md text-[11px] font-bold bg-rose-600 text-white transition-all cursor-pointer';
        const inactiveM = 'px-2.5 py-1 rounded-md text-[11px] font-bold text-slate-600 hover:text-slate-900 transition-all cursor-pointer';
        btnImp.className = fuelFilterState.metric === 'importe' ? activeM : inactiveM;
        btnLit.className = fuelFilterState.metric === 'litros' ? activeM : inactiveM;
    }
}

function _buildFuelPeriodLabel(data) {
    const fDesde = data?.fecha_desde || fuelFilterState.fecha_desde;
    const fHasta = data?.fecha_hasta || fuelFilterState.fecha_hasta;
    if (fDesde && fHasta) {
        if (fDesde === fHasta) return `Día: ${_formatISODateAR(fDesde)}`;
        return `Del ${_formatISODateAR(fDesde)} al ${_formatISODateAR(fHasta)}`;
    }
    if (fDesde) return `Desde ${_formatISODateAR(fDesde)}`;
    if (fHasta) return `Hasta ${_formatISODateAR(fHasta)}`;
    if (fuelFilterState.mode === 'todos' || data?.modo === 'todos') {
        return 'Todos los registros (histórico)';
    }
    const anio = data?.anio || document.getElementById('filter-year')?.value;
    if (anio && String(anio).toLowerCase() !== 'todos') {
        return `Año ${anio} (sin filtro personalizado)`;
    }
    return 'Todos los registros (histórico)';
}

function setFuelChartMetric(metric) {
    fuelFilterState.metric = metric === 'litros' ? 'litros' : 'importe';
    _updateFuelQuickButtonsUI();
    if (fuelFilterState.lastData) {
        renderUnitFuelChart(fuelFilterState.lastData);
    }
}

function applyFuelQuickFilter(preset) {
    const dEl = document.getElementById('fuel-fecha-desde');
    const hEl = document.getElementById('fuel-fecha-hasta');
    const now = new Date();
    const y = now.getFullYear();
    const m = now.getMonth() + 1;

    _setFuelValidationError('');

    if (preset === 'mes') {
        const lastDay = new Date(y, m, 0).getDate();
        const desde = `${y}-${_pad2(m)}-01`;
        const hasta = `${y}-${_pad2(m)}-${_pad2(lastDay)}`;
        fuelFilterState.mode = 'mes';
        fuelFilterState.fecha_desde = desde;
        fuelFilterState.fecha_hasta = hasta;
        if (dEl) dEl.value = desde;
        if (hEl) hEl.value = hasta;
    } else if (preset === 'anio') {
        const desde = `${y}-01-01`;
        const hasta = `${y}-12-31`;
        fuelFilterState.mode = 'anio';
        fuelFilterState.fecha_desde = desde;
        fuelFilterState.fecha_hasta = hasta;
        if (dEl) dEl.value = desde;
        if (hEl) hEl.value = hasta;
    } else if (preset === 'todos') {
        fuelFilterState.mode = 'todos';
        fuelFilterState.fecha_desde = '';
        fuelFilterState.fecha_hasta = '';
        if (dEl) dEl.value = '';
        if (hEl) hEl.value = '';
    }

    _updateFuelQuickButtonsUI();
    loadUnitFuelChartData();
}

function onFuelDateFilterChange() {
    const dVal = (document.getElementById('fuel-fecha-desde')?.value || '').trim();
    const hVal = (document.getElementById('fuel-fecha-hasta')?.value || '').trim();

    if (dVal && hVal && dVal > hVal) {
        _setFuelValidationError('La fecha desde no puede ser posterior a la fecha hasta.');
        return;
    }

    _setFuelValidationError('');
    fuelFilterState.fecha_desde = dVal;
    fuelFilterState.fecha_hasta = hVal;
    fuelFilterState.mode = (dVal || hVal) ? 'custom' : 'default';
    _updateFuelQuickButtonsUI();
    loadUnitFuelChartData();
}

function resetFuelFilters() {
    const dEl = document.getElementById('fuel-fecha-desde');
    const hEl = document.getElementById('fuel-fecha-hasta');
    if (dEl) dEl.value = '';
    if (hEl) hEl.value = '';
    _setFuelValidationError('');
    fuelFilterState.mode = 'default';
    fuelFilterState.fecha_desde = '';
    fuelFilterState.fecha_hasta = '';
    _updateFuelQuickButtonsUI();
    loadUnitFuelChartData();
}

async function loadUnitFuelChartData() {
    const loader = document.getElementById('fuel-chart-loader');
    const seq = ++fuelFilterState.reqSeq;

    const params = new URLSearchParams();
    if (fuelFilterState.fecha_desde) params.set('fecha_desde', fuelFilterState.fecha_desde);
    if (fuelFilterState.fecha_hasta) params.set('fecha_hasta', fuelFilterState.fecha_hasta);

    if (!fuelFilterState.fecha_desde && !fuelFilterState.fecha_hasta) {
        if (fuelFilterState.mode === 'todos') {
            params.set('anio', 'todos');
        } else {
            const dashAnio = document.getElementById('filter-year')?.value || 'todos';
            params.set('anio', dashAnio);
        }
    }
    params.set('_t', String(Date.now()));

    if (loader) {
        loader.classList.remove('hidden');
        loader.classList.add('flex');
    }

    try {
        const res = await fetch(`/api/dashboard/combustible_por_unidad?${params.toString()}`);
        const json = await res.json();
        if (seq !== fuelFilterState.reqSeq) return; // Respuesta obsoleta

        if (!res.ok || json.status !== 'success') {
            _setFuelValidationError(json.message || 'No se pudieron consultar los gastos de combustible.');
            return;
        }
        _setFuelValidationError('');
        renderUnitFuelChart(json.data);
    } catch (err) {
        if (seq !== fuelFilterState.reqSeq) return;
        console.error('Error al consultar gastos de combustible por unidad:', err);
        _setFuelValidationError('Error de conexión al consultar los gastos de combustible.');
    } finally {
        if (seq === fuelFilterState.reqSeq && loader) {
            loader.classList.add('hidden');
            loader.classList.remove('flex');
        }
    }
}

function _normalizeFuelPayload(fuelInput) {
    if (fuelInput && Array.isArray(fuelInput.unidades)) {
        return fuelInput;
    }
    // Compatibilidad con formato legacy { unidad: litros }
    const entries = Object.entries(fuelInput || {});
    const unidades = entries.map(([u, lit]) => ({
        unidad: u,
        total_importe: 0,
        total_litros: Number(lit) || 0,
        cantidad_registros: 0
    }));
    const totalLitros = unidades.reduce((acc, x) => acc + x.total_litros, 0);
    return {
        unidades,
        total_importe: 0,
        total_litros: Math.round(totalLitros * 10) / 10,
        cantidad_registros: 0,
        fecha_desde: fuelFilterState.fecha_desde || null,
        fecha_hasta: fuelFilterState.fecha_hasta || null,
        anio: null,
        modo: fuelFilterState.mode
    };
}

function renderUnitFuelChart(fuelInput) {
    const ctxElement = document.getElementById('chart-unit-fuel');
    if (!ctxElement) return;

    const data = _normalizeFuelPayload(fuelInput);
    fuelFilterState.lastData = data;
    _updateFuelQuickButtonsUI();

    const unidades = Array.isArray(data.unidades) ? data.unidades : [];
    const totalImporte = Number(data.total_importe) || 0;
    const totalLitros = Number(data.total_litros) || 0;
    const totalRegistros = Number(data.cantidad_registros) || 0;

    // Actualizar totales y etiqueta de período
    const elTotImp = document.getElementById('fuel-total-importe');
    const elTotLit = document.getElementById('fuel-total-litros');
    const elTotCnt = document.getElementById('fuel-total-count');
    const elPeriodLbl = document.getElementById('fuel-active-period-label');
    if (elTotImp) elTotImp.innerText = formatARS(totalImporte);
    if (elTotLit) elTotLit.innerText = `${totalLitros.toLocaleString('es-AR', { maximumFractionDigits: 1 })} L`;
    if (elTotCnt) elTotCnt.innerText = `${totalRegistros} ${totalRegistros === 1 ? 'carga' : 'cargas'}`;
    const periodText = _buildFuelPeriodLabel(data);
    if (elPeriodLbl) elPeriodLbl.innerText = `Período: ${periodText}`;

    const emptyEl = document.getElementById('fuel-chart-empty');
    const emptySubEl = document.getElementById('fuel-chart-empty-sub');
    const breakdownEl = document.getElementById('fuel-units-breakdown');

    if (chartUnitFuel) {
        chartUnitFuel.destroy();
        chartUnitFuel = null;
    }

    if (unidades.length === 0) {
        ctxElement.classList.add('hidden');
        if (emptyEl) {
            emptyEl.classList.remove('hidden');
            emptyEl.classList.add('flex');
        }
        if (emptySubEl) {
            emptySubEl.innerText = `No se encontraron gastos de combustible registrados para: ${periodText}.`;
        }
        if (breakdownEl) {
            breakdownEl.innerHTML = '<p class="text-xs text-slate-400 text-center py-1 font-medium">Sin unidades con gastos en este período</p>';
        }
        return;
    }

    ctxElement.classList.remove('hidden');
    if (emptyEl) {
        emptyEl.classList.add('hidden');
        emptyEl.classList.remove('flex');
    }

    const isLitros = fuelFilterState.metric === 'litros';
    const sorted = [...unidades].sort((a, b) =>
        isLitros
            ? (b.total_litros - a.total_litros) || (b.total_importe - a.total_importe)
            : (b.total_importe - a.total_importe) || (b.total_litros - a.total_litros)
    );

    const labels = sorted.map(u => u.unidad);
    const values = sorted.map(u => isLitros ? Number(u.total_litros || 0) : Number(u.total_importe || 0));

    const ctx = ctxElement.getContext('2d');
    chartUnitFuel = new Chart(ctx, {
        type: 'bar',
        data: {
            labels,
            datasets: [{
                label: isLitros ? 'Combustible (Litros)' : 'Gasto Combustible ($)',
                data: values,
                backgroundColor: '#E11D48',
                hoverBackgroundColor: '#BE123C',
                borderRadius: 6,
                maxBarThickness: 54
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { display: false },
                tooltip: {
                    callbacks: {
                        label: (context) => {
                            const item = sorted[context.dataIndex];
                            if (!item) return '';
                            const lines = [
                                ` Gasto: ${formatARS(item.total_importe)}`,
                                ` Consumo: ${Number(item.total_litros || 0).toLocaleString('es-AR', { maximumFractionDigits: 1 })} L`
                            ];
                            if (item.cantidad_registros) {
                                lines.push(` Registros: ${item.cantidad_registros} ${item.cantidad_registros === 1 ? 'carga' : 'cargas'}`);
                            }
                            return lines;
                        }
                    }
                }
            },
            scales: {
                x: {
                    ticks: {
                        autoSkip: false,
                        maxRotation: 25,
                        minRotation: 0,
                        font: { size: 10 },
                        callback: function(value) {
                            const lbl = this.getLabelForValue(value) || '';
                            return lbl.length > 22 ? lbl.slice(0, 20) + '…' : lbl;
                        }
                    }
                },
                y: {
                    beginAtZero: true,
                    ticks: {
                        callback: v => isLitros
                            ? v.toLocaleString('es-AR') + ' L'
                            : '$' + (v >= 1000000 ? (v / 1000000).toFixed(1) + 'M' : v.toLocaleString('es-AR'))
                    }
                }
            }
        }
    });

    if (breakdownEl) {
        const denom = isLitros ? totalLitros : totalImporte;
        let html = '<div class="grid grid-cols-1 sm:grid-cols-2 gap-1.5">';
        sorted.forEach(item => {
            const baseVal = isLitros ? item.total_litros : item.total_importe;
            const pct = denom > 0 ? ((baseVal / denom) * 100).toFixed(1) : '0.0';
            const uSafe = _escapeHtmlFuel(item.unidad);
            html += `
                <div class="flex items-center justify-between text-xs py-1.5 px-2.5 rounded-lg bg-slate-50/90 hover:bg-rose-50/60 border border-slate-100 transition-colors">
                    <div class="flex items-center gap-2 min-w-0 pr-2">
                        <span class="w-2.5 h-2.5 rounded-full bg-rose-600 flex-shrink-0"></span>
                        <span class="text-slate-700 font-semibold truncate" title="${uSafe}">${uSafe}</span>
                    </div>
                    <div class="flex items-center gap-1.5 flex-shrink-0 text-right">
                        <span class="font-bold text-navy text-[11px] font-mono">${formatARS(item.total_importe)}</span>
                        <span class="text-[10px] font-semibold text-slate-500">${Number(item.total_litros || 0).toLocaleString('es-AR', { maximumFractionDigits: 1 })} L</span>
                        <span class="text-[10px] font-semibold text-slate-400">(${pct}%)</span>
                    </div>
                </div>
            `;
        });
        html += '</div>';
        breakdownEl.innerHTML = html;
    }
}

function renderChequesStatusChart(chequesData) {
    const ctxElement = document.getElementById('chart-cheques-status');
    if (!ctxElement) return;
    const ctx = ctxElement.getContext('2d');
    
    const entries = Object.entries(chequesData || {}).filter(([_, v]) => Number(v) > 0);
    entries.sort((a, b) => b[1] - a[1]);

    const labels = entries.map(e => e[0]);
    const values = entries.map(e => e[1]);

    const statusColorMap = {
        'Disponibles': '#10B981',
        'Cobrados / Regularizados': '#002B5C',
        'Entregados / Endosados': '#3B82F6',
        'En Re-presentación / Rechazados': '#EF4444'
    };
    const defaultPalette = ['#10B981', '#3B82F6', '#EF4444', '#002B5C', '#64748B'];
    const colors = labels.map((l, i) => statusColorMap[l] || defaultPalette[i % defaultPalette.length]);

    if (chartChequesStatus) chartChequesStatus.destroy();

    const hasData = values.length > 0 && values.some(v => v > 0);

    chartChequesStatus = new Chart(ctx, {
        type: 'doughnut',
        data: {
            labels: hasData ? labels : ['Sin datos'],
            datasets: [{
                data: hasData ? values : [1],
                backgroundColor: hasData ? colors : ['#E2E8F0'],
                borderWidth: 2,
                borderColor: '#FFFFFF'
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            cutout: '65%',
            plugins: {
                legend: { display: false },
                tooltip: {
                    enabled: hasData,
                    callbacks: {
                        label: (ctx) => ` ${ctx.label}: ${formatARS(ctx.parsed)}`
                    }
                }
            }
        }
    });

    const legendItems = labels.map((label, idx) => ({
        label,
        value: values[idx],
        color: colors[idx]
    }));
    renderDoughnutLegend('legend-cheques-status', legendItems, '$');
}



function renderRetencionesChart(retData) {
    const ctxElement = document.getElementById('chart-retenciones');
    if (!ctxElement) return;
    const ctx = ctxElement.getContext('2d');

    const entries = Object.entries(retData || {});
    // Ensure both categories exist even if 0 for legend
    const dataMap = {
        'Retención Ganancias': 0,
        'Retención IVA': 0
    };
    entries.forEach(([k, v]) => {
        if (k.toLowerCase().includes('ganancia')) dataMap['Retención Ganancias'] = Number(v) || 0;
        else if (k.toLowerCase().includes('iva')) dataMap['Retención IVA'] = Number(v) || 0;
        else dataMap[k] = Number(v) || 0;
    });

    const labels = Object.keys(dataMap);
    const values = Object.values(dataMap);
    const statusColorMap = {
        'Retención Ganancias': '#D48806', // Amber cálido
        'Retención IVA': '#002B5C'        // Navy oficial
    };
    const colors = labels.map(l => statusColorMap[l] || '#10B981');

    if (chartRetenciones) chartRetenciones.destroy();

    const hasData = values.some(v => v > 0);

    chartRetenciones = new Chart(ctx, {
        type: 'doughnut',
        data: {
            labels: hasData ? labels : ['Sin retenciones registradas'],
            datasets: [{
                data: hasData ? values : [1],
                backgroundColor: hasData ? colors : ['#E2E8F0'],
                borderWidth: 2,
                borderColor: '#FFFFFF'
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            cutout: '65%',
            plugins: {
                legend: { display: false },
                tooltip: {
                    enabled: hasData,
                    callbacks: {
                        label: (ctx) => ` ${ctx.label}: ${formatARS(ctx.parsed)}`
                    }
                }
            }
        }
    });

    const legendItems = labels.map((label, idx) => ({
        label,
        value: values[idx],
        color: colors[idx]
    }));
    renderDoughnutLegend('legend-retenciones', legendItems, '$');
}
