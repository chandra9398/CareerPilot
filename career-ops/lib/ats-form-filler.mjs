import { existsSync, readFileSync } from 'node:fs';
import { chromium } from 'playwright';
import { getCdpStatePath } from '../launch_visible_browser.mjs';
import { browserLaunchOptions } from './browser-launch.mjs';

export const SUPPORTED_ATS = new Set([
  'ashby',
  'greenhouse',
  'lever',
  'workable',
  'smartrecruiters',
]);

export function detectAtsFromUrl(url) {
  const s = String(url || '').toLowerCase();
  if (s.includes('ashbyhq.com')) return 'ashby';
  if (s.includes('greenhouse.io') || s.includes('gh_jid=')) return 'greenhouse';
  if (s.includes('lever.co')) return 'lever';
  if (s.includes('workable.com')) return 'workable';
  if (s.includes('smartrecruiters.com')) return 'smartrecruiters';
  return 'generic';
}

export function isSupportedAtsUrl(url) {
  return SUPPORTED_ATS.has(detectAtsFromUrl(url));
}

export async function openApplyBrowser({ visible = true, useCdp = true, cdpUrl = '' } = {}) {
  let targetCdp = cdpUrl;
  if (!targetCdp && useCdp) {
    const statePath = getCdpStatePath();
    if (existsSync(statePath)) {
      try {
        const parsed = JSON.parse(readFileSync(statePath, 'utf-8'));
        targetCdp = parsed.cdpUrl || '';
      } catch {
        targetCdp = '';
      }
    }
  }

  if (targetCdp) {
    try {
      const browser = await chromium.connectOverCDP(targetCdp, { timeout: 3000 });
      const context = browser.contexts()[0] || (await browser.newContext());
      return { browser, context, isCdp: true, close: async () => {} };
    } catch {
      // Fall through to fresh Playwright launch
    }
  }

  const browser = await chromium.launch(browserLaunchOptions({ headless: !visible }));
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  return {
    browser,
    context,
    isCdp: false,
    close: async () => {
      await browser.close().catch(() => {});
    },
  };
}

export async function navigateToApplicationForm(page, url, ats) {
  await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 45_000 });
  await page.waitForTimeout(1200);

  if (ats === 'ashby' && !url.endsWith('/application')) {
    const applyBtn = page.locator('a[href*="/application"], button:has-text("Apply for this job"), button:has-text("Apply")').first();
    if (await applyBtn.count().catch(() => 0)) {
      await applyBtn.click({ timeout: 5000 }).catch(() => {});
      await page.waitForTimeout(1000);
    }
  } else if (ats === 'lever' && !url.endsWith('/apply')) {
    const applyBtn = page.locator('a.postings-btn[href*="/apply"], a:has-text("Apply for this job")').first();
    if (await applyBtn.count().catch(() => 0)) {
      await applyBtn.click({ timeout: 5000 }).catch(() => {});
      await page.waitForTimeout(1000);
    }
  } else if (ats === 'workable') {
    const applyBtn = page.locator('button[data-ui="overview-apply-now"], button:has-text("Apply for this job"), a:has-text("Apply")').first();
    if (await applyBtn.count().catch(() => 0)) {
      await applyBtn.click({ timeout: 5000 }).catch(() => {});
      await page.waitForTimeout(1000);
    }
  } else if (ats === 'smartrecruiters') {
    const applyBtn = page.locator('a#st-apply, button:has-text("I\'m interested"), a:has-text("Apply")').first();
    if (await applyBtn.count().catch(() => 0)) {
      await applyBtn.click({ timeout: 5000 }).catch(() => {});
      await page.waitForTimeout(1200);
    }
  } else if (ats === 'generic') {
    const formCount = await page.locator('form input:not([type="hidden"]), form textarea').count().catch(() => 0);
    if (formCount < 2) {
      const applyBtn = page.locator('a:has-text("Apply Now"), button:has-text("Apply Now"), a:has-text("Apply for this job"), button:has-text("Apply")').first();
      if (await applyBtn.count().catch(() => 0)) {
        await applyBtn.click({ timeout: 5000 }).catch(() => {});
        await page.waitForTimeout(1200);
      }
    }
  }
}

export async function inspectFormFields(page) {
  return page.evaluate(() => {
    const isVisible = (el) => {
      if (!el) return false;
      const style = window.getComputedStyle(el);
      if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    };

    const getOptionLabel = (el) => {
      if (el.id) {
        const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (lbl?.innerText?.trim()) return lbl.innerText.trim();
      }
      const parentLabel = el.closest('label');
      if (parentLabel?.innerText?.trim()) return parentLabel.innerText.trim();
      return el.getAttribute('aria-label') || el.value || '';
    };

    const getLabel = (el) => {
      const t = (el.getAttribute('type') || '').toLowerCase();
      if (t === 'radio' || t === 'checkbox') {
        const qContainer = el.closest('li.application-question, li[class*="question"], fieldset, [class*="question"]');
        const qHead = qContainer?.querySelector('.application-label, .text, legend, h3, h4, .label');
        const qTxt = qHead?.innerText?.replace(/\s+/g, ' ').trim() || '';
        const optTxt = getOptionLabel(el).replace(/\s+/g, ' ').trim();
        if (qTxt && optTxt && qTxt !== optTxt) return qTxt;
        if (optTxt) return optTxt;
      }
      if (el.id) {
        const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (lbl?.innerText?.trim()) return lbl.innerText.trim();
      }
      const aria = el.getAttribute('aria-label') || '';
      if (aria.trim()) return aria.trim();
      const labelledBy = el.getAttribute('aria-labelledby');
      if (labelledBy) {
        const ref = document.getElementById(labelledBy);
        if (ref?.innerText?.trim()) return ref.innerText.trim();
      }
      const qBox = el.closest('li.application-question, li[class*="question"], [class*="question"], fieldset, [class*="form-group"], [class*="field"]');
      if (qBox) {
        const qHead = qBox.querySelector('.application-label, legend, .question-text, .label, label, h3, h4');
        const txt = qHead?.innerText?.replace(/\s+/g, ' ').trim() || '';
        if (txt && txt.length < 240 && !/^(type your response|attach)$/i.test(txt)) return txt;
      }
      const parentLabel = el.closest('label');
      if (parentLabel?.innerText?.trim()) {
        const cloned = parentLabel.cloneNode(true);
        cloned.querySelectorAll('input, select, textarea').forEach((n) => n.remove());
        const txt = cloned.innerText?.replace(/\s+/g, ' ').trim() || '';
        if (txt && !/^(type your response|attach)$/i.test(txt)) return txt;
      }
      const container = el.closest('div, fieldset, li, section');
      if (container) {
        const q = container.querySelector('label, legend, span, p, h3, h4');
        const txt = q?.innerText?.replace(/\s+/g, ' ').trim() || '';
        if (txt && txt.length < 240 && !/^(type your response|attach)$/i.test(txt)) return txt;
      }
      return el.getAttribute('placeholder') || el.getAttribute('name') || el.id || '';
    };

    const fields = [];
    const controls = Array.from(document.querySelectorAll('input, textarea, select'));
    controls.forEach((el, index) => {
      const type = (el.getAttribute('type') || el.tagName.toLowerCase()).toLowerCase();
      if (['hidden', 'submit', 'button', 'reset', 'image', 'password'].includes(type)) return;
      if (el.id?.startsWith('iti-') || el.classList?.contains('iti__search-input')) return;
      if (type !== 'file' && !isVisible(el)) return;

      const label = getLabel(el).replace(/\s+/g, ' ').trim();
      const optionLabel = (type === 'radio' || type === 'checkbox')
        ? getOptionLabel(el).replace(/\s+/g, ' ').trim()
        : '';
      const name = el.getAttribute('name') || '';
      const id = el.id || '';
      const required = el.required || el.getAttribute('aria-required') === 'true' || /\*|✱/.test(label);
      const role = el.getAttribute('role') || '';
      const options = el.tagName.toLowerCase() === 'select'
        ? Array.from(el.options).map((o) => ({ value: o.value, text: o.text.trim() })).filter((o) => o.text)
        : [];
      let currentValue = '';
      if (type === 'checkbox' || type === 'radio') {
        currentValue = Boolean(el.checked);
      } else if (role === 'combobox') {
        const ctrl = el.closest('[class*="control"], [class*="select"], .select__control');
        const single = ctrl?.querySelector('[class*="single-value"], [class*="singleValue"]');
        currentValue = (single?.textContent || el.value || '').trim();
      } else {
        currentValue = el.value || '';
      }

      fields.push({
        index,
        tag: el.tagName.toLowerCase(),
        type,
        role,
        id,
        name,
        label,
        optionLabel,
        placeholder: el.getAttribute('placeholder') || '',
        required,
        currentValue,
        options,
      });
    });

    const buttons = Array.from(document.querySelectorAll('button, input[type="submit"]'))
      .filter((b) => isVisible(b))
      .map((b) => ({
        text: (b.innerText || b.value || b.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim(),
        type: b.getAttribute('type') || '',
      }))
      .filter((b) => b.text);

    return { url: window.location.href, title: document.title, fields, buttons };
  });
}

export function matchAnswerForField(field, profile, { franceOnly = false } = {}) {
  const key = `${field.label} ${field.name} ${field.id} ${field.placeholder}`.toLowerCase();
  const labelOnly = String(field.label || '').replace(/[\*✱]+/g, '').trim().toLowerCase();

  if (field.type === 'file') {
    if (/cover[_\s-]*letter/i.test(key)) {
      return profile.coverLetterPath ? { kind: 'file', value: profile.coverLetterPath } : null;
    }
    if (/photo|photograph|picture|avatar|selfie/i.test(key)) {
      return profile.photoPath ? { kind: 'file', value: profile.photoPath } : null;
    }
    if (/id[_\s-]*proof|passport|aadhaar|pan\s*card/i.test(key)) {
      return profile.idProofPath ? { kind: 'file', value: profile.idProofPath } : null;
    }
    if (/resume|cv|curriculum|upload|attach/i.test(key) || !/cover|photo|id[_\s-]*proof/i.test(key)) {
      return profile.resumePath ? { kind: 'file', value: profile.resumePath } : null;
    }
    return null;
  }
  if (/resume|cv|curriculum/i.test(key) && field.type !== 'text' && field.type !== 'url') {
    return profile.resumePath ? { kind: 'file', value: profile.resumePath } : null;
  }

  // Match saved answers carefully without allowing short option labels ("No") to match ("Notice Period")
  if (labelOnly.length >= 4 && !/^(yes|no|male|female|others?|n\/?a|not applicable)$/i.test(labelOnly)) {
    for (const [savedQ, savedVal] of Object.entries(profile.customAnswers || {})) {
      const qNorm = savedQ.toLowerCase().trim();
      if (qNorm.length >= 4 && (labelOnly === qNorm || labelOnly.includes(qNorm) || (labelOnly.length >= 6 && qNorm.includes(labelOnly)))) {
        const raw = String(savedVal);
        if ((field.type === 'number' || /\bin\s*days\b/i.test(labelOnly)) && /\d+/.test(raw) && !/^\d+(\.\d+)?$/.test(raw.trim())) {
          return { kind: 'text', value: raw.match(/\d+(\.\d+)?/)[0] };
        }
        return { kind: 'text', value: raw };
      }
    }
  }

  if (/\bmiddle\s*name\b/.test(key)) {
    return profile.middleName ? { kind: 'text', value: profile.middleName } : null;
  }
  if (/\bfirst\s*name\b|\bgiven\s*name\b|\bprénom\b/.test(key)) {
    return profile.firstName ? { kind: 'text', value: profile.firstName } : null;
  }
  if (/\blast\s*name\b|\bfamily\s*name\b|\bsurname\b|\bnom\b/.test(key) && !/\bcompany\b|\bfull\b/.test(key)) {
    return profile.lastName ? { kind: 'text', value: profile.lastName } : null;
  }
  if (/\bfull\s*name\b|\byour\s*name\b|\bname\b/.test(key) && !/\bcompany\b|\buser\b|\blast\b|\bfirst\b|\bmiddle\b/.test(key)) {
    return profile.fullName ? { kind: 'text', value: profile.fullName } : null;
  }
  if (/\balternate\s*e-?mail\b|\bsecondary\s*e-?mail\b/.test(key)) {
    return (profile.alternateEmail || profile.email) ? { kind: 'text', value: profile.alternateEmail || profile.email } : null;
  }
  if (/\bemail\b|\be-mail\b|\bcourriel\b/.test(key)) {
    return profile.email ? { kind: 'text', value: profile.email } : null;
  }
  if (/\balternate\s*(phone|mobile)\b|\bsecondary\s*(phone|mobile)\b/.test(key)) {
    return (profile.alternatePhone || profile.phone) ? { kind: 'text', value: profile.alternatePhone || profile.phone } : null;
  }
  if (/\bphone\b|\bmobile\b|\btéléphone\b|\btel\b/.test(key)) {
    return profile.phone ? { kind: 'text', value: profile.phone } : null;
  }
  if (/\bdate\s*of\s*birth\b|\bbirth\s*date\b|\bdob\b/.test(key)) {
    return profile.dob ? { kind: 'text', value: String(profile.dob) } : null;
  }
  if (/\bgender\b|\bsex\b/.test(key)) {
    return profile.gender ? { kind: 'text', value: String(profile.gender) } : null;
  }
  if (/\blinkedin\b/.test(key)) {
    return profile.linkedin ? { kind: 'text', value: profile.linkedin } : null;
  }
  if (/\bgithub\b/.test(key)) {
    return (profile.github || profile.githubRepo) ? { kind: 'text', value: profile.github || profile.githubRepo } : null;
  }
  if (/\bportfolio\b|\bwebsite\b|\bpersonal\s*url\b/.test(key)) {
    return (profile.portfolio || profile.portfolioUrl || profile.personalWebsite || profile.github)
      ? { kind: 'text', value: profile.portfolio || profile.portfolioUrl || profile.personalWebsite || profile.github }
      : null;
  }
  if (/\bcity\b|\bville\b/.test(key)) {
    return profile.city ? { kind: 'text', value: profile.city } : (franceOnly ? { kind: 'text', value: 'Paris' } : null);
  }
  if (/\bcountry\b|\bpays\b/.test(key)) {
    return profile.country ? { kind: 'text', value: profile.country } : (franceOnly ? { kind: 'text', value: 'France' } : null);
  }
  if (/\bpermanent\s*address\b/.test(key)) {
    return (profile.permanentAddress || profile.currentAddress || profile.location)
      ? { kind: 'text', value: profile.permanentAddress || profile.currentAddress || profile.location }
      : null;
  }
  if (/\bcurrent\s*address\b|\bstreet\b|\baddress\b/.test(key)) {
    return (profile.currentAddress || profile.permanentAddress || profile.location)
      ? { kind: 'text', value: profile.currentAddress || profile.permanentAddress || profile.location }
      : null;
  }
  if (/\blocation\b|\bwhere are you based\b/.test(key)) {
    if (franceOnly) return { kind: 'text', value: profile.location || 'Paris, France' };
    return (profile.location || profile.currentJobLocation || profile.city)
      ? { kind: 'text', value: profile.location || profile.currentJobLocation || profile.city }
      : null;
  }
  if (/\bprevious\s*company\b/.test(key)) {
    return profile.previousCompany ? { kind: 'text', value: profile.previousCompany } : null;
  }
  if (/\bcurrent\s*company\b|\bemployer\b/.test(key)) {
    return profile.currentCompany ? { kind: 'text', value: profile.currentCompany } : null;
  }
  if (/\bcurrent\s*(job\s*)?title\b|\bcurrent\s*role\b/.test(key)) {
    return (profile.currentTitle || profile.preferredRole) ? { kind: 'text', value: profile.currentTitle || profile.preferredRole } : null;
  }
  if (/\buniversity\b|\bcollege\b|\bschool\b|\binstitution\b/.test(key)) {
    return profile.college ? { kind: 'text', value: profile.college } : null;
  }
  if (/\bdegree\b|\bqualification\b/.test(key)) {
    return (profile.degree || profile.highestQualification) ? { kind: 'text', value: profile.degree || profile.highestQualification } : null;
  }
  if (/\bmajor\b|\bspecialization\b|\bfield of study\b/.test(key)) {
    return profile.specialization ? { kind: 'text', value: profile.specialization } : null;
  }
  if (/\bgpa\b|\bcgpa\b|\bpercentage\b/.test(key)) {
    return profile.cgpa ? { kind: 'text', value: String(profile.cgpa) } : null;
  }
  if (/\bgraduation\b|\byear of passing\b/.test(key)) {
    return profile.yearOfPassing ? { kind: 'text', value: String(profile.yearOfPassing) } : null;
  }
  if (/\brelocate\b|\brelocation\b/.test(key)) {
    return profile.willingToRelocate ? { kind: 'text', value: String(profile.willingToRelocate) } : null;
  }
  if (/\bstate\b|\bprovince\b/.test(key)) {
    return profile.state ? { kind: 'text', value: profile.state } : null;
  }
  if (/\bpin\s*code\b|\bzip\b|\bpostal\b/.test(key)) {
    return profile.pinCode ? { kind: 'text', value: String(profile.pinCode) } : null;
  }
  if (/\bnationality\b|\bcitizenship\b/.test(key)) {
    return profile.nationality ? { kind: 'text', value: profile.nationality } : null;
  }
  if (/\b(current|present|existing|last|drawn)\b.*\b(ctc|salary|comp|compensation|pay|package|remuneration|earnings)\b|\bcurrent\s*annual\b/.test(key)) {
    const cur = profile.currentCtc;
    return cur ? { kind: 'text', value: String(cur) } : null;
  }
  if (/\b(expected|desired|target|asking|anticipated|min(?:imum)?|max(?:imum)?)\b.*\b(ctc|salary|comp|compensation|pay|package|remuneration)\b|\bsalary\b|\bcompensation\b|\bsalaire\b|\bexpected\s*ctc\b/.test(key)) {
    const sal = profile.expectedCtc || profile.salaryExpectation || profile.minExpectedSalary;
    return sal ? { kind: 'text', value: String(sal) } : null;
  }
  if (/\bnotice\b|\bserving\b|\bjoining\s*(time|period|days)\b|\bhow\s*soon\b|\bearliest\s*start\b|\bpréavis\b|\bwhen can you start\b|\bavailability\b/.test(key)) {
    if (!profile.noticePeriod) return null;
    const raw = String(profile.noticePeriod);
    if ((field.type === 'number' || /\bin\s*days\b|\bdays\b/i.test(labelOnly)) && /\d+/.test(raw)) {
      return { kind: 'text', value: raw.match(/\d+/)[0] };
    }
    return { kind: 'text', value: raw };
  }
  if (/\bwork\s*mode\b|\bremote\s*preference\b/.test(key)) {
    const wm = profile.preferredWorkMode || profile.workModePreference;
    return wm ? { kind: 'text', value: String(wm) } : null;
  }
  if (/\bemployment\s*type\b/.test(key)) {
    const et = profile.preferredEmploymentType || profile.employmentType;
    return et ? { kind: 'text', value: String(et) } : null;
  }
  if (/\b(total|overall|relevant|how\s*many\s*years?|years?\s*of)\b.*\b(experience|exp|yrs)\b|\bwork\s*experience\b/.test(key)) {
    const exp = profile.relevantExperience || profile.totalExperience || profile.yearsExperience;
    if (!exp) return null;
    const raw = String(exp);
    if (field.type === 'number' && /\d+/.test(raw)) {
      return { kind: 'text', value: raw.match(/\d+/)[0] };
    }
    return { kind: 'text', value: raw };
  }
  if (/\b(how did you hear|how did you find|get to know about|where did you see|referral|source)\b/.test(key)) {
    return { kind: 'text', value: 'LinkedIn' };
  }
  if (/\b(pending\s*offers?|any\s*other\s*offers?)\b/.test(key)) {
    return profile.pendingOffers ? { kind: 'text', value: String(profile.pendingOffers) } : null;
  }
  if (/\b(work\s*in\s*shifts?|shift\s*flexibility)\b/.test(key)) {
    return profile.willingShifts ? { kind: 'text', value: String(profile.willingShifts) } : null;
  }
  if (/\b(work\s*weekends?|weekend\s*availability)\b/.test(key)) {
    return profile.willingWeekends ? { kind: 'text', value: String(profile.willingWeekends) } : null;
  }
  if (/\bbacklogs?\b/.test(key)) {
    return profile.backlogs ? { kind: 'text', value: String(profile.backlogs) } : null;
  }
  if (/\b12th\s*board\b|\b12th\s*percentage\b|\bhsc\b/.test(key)) {
    const v = /board/.test(key) ? profile.board12 : profile.pct12;
    return v ? { kind: 'text', value: String(v) } : null;
  }
  if (/\b10th\s*board\b|\b10th\s*percentage\b|\bssc\b/.test(key)) {
    const v = /board/.test(key) ? profile.board10 : profile.pct10;
    return v ? { kind: 'text', value: String(v) } : null;
  }
  if (/\bcertificat(e|ion)\b/.test(key)) {
    const v = /provider/.test(key) ? profile.certProvider : (/url|link/.test(key) ? profile.certUrl : profile.certName);
    return v ? { kind: 'text', value: String(v) } : null;
  }
  if (/\blanguages?\b/.test(key) && Array.isArray(profile.languagesKnown) && profile.languagesKnown.length) {
    return { kind: 'text', value: profile.languagesKnown.join(', ') };
  }
  if (/\b(skills?|technologies|tech\s*stack)\b/.test(key) && Array.isArray(profile.primarySkills) && profile.primarySkills.length) {
    return { kind: 'text', value: [...profile.primarySkills, ...(profile.secondarySkills || [])].slice(0, 8).join(', ') };
  }
  if (/\b(cover\s*note|career\s*objective|summary|about\s*yourself|additional\s*(info|comments|notes)|anything else)\b/.test(key)) {
    const txt = profile.careerObjective || profile.additionalComments;
    return txt ? { kind: 'text', value: String(txt) } : null;
  }
  if ((field.type === 'checkbox' || field.type === 'radio' || field.role === 'combobox') && /\b(confirm|privacy|agree|consent|authorize|acknowledge|terms)\b/.test(key) && !/\blegally\s+authorized\b|\bwork\s+authorization\b/.test(key)) {
    if (profile.agreePrivacy !== false && profile.confirmAccurate !== false) {
      return { kind: 'text', value: 'Yes' };
    }
  }
  if (/\bauthorized to work\b|\bwork authorization\b|\blegally authorized\b|\bautorisé\b/.test(key)) {
    const auth = franceOnly
      ? profile.workAuthorization?.france
      : (profile.workAuthorization?.default || profile.workAuthorization?.india);
    if (auth !== undefined) return { kind: 'text', value: String(auth) };
  }
  if (/\bsponsorship\b|\bvisa\b|\bparrainage\b/.test(key)) {
    const sponsor = franceOnly
      ? profile.workAuthorization?.franceSponsorship
      : profile.workAuthorization?.sponsorship;
    if (sponsor !== undefined) return { kind: 'text', value: String(sponsor) };
  }

  // Fuzzy word-relevance fallback across profile lexicon
  const words = new Set(labelOnly.split(/[^a-z0-9]+/).filter((w) => w.length >= 2));
  if (words.size > 0 && !/^(yes|no|male|female|others?|type your response)$/i.test(labelOnly)) {
    const lexicon = [
      { key: 'currentCtc', tokens: ['current', 'present', 'existing', 'ctc', 'salary', 'compensation', 'pay', 'package', 'remuneration'], avoid: ['expected', 'desired', 'target'] },
      { key: 'expectedCtc', tokens: ['expected', 'desired', 'target', 'asking', 'ctc', 'salary', 'compensation', 'pay', 'package'], avoid: ['current', 'present'] },
      { key: 'totalExperience', tokens: ['total', 'overall', 'relevant', 'work', 'years', 'experience', 'exp'], avoid: [] },
      { key: 'noticePeriod', tokens: ['notice', 'period', 'days', 'joining', 'soon', 'earliest', 'availability'], avoid: [] },
      { key: 'currentCompany', tokens: ['current', 'recent', 'present', 'company', 'employer', 'organization', 'firm'], avoid: ['previous', 'former'] },
      { key: 'previousCompany', tokens: ['previous', 'past', 'former', 'last', 'company', 'employer'], avoid: ['current', 'present'] },
      { key: 'currentTitle', tokens: ['current', 'recent', 'job', 'title', 'role', 'designation', 'position'], avoid: [] },
      { key: 'college', tokens: ['college', 'university', 'institute', 'school', 'campus'], avoid: [] },
      { key: 'degree', tokens: ['highest', 'qualification', 'degree', 'education'], avoid: [] },
      { key: 'specialization', tokens: ['specialization', 'branch', 'stream', 'major', 'discipline'], avoid: [] },
      { key: 'cgpa', tokens: ['cgpa', 'gpa', 'percentage', 'marks', 'score', 'grade'], avoid: [] },
      { key: 'yearOfPassing', tokens: ['year', 'passing', 'graduation', 'graduated', 'batch'], avoid: [] },
      { key: 'willingToRelocate', tokens: ['willing', 'relocate', 'relocation', 'move'], avoid: [] },
      { key: 'city', tokens: ['city', 'town', 'current', 'location'], avoid: ['company'] },
      { key: 'state', tokens: ['state', 'province', 'region'], avoid: [] },
      { key: 'country', tokens: ['country', 'nation'], avoid: [] },
      { key: 'pinCode', tokens: ['pin', 'pincode', 'postal', 'zip', 'code'], avoid: [] },
      { key: 'nationality', tokens: ['nationality', 'citizenship'], avoid: [] },
      { key: 'gender', tokens: ['gender', 'sex', 'pronouns'], avoid: [] },
    ];
    let best = null;
    for (const item of lexicon) {
      const val = profile[item.key];
      if (val === undefined || val === null || String(val).trim() === '') continue;
      if (item.avoid.some((a) => words.has(a))) continue;
      const hits = item.tokens.filter((t) => words.has(t)).length;
      const strongSingle = words.has('ctc') || words.has('cgpa') || words.has('pincode') || words.has('nationality') || words.has('gender');
      if (hits >= 2 || (hits >= 1 && strongSingle)) {
        if (!best || hits > best.hits) best = { hits, value: String(val) };
      }
    }
    if (best) return { kind: 'text', value: best.value };
  }
  return null;
}

export async function applyValueToField(page, field, value, ats) {
  const selector = selectorForField(field);
  const loc = selector ? page.locator(selector).first() : page.locator('input, textarea, select').nth(field.index);

  if (field.type === 'file') {
    await loc.setInputFiles(value);
    await loc.dispatchEvent('input').catch(() => {});
    await loc.dispatchEvent('change').catch(() => {});
    await page.waitForTimeout(600);
    return true;
  }

  if (field.tag === 'select') {
    const strVal = String(value).toLowerCase();
    const match = field.options.find((o) => o.text.toLowerCase() === strVal || o.value.toLowerCase() === strVal)
      || field.options.find((o) => o.text.toLowerCase().includes(strVal));
    if (match) {
      await loc.selectOption(match.value);
      return true;
    }
    return false;
  }

  if (field.type === 'checkbox' || field.type === 'radio') {
    if (field.type === 'radio' && field.optionLabel) {
      const optL = field.optionLabel.toLowerCase().trim();
      const valL = String(value).toLowerCase().trim();
      const matched = optL === valL || optL.includes(valL) || (valL.includes(optL) && optL.length >= 2);
      if (matched && !field.currentValue) {
        await loc.check({ force: true }).catch(() => loc.click({ force: true }));
        return true;
      }
      return false;
    }
    const truthy = ['yes', 'true', '1', 'oui'].includes(String(value).toLowerCase());
    if (truthy && !field.currentValue) {
      await loc.check({ force: true }).catch(() => loc.click({ force: true }));
      return true;
    }
    return false;
  }

  if (field.role === 'combobox') {
    await loc.scrollIntoViewIfNeeded().catch(() => {});
    await loc.click({ force: true, timeout: 3000 });
    await page.waitForTimeout(250);
    const strVal = String(value).trim().toLowerCase();

    const optLocator = page.locator('[role="listbox"] [role="option"], [class*="menu"] [role="option"], [class*="select__option"]');
    const count = await optLocator.count().catch(() => 0);
    if (count > 0) {
      const texts = [];
      for (let i = 0; i < Math.min(count, 60); i++) {
        const t = ((await optLocator.nth(i).textContent().catch(() => '')) || '').replace(/\s+/g, ' ').trim();
        texts.push(t);
      }
      let idx = texts.findIndex((t) => t.toLowerCase() === strVal);
      if (idx < 0) idx = texts.findIndex((t) => t.toLowerCase().includes(strVal));
      if (idx < 0 && strVal === 'yes') {
        idx = texts.findIndex((t) => /^(yes|i agree|agree|confirm|accept|true)$/i.test(t) || /\b(agree|confirm|acknowledge|yes)\b/i.test(t));
      }
      if (idx < 0 && strVal === 'n/a') {
        idx = texts.findIndex((t) => /^(n\/?a|na|not applicable|prefer not|decline|none|other)$/i.test(t) || /not applicable|prefer not|decline/i.test(t));
      }
      if (idx >= 0) {
        await optLocator.nth(idx).click({ timeout: 3000 });
        await page.waitForTimeout(150);
        return true;
      }
      await page.keyboard.press('Escape').catch(() => {});
      return false;
    }

    await loc.fill('');
    await loc.pressSequentially(String(value), { delay: 30 });
    await page.waitForTimeout(350);
    await page.keyboard.press('Enter');
    return true;
  }

  if (ats === 'workable') {
    await loc.click({ timeout: 3000 });
    await loc.fill(String(value));
    await loc.dispatchEvent('input');
    await loc.dispatchEvent('change');
    return true;
  }

  await loc.fill(String(value));
  return true;
}

export async function fillFormFields(page, profile, { ats = 'generic', franceOnly = false } = {}) {
  const snapshot = await inspectFormFields(page);
  const filled = [];
  const unanswered = [];
  const skipped = [];
  const handledRadioNames = new Set(
    snapshot.fields.filter((f) => f.type === 'radio' && f.currentValue && f.name).map((f) => f.name),
  );
  const radioGroups = new Map();
  for (const f of snapshot.fields) {
    if (f.type === 'radio' && f.name) {
      if (!radioGroups.has(f.name)) radioGroups.set(f.name, []);
      radioGroups.get(f.name).push(f);
    }
  }

  for (const field of snapshot.fields) {
    if (ats === 'lever' && field.type === 'checkbox') {
      skipped.push({ field, reason: 'Lever checkbox left for manual completion (hCaptcha guard)' });
      continue;
    }
    if (field.type === 'radio' && field.name) {
      if (handledRadioNames.has(field.name)) continue;
      const match = matchAnswerForField(field, profile, { franceOnly });
      if (match && field.optionLabel) {
        const optL = field.optionLabel.toLowerCase().trim();
        const valL = String(match.value).toLowerCase().trim();
        const isOptMatch = optL === valL || optL.includes(valL) || (valL.includes(optL) && optL.length >= 2);
        if (!isOptMatch) {
          const group = radioGroups.get(field.name) || [];
          const isLastInGroup = group[group.length - 1] === field;
          if (isLastInGroup && field.required && !handledRadioNames.has(field.name)) {
            unanswered.push(group[0]);
          }
          continue;
        }
      } else if (!match) {
        const group = radioGroups.get(field.name) || [];
        if (group[0] === field && field.required) unanswered.push(field);
        continue;
      }
    }
    if (field.currentValue && field.type !== 'file') continue;

    const match = matchAnswerForField(field, profile, { franceOnly });
    if (!match) {
      if (field.required || field.tag === 'textarea' || field.tag === 'select') {
        unanswered.push(field);
      }
      continue;
    }

    try {
      const ok = await applyValueToField(page, field, match.value, ats);
      if (ok) {
        if (field.type === 'radio' && field.name) handledRadioNames.add(field.name);
        filled.push({ label: field.label, value: field.type === 'file' ? '[resume file]' : match.value });
      } else {
        unanswered.push(field);
      }
    } catch {
      unanswered.push(field);
    }
  }

  return {
    url: snapshot.url,
    title: snapshot.title,
    filled,
    unanswered,
    skipped,
    buttons: snapshot.buttons,
  };
}

function selectorForField(field) {
  if (field.id) return `#${field.id.replace(/([^\w-])/g, '\\$1')}`;
  if (field.name && field.type !== 'radio' && field.type !== 'checkbox') {
    return `${field.tag}[name="${field.name.replace(/"/g, '\\"')}"]`;
  }
  return null;
}

async function isFieldPopulated(page, field) {
  if (field.type === 'radio' && field.name) {
    return page.evaluate((nm) => {
      return Array.from(document.querySelectorAll(`input[type="radio"][name="${CSS.escape(nm)}"]`)).some((r) => r.checked);
    }, field.name).catch(() => false);
  }
  const sel = selectorForField(field);
  const loc = sel ? page.locator(sel).first() : page.locator('input, textarea, select').nth(field.index);
  return loc.evaluate((el) => {
    const t = (el.getAttribute('type') || el.tagName.toLowerCase()).toLowerCase();
    if (t === 'checkbox' || t === 'radio') return Boolean(el.checked);
    if (t === 'file') return Boolean(el.files && el.files.length > 0);
    if (el.getAttribute('role') === 'combobox') {
      const ctrl = el.closest('[class*="control"], [class*="select"], .select__control');
      const single = ctrl?.querySelector('[class*="single-value"], [class*="singleValue"]');
      if (single?.textContent?.trim()) return true;
    }
    return String(el.value || '').trim().length > 0;
  }).catch(() => false);
}

export async function bringPageToFront(page) {
  try {
    await page.bringToFront();
    const client = await page.context().newCDPSession(page);
    await client.send('Page.bringToFront').catch(() => {});
    const { targetInfo } = await client.send('Target.getTargetInfo').catch(() => ({}));
    if (targetInfo?.targetId) {
      const { windowId, bounds } = await client.send('Browser.getWindowForTarget', { targetId: targetInfo.targetId }).catch(() => ({}));
      if (windowId && bounds?.windowState === 'minimized') {
        await client.send('Browser.setWindowBounds', { windowId, bounds: { windowState: 'normal' } }).catch(() => {});
      }
    }
    await client.detach().catch(() => {});
  } catch {
    // Ignore bringToFront failure
  }
}

async function setApplyToast(page, message) {
  await page.evaluate((msg) => {
    let el = document.getElementById('careerops-apply-toast');
    if (!msg) {
      if (el) el.remove();
      return;
    }
    if (!el) {
      el = document.createElement('div');
      el.id = 'careerops-apply-toast';
      Object.assign(el.style, {
        position: 'fixed',
        top: '14px',
        right: '14px',
        zIndex: '2147483647',
        maxWidth: '380px',
        padding: '12px 15px',
        borderRadius: '10px',
        background: 'linear-gradient(135deg, #1e293b 0%, #312e81 100%)',
        color: '#f8fafc',
        fontFamily: '-apple-system, BlinkMacSystemFont, Segoe UI, sans-serif',
        fontSize: '13px',
        fontWeight: '600',
        boxShadow: '0 10px 25px rgba(15,23,42,0.35)',
        border: '1px solid #60a5fa',
        pointerEvents: 'none',
      });
      document.body.appendChild(el);
    }
    el.textContent = msg;
  }, message).catch(() => {});
}

export async function waitForUnansweredAndFillNA(
  page,
  unanswered,
  { ats = 'generic', waitSeconds = 30, pollMs = 1000, fallbackText = 'N/A', profile = {} } = {},
) {
  const targets = (unanswered || []).filter((f) => f && f.type !== 'file' && f.type !== 'password');
  if (targets.length === 0) {
    return { userFilled: [], naFilled: [], remaining: [] };
  }

  let pending = [...targets];
  const userFilled = [];
  const totalWaitMs = Math.max(0, Number(waitSeconds) || 0) * 1000;
  const deadline = Date.now() + totalWaitMs;

  while (pending.length > 0 && Date.now() < deadline) {
    const secsLeft = Math.max(1, Math.ceil((deadline - Date.now()) / 1000));
    await setApplyToast(
      page,
      `Auto-Apply: ${pending.length} field(s) missing from profile. Fill now or "${fallbackText}" auto-fills in ${secsLeft}s`,
    );
    const nextPending = [];
    for (const f of pending) {
      if (await isFieldPopulated(page, f)) {
        userFilled.push({ label: f.label, source: 'user' });
      } else {
        nextPending.push(f);
      }
    }
    pending = nextPending;
    if (pending.length === 0) break;
    await page.waitForTimeout(Math.min(pollMs, Math.max(50, deadline - Date.now())));
  }

  // Final check before applying N/A fallback
  const stillEmpty = [];
  for (const f of pending) {
    if (await isFieldPopulated(page, f)) {
      userFilled.push({ label: f.label, source: 'user' });
    } else {
      stillEmpty.push(f);
    }
  }

  const naFilled = [];
  const remaining = [];

  for (const field of stillEmpty) {
    let fallbackVal = fallbackText;
    if (field.type === 'number') {
      fallbackVal = '0';
    } else if (field.type === 'tel') {
      fallbackVal = profile.phone || '0000000000';
    } else if (field.type === 'email') {
      fallbackVal = profile.email || 'na@example.com';
    } else if (field.type === 'url') {
      fallbackVal = profile.linkedin || profile.github || 'https://na.example.com';
    } else if (field.type === 'checkbox' || field.type === 'radio') {
      if (field.required) {
        fallbackVal = 'Yes';
      } else {
        remaining.push(field);
        continue;
      }
    } else if (field.tag === 'select') {
      const naOpt = (field.options || []).find((o) =>
        /^(n\/?a|na|not applicable|prefer not|decline|none|other)$/i.test(o.text.trim()),
      ) || (field.options || []).find((o) => /not applicable|prefer not|n\/a/i.test(o.text));
      if (naOpt) {
        fallbackVal = naOpt.text;
      } else if (field.required) {
        const validOpt = (field.options || []).find((o) => o.value && !/^(select|choose|--)/i.test(o.text.trim()));
        if (validOpt) fallbackVal = validOpt.text;
      } else {
        remaining.push(field);
        continue;
      }
    } else if (field.role === 'combobox') {
      const ok = await applyValueToField(page, field, fallbackText, ats);
      if (ok) {
        naFilled.push({ label: field.label, value: fallbackText });
        continue;
      }
      if (field.required) {
        const sel = selectorForField(field);
        const loc = sel ? page.locator(sel).first() : null;
        if (loc) {
          await loc.click({ force: true, timeout: 3000 }).catch(() => {});
          await page.waitForTimeout(200);
          const firstOpt = page.locator('[role="listbox"] [role="option"], [class*="menu"] [role="option"], [class*="select__option"]').first();
          const optText = ((await firstOpt.textContent().catch(() => '')) || '').trim();
          if (optText && !/^(select|choose|--)/i.test(optText)) {
            await firstOpt.click({ timeout: 3000 }).catch(() => {});
            naFilled.push({ label: field.label, value: optText });
            continue;
          }
          await page.keyboard.press('Escape').catch(() => {});
        }
      }
      remaining.push(field);
      continue;
    }

    try {
      const ok = await applyValueToField(page, field, fallbackVal, ats);
      if (ok) {
        naFilled.push({ label: field.label, value: fallbackVal });
      } else {
        remaining.push(field);
      }
    } catch {
      remaining.push(field);
    }
  }

  if (naFilled.length > 0) {
    await setApplyToast(page, `Auto-Apply: Auto-filled ${naFilled.length} remaining field(s) with ${fallbackText}.`);
    await page.waitForTimeout(800);
  }
  await setApplyToast(page, '');

  return { userFilled, naFilled, remaining };
}

export async function findSubmitButton(page) {
  const candidates = [
    'button[type="submit"]',
    'input[type="submit"]',
    'button:has-text("Submit application")',
    'button:has-text("Submit Application")',
    'button:has-text("Submit")',
    'button:has-text("Send application")',
    'button:has-text("Apply")',
  ];
  for (const sel of candidates) {
    const btn = page.locator(sel).first();
    if ((await btn.count().catch(() => 0)) > 0 && (await btn.isVisible().catch(() => false))) {
      return btn;
    }
  }
  return null;
}

export async function detectFormErrors(page) {
  return page.evaluate(() => {
    const selectors = [
      '[role="alert"]',
      '[aria-invalid="true"]',
      '.error',
      '.field-error',
      '.error-message',
      '[class*="error" i]',
    ];
    const msgs = new Set();
    for (const sel of selectors) {
      for (const el of document.querySelectorAll(sel)) {
        const text = (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
        if (text && text.length < 300) msgs.add(text);
      }
    }
    return [...msgs];
  });
}
