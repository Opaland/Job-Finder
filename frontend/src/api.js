// Client API — même origine (le backend FastAPI sert le build), proxy Vite en dev.
// En build "démo" (GitHub Pages), les appels sont simulés avec des données d'exemple.

export const DEMO = import.meta.env.VITE_DEMO === '1'

async function request(path, options = {}) {
  if (DEMO) {
    const { demoRequest } = await import('./demoApi.js')
    return demoRequest(path, options)
  }
  let res
  try {
    res = await fetch(path, {
      headers: { 'Content-Type': 'application/json' },
      ...options,
    })
  } catch {
    // Panne la plus probable de l'appli : la fenêtre du serveur est fermée.
    // Sans ce garde, l'écran affichait « Failed to fetch » — en anglais, sans
    // rien à faire.
    throw new Error(
      "Le serveur Job Finder ne répond pas. Vérifie que la fenêtre noire est "
      + 'toujours ouverte (sinon relance start.bat), puis recharge la page.',
    )
  }
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`
    try {
      const data = await res.json()
      if (data.detail) detail = data.detail
    } catch { /* réponse non JSON */ }
    throw new Error(detail)
  }
  return res.json()
}

export const api = {
  offers: (params = {}) => {
    const q = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.set(k, v)
    })
    return request(`/api/offers?${q}`)
  },
  offer: (id) => request(`/api/offers/${id}`),
  updateOffer: (id, body) =>
    request(`/api/offers/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  generateLetter: (id) => request(`/api/offers/${id}/letter`, { method: 'POST' }),
  restoreLetter: (id, index) => request(`/api/offers/${id}/letter/restore/${index}`, { method: 'POST' }),
  addManualOffer: (body) => request('/api/offers/manual', { method: 'POST', body: JSON.stringify(body) }),
  bulkReject: (params) => {
    const q = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== '') q.set(k, v) })
    return request(`/api/offers/bulk-reject?${q}`, { method: 'POST' })
  },
  enrichOffer: (id) => request(`/api/offers/${id}/enrich`, { method: 'POST' }),
  interviewPrep: (id) => request(`/api/offers/${id}/interview-prep`, { method: 'POST' }),
  generateEmail: (id, kind) => request(`/api/offers/${id}/email?kind=${kind}`, { method: 'POST' }),
  gapAnalysis: (id) => request(`/api/offers/${id}/gap-analysis`, { method: 'POST' }),
  simulateInterview: (id, echange) =>
    request(`/api/offers/${id}/simulation`, { method: 'POST', body: JSON.stringify({ echange }) }),
  reformulationAts: (id) => request(`/api/offers/${id}/ats`, { method: 'POST' }),

  addInterview: (id, body) =>
    request(`/api/offers/${id}/interviews`, { method: 'POST', body: JSON.stringify(body) }),
  updateInterview: (id, index, body) =>
    request(`/api/offers/${id}/interviews/${index}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteInterview: (id, index) =>
    request(`/api/offers/${id}/interviews/${index}`, { method: 'DELETE' }),

  contacts: (company) => request(`/api/contacts${company ? `?company=${encodeURIComponent(company)}` : ''}`),
  addContact: (body) => request('/api/contacts', { method: 'POST', body: JSON.stringify(body) }),
  deleteContact: (id) => request(`/api/contacts/${id}`, { method: 'DELETE' }),

  pistes: () => request('/api/pistes'),
  pistesATraiter: () => request('/api/pistes/a-traiter'),
  addPiste: (body) => request('/api/pistes', { method: 'POST', body: JSON.stringify(body) }),
  updatePiste: (id, body) =>
    request(`/api/pistes/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deletePiste: (id) => request(`/api/pistes/${id}`, { method: 'DELETE' }),
  // type : clé de PISTE_INTERACTIONS ; statut (optionnel) : changement décidé par le même clic.
  pisteInteraction: (id, body) =>
    request(`/api/pistes/${id}/interaction`, { method: 'POST', body: JSON.stringify(body) }),
  pistesCsvUrl: () => '/api/exports/pistes.csv',

  profile: () => request('/api/profile'),
  updateProfile: (body) => request('/api/profile', { method: 'PUT', body: JSON.stringify(body) }),
  uploadCv: (file) => {
    if (DEMO) {
      return Promise.reject(
        new Error("Import de CV disponible uniquement dans l'application locale (démo en ligne)."),
      )
    }
    const form = new FormData()
    form.append('file', file)
    return fetch('/api/profile/cv', { method: 'POST', body: form }).then(async (res) => {
      if (!res.ok) {
        const data = await res.json().catch(() => ({}))
        throw new Error(data.detail || res.statusText)
      }
      return res.json()
    })
  },
  rescore: () => request('/api/profile/rescore', { method: 'POST' }),
  scoringDefaults: () => request('/api/profile/scoring-defaults'),

  startScan: () => request('/api/scans', { method: 'POST' }),
  scanStatus: () => request('/api/scans/status'),
  scans: (limit = 10) => request(`/api/scans?limit=${limit}`),

  digestToday: () => request('/api/digests/today'),
  sendDigestEmail: () => request('/api/digests/send-email', { method: 'POST' }),
  testEmail: () => request('/api/digests/test-email', { method: 'POST' }),
  sendReminder: () => request('/api/digests/reminder', { method: 'POST' }),
  weeklySummary: () => request('/api/digests/weekly-summary'),
  weeklyReview: () => request('/api/digests/weekly-review', { method: 'POST' }),
  lastWeeklyReview: () => request('/api/digests/weekly-review/last'),

  csvUrl: () => '/api/exports/offres.csv',
  importCsv: (file) => {
    if (DEMO) return Promise.reject(new Error("Import CSV disponible uniquement dans l'application locale (démo en ligne)."))
    const form = new FormData()
    form.append('file', file)
    return fetch('/api/exports/offres.csv', { method: 'POST', body: form }).then(async (res) => {
      if (!res.ok) { const d = await res.json().catch(() => ({})); throw new Error(d.detail || res.statusText) }
      return res.json()
    })
  },

  justificatifUrl: (depuis, jusquA) =>
    `/api/exports/justificatif.pdf?depuis=${depuis}&jusqu_a=${jusquA}`,

  marketSkills: () => request('/api/market/skills'),
  marketCompanies: () => request('/api/market/companies'),
  marketGaps: () => request('/api/market/gaps'),
  marketFreshness: () => request('/api/market/freshness'),

  sources: () => request('/api/sources'),
  stats: () => request('/api/stats'),
  journal: (kind, limit) => {
    const q = new URLSearchParams()
    if (kind) q.set('kind', kind)
    if (limit) q.set('limit', limit)
    return request(`/api/journal?${q}`)
  },
  restore: (file) => {
    if (DEMO) {
      return Promise.reject(new Error("Restauration disponible uniquement dans l'application locale (démo en ligne)."))
    }
    const form = new FormData()
    form.append('file', file)
    return fetch('/api/restore', { method: 'POST', body: form }).then(async (res) => {
      if (!res.ok) {
        const data = await res.json().catch(() => ({}))
        throw new Error(data.detail || res.statusText)
      }
      return res.json()
    })
  },
}

export const STATUS_LABELS = {
  nouvelle: 'Nouvelle',
  vue: 'Vue',
  a_postuler: 'À postuler',
  postulee: 'Postulée',
  relancee: 'Relancée',
  entretien: 'Entretien',
  refusee: 'Refusée',
  fermee: 'Fermée',
}

// Groupes de statuts — miroir de models.py (backend). Ne jamais réécrire une
// liste littérale de statuts dans un composant : importer le groupe.
export const STATUTS_NON_TRAITES = ['nouvelle', 'vue', 'a_postuler']
export const STATUTS_EN_ATTENTE = ['postulee', 'relancee']
export const STATUTS_CLOS = ['refusee', 'fermee']
export const STATUTS_CANDIDATURE = ['postulee', 'relancee', 'entretien', 'refusee']
export const STATUTS_REPONSE = ['entretien', 'refusee']
export const STATUTS_ACTIFS = ['a_postuler', 'postulee', 'relancee', 'entretien']

export const STATUS_COLORS = {
  nouvelle: '#0969da',
  vue: '#57606a',
  a_postuler: '#8250df',
  postulee: '#9a6700',
  relancee: '#bc4c00',
  entretien: '#1a7f37',
  refusee: '#cf222e',
  fermee: '#6e7781',
}

// --- Pistes (marché caché) — miroirs de models.py, égalité vérifiée par
// backend/tests/test_pistes.py. L'ordre des clés est l'ordre d'affichage.
export const PISTE_STATUT_LABELS = {
  a_contacter: 'À contacter',
  contacte: 'Contacté',
  echange: 'Échange eu',
  besoin_identifie: 'Besoin identifié',
  en_process: 'En process',
  dormant: 'Dormant',
  clos: 'Clos',
}

// Mêmes teintes que STATUS_COLORS (contraste AA déjà vérifié sur fond clair et sombre).
export const PISTE_STATUT_COLORS = {
  a_contacter: '#0969da',
  contacte: '#9a6700',
  echange: '#8250df',
  besoin_identifie: '#bc4c00',
  en_process: '#1a7f37',
  dormant: '#57606a',
  clos: '#6e7781',
}

export const PISTE_TYPES = {
  editeur: 'Éditeur de logiciels',
  client_final: 'Client final / DSI',
  esn: 'ESN',
  pure_player_test: 'Pure player du test',
  cabinet: 'Cabinet de recrutement',
  transition: 'Management de transition',
  autre: 'Autre',
}

export const PISTE_CANAUX = {
  linkedin: 'LinkedIn',
  email: 'Email',
  telephone: 'Téléphone',
  rencontre: 'Rencontre',
}

export const PISTE_INTERACTIONS = {
  message: 'Prise de contact',
  echange: 'Échange',
  relance: 'Relance',
  candidature_spontanee: 'Candidature spontanée',
}

export const SOURCE_LABELS = {
  france_travail: 'France Travail',
  adzuna: 'Adzuna',
  jsearch: 'LinkedIn/Indeed (JSearch)',
  wttj: 'Welcome to the Jungle',
  apec: 'APEC',
  hellowork: 'HelloWork',
  freework: 'Free-Work',
  manuelle: 'Ajout manuel',
}

// Seuil « pépite » — garder aligné avec GEM_SCORE (backend/app/services/digest.py).
export const GEM_SCORE = 80

// Une pépite : score au seuil, pas encore traitée, et score CONFIRMÉ (annonce
// complète ou avis de l'IA) — même règle que gems() côté backend. Le score d'un
// simple extrait (APEC, HelloWork) ne repose que sur le titre, le lieu et le contrat.
export const estPepite = (offer) =>
  offer.final_score >= GEM_SCORE
  && STATUTS_NON_TRAITES.includes(offer.status)
  && offer.still_online !== false
  && (offer.description_complete !== false || offer.ai_score != null)

// Seuils alignés à la main avec badge_color (backend/app/services/digest.py,
// email HTML du point quotidien) — pas d'import possible entre les deux.
export function scoreColor(score) {
  if (score >= 70) return '#1a7f37'
  if (score >= 45) return '#9a6700'
  return '#57606a'
}

export function formatDate(iso) {
  if (!iso) return '—'
  return new Date(iso).toLocaleDateString('fr-FR', { day: '2-digit', month: 'short', year: 'numeric' })
}

// Étapes de la checklist de candidature — miroir de CHECKLIST_ETAPES
// (backend/app/models.py), comme STATUS_LABELS : une source par langage.
export const CHECKLIST_ETAPES = {
  cv_adapte: 'CV adapté',
  lettre_prete: 'Lettre prête',
  envoyee: 'Candidature envoyée',
  relancee: 'Relancée',
}

// Avancement de la checklist d'une offre : { faites, total }.
export function checklistAvancement(offer) {
  const etapes = Object.keys(CHECKLIST_ETAPES)
  const coche = offer.checklist || {}
  return { faites: etapes.filter((e) => coche[e]).length, total: etapes.length }
}

// Une action planifiée est « due » si son échéance est aujourd'hui (inclus) ou passée.
// Vaut pour une offre comme pour une piste (même champ `next_action_date`).
export function actionDue(offer) {
  return Boolean(offer.next_action_date) && new Date(offer.next_action_date) <= new Date().setHours(23, 59, 59)
}

// Déclenche le téléchargement d'un fichier servi par le backend (export Excel,
// lettre Word, sauvegarde…). L'appelant garde la responsabilité du garde DEMO.
export function downloadFile(path) {
  const link = document.createElement('a')
  link.href = path
  link.download = ''
  document.body.appendChild(link)
  link.click()
  link.remove()
}
