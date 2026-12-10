import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { getCareerOpsRoot, getProfilePath } from '../path-resolver.mjs';
import { loadYaml } from './yaml-document.mjs';

const CODE_ROOT = dirname(dirname(fileURLToPath(import.meta.url)));

export function getRoots() {
  const dataRoot = getCareerOpsRoot();
  return { codeRoot: CODE_ROOT, dataRoot };
}

export async function loadDotenv() {
  try {
    const { config } = await import('dotenv');
    const { codeRoot, dataRoot } = getRoots();
    config({ path: [join(dataRoot, '.env'), join(codeRoot, '.env'), join(process.cwd(), '.env')] });
  } catch {
    // dotenv optional
  }
}

function readJsonSafe(filePath) {
  if (!existsSync(filePath)) return null;
  try {
    return JSON.parse(readFileSync(filePath, 'utf-8').replace(/^\uFEFF/, ''));
  } catch {
    return null;
  }
}

export function parseCvBasics(cvPath) {
  if (!existsSync(cvPath)) return {};
  const text = readFileSync(cvPath, 'utf-8').replace(/^\uFEFF/, '');
  const out = {};
  const nameMatch = text.match(/^#\s+(?:CV\s*[-–—]+\s*)?(.+)$/m);
  if (nameMatch) {
    out.fullName = nameMatch[1].trim();
    const parts = out.fullName.split(/\s+/);
    if (parts.length >= 2) {
      out.firstName = parts[0];
      out.lastName = parts.slice(1).join(' ');
    } else {
      out.firstName = out.fullName;
      out.lastName = '';
    }
  }
  const phoneMatch = text.match(/\*\*Phone:\*\*\s*(.+)/i);
  if (phoneMatch) out.phone = phoneMatch[1].trim();
  const emailMatch = text.match(/\*\*Email:\*\*\s*([^\s|]+)/i);
  if (emailMatch) out.email = emailMatch[1].trim();
  const linkedinMatch = text.match(/\*\*LinkedIn:\*\*\s*([^\s|]+)/i);
  if (linkedinMatch) {
    const raw = linkedinMatch[1].trim();
    out.linkedin = raw.startsWith('http') ? raw : `https://${raw}`;
  }
  const githubMatch = text.match(/\*\*GitHub:\*\*\s*([^\s|]+)/i);
  if (githubMatch) {
    const raw = githubMatch[1].trim();
    out.github = raw.startsWith('http') ? raw : `https://${raw}`;
  }
  return out;
}

export function resolveResumePath(dataRoot, codeRoot, configuredPath) {
  const docCandidates = [];
  for (const root of [dataRoot, codeRoot]) {
    const docsDir = join(root, 'local', 'documents');
    if (existsSync(docsDir)) {
      try {
        const files = readdirSync(docsDir)
          .filter((f) => /^resume/i.test(f) && /\.(pdf|docx?)$/i.test(f))
          .sort();
        for (const f of files) docCandidates.push(join(docsDir, f));
      } catch {
        // ignore
      }
    }
  }
  const candidates = [
    configuredPath ? resolve(dataRoot, configuredPath) : null,
    configuredPath ? resolve(codeRoot, configuredPath) : null,
    ...docCandidates,
    join(dataRoot, 'local', 'uploaded-resume.pdf'),
    join(dataRoot, 'local', 'uploaded-resume.docx'),
    join(dataRoot, 'cv.pdf'),
    join(codeRoot, 'cv.pdf'),
  ].filter(Boolean);

  for (const c of candidates) {
    if (existsSync(c)) return c;
  }

  for (const root of [dataRoot, codeRoot]) {
    const outDir = join(root, 'output');
    if (!existsSync(outDir)) continue;
    try {
      const pdfs = readdirSync(outDir)
        .filter((f) => f.toLowerCase().endsWith('.pdf'))
        .sort();
      if (pdfs.length > 0) return join(outDir, pdfs[0]);
    } catch {
      // ignore
    }
  }
  return null;
}

export function loadCandidateProfile() {
  const { codeRoot, dataRoot } = getRoots();
  const hubProfilePath = join(dataRoot, 'data', 'hub-profile.json');
  const applyConfigPath = join(dataRoot, 'local', 'apply-config.json');
  const fallbackHubPath = join(codeRoot, 'data', 'hub-profile.json');
  const fallbackApplyPath = join(codeRoot, 'local', 'apply-config.json');
  const profileYmlPath = getProfilePath();
  const cvPath = join(dataRoot, 'cv.md');

  const hubProfile = readJsonSafe(hubProfilePath) || readJsonSafe(fallbackHubPath) || {};
  const applyConfig = readJsonSafe(applyConfigPath) || readJsonSafe(fallbackApplyPath) || {};

  let profileYml = {};
  if (existsSync(profileYmlPath)) {
    try {
      profileYml = loadYaml(readFileSync(profileYmlPath, 'utf-8')) || {};
    } catch {
      profileYml = {};
    }
  }

  const cvBasics = parseCvBasics(cvPath);
  const candidateYml = profileYml?.candidate || {};

  const merged = {
    ...hubProfile,
    fullName: hubProfile.fullName || hubProfile.name || applyConfig.fullName || candidateYml.full_name || cvBasics.fullName || '',
    firstName: hubProfile.firstName || applyConfig.firstName || cvBasics.firstName || '',
    middleName: hubProfile.middleName || applyConfig.middleName || '',
    lastName: hubProfile.lastName || applyConfig.lastName || cvBasics.lastName || '',
    email: hubProfile.email || applyConfig.email || candidateYml.email || cvBasics.email || '',
    phone: hubProfile.phone || applyConfig.phone || candidateYml.phone || cvBasics.phone || '',
    linkedin: hubProfile.linkedin || applyConfig.linkedin || candidateYml.linkedin || cvBasics.linkedin || '',
    github: hubProfile.github || applyConfig.github || candidateYml.github || cvBasics.github || '',
    portfolio: hubProfile.portfolio || hubProfile.personalWebsite || applyConfig.portfolio || candidateYml.portfolio || '',
    location: hubProfile.location || hubProfile.currentJobLocation || applyConfig.location || candidateYml.location || '',
    city: hubProfile.city || applyConfig.city || '',
    state: hubProfile.state || applyConfig.state || '',
    country: hubProfile.country || applyConfig.country || '',
    pinCode: hubProfile.pinCode || applyConfig.pinCode || '',
    nationality: hubProfile.nationality || applyConfig.nationality || '',
    workAuthorization: hubProfile.workAuthorization || applyConfig.workAuthorization || {},
    salaryExpectation: hubProfile.expectedCtc || hubProfile.salaryExpectation || applyConfig.salaryExpectation || '',
    noticePeriod: hubProfile.noticePeriod || applyConfig.noticePeriod || '',
    yearsExperience: hubProfile.totalExperience || hubProfile.yearsExperience || applyConfig.yearsExperience || '',
    customAnswers: {
      ...(hubProfile.customAnswers || {}),
      ...(applyConfig.customAnswers || {}),
    },
    resumePath: resolveResumePath(dataRoot, codeRoot, hubProfile.resumePath || applyConfig.resumePath),
    coverLetterPath: hubProfile.coverLetterPath || applyConfig.coverLetterPath || null,
    cvPath: existsSync(cvPath) ? cvPath : join(codeRoot, 'cv.md'),
    hubProfilePath,
    applyConfigPath,
  };

  if (!merged.firstName && merged.fullName) {
    const parts = merged.fullName.trim().split(/\s+/);
    merged.firstName = parts[0] || '';
    merged.lastName = merged.lastName || parts.slice(1).join(' ');
  }

  return merged;
}

export function getAihawkDbPath() {
  return process.env.AIHAWK_DB_PATH || join(homedir(), '.aihawk', 'data', 'jobs.db');
}
