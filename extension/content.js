// Executed inside the active tab via chrome.scripting.executeScript from popup.js.
// Keeps permissions minimal (activeTab + scripting only — no blanket all_urls content script).

window.jobApplierExtract = function jobApplierExtract() {
  const url = window.location.href;
  const low = url.toLowerCase();

  let ats = 'custom';
  if (low.includes('greenhouse.io')) ats = 'greenhouse';
  else if (low.includes('lever.co')) ats = 'lever';
  else if (low.includes('ashbyhq.com')) ats = 'ashby';
  else if (low.includes('smartrecruiters.com')) ats = 'smartrecruiters';
  else if (low.includes('workable.com')) ats = 'workable';
  else if (low.includes('recruitee.com')) ats = 'recruitee';
  else if (low.includes('myworkdayjobs.com') || low.includes('workday.com')) ats = 'workday';
  else if (low.includes('icims.com')) ats = 'icims';
  else if (low.includes('linkedin.com')) ats = 'linkedin';
  else if (low.includes('indeed.')) ats = 'indeed';
  else if (low.includes('instahyre.com')) ats = 'instahyre';
  else if (low.includes('naukri.com')) ats = 'naukri';
  else if (low.includes('wellfound.com') || low.includes('angel.co')) ats = 'wellfound';
  else if (low.includes('cutshort.io')) ats = 'cutshort';

  const pickText = (selectors) => {
    for (const sel of selectors) {
      const el = document.querySelector(sel);
      if (el && el.textContent && el.textContent.trim()) {
        return el.textContent.replace(/\s+/g, ' ').trim();
      }
    }
    return '';
  };

  let title = '';
  let company = '';
  let location = '';
  let jd = '';

  if (ats === 'greenhouse') {
    title = pickText(['h1.app-title', 'h1.section-header', 'h1']);
    company = pickText(['span.company-name']) || url.split('/').filter(Boolean)[2] || '';
    location = pickText(['.location', '.job__location']);
    jd = pickText(['#content', '.job__description', 'main']);
  } else if (ats === 'lever') {
    title = pickText(['.posting-headline h2', 'h1']);
    company = (document.title.split('-')[0] || '').trim() || url.split('/').filter(Boolean)[2] || '';
    location = pickText(['.posting-categories .location', '.workplaceTypes']);
    jd = pickText(['.section-wrapper', '.content', 'main']);
  } else if (ats === 'ashby') {
    title = pickText(['h1']);
    location = pickText(['[class*="location" i]']);
    jd = pickText(['[class*="description" i]', 'main']);
  } else if (ats === 'workday') {
    title = pickText(['[data-automation-id="jobPostingHeader"]', 'h2', 'h1']);
    company = (window.location.hostname.split('.')[0] || '').trim();
    location = pickText(['[data-automation-id="locations"] dd', '[data-automation-id="locations"]']);
    jd = pickText(['[data-automation-id="jobPostingDescription"]', 'main']);
  } else if (ats === 'linkedin') {
    title = pickText([
      '.job-details-jobs-unified-top-card__job-title',
      '.jobs-unified-top-card__job-title',
      'h1',
    ]);
    company = pickText([
      '.job-details-jobs-unified-top-card__company-name',
      '.jobs-unified-top-card__company-name',
    ]);
    location = pickText([
      '.job-details-jobs-unified-top-card__bullet',
      '.jobs-unified-top-card__primary-description-container',
    ]);
    jd = pickText(['#job-details', '.jobs-description__content']);
  } else if (ats === 'indeed') {
    title = pickText(['[data-testid="jobsearch-JobInfoHeader-title"]', 'h1']);
    company = pickText(['[data-testid="inlineHeader-companyName"]', '[data-company-name="true"]']);
    location = pickText(['[data-testid="inlineHeader-companyLocation"]']);
    jd = pickText(['#jobDescriptionText']);
  } else if (ats === 'instahyre') {
    title = pickText(['.profile-info h1', 'h1', 'h2']);
    company = pickText(['.company-name', '.employer-name', '.profile-info h2']);
    location = pickText(['.job-locations', '.location', '[class*="location" i]']);
    jd = pickText(['.job-description', '.jd-section', 'main']);
  } else if (ats === 'smartrecruiters') {
    title = pickText(['h1.job-title', 'h1']);
    company = pickText(['.company-name', '[data-test="company-name"]']) || url.split('/').filter(Boolean)[2] || '';
    location = pickText(['.job-details-location', '[itemprop="jobLocation"]']);
    jd = pickText(['.job-sections', '[itemprop="description"]', 'main']);
  } else if (ats === 'workable') {
    title = pickText(['[data-ui="job-title"]', 'h1']);
    location = pickText(['[data-ui="job-location"]']);
    jd = pickText(['[data-ui="job-description"]', 'main']);
  } else if (ats === 'recruitee') {
    title = pickText(['h1']);
    company = window.location.hostname.split('.')[0] || '';
    location = pickText(['[data-testid="location"]', '[class*="location" i]']);
    jd = pickText(['[class*="description" i]', 'main']);
  } else if (ats === 'naukri') {
    title = pickText(['h1.styles_jd-header-title__rZwM1', 'h1']);
    company = pickText(['.styles_jd-header-comp-name__MvqAI a', '[class*="comp-name" i]']);
    location = pickText(['.styles_jhc__location__W_pVs', '[class*="location" i]']);
    jd = pickText(['.styles_JDC__dang-inner-html__h0K4t', '[class*="dang-inner-html" i]', 'main']);
  } else if (ats === 'wellfound') {
    title = pickText(['h1']);
    company = pickText(['h2 a', '[class*="companyName" i]']);
    location = pickText(['[class*="location" i]']);
    jd = pickText(['[class*="description" i]', 'main']);
  } else if (ats === 'cutshort') {
    title = pickText(['h1']);
    company = pickText(['[class*="company" i]']);
    location = pickText(['[class*="location" i]']);
    jd = pickText(['[class*="description" i]', 'main']);
  }

  if (!title) title = pickText(['h1']) || document.title;
  if (!company) {
    const ogSite = document.querySelector('meta[property="og:site_name"]');
    company = (ogSite && ogSite.getAttribute('content')) || '';
  }
  if (!jd) {
    const descEl = document.querySelector('main, article, [role="main"]');
    jd = descEl ? descEl.innerText.trim() : '';
  }

  return {
    ats_type: ats,
    url,
    title: title.slice(0, 180),
    company_name: company.replace(/^at\s+/i, '').slice(0, 140),
    location: location.slice(0, 140),
    jd_raw: jd.slice(0, 8000),
  };
};

window.jobApplierAutofill = function jobApplierAutofill(payload) {
  const profile = (payload && payload.profile) || {};
  const answerBank = (payload && payload.answer_bank) || [];

  const fullName = (profile.full_name || '').trim();
  const nameParts = fullName.split(/\s+/).filter(Boolean);
  const firstName = nameParts[0] || '';
  const lastName = nameParts.length > 1 ? nameParts.slice(1).join(' ') : '';

  const filled = [];
  const skipped = [];

  const getFieldLabel = (el) => {
    const bits = [];
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl && lbl.textContent) bits.push(lbl.textContent);
    }
    const parentLabel = el.closest('label');
    if (parentLabel && parentLabel.textContent) bits.push(parentLabel.textContent);
    const ariaLabel = el.getAttribute('aria-label');
    if (ariaLabel) bits.push(ariaLabel);
    const ariaBy = el.getAttribute('aria-labelledby');
    if (ariaBy) {
      ariaBy.split(/\s+/).forEach((id) => {
        const ref = document.getElementById(id);
        if (ref && ref.textContent) bits.push(ref.textContent);
      });
    }
    bits.push(
      el.getAttribute('name') || '',
      el.getAttribute('placeholder') || '',
      el.getAttribute('autocomplete') || '',
      el.getAttribute('data-automation-id') || '',
      el.id || ''
    );
    return bits.join(' ').replace(/\s+/g, ' ').trim().toLowerCase();
  };

  const setNativeValue = (el, value) => {
    const proto = el.tagName === 'TEXTAREA'
      ? window.HTMLTextAreaElement.prototype
      : el.tagName === 'SELECT'
        ? window.HTMLSelectElement.prototype
        : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
    if (setter) setter.call(el, value);
    else el.value = value;
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    el.dispatchEvent(new Event('blur', { bubbles: true }));
    el.style.outline = '2px solid #10b981';
    el.style.backgroundColor = '#f0fdf4';
  };

  const isVisible = (el) => {
    const style = window.getComputedStyle(el);
    return style.display !== 'none' && style.visibility !== 'hidden' && el.offsetParent !== null;
  };

  const rules = [
    { key: 'first_name', test: /first\s*name|given\s*name|fname|legalname.*first/, val: firstName },
    { key: 'last_name', test: /last\s*name|family\s*name|surname|lname|legalname.*last/, val: lastName },
    { key: 'full_name', test: /\bfull\s*name\b|^name\b|\byour\s*name\b/, val: fullName },
    { key: 'email', test: /e-?mail/, val: profile.email || '' },
    { key: 'phone', test: /phone|mobile|telephone|contact\s*number/, val: profile.phone || '' },
    { key: 'linkedin', test: /linkedin/, val: profile.linkedin_url || '' },
    { key: 'github', test: /github/, val: profile.github_url || '' },
    { key: 'portfolio', test: /portfolio|personal\s*site|website|blog/, val: profile.portfolio_url || profile.other_url || '' },
    { key: 'current_company', test: /current\s*company|current\s*employer|\bcompany\b|\borganization\b/, val: profile.current_company || '' },
    { key: 'current_title', test: /current\s*title|job\s*title|designation|current\s*role/, val: profile.current_title || '' },
    { key: 'location', test: /\blocation\b|\bcity\b|current\s*address|where\s*are\s*you\s*based/, val: profile.location || '' },
    { key: 'years_exp', test: /years?\s*(of)?\s*experience|total\s*experience/, val: profile.years_experience != null ? String(profile.years_experience) : '' },
    { key: 'notice_period', test: /notice\s*period|earliest\s*start|start\s*date|joining/, val: profile.notice_period || '' },
    { key: 'work_auth', test: /work\s*authorization|authorized\s*to\s*work|legally\s*authorized/, val: profile.work_authorization || '' },
    { key: 'salary', test: /salary|compensation|expected\s*ctc|\bctc\b/, val: profile.salary_min ? String(profile.salary_min) : '' },
    { key: 'summary', test: /summary|bio|about\s*yourself|cover\s*note/, val: profile.summary || '' },
  ];

  const matchAnswerBank = (label) => {
    for (const item of answerBank) {
      if (!item.answer || !item.answer.trim()) continue;
      const kws = (item.keywords_csv || '')
        .split(',')
        .map((k) => k.trim().toLowerCase())
        .filter((k) => k.length >= 3);
      if (kws.some((kw) => label.includes(kw))) {
        return { key: `answer_bank: ${item.question.slice(0, 32)}`, val: item.answer.trim() };
      }
    }
    return null;
  };

  const fields = document.querySelectorAll('input, textarea, select');
  for (const el of fields) {
    if (el.disabled || el.readOnly) continue;
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'password', 'file', 'image'].includes(type)) {
      if (type === 'file') skipped.push('Resume/file upload (attach manually)');
      continue;
    }
    if (!isVisible(el)) continue;
    if (type === 'checkbox' || type === 'radio') continue;
    if (el.value && el.value.trim().length > 0) continue; // Don't overwrite already filled fields

    const label = getFieldLabel(el);
    if (!label) continue;

    let match = null;
    for (const rule of rules) {
      if (rule.val && rule.test.test(label)) {
        match = { key: rule.key, val: rule.val };
        break;
      }
    }
    if (!match && el.tagName === 'TEXTAREA') {
      match = matchAnswerBank(label);
    }

    if (match) {
      if (el.tagName === 'SELECT') {
        const targetVal = match.val.toLowerCase();
        const opt = Array.from(el.options).find(
          (o) =>
            o.value.toLowerCase() === targetVal ||
            o.text.toLowerCase().includes(targetVal)
        );
        if (opt) {
          setNativeValue(el, opt.value);
          filled.push(match.key);
        } else {
          skipped.push(`Dropdown '${label.slice(0, 30)}' (no option matched '${match.val}')`);
        }
      } else {
        setNativeValue(el, match.val);
        filled.push(match.key);
      }
    }
  }

  return {
    filledCount: filled.length,
    filled: Array.from(new Set(filled)),
    skipped: Array.from(new Set(skipped)).slice(0, 8),
  };
};
