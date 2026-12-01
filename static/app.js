/* ══════════════════════════════════════════════════════════
   Multimodal Audit Intelligence Agent — Frontend Logic
   ══════════════════════════════════════════════════════════ */

'use strict';

// ── State ──────────────────────────────────────────────────────────────────
let selectedFiles = [];
let engagementFile = null;
let currentUploadId = null;

// ── DOM references ──────────────────────────────────────────────────────────
const dropZone    = document.getElementById('drop-zone');
const fileInput   = document.getElementById('file-input');
const fileList    = document.getElementById('file-list');
const yearSlider  = document.getElementById('lookback-years');
const yearsDisplay= document.getElementById('years-display');
const apiKeyInput = document.getElementById('api-key');
const toggleKey   = document.getElementById('toggle-key');
const analyzeBtn  = document.getElementById('analyze-btn');

const elDropZone    = document.getElementById('el-drop-zone');
const engagementInput = document.getElementById('engagement-input');
const engagementFilename = document.getElementById('engagement-filename');
const engagementName = document.getElementById('engagement-name');
const engagementRemove = document.getElementById('engagement-remove');

const uploadSection   = document.getElementById('upload-section');
const progressSection = document.getElementById('progress-section');
const progressSteps   = document.getElementById('progress-steps');
const returnToInput = document.getElementById('return-to-input');

const reportSection  = document.getElementById('report-section');
const reportContent  = document.getElementById('report-content');
const downloadHtml   = document.getElementById('download-html');
const downloadDocx   = document.getElementById('download-docx');
const downloadPdf    = document.getElementById('download-pdf');
const newAnalysisBtn = document.getElementById('new-analysis');

// ── Tabs ────────────────────────────────────────────────────────────────────
document.querySelectorAll('.tab-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('tab-active'));
    document.querySelectorAll('.tab-panel').forEach(p => p.classList.add('hidden'));
    btn.classList.add('tab-active');
    document.getElementById('tab-' + btn.dataset.tab).classList.remove('hidden');
    updateAnalyzeBtn();
  });
});

// SharePoint fields
const spFields = ['sp-site-url', 'sp-folder', 'sp-username', 'sp-password'];
spFields.forEach(id => {
  document.getElementById(id).addEventListener('input', updateAnalyzeBtn);
});

function getSpValues() {
  return spFields.map(id => document.getElementById(id).value.trim());
}
function allSpFilled() {
  return getSpValues().every(Boolean);
}

// ── File icons ─────────────────────────────────────────────────────────────
function fileIcon(name) {
  const ext = (name.split('.').pop() || '').toLowerCase();
  return { pdf: '📄', pptx: '📊', xlsx: '📈', xls: '📈', docx: '📝',
           png: '🖼', jpg: '🖼', jpeg: '🖼', gif: '🖼', webp: '🖼' }[ext] || '📎';
}

function formatSize(bytes) {
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
  return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
}

function escHtml(str) {
  return String(str).replace(/[&<>"']/g, c =>
    ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;' }[c]));
}

// ── Analyze button state ────────────────────────────────────────────────────
function updateAnalyzeBtn() {
  const activeTab = document.querySelector('.tab-btn.tab-active')?.dataset?.tab;
  const hasFiles = selectedFiles.length > 0;
  const hasSP = activeTab === 'sharepoint' && allSpFilled();
  const hasKey = Boolean(apiKeyInput.value.trim()) || apiKeyInput.dataset.serverKey === 'true';
  analyzeBtn.disabled = !(hasFiles || hasSP) || !hasKey;
}

// ── Local file management ──────────────────────────────────────────────────
function addFiles(newFiles) {
  selectedFiles.push(...newFiles);
  renderFileList();
}

function removeFile(index) {
  selectedFiles.splice(index, 1);
  renderFileList();
}

function renderFileList() {
  if (selectedFiles.length === 0) {
    fileList.classList.add('hidden');
    updateAnalyzeBtn();
    return;
  }
  fileList.classList.remove('hidden');
  fileList.innerHTML = selectedFiles.map((f, i) => `
    <div class="file-item">
      <span class="file-icon">${fileIcon(f.name)}</span>
      <span class="file-name">${escHtml(f.name)}</span>
      <span class="file-size">${formatSize(f.size)}</span>
      <button class="file-remove" onclick="removeFile(${i})" title="Verwijder">✕</button>
    </div>
  `).join('');
  updateAnalyzeBtn();
}

// ── Local drop zone events ─────────────────────────────────────────────────
dropZone.addEventListener('click', () => fileInput.click());
fileInput.addEventListener('change', () => { addFiles(fileInput.files); fileInput.value = ''; });
dropZone.addEventListener('dragover', e => { e.preventDefault(); dropZone.classList.add('drag-over'); });
dropZone.addEventListener('dragleave', () => dropZone.classList.remove('drag-over'));
dropZone.addEventListener('drop', e => {
  e.preventDefault(); dropZone.classList.remove('drag-over');
  addFiles(e.dataTransfer.files);
});

// ── Engagement letter ──────────────────────────────────────────────────────
elDropZone.addEventListener('click', () => engagementInput.click());
engagementInput.addEventListener('change', () => {
  if (engagementInput.files[0]) setEngagementFile(engagementInput.files[0]);
});
elDropZone.addEventListener('dragover', e => { e.preventDefault(); elDropZone.classList.add('drag-over'); });
elDropZone.addEventListener('dragleave', () => elDropZone.classList.remove('drag-over'));
elDropZone.addEventListener('drop', e => {
  e.preventDefault(); elDropZone.classList.remove('drag-over');
  const f = e.dataTransfer.files[0];
  if (f) setEngagementFile(f);
});

function setEngagementFile(file) {
  engagementFile = file;
  engagementName.textContent = file.name;
  engagementFilename.classList.remove('hidden');
  elDropZone.style.display = 'none';
}

engagementRemove.addEventListener('click', () => {
  engagementFile = null;
  engagementInput.value = '';
  engagementFilename.classList.add('hidden');
  elDropZone.style.display = '';
});

// ── Slider ─────────────────────────────────────────────────────────────────
yearSlider.addEventListener('input', () => yearsDisplay.textContent = yearSlider.value);

// ── API key toggle ──────────────────────────────────────────────────────────
toggleKey.addEventListener('click', () => {
  const isText = apiKeyInput.type === 'text';
  apiKeyInput.type = isText ? 'password' : 'text';
  toggleKey.textContent = isText ? '👁' : '🙈';
});
apiKeyInput.addEventListener('input', updateAnalyzeBtn);

// ── Progress helpers ────────────────────────────────────────────────────────
function addProgressStep(msg, type = 'active') {
  const prev = progressSteps.querySelector('.step-active');
  if (prev) {
    prev.classList.remove('step-active');
    prev.classList.add('step-done');
    prev.querySelector('.step-spinner')?.remove();
    if (!prev.querySelector('.step-check')) {
      prev.insertAdjacentHTML('afterbegin', '<span class="step-check">✅ </span>');
    }
  }
  const div = document.createElement('div');
  div.className = `progress-step step-${type}`;
  const spinner = type === 'active' ? '<div class="step-spinner"></div>' : '';
  div.innerHTML = `${spinner}<span>${escHtml(msg)}</span>`;
  progressSteps.appendChild(div);
  div.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

function setStepError(msg) {
  returnToInput.classList.remove('hidden');
  const last = progressSteps.lastElementChild;
  if (last) {
    last.classList.remove('step-active', 'step-done');
    last.classList.add('step-error');
    last.querySelector('.step-spinner')?.remove();
    last.innerHTML = `<span>❌ ${escHtml(msg)}</span>`;
  }
}

// ── Main analyse ────────────────────────────────────────────────────────────
analyzeBtn.addEventListener('click', startAnalysis);

async function startAnalysis() {
  const activeTab = document.querySelector('.tab-btn.tab-active')?.dataset?.tab;
  const hasFiles = selectedFiles.length > 0;
  const hasSP = activeTab === 'sharepoint' && allSpFilled();

  if (analyzeBtn.disabled) return;

  // Switch to progress view
  uploadSection.classList.add('hidden');
  progressSection.classList.remove('hidden');
  reportSection.classList.add('hidden');
  progressSteps.innerHTML = '';
  returnToInput.classList.add('hidden');

  const label = hasSP && !hasFiles ? 'SharePoint map ophalen...'
              : hasFiles && hasSP   ? `${selectedFiles.length} bestand(en) + SharePoint verwerken...`
              : `${selectedFiles.length} bestand(en) uploaden en verwerken...`;
  addProgressStep(label);

  // Build form data
  const formData = new FormData();
  for (const file of selectedFiles) formData.append('files[]', file);
  formData.append('lookback_years', yearSlider.value);
  formData.append('api_key', apiKeyInput.value.trim());

  // SharePoint
  if (hasSP) {
    const [siteUrl, folder, username, password] = getSpValues();
    formData.append('sp_site_url', siteUrl);
    formData.append('sp_folder',   folder);
    formData.append('sp_username', username);
    formData.append('sp_password', password);
  }

  // Engagement letter
  if (engagementFile) formData.append('engagement_letter', engagementFile);

  // Keywords
  const kw = document.getElementById('keywords').value.trim();
  if (kw) formData.append('keywords', kw);

  try {
    const response = await fetch('/analyze', { method: 'POST', body: formData });
    if (!response.ok) throw new Error(`Server fout: ${response.status}`);

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop();

      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        const raw = line.slice(6).trim();
        if (!raw) continue;
        let event;
        try { event = JSON.parse(raw); } catch { continue; }
        handleStreamEvent(event);
      }
    }
  } catch (err) {
    setStepError(err.message);
  }
}

function handleStreamEvent(event) {
  switch (event.type) {
    case 'progress':
      addProgressStep(event.message);
      break;

    case 'done': {
      const last = progressSteps.lastElementChild;
      if (last) {
        last.classList.remove('step-active');
        last.classList.add('step-done');
        last.querySelector('.step-spinner')?.remove();
        if (!last.querySelector('.step-check'))
          last.insertAdjacentHTML('afterbegin', '<span class="step-check">✅ </span>');
      }
      addProgressStep('Rapport klaar!', 'done');
      currentUploadId = event.upload_id;
      reportContent.innerHTML = event.report_html;
      setTimeout(() => {
        progressSection.classList.add('hidden');
        reportSection.classList.remove('hidden');
        reportSection.scrollIntoView({ behavior: 'smooth' });
      }, 800);
      break;
    }

    case 'error':
      setStepError(event.message || 'Onbekende fout');
      for (const source of event.bronstatus || []) {
        addProgressStep(source.bestand + ' — ' + source.toelichting, 'error');
      }
      break;
  }
}

// ── Downloads ───────────────────────────────────────────────────────────────
downloadHtml.addEventListener('click', () => {
  if (currentUploadId) window.location.href = `/download/${currentUploadId}/html`;
});
downloadDocx.addEventListener('click', () => {
  if (currentUploadId) window.location.href = `/download/${currentUploadId}/docx`;
});
downloadPdf.addEventListener('click', () => {
  if (currentUploadId) window.location.href = `/download/${currentUploadId}/pdf`;
});


newAnalysisBtn.addEventListener('click', () => {
  selectedFiles = [];
  engagementFile = null;
  currentUploadId = null;
  fileList.innerHTML = '';
  fileList.classList.add('hidden');
  engagementFilename.classList.add('hidden');
  elDropZone.style.display = '';
  engagementInput.value = '';
  fileInput.value = '';
  document.getElementById('keywords').value = '';
  updateAnalyzeBtn();
  reportSection.classList.add('hidden');
  uploadSection.classList.remove('hidden');
  uploadSection.scrollIntoView({ behavior: 'smooth' });
});

returnToInput.addEventListener('click', () => {
  progressSection.classList.add('hidden');
  uploadSection.classList.remove('hidden');
  uploadSection.scrollIntoView({ behavior: 'smooth' });
});

// ── Initial state ───────────────────────────────────────────────────────────
updateAnalyzeBtn();
