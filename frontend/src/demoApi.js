// Mode démo (GitHub Pages) : simule l'API du backend avec des données d'exemple
// produites par le vrai moteur de scoring (et une lettre réellement générée par Claude).
// Les modifications (statuts, notes…) vivent en mémoire le temps de la visite.
import data from './demoData.json'
// Import sûr : api.js ne charge demoApi.js que dynamiquement (pas de cycle).
import {
  estPepite, PISTE_CANAUX, PISTE_INTERACTIONS, PISTE_STATUT_LABELS, PISTE_TYPES, SOURCE_LABELS, STATUS_LABELS,
  STATUTS_CANDIDATURE, STATUTS_CLOS, STATUTS_EN_ATTENTE, STATUTS_NON_TRAITES, STATUTS_REPONSE,
} from './api.js'

const JOUR = 86400e3

// Les pistes de démo sont stockées en dates relatives (jours avant aujourd'hui,
// négatif = à venir) pour que les relances suggérées vivent quel que soit le jour.
function ilYA(jours) {
  return jours === null || jours === undefined ? null : new Date(Date.now() - jours * JOUR).toISOString()
}

function pisteDemo({ interaction_il_y_a, action_il_y_a, historique, ...piste }) {
  const premier = Math.max(...historique.map((e) => e.il_y_a))
  return {
    ...piste,
    derniere_interaction: ilYA(interaction_il_y_a),
    next_action_date: ilYA(action_il_y_a),
    historique: historique.map(({ il_y_a, ...entree }) => ({ date: ilYA(il_y_a), ...entree })),
    created_at: ilYA(premier),
    updated_at: ilYA(Math.min(...historique.map((e) => e.il_y_a))),
  }
}

const state = {
  pistes: data.pistes.map(pisteDemo),
  offers: JSON.parse(JSON.stringify(data.offers)),
  profile: JSON.parse(JSON.stringify(data.profile)),
  contacts: [
    { id: 1, company: 'Éditeur logiciels santé', name: 'Claire Dupont', role: 'Talent Acquisition', email: 'c.dupont@exemple.fr', phone: '', notes: '' },
  ],
}

const LOCAL_ONLY =
  "Disponible uniquement dans l'application locale (elle tourne sur ton poste avec ta session Claude Code). " +
  'Ceci est une démo en ligne avec des données d’exemple.'

function offerById(id) {
  return state.offers.find((o) => o.id === Number(id))
}

// Miroir de services/proches.py (issue #43) : signal faible, jamais une fusion.
const SEUIL_SIMILARITE_PROCHES = 0.85
const DESCRIPTION_MIN_PROCHES = 50

function normaliseTexte(t) {
  return (t || '').toLowerCase().replace(/\s+/g, ' ').trim()
}

function bigrammes(s) {
  const b = []
  for (let i = 0; i < s.length - 1; i++) b.push(s.slice(i, i + 2))
  return b
}

// Coefficient de Dice sur bigrammes — approximation légère du ratio difflib
// du backend, suffisante pour la démo (pas de dépendance côté navigateur).
function similarite(a, b) {
  const ba = bigrammes(a)
  const bb = bigrammes(b)
  if (!ba.length || !bb.length) return 0
  const compte = new Map()
  ba.forEach((g) => compte.set(g, (compte.get(g) || 0) + 1))
  let intersection = 0
  bb.forEach((g) => {
    const n = compte.get(g) || 0
    if (n > 0) { intersection += 1; compte.set(g, n - 1) }
  })
  return (2 * intersection) / (ba.length + bb.length)
}

function offresProches(offer) {
  const description = normaliseTexte(offer.description)
  if (description.length < DESCRIPTION_MIN_PROCHES) return []
  return state.offers
    .filter((o) => o.id !== offer.id && !STATUTS_CLOS.includes(o.status))
    .map((o) => ({ o, desc: normaliseTexte(o.description) }))
    .filter(({ desc }) => desc.length >= DESCRIPTION_MIN_PROCHES)
    .map(({ o, desc }) => ({
      id: o.id, title: o.title, company: o.company, source: o.source, url: o.url,
      ratio: Math.round(similarite(description, desc) * 100) / 100,
    }))
    .filter((p) => p.ratio >= SEUIL_SIMILARITE_PROCHES)
    .sort((a, b) => b.ratio - a.ratio)
}

// --- Pistes : miroir de services/pistes.py et routers/pistes.py ---------------
const DELAI_RELANCE_JOURS = 10
const DELAI_REPRISE_JOURS = 75
const TYPES_INTERMEDIAIRES = ['cabinet', 'transition']

function joursCalendaires(iso) {
  const minuit = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  return Math.round((minuit(new Date()) - minuit(new Date(iso))) / JOUR)
}

function dernierPassage(piste, statut) {
  for (let i = piste.historique.length - 1; i >= 0; i--) {
    if (piste.historique[i].statut === statut) return i
  }
  return -1
}

function pistesATraiter() {
  const finDeJournee = new Date().setHours(23, 59, 59, 999)
  const resultat = []
  state.pistes.filter((p) => p.statut !== 'clos').forEach((p) => {
    const qui = p.personne_nom ? `${p.personne_nom} (${p.organisation})` : p.organisation
    const commun = {
      piste_id: p.id, organisation: p.organisation, personne: p.personne_nom,
      type_organisation: p.type_organisation, statut: p.statut, echeance: null, note: '',
    }
    if (p.next_action_date) {
      if (new Date(p.next_action_date) <= finDeJournee) {
        const retard = joursCalendaires(p.next_action_date)
        const note = (p.next_action_note || '').trim()
        resultat.push({
          ...commun, motif: 'action', jours: retard, echeance: p.next_action_date, note,
          libelle: `${note || 'Action prévue'} — ${qui}${retard > 0 ? ` (en retard de ${retard} j)` : ''}`,
        })
      }
      return
    }
    const reference = p.derniere_interaction || p.created_at
    if (p.statut === 'dormant' || (TYPES_INTERMEDIAIRES.includes(p.type_organisation) && p.statut !== 'a_contacter')) {
      let referenceReprise = reference
      const sommeil = p.statut === 'dormant' ? p.historique[dernierPassage(p, 'dormant')]?.date : null
      if (sommeil && new Date(sommeil) > new Date(referenceReprise)) referenceReprise = sommeil
      const jours = joursCalendaires(referenceReprise)
      if (jours >= DELAI_REPRISE_JOURS) {
        resultat.push({
          ...commun, motif: 'reprise', jours,
          libelle: `Reprendre contact avec ${qui} — aucun échange depuis ${jours} jours`,
        })
        return
      }
    }
    const dejaRelancee = p.historique.slice(dernierPassage(p, 'contacte') + 1).some((e) => e.interaction === 'relance')
    if (p.statut === 'contacte' && !dejaRelancee) {
      const jours = joursCalendaires(reference)
      if (jours >= DELAI_RELANCE_JOURS) {
        resultat.push({
          ...commun, motif: 'relance', jours,
          libelle: `Relancer ${qui} — contacté il y a ${jours} jours, sans nouvelle`,
        })
      }
    }
  })
  const ordre = ['action', 'relance', 'reprise']
  return resultat.sort((a, b) =>
    ordre.indexOf(a.motif) - ordre.indexOf(b.motif) || b.jours - a.jours || a.piste_id - b.piste_id)
}

function pisteSortie(piste) {
  return {
    ...piste,
    offres: (piste.offres_liees || []).map(offerById).filter(Boolean)
      .map((o) => ({ id: o.id, title: o.title, company: o.company, status: o.status })),
  }
}

function pisteParId(id) {
  const piste = state.pistes.find((p) => p.id === Number(id))
  if (!piste) throw new Error('Piste introuvable — elle a peut-être été supprimée. Recharge la page.')
  return piste
}

// Mêmes refus que le backend, mêmes phrases.
function validerPiste(champs) {
  if ('organisation' in champs && !(champs.organisation || '').trim()) {
    throw new Error("L'organisation est obligatoire : indique l'entreprise ou le cabinet visé.")
  }
  if (champs.type_organisation != null && !(champs.type_organisation in PISTE_TYPES)) {
    throw new Error(`Type d'organisation inconnu : « ${champs.type_organisation} ».`)
  }
  if (champs.canal && !(champs.canal in PISTE_CANAUX)) throw new Error(`Canal inconnu : « ${champs.canal} ».`)
  if (champs.statut != null && !(champs.statut in PISTE_STATUT_LABELS)) {
    throw new Error(`Statut de piste inconnu : « ${champs.statut} ».`)
  }
  const email = (champs.personne_email || '').trim()
  if (email && (!email.includes('@') || email.includes(' '))) {
    throw new Error(`L'adresse email « ${email} » n'est pas valide (il manque le « @ » ?).`)
  }
  const propre = { ...champs }
  if ('organisation' in propre) propre.organisation = propre.organisation.trim()
  if (propre.personne_lien != null) {
    const lien = propre.personne_lien.trim()
    if (lien && !/^https?:\/\//i.test(lien)) {
      if (lien.includes('://') || /^(javascript|data|vbscript|file|mailto|tel):/i.test(lien)) {
        throw new Error("Le lien doit être une adresse web (https://…), par exemple l'adresse du profil LinkedIn.")
      }
      propre.personne_lien = `https://${lien}`
    } else {
      propre.personne_lien = lien
    }
  }
  return propre
}

function params_get(query, key) {
  return new URLSearchParams(query).get(key)
}

function listOffers(query) {
  const params = new URLSearchParams(query)
  let items = [...state.offers]
  const status = params.get('status')
  if (status) {
    const wanted = status.split(',')
    items = items.filter((o) => wanted.includes(o.status))
  }
  const source = params.get('source')
  if (source) items = items.filter((o) => o.source === source)
  const minScore = params.get('min_score')
  if (minScore) items = items.filter((o) => o.final_score >= Number(minScore))
  const favorite = params.get('favorite')
  if (favorite) items = items.filter((o) => String(o.favorite) === favorite)
  const stillOnline = params.get('still_online')
  if (stillOnline) items = items.filter((o) => String(o.still_online !== false) === stillOnline)
  const search = (params.get('search') || '').toLowerCase()
  if (search) {
    items = items.filter((o) =>
      [o.title, o.company, o.description].join(' ').toLowerCase().includes(search),
    )
  }
  const company = (params.get('company') || '').toLowerCase()
  if (company) items = items.filter((o) => (o.company || '').toLowerCase().includes(company))
  const sort = params.get('sort')
  if (sort === 'date') {
    items.sort((a, b) => (b.collected_at > a.collected_at ? 1 : -1))
  } else if (sort === 'published') {
    items.sort((a, b) => ((b.published_at || '') > (a.published_at || '') ? 1 : -1))
  } else {
    items.sort((a, b) => b.final_score - a.final_score)
  }
  const total = items.length
  const offset = Number(params.get('offset') || 0)
  const limit = Number(params.get('limit') || 100)
  return { total, items: items.slice(offset, offset + limit) }
}

function bulkReject(query) {
  const params = new URLSearchParams(query)
  const maxScore = Number(params.get('max_score'))
  const status = params.get('status')
  const wanted = status ? status.split(',') : null
  const source = params.get('source')
  const company = (params.get('company') || '').toLowerCase()
  const search = (params.get('search') || '').toLowerCase()
  const stillOnline = params.get('still_online')

  let rejected = 0
  state.offers.forEach((o) => {
    if (STATUTS_CLOS.includes(o.status)) return
    if (o.final_score >= maxScore) return
    if (wanted && !wanted.includes(o.status)) return
    if (source && o.source !== source) return
    if (stillOnline && String(o.still_online !== false) !== stillOnline) return
    if (company && !(o.company || '').toLowerCase().includes(company)) return
    if (search && !([o.title, o.company, o.description].join(' ').toLowerCase().includes(search))) return
    o.status = 'fermee'
    o.status_history = [...(o.status_history || []), { status: 'fermee', date: new Date().toISOString(), par: 'rejet en masse (démo)' }]
    rejected += 1
  })
  return { rejected }
}

const STATUS_ORDER = Object.keys(STATUS_LABELS)

function computeStats() {
  const offers = state.offers
  const counts = {}
  offers.forEach((o) => { counts[o.status] = (counts[o.status] || 0) + 1 })
  // Même règle que le backend : candidatures et réponses se lisent dans
  // l'historique, pas seulement dans le statut courant.
  const statutsDe = (o) => new Set([...(o.status_history || []).map((h) => h.status), o.status])
  const aTouche = (o, groupe) => groupe.some((s) => statutsDe(o).has(s))
  const sent = offers.filter((o) => aTouche(o, STATUTS_CANDIDATURE)).length
  const responses = offers.filter((o) => aTouche(o, STATUTS_REPONSE)).length
  const interviews = offers.filter((o) => statutsDe(o).has('entretien')).length
  const open = offers.filter((o) => !STATUTS_CLOS.includes(o.status))
  const top20 = open.map((o) => o.final_score).sort((a, b) => b - a).slice(0, 20)

  const bySource = {}
  offers.forEach((o) => { bySource[o.source] = (bySource[o.source] || 0) + 1 })

  const bins = Array.from({ length: 10 }, () => 0)
  offers.forEach((o) => { bins[Math.min(9, Math.floor(o.final_score / 10))] += 1 })

  const perDay = []
  for (let i = 29; i >= 0; i--) {
    const d = new Date(Date.now() - i * 86400000)
    const key = d.toISOString().slice(0, 10)
    // Petit historique plausible pour la démo : quelques collectes réparties.
    const count = i === 0 ? offers.length - 3 : ([3, 9, 15, 22].includes(i) ? 1 : 0)
    perDay.push({ date: key, count: Math.max(0, count) })
  }

  // Miroir de _company_stats (routers/stats.py) : regroupé par entreprise, pas
  // une ligne par candidature (issue #10) — et les délais/attentes s'accumulent
  // sur TOUTES les candidatures de l'entreprise, pas seulement la première.
  const parDay = (ms) => Math.max(0, Math.floor(ms / 86400000))
  const byCompany = new Map()
  offers.forEach((o) => {
    const applied = (o.status_history || []).find((h) => h.status === 'postulee')
    if (!applied) return
    const appliedAt = new Date(applied.date)
    const reponse = (o.status_history || [])
      .filter((h) => ['entretien', 'refusee'].includes(h.status) && new Date(h.date) >= appliedAt)
      .sort((a, b) => new Date(a.date) - new Date(b.date))[0]

    const nom = o.company || 'Entreprise non précisée'
    const entry = byCompany.get(nom) || { applications: 0, responses: 0, delays: [], pending: [] }
    entry.applications += 1
    if (reponse) {
      entry.responses += 1
      entry.delays.push(parDay(new Date(reponse.date) - appliedAt))
    } else if (STATUTS_EN_ATTENTE.includes(o.status)) {
      entry.pending.push(parDay(Date.now() - appliedAt))
    }
    byCompany.set(nom, entry)
  })
  const companies = Array.from(byCompany, ([company, e]) => ({
    company,
    applications: e.applications,
    responses: e.responses,
    avg_response_days: e.delays.length
      ? Math.round(e.delays.reduce((a, b) => a + b, 0) / e.delays.length) : null,
    pending_days: e.pending.length ? Math.max(...e.pending) : null,
  })).sort((a, b) => b.applications - a.applications || a.company.localeCompare(b.company))
    .slice(0, 25)

  return {
    totals: {
      offers: offers.length,
      new_7d: offers.length - 2,
      sent,
      interviews,
      response_rate: sent ? Math.round((100 * responses) / sent) : null,
      avg_top20: top20.length ? Math.round((top20.reduce((a, b) => a + b, 0) / top20.length) * 10) / 10 : null,
    },
    by_status: STATUS_ORDER.map((s) => ({ status: s, count: counts[s] || 0 })),
    by_source: Object.entries(bySource)
      .map(([source, count]) => ({ source, label: SOURCE_LABELS[source] || source, count }))
      .sort((a, b) => b.count - a.count),
    score_bins: bins.map((count, i) => ({ label: i < 9 ? `${i * 10}-${i * 10 + 9}` : '90-100', count })),
    per_day: perDay,
    companies,
    conversion_sources: Object.entries(bySource).map(([source, count]) => {
      const desSource = offers.filter((o) => o.source === source)
      const candidatures = desSource.filter((o) =>
        (o.status_history || []).some((h) => h.status === 'postulee')).length
      const entretiens = desSource.filter((o) =>
        o.status === 'entretien' || (o.status_history || []).some((h) => h.status === 'entretien')).length
      return {
        source, label: SOURCE_LABELS[source] || source, offres: count, candidatures, entretiens,
        taux_entretien: candidatures ? Math.round((100 * entretiens) / candidatures) : null,
      }
    }).sort((a, b) => (b.taux_entretien ?? -1) - (a.taux_entretien ?? -1)),
  }
}

export async function demoRequest(path, options = {}) {
  const [route, query] = path.split('?')
  const method = (options.method || 'GET').toUpperCase()
  const body = options.body ? JSON.parse(options.body) : {}

  if (route === '/api/health') return { ok: true }
  if (route === '/api/offers/bulk-reject' && method === 'POST') return bulkReject(query)
  if (route === '/api/offers/manual' && method === 'POST') {
    const lines = (body.raw_text || '').split('\n').map((l) => l.trim()).filter(Boolean)
    const title = (body.title || '').trim() || (lines[0] || '').slice(0, 120)
    if (!title) throw new Error("Donne au moins un titre, ou colle le texte de l'annonce.")
    const low = ((body.raw_text || '') + ' ' + title).toLowerCase()
    // Score simplifié pour la démo (l'appli locale utilise le vrai moteur).
    const score = /test manager|qa lead|responsable test/.test(low) ? 88 : (/\bqa\b|test/.test(low) ? 62 : 35)
    const offer = {
      id: Math.max(0, ...state.offers.map((o) => o.id)) + 1,
      source: 'manuelle', source_id: `demo-${Date.now()}`,
      title, company: (body.company || '').trim() || (lines[1] && lines[1].length <= 60 ? lines[1] : ''),
      location: (body.location || '').trim(), description: body.raw_text || '',
      url: (body.url || '').trim(), contract_type: /cdi/.test(low) ? 'CDI' : '',
      salary_text: '', remote: /t[ée]l[ée]travail|remote/.test(low),
      published_at: null, collected_at: new Date().toISOString(), last_seen_at: new Date().toISOString(),
      still_online: true, score, ai_score: null, ai_reason: '', final_score: score,
      score_breakdown: [{ label: 'Démo', points: score, max: 100, detail: 'Score simplifié dans la démo — l’application locale applique le vrai moteur pondéré.' }],
      status: 'nouvelle', status_history: [{ status: 'nouvelle', date: new Date().toISOString(), par: 'ajout manuel (démo)' }],
      favorite: false, notes: '', cover_letter: '', interview_prep: null, interviews: [], letter_versions: [], checklist: {}, other_sources: [],
    }
    state.offers.push(offer)
    return offer
  }
  if (route === '/api/offers' && method === 'GET') return listOffers(query)

  const offerMatch = route.match(/^\/api\/offers\/(\d+)$/)
  if (offerMatch) {
    const offer = offerById(offerMatch[1])
    if (!offer) throw new Error('Offre introuvable')
    if (method === 'PATCH') {
      if (body.status && body.status !== offer.status) {
        offer.status = body.status
        offer.status_history = [
          ...(offer.status_history || []),
          { status: body.status, date: new Date().toISOString(), par: 'utilisateur (démo)' },
        ]
      }
      if (body.checklist !== undefined) offer.checklist = { ...(offer.checklist || {}), ...body.checklist }
      if (body.notes !== undefined) offer.notes = body.notes
      if (body.favorite !== undefined) offer.favorite = body.favorite
      if (body.cover_letter !== undefined && body.cover_letter !== offer.cover_letter) {
        if ((offer.cover_letter || '').trim()) {
          offer.letter_versions = [
            { date: new Date().toISOString(), texte: offer.cover_letter, par: 'édition manuelle' },
            ...(offer.letter_versions || []),
          ].slice(0, 10)
        }
        offer.cover_letter = body.cover_letter
      }
      if (body.interview_prep !== undefined) offer.interview_prep = body.interview_prep
      if ('next_action_date' in body) offer.next_action_date = body.next_action_date
      if ('next_action_note' in body) offer.next_action_note = body.next_action_note
    }
    return { ...offer, offres_proches: offresProches(offer) }
  }

  const interviewAdd = route.match(/^\/api\/offers\/(\d+)\/interviews$/)
  if (interviewAdd && method === 'POST') {
    const offer = offerById(interviewAdd[1])
    if (!offer) throw new Error('Offre introuvable')
    offer.interviews = [
      ...(offer.interviews || []),
      { date: body.date, format: body.format || '', interlocuteur: body.interlocuteur || '', notes: body.notes || '', compte_rendu: '', ressenti: '', suite: '' },
    ].sort((a, b) => (a.date > b.date ? 1 : -1))
    return offer
  }
  const interviewDel = route.match(/^\/api\/offers\/(\d+)\/interviews\/(\d+)$/)
  if (interviewDel && method === 'PATCH') {
    const offer = offerById(interviewDel[1])
    if (!offer) throw new Error('Offre introuvable')
    const i = Number(interviewDel[2])
    const liste = [...(offer.interviews || [])]
    if (!liste[i]) throw new Error("Cet entretien n'existe pas.")
    liste[i] = { ...liste[i], ...body }
    offer.interviews = liste
    if ('relance_le' in body) offer.next_action_date = body.relance_le
    return offer
  }
  if (interviewDel && method === 'DELETE') {
    const offer = offerById(interviewDel[1])
    if (!offer) throw new Error('Offre introuvable')
    offer.interviews = (offer.interviews || []).filter((_, i) => i !== Number(interviewDel[2]))
    return offer
  }

  const restore = route.match(/^\/api\/offers\/(\d+)\/letter\/restore\/(\d+)$/)
  if (restore && method === 'POST') {
    const offer = offerById(restore[1])
    if (!offer) throw new Error('Offre introuvable')
    const versions = offer.letter_versions || []
    const voulue = versions[Number(restore[2])]
    if (!voulue) throw new Error("Cette version de lettre n'existe plus.")
    offer.letter_versions = [
      { date: new Date().toISOString(), texte: offer.cover_letter || '', par: 'avant restauration' },
      ...versions,
    ]
    offer.cover_letter = voulue.texte
    return offer
  }

  if (route.match(/^\/api\/offers\/\d+\/letter$/)) throw new Error(LOCAL_ONLY)
  if (route.match(/^\/api\/offers\/\d+\/enrich$/)) throw new Error(LOCAL_ONLY)
  if (route.match(/^\/api\/offers\/\d+\/interview-prep$/)) throw new Error(LOCAL_ONLY)
  if (route.match(/^\/api\/offers\/\d+\/email$/)) throw new Error(LOCAL_ONLY)
  if (route.match(/^\/api\/offers\/\d+\/gap-analysis$/)) throw new Error(LOCAL_ONLY)
  if (route.match(/^\/api\/offers\/\d+\/simulation$/)) throw new Error(LOCAL_ONLY)
  if (route.match(/^\/api\/offers\/\d+\/ats$/)) throw new Error(LOCAL_ONLY)
  if (route === '/api/profile/scoring-defaults') {
    // Copie des défauts du backend (source : backend/app/services/scoring.py).
    return { titre: 40, competences: 25, seniorite: 10, localisation: 15, contrat: 5, secteur: 5 }
  }
  if (route === '/api/profile' && method === 'GET') return state.profile
  if (route === '/api/profile' && method === 'PUT') {
    Object.assign(state.profile, body)
    return state.profile
  }
  if (route === '/api/profile/rescore') return { rescored: state.offers.length }
  if (route === '/api/scans' && method === 'POST') throw new Error(LOCAL_ONLY)
  if (route === '/api/scans/status') return { running: false, scan_id: null }
  if (route === '/api/scans') return data.scans
  if (route === '/api/digests/today') {
    // Le réseau est vivant dans la démo : on le recalcule à chaque affichage.
    return { ...data.digest, payload: { ...data.digest.payload, pistes_a_traiter: pistesATraiter() } }
  }
  if (route === '/api/digests') return [data.digest]
  if (route === '/api/digests/weekly-summary') {
    const compte = (statut) => state.offers.filter((o) =>
      (o.status_history || []).some((h) => h.status === statut)).length
    return {
      objectif_hebdo: state.profile.weekly_goal || 5,
      candidatures_envoyees: compte('postulee'), relances: compte('relancee'),
      entretiens_obtenus: compte('entretien'), entretiens_a_venir: 0,
      nouvelles_offres_collectees: state.offers.length, pepites_en_attente:
        state.offers.filter(estPepite).length,
      relances_en_retard: 0, actions_en_retard: 0,
    }
  }
  if (route === '/api/digests/reminder') throw new Error(LOCAL_ONLY)
  if (route.startsWith('/api/digests/')) throw new Error(LOCAL_ONLY)
  if (route === '/api/contacts' && method === 'GET') {
    const company = (params_get(query, 'company') || '').toLowerCase()
    return company
      ? state.contacts.filter((c) => c.company.toLowerCase() === company)
      : state.contacts
  }
  if (route === '/api/contacts' && method === 'POST') {
    const contact = { id: Math.max(0, ...state.contacts.map((c) => c.id)) + 1, role: '', email: '', phone: '', notes: '', ...body }
    state.contacts.push(contact)
    return contact
  }
  const contactMatch = route.match(/^\/api\/contacts\/(\d+)$/)
  if (contactMatch && method === 'DELETE') {
    state.contacts = state.contacts.filter((c) => c.id !== Number(contactMatch[1]))
    return { deleted: true }
  }
  if (route === '/api/sources') {
    // Sauvegarde automatique simulée : « hier à 07:31 », comme après un scan quotidien.
    const hier = new Date(Date.now() - 86400000)
    hier.setHours(7, 31, 0, 0)
    return {
      ...data.sources,
      sauvegardes: {
        dossier: 'data/sauvegardes', meme_disque: true, nombre: 9, derniere: hier.toISOString(),
        perimee: false, echec: null, alerte: false,
      },
    }
  }
  if (route === '/api/pistes' && method === 'GET') {
    return [...state.pistes].sort((a, b) => (b.updated_at > a.updated_at ? 1 : -1)).map(pisteSortie)
  }
  if (route === '/api/pistes/a-traiter') return pistesATraiter()
  if (route === '/api/pistes' && method === 'POST') {
    const maintenant = new Date().toISOString()
    const piste = {
      type_organisation: 'autre', personne_nom: '', personne_role: '', personne_lien: '',
      personne_email: '', personne_telephone: '', origine: '', canal: '', statut: 'a_contacter',
      derniere_interaction: null, next_action_date: null, next_action_note: null, notes: '',
      offres_liees: [],
      ...validerPiste(body),
      id: Math.max(0, ...state.pistes.map((p) => p.id)) + 1,
      created_at: maintenant, updated_at: maintenant,
    }
    piste.historique = [{ date: maintenant, statut: piste.statut }]
    state.pistes.push(piste)
    return pisteSortie(piste)
  }
  const pisteInteraction = route.match(/^\/api\/pistes\/(\d+)\/interaction$/)
  if (pisteInteraction && method === 'POST') {
    const piste = pisteParId(pisteInteraction[1])
    const type = body.type || 'message'
    if (!(type in PISTE_INTERACTIONS)) throw new Error(`Type d'interaction inconnu : « ${type} ».`)
    validerPiste({ statut: body.statut })
    const maintenant = new Date().toISOString()
    const quand = body.date ? new Date(body.date).toISOString() : maintenant
    if (joursCalendaires(quand) < 0) {
      throw new Error("Une interaction ne peut pas être datée dans le futur — pour un rendez-vous à venir, utilise la prochaine action.")
    }
    piste.historique = [...piste.historique, { date: quand, interaction: type, texte: (body.texte || '').trim() }]
    if (!piste.derniere_interaction || quand > piste.derniere_interaction) piste.derniere_interaction = quand
    if (body.statut && body.statut !== piste.statut) {
      piste.statut = body.statut
      piste.historique = [...piste.historique, { date: maintenant, statut: body.statut }]
    }
    piste.updated_at = maintenant
    return pisteSortie(piste)
  }
  const pisteMatch = route.match(/^\/api\/pistes\/(\d+)$/)
  if (pisteMatch) {
    const piste = pisteParId(pisteMatch[1])
    if (method === 'DELETE') {
      state.pistes = state.pistes.filter((p) => p !== piste)
      return { deleted: true }
    }
    if (method === 'PATCH') {
      const { statut, ...reste } = validerPiste(body)
      const maintenant = new Date().toISOString()
      Object.assign(piste, reste, { updated_at: maintenant })
      if (statut && statut !== piste.statut) {
        piste.statut = statut
        piste.historique = [...piste.historique, { date: maintenant, statut }]
      }
    }
    return pisteSortie(piste)
  }
  if (route === '/api/market/skills') {
    // Comptage réel sur les descriptions des offres d'exemple.
    const taxonomie = ['selenium', 'playwright', 'cypress', 'jira', 'ci/cd', 'api rest', 'jmeter',
      'squash tm', 'agile', 'iso 13485', 'sql', 'gitlab', 'cucumber', 'postman']
    const duCv = (state.profile.skills || []).map((s) => s.toLowerCase())
    const total = state.offers.length
    const classement = taxonomie.map((c) => {
      const offres = state.offers.filter((o) =>
        `${o.title} ${o.description}`.toLowerCase().includes(c)).length
      return { competence: c, offres, part: total ? Math.round((100 * offres) / total) : 0,
               dans_le_cv: duCv.some((s) => s.includes(c) || c.includes(s)) }
    }).filter((c) => c.offres > 0).sort((a, b) => b.offres - a.offres)
    return {
      total_offres: total, assez_de_donnees: total >= 3, competences: classement,
      manquantes: classement.filter((c) => !c.dans_le_cv).slice(0, 10),
    }
  }
  if (route === '/api/market/companies') {
    const par = {}
    // Une offre refusée/fermée n'est plus un recruteur actif (issue #13).
    state.offers.filter((o) => !STATUTS_CLOS.includes(o.status)).forEach((o) => {
      const nom = o.company || 'Entreprise non précisée'
      par[nom] = par[nom] || { entreprise: nom, offres: 0, scores: [] }
      par[nom].offres += 1
      par[nom].scores.push(o.final_score)
    })
    const entreprises = Object.values(par)
      .map((e) => ({ entreprise: e.entreprise, offres: e.offres,
                     score_moyen: Math.round((e.scores.reduce((a, b) => a + b, 0) / e.scores.length) * 10) / 10 }))
      .sort((a, b) => b.offres - a.offres)
    return {
      entreprises,
      salaires: [
        { intitule: 'test manager', offres: 2, minimum: 50000, median: 55000, maximum: 62000, fiable: false },
        { intitule: 'qa lead', offres: 1, minimum: 45000, median: 48000, maximum: 52000, fiable: false },
      ],
      offres_avec_salaire: 3,
      salaires_fiables_a_partir_de: 3,
    }
  }
  if (route === '/api/market/gaps') {
    return { analyses: 1, manques: [{ competence: 'github actions', citee_dans: 1 }, { competence: 'k6', citee_dans: 1 }] }
  }
  if (route === '/api/market/freshness') {
    const jours = (o) => Math.floor((Date.now() - new Date(o.published_at || o.collected_at)) / 86400000)
    const ouvertes = state.offers.filter((o) => !['refusee', 'fermee'].includes(o.status))
    const tranches = { '0-7': 0, '8-30': 0, '31-60': 0, '60+': 0, inconnue: 0 }
    const fantomes = []
    ouvertes.forEach((o) => {
      if (!o.published_at) { tranches.inconnue += 1; return }
      const j = jours(o)
      if (j <= 7) tranches['0-7'] += 1
      else if (j <= 30) tranches['8-30'] += 1
      else if (j <= 60) tranches['31-60'] += 1
      else { tranches['60+'] += 1; fantomes.push({ id: o.id, title: o.title, company: o.company, url: o.url, final_score: o.final_score, jours: j, status: o.status }) }
    })
    return {
      tranches: Object.entries(tranches).map(([tranche, offres]) => ({ tranche, offres })),
      seuil_fantome_jours: 60, fantomes,
    }
  }
  if (route === '/api/stats') return computeStats()
  if (route === '/api/journal') {
    const kind = params_get(query, 'kind')
    const now = Date.now()
    const all = [
      { id: 4, at: new Date(now - 3600e3).toISOString(), kind: 'statut', message: '« Consultant Test Manager » (Cabinet de conseil) : a_postuler → postulee', offer_id: 3 },
      { id: 3, at: new Date(now - 5400e3).toISOString(), kind: 'ia', message: 'Lettre de motivation générée pour « Test Manager H/F ».', offer_id: 1 },
      { id: 2, at: new Date(now - 7200e3).toISOString(), kind: 'scan', message: 'Scan quotidien terminé : 3 nouvelle(s) offre(s), 269 déjà connue(s), 0 erreur(s) de source.', offer_id: null },
      { id: 1, at: new Date(now - 90000e3).toISOString(), kind: 'cv', message: 'CV importé (CV_MORETTI_Cedric.pdf) : 59 compétences détectées, scores recalculés.', offer_id: null },
    ]
    return kind ? all.filter((e) => e.kind === kind) : all
  }
  if (route === '/api/backup') throw new Error(LOCAL_ONLY)

  throw new Error(`Endpoint non simulé dans la démo : ${route}`)
}
