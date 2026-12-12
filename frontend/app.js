const API_BASE = '/api/v1';
let state = {
  datasets: [],
  activeDatasetId: null,
  explorerPage: 1,
  explorerSortBy: null,
  explorerSortDir: 'asc',
  charts: {}
};

function notify(msg, type = 'success') {
  const el = document.getElementById('alertContainer');
  el.innerHTML = `<div class="alert alert-${type} alert-dismissible fade show">${msg}<button type="button" class="btn-close" onclick="this.parentElement.remove()"></button></div>`;
}

async function apiFetch(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, options);
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail?.message || data.detail || 'Request failed');
  return data;
}

function renderChart(canvasId, type, labels, values, labelText) {
  if (state.charts[canvasId]) state.charts[canvasId].destroy();
  const ctx = document.getElementById(canvasId);
  if (!ctx) return;
  state.charts[canvasId] = new Chart(ctx, {
    type,
    data: {
      labels,
      datasets: [{ label: labelText, data: values, backgroundColor: ['#2563eb', '#16a34a', '#dc2626', '#f59e0b', '#7c3aed', '#0891b2'] }]
    },
    options: { responsive: true, plugins: { legend: { display: type !== 'bar' } } }
  });
}

async function loadDatasets() {
  state.datasets = await apiFetch('/datasets');
  const sel = document.getElementById('globalDatasetSelect');
  sel.innerHTML = state.datasets.map(d => `<option value="${d.id}">#${d.id} - ${d.name} (${d.row_count} rows)</option>`).join('');
  if (!state.activeDatasetId && state.datasets.length) state.activeDatasetId = state.datasets[0].id;
  if (state.activeDatasetId) sel.value = state.activeDatasetId;
}

async function loadDashboard() {
  const stats = await apiFetch('/dashboard/stats');
  document.getElementById('kpiDatasets').textContent = stats.kpis.total_datasets;
  document.getElementById('kpiJobs').textContent = stats.kpis.total_jobs;
  document.getElementById('kpiRows').textContent = stats.kpis.total_rows_loaded;
  document.getElementById('kpiErrors').textContent = stats.kpis.total_validation_errors;

  renderChart('jobStatusChart', 'doughnut', Object.keys(stats.job_status_distribution), Object.values(stats.job_status_distribution), 'Jobs');
  renderChart('formatDistChart', 'bar', Object.keys(stats.dataset_format_distribution), Object.values(stats.dataset_format_distribution), 'Datasets');
}

async function loadExplorer() {
  if (!state.activeDatasetId) return;
  const search = encodeURIComponent(document.getElementById('explorerSearch').value || '');
  const sortParam = state.explorerSortBy ? `&sort_by=${encodeURIComponent(state.explorerSortBy)}&sort_dir=${state.explorerSortDir}` : '';
  const data = await apiFetch(`/datasets/${state.activeDatasetId}/preview?page=${state.explorerPage}&page_size=25&search=${search}${sortParam}`);

  document.getElementById('explorerPageInfo').textContent = `Page ${data.page} (${data.total_rows} rows)`;
  const thead = `<thead><tr>${data.columns.map(c => `<th onclick="toggleSort('${c}')">${c} ⇅</th>`).join('')}</tr></thead>`;
  const tbody = `<tbody>${data.rows.map(r => `<tr>${data.columns.map(c => `<td>${r[c] ?? '<span class="text-muted">NULL</span>'}</td>`).join('')}</tr>`).join('')}</tbody>`;
  document.getElementById('explorerTable').innerHTML = thead + tbody;
}

window.toggleSort = (col) => {
  state.explorerSortDir = (state.explorerSortBy === col && state.explorerSortDir === 'asc') ? 'desc' : 'asc';
  state.explorerSortBy = col;
  loadExplorer();
};

async function loadProfiling() {
  if (!state.activeDatasetId) return;
  const res = await apiFetch(`/datasets/${state.activeDatasetId}/profile`);
  const p = res.profile;
  document.getElementById('profileSummaryCards').innerHTML = `
    <div class="col-md-3"><div class="card kpi-card p-3"><small>Rows</small><h4>${p.row_count}</h4></div></div>
    <div class="col-md-3"><div class="card kpi-card p-3"><small>Columns</small><h4>${p.column_count}</h4></div></div>
    <div class="col-md-3"><div class="card kpi-card p-3"><small>Duplicates</small><h4>${p.duplicate_count}</h4></div></div>
    <div class="col-md-3"><div class="card kpi-card p-3"><small>Memory Usage</small><h4>${p.memory_usage_kb} KB</h4></div></div>
  `;
  renderChart('missingChart', 'bar', Object.keys(p.missing_values_by_column), Object.values(p.missing_values_by_column), 'Missing Count');
  renderChart('dtypeChart', 'pie', Object.keys(p.dtype_distribution), Object.values(p.dtype_distribution), 'Data Types');

  document.getElementById('profileColumnsTable').innerHTML = `
    <thead><tr><th>Column</th><th>Type</th><th>Missing</th><th>Unique</th><th>Stats / Top Values</th></tr></thead>
    <tbody>${p.columns.map(c => `
      <tr>
        <td class="fw-semibold">${c.name}</td>
        <td><span class="badge bg-secondary">${c.dtype}</span></td>
        <td>${c.missing_count} (${c.missing_pct}%)</td>
        <td>${c.unique_count}</td>
        <td class="small">${c.numeric_stats ? `Mean: ${c.numeric_stats.mean}, Std: ${c.numeric_stats.std}, Min: ${c.numeric_stats.min}, Max: ${c.numeric_stats.max}` : JSON.stringify(c.categorical_distribution || {})}</td>
      </tr>`).join('')}
    </tbody>`;
}

async function loadValidationRules() {
  const rules = await apiFetch('/validation-rules');
  document.getElementById('rulesTable').innerHTML = `
    <thead><tr><th>ID</th><th>Name</th><th>Column</th><th>Type</th><th>Params</th><th>Action</th></tr></thead>
    <tbody>${rules.map(r => `<tr><td>${r.id}</td><td>${r.name}</td><td>${r.column_name}</td><td>${r.rule_type}</td><td><code>${JSON.stringify(r.rule_params)}</code></td><td><button class="btn btn-sm btn-outline-danger" onclick="deleteRule(${r.id})">Delete</button></td></tr>`).join('')}</tbody>`;
}

window.deleteRule = async (id) => {
  await apiFetch(`/validation-rules/${id}`, { method: 'DELETE' });
  loadValidationRules();
};

async function loadJobHistory() {
  const jobs = await apiFetch('/etl/jobs');
  document.getElementById('jobsHistoryTable').innerHTML = `
    <thead><tr><th>ID</th><th>Job Name</th><th>Dataset</th><th>Status</th><th>Extracted</th><th>Valid</th><th>Invalid</th><th>Loaded</th><th>Actions</th></tr></thead>
    <tbody>${jobs.map(j => `
      <tr>
        <td>#${j.id}</td><td>${j.job_name}</td><td>#${j.dataset_id}</td>
        <td><span class="badge bg-${j.status === 'completed' ? 'success' : j.status === 'failed' ? 'danger' : 'warning'}">${j.status}</span></td>
        <td>${j.records_extracted}</td><td>${j.records_valid}</td><td>${j.records_invalid}</td><td>${j.records_loaded}</td>
        <td>
          <button class="btn btn-sm btn-outline-primary" onclick="inspectJob(${j.id})">Inspect</button>
          <button class="btn btn-sm btn-outline-secondary" onclick="rerunJob(${j.id})">Re-run</button>
        </td>
      </tr>`).join('')}</tbody>`;
}

window.inspectJob = async (jobId) => {
  const detail = await apiFetch(`/etl/jobs/${jobId}`);
  const box = document.getElementById('jobErrorInspector');
  box.style.display = 'block';
  document.getElementById('jobErrorsTable').innerHTML = `
    <thead><tr><th>Row</th><th>Column</th><th>Rule</th><th>Invalid Value</th><th>Reason</th></tr></thead>
    <tbody>${detail.validation_errors.length ? detail.validation_errors.map(e => `<tr><td>${e.row_index}</td><td>${e.column_name}</td><td>${e.rule_name}</td><td>${e.invalid_value ?? 'NULL'}</td><td class="text-danger">${e.reason}</td></tr>`).join('') : '<tr><td colspan="5">No validation errors recorded.</td></tr>'}</tbody>`;
};

window.rerunJob = async (jobId) => {
  await apiFetch(`/etl/jobs/${jobId}/rerun`, { method: 'POST' });
  notify(`Job #${jobId} re-executed.`);
  loadJobHistory();
  loadDashboard();
};

// Navigation & Event Listeners
document.querySelectorAll('#navMenu .nav-link').forEach(link => {
  link.addEventListener('click', async () => {
    document.querySelectorAll('#navMenu .nav-link').forEach(l => l.classList.remove('active'));
    link.classList.add('active');
    const view = link.dataset.view;
    document.getElementById('pageTitle').textContent = link.textContent;
    document.querySelectorAll('.view-section').forEach(s => s.classList.remove('active'));
    document.getElementById(`view-${view}`).classList.add('active');

    if (view === 'dashboard') await loadDashboard();
    if (view === 'explorer') await loadExplorer();
    if (view === 'profiling') await loadProfiling();
    if (view === 'validation') await loadValidationRules();
    if (view === 'history') await loadJobHistory();
  });
});

document.getElementById('globalDatasetSelect').addEventListener('change', (e) => {
  state.activeDatasetId = Number(e.target.value);
  state.explorerPage = 1;
});

document.getElementById('btnUploadFiles').addEventListener('click', async () => {
  const files = document.getElementById('fileInput').files;
  if (!files.length) return notify('Select at least one CSV, JSON, or XML file.', 'warning');
  const fd = new FormData();
  for (const f of files) fd.append('files', f);
  try {
    const res = await apiFetch('/datasets/upload', { method: 'POST', body: fd });
    notify(`Uploaded ${res.uploaded.length} dataset(s) successfully.`);
    await loadDatasets();
  } catch (err) { notify(err.message, 'danger'); }
});

document.getElementById('btnIngestApi').addEventListener('click', async () => {
  try {
    const payload = {
      name: document.getElementById('apiName').value || 'API Dataset',
      url: document.getElementById('apiUrl').value,
      records_path: document.getElementById('apiRecordsPath').value || null
    };
    const res = await apiFetch('/datasets/ingest-api', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    notify(`Ingested ${res.row_count} records from REST API.`);
    await loadDatasets();
  } catch (err) { notify(err.message, 'danger'); }
});

document.getElementById('explorerSearch').addEventListener('input', () => { state.explorerPage = 1; loadExplorer(); });
document.getElementById('btnPrevPage').addEventListener('click', () => { if (state.explorerPage > 1) { state.explorerPage--; loadExplorer(); } });
document.getElementById('btnNextPage').addEventListener('click', () => { state.explorerPage++; loadExplorer(); });

async function runClean(previewOnly) {
  if (!state.activeDatasetId) return;
  try {
    const payload = {
      preview_only: previewOnly,
      operations: [{ operation: document.getElementById('cleanOpSelect').value, params: JSON.parse(document.getElementById('cleanParamsInput').value || '{}') }]
    };
    const res = await apiFetch(`/datasets/${state.activeDatasetId}/clean`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload)
    });
    document.getElementById('cleanPreviewOutput').innerHTML = `<p class="small text-muted">Rows: ${res.rows_before} → ${res.rows_after}</p><table class="table table-sm table-bordered"><thead><tr>${res.columns.map(c => `<th>${c}</th>`).join('')}</tr></thead><tbody>${res.preview_rows.slice(0, 10).map(r => `<tr>${res.columns.map(c => `<td>${r[c] ?? ''}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
    if (!previewOnly) { notify('Cleaning operation applied and saved.'); await loadDatasets(); }
  } catch (err) { notify(err.message, 'danger'); }
}
document.getElementById('btnPreviewClean').addEventListener('click', () => runClean(true));
document.getElementById('btnApplyClean').addEventListener('click', () => runClean(false));

async function runTransform(previewOnly) {
  if (!state.activeDatasetId) return;
  try {
    const payload = {
      preview_only: previewOnly,
      operations: [{ operation: document.getElementById('transformOpSelect').value, params: JSON.parse(document.getElementById('transformParamsInput').value || '{}') }]
    };
    const res = await apiFetch(`/datasets/${state.activeDatasetId}/transform`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload)
    });
    document.getElementById('transformPreviewOutput').innerHTML = `<p class="small text-muted">Rows: ${res.rows_before} → ${res.rows_after}</p><table class="table table-sm table-bordered"><thead><tr>${res.columns.map(c => `<th>${c}</th>`).join('')}</tr></thead><tbody>${res.preview_rows.slice(0, 10).map(r => `<tr>${res.columns.map(c => `<td>${r[c] ?? ''}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
    if (!previewOnly) { notify('Transformation applied and saved.'); await loadDatasets(); }
  } catch (err) { notify(err.message, 'danger'); }
}
document.getElementById('btnPreviewTransform').addEventListener('click', () => runTransform(true));
document.getElementById('btnApplyTransform').addEventListener('click', () => runTransform(false));

document.getElementById('btnAddRule').addEventListener('click', async () => {
  try {
    await apiFetch('/validation-rules', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        dataset_id: state.activeDatasetId,
        name: document.getElementById('ruleName').value,
        column_name: document.getElementById('ruleCol').value,
        rule_type: document.getElementById('ruleType').value,
        rule_params: JSON.parse(document.getElementById('ruleParams').value || '{}')
      })
    });
    notify('Validation rule created.');
    loadValidationRules();
  } catch (err) { notify(err.message, 'danger'); }
});

document.getElementById('btnRunEtl').addEventListener('click', async () => {
  if (!state.activeDatasetId) return notify('Upload or select a dataset first.', 'warning');
  try {
    const res = await apiFetch('/etl/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        job_name: document.getElementById('etlJobName').value,
        dataset_id: state.activeDatasetId,
        target_table_name: document.getElementById('etlTargetTable').value || null,
        drop_invalid_records: document.getElementById('etlDropInvalid').checked
      })
    });
    document.getElementById('etlExecutionResult').innerHTML = `
      <div class="alert alert-info">
        <strong>Job #${res.id} (${res.status})</strong> — Extracted: ${res.records_extracted}, Valid: ${res.records_valid}, Invalid: ${res.records_invalid}, Loaded: ${res.records_loaded}
      </div>
      <ul class="list-group">${res.steps.map(s => `<li class="list-group-item d-flex justify-content-between"><span>${s.step_order}. ${s.step_name}</span><span class="badge bg-primary">${s.duration_ms} ms</span></li>`).join('')}</ul>`;
    await loadDatasets();
  } catch (err) { notify(err.message, 'danger'); }
});

document.getElementById('btnExportData').addEventListener('click', async () => {
  if (!state.activeDatasetId) return;
  try {
    const res = await apiFetch('/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        dataset_id: state.activeDatasetId,
        export_type: document.getElementById('exportType').value,
        export_format: document.getElementById('exportFormat').value
      })
    });
    window.open(res.download_url, '_blank');
  } catch (err) { notify(err.message, 'danger'); }
});

(async function init() {
  await loadDatasets();
  await loadDashboard();
})();