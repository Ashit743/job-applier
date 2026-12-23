const API_BASE = 'http://127.0.0.1:8000';

const $ = (id) => document.getElementById(id);

function showStatus(msg, isError = false) {
  const el = $('status');
  el.textContent = msg;
  el.className = `status ${isError ? 'err' : 'ok'}`;
}

function clearStatus() {
  $('status').className = 'status hidden';
}

async function getActiveTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab;
}

async function checkBackend() {
  const badge = $('connBadge');
  try {
    const res = await fetch(`${API_BASE}/api/health`);
    if (!res.ok) throw new Error('offline');
    badge.textContent = 'API Online';
    badge.className = 'badge online';
    return true;
  } catch {
    badge.textContent = 'API Offline';
    badge.className = 'badge offline';
    return false;
  }
}

async function extractFromCurrentTab() {
  clearStatus();
  const tab = await getActiveTab();
  if (!tab || !tab.id || !tab.url || !tab.url.startsWith('http')) {
    showStatus('Open a job posting page first.', true);
    return;
  }
  try {
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ['content.js'] });
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: () => window.jobApplierExtract(),
    });
    if (result) {
      $('atsType').value = result.ats_type || 'custom';
      $('title').value = result.title || '';
      $('company').value = result.company_name || '';
      $('location').value = result.location || '';
      $('url').value = result.url || tab.url;
      $('jd').value = result.jd_raw || '';
    }
  } catch (err) {
    showStatus(`Could not read this page: ${err.message}`, true);
  }
}

async function loadAutofillPreview() {
  const preview = $('profilePreview');
  try {
    const res = await fetch(`${API_BASE}/api/autofill-payload`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const p = data.profile || {};
    const name = p.full_name || '(No name set)';
    const email = p.email || '(No email set)';
    const resume = data.default_resume ? data.default_resume.name : 'None';
    const ansCount = String((data.answer_bank || []).length);

    preview.textContent = '';
    const strongName = document.createElement('strong');
    strongName.textContent = name;
    preview.appendChild(strongName);
    preview.appendChild(document.createElement('br'));
    preview.appendChild(document.createTextNode(email));
    preview.appendChild(document.createElement('br'));
    preview.appendChild(document.createTextNode('Default resume: '));
    const strongRes = document.createElement('strong');
    strongRes.textContent = resume;
    preview.appendChild(strongRes);
    preview.appendChild(document.createTextNode(' · Answer Bank items: '));
    const strongCount = document.createElement('strong');
    strongCount.textContent = ansCount;
    preview.appendChild(strongCount);
    return data;
  } catch {
    preview.textContent = 'Backend offline. Start the server on http://127.0.0.1:8000 first.';
    return null;
  }
}

document.querySelectorAll('.tab').forEach((btn) => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.tab').forEach((b) => b.classList.remove('active'));
    document.querySelectorAll('.panel').forEach((p) => p.classList.remove('active'));
    btn.classList.add('active');
    $(`tab-${btn.dataset.tab}`).classList.add('active');
    clearStatus();
    if (btn.dataset.tab === 'fill') loadAutofillPreview();
  });
});

$('btnExtract').addEventListener('click', extractFromCurrentTab);

$('btnSave').addEventListener('click', async () => {
  const payload = {
    url: $('url').value.trim(),
    title: $('title').value.trim(),
    company_name: $('company').value.trim(),
    location: $('location').value.trim(),
    jd_raw: $('jd').value.trim(),
    ats_type: $('atsType').value || undefined,
    source: 'clipper',
  };
  if (!payload.url || !payload.title || !payload.company_name) {
    showStatus('URL, Title, and Company are required.', true);
    return;
  }
  try {
    const res = await fetch(`${API_BASE}/api/jobs`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const body = await res.json();
    if (res.status === 409) {
      // v0.3: auto-enrich existing tracked job with full JD instead of dead-ending on duplicate!
      const enrichRes = await fetch(`${API_BASE}/api/jobs/enrich-by-url`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const enriched = await enrichRes.json();
      if (!enrichRes.ok) {
        showStatus(enriched.detail || body.detail || 'Already tracked.', true);
        return;
      }
      showStatus(`Enriched existing Job #${enriched.id}! Full JD saved · Match: ${enriched.match_score}%`);
      return;
    }
    if (!res.ok) {
      showStatus(body.detail || `Error ${res.status}`, true);
      return;
    }
    showStatus(`Saved! Match score: ${body.match_score}% (ID #${body.id})`);
  } catch {
    showStatus('Could not reach local API on 127.0.0.1:8000.', true);
  }
});

$('btnAutofill').addEventListener('click', async () => {
  clearStatus();
  const payload = await loadAutofillPreview();
  if (!payload) {
    showStatus('Start the local API server first.', true);
    return;
  }
  const tab = await getActiveTab();
  if (!tab || !tab.id || !tab.url || !tab.url.startsWith('http')) {
    showStatus('Open an application form page first.', true);
    return;
  }
  try {
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ['content.js'] });
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: (data) => window.jobApplierAutofill(data),
      args: [payload],
    });
    const report = $('fillReport');
    report.classList.remove('hidden');
    if (result) {
      report.textContent = '';
      const filledDiv = document.createElement('div');
      if (result.filled.length) {
        const strong = document.createElement('strong');
        strong.textContent = `Filled (${result.filledCount}): `;
        filledDiv.appendChild(strong);
        filledDiv.appendChild(document.createTextNode(result.filled.join(', ')));
      } else {
        filledDiv.textContent = 'No empty matching text inputs found on this page.';
      }
      report.appendChild(filledDiv);
      if (result.skipped.length) {
        const skipDiv = document.createElement('div');
        skipDiv.style.marginTop = '6px';
        skipDiv.style.color = '#92400e';
        const strong = document.createElement('strong');
        strong.textContent = 'Review manually:';
        skipDiv.appendChild(strong);
        result.skipped.forEach((s) => {
          skipDiv.appendChild(document.createElement('br'));
          skipDiv.appendChild(document.createTextNode(`• ${s}`));
        });
        report.appendChild(skipDiv);
      }
      showStatus(`Autofilled ${result.filledCount} field(s). Please review before submitting.`);
    }
  } catch (err) {
    showStatus(`Autofill failed: ${err.message}`, true);
  }
});

(async () => {
  await checkBackend();
  await extractFromCurrentTab();
})();
