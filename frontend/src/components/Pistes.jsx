import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  actionDue, api, DEMO, downloadFile, formatDate, PISTE_CANAUX, PISTE_INTERACTIONS,
  PISTE_STATUT_COLORS, PISTE_STATUT_LABELS, PISTE_TYPES, STATUTS_CLOS,
} from '../api.js'
import { useToast } from '../App.jsx'
import Chargement from './Chargement.jsx'

// Suggestions d'origine (texte libre : la liste ne fait que proposer).
const ORIGINES = ['Ancien collègue', 'Réseau', 'Blog', 'Meetup', 'Cooptation', 'Approche directe', 'Autre']

const MOTIFS = {
  action: ['📌', 'Action prévue'],
  relance: ['🔁', 'À relancer'],
  reprise: ['🌱', 'Reprendre contact'],
}

const PISTE_VIDE = {
  organisation: '', type_organisation: 'autre', personne_nom: '', personne_role: '',
  personne_lien: '', personne_email: '', personne_telephone: '', origine: '', canal: '',
  statut: 'a_contacter', derniere_interaction: '', next_action_date: '', next_action_note: '',
  notes: '', offres_liees: [],
}

const jourISO = (iso) => (iso ? iso.slice(0, 10) : '')
const aujourdhuiISO = () => {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function ilYA(iso) {
  const minuit = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const jours = Math.round((minuit(new Date()) - minuit(new Date(iso))) / 86400e3)
  if (jours <= 0) return "aujourd'hui"
  if (jours === 1) return 'hier'
  return `il y a ${jours} j`
}

// Le clic « Message envoyé » / « Échange » fait avancer une piste encore en amont.
// Le libellé du bouton l'annonce (« → Contacté ») : c'est une décision de
// l'utilisateur, jamais une déduction — le backend n'applique que ce qu'on lui envoie.
function statutApres(piste, type) {
  if (type === 'message' && piste.statut === 'a_contacter') return 'contacte'
  if (type === 'echange' && ['a_contacter', 'contacte'].includes(piste.statut)) return 'echange'
  return null
}

function FichePiste({ piste, pistes, onClose, onSaved, onDeleted }) {
  const creation = !piste.id
  const [form, setForm] = useState({
    ...PISTE_VIDE,
    ...piste,
    derniere_interaction: jourISO(piste.derniere_interaction),
    next_action_date: jourISO(piste.next_action_date),
    next_action_note: piste.next_action_note || '',
  })
  const [offres, setOffres] = useState([])
  const [societesContacts, setSocietesContacts] = useState([])
  const [interaction, setInteraction] = useState({ type: 'message', date: aujourdhuiISO(), texte: '' })
  const [busy, setBusy] = useState(null)
  const showToast = useToast()
  const set = (k, v) => setForm((f) => ({ ...f, [k]: v }))

  // Entreprises déjà connues (offres, contacts, autres pistes) pour l'autocomplétion,
  // et offres ouvertes pour le rattachement. Facultatif : un échec ne bloque pas la saisie.
  useEffect(() => {
    let actif = true
    Promise.all([
      api.offers({ limit: 2000, sort: 'score' }).catch(() => ({ items: [] })),
      api.contacts().catch(() => []),
    ]).then(([liste, contacts]) => {
      if (!actif) return
      setOffres(liste.items)
      setSocietesContacts(contacts.map((c) => c.company))
    })
    return () => { actif = false }
  }, [])

  const entreprises = useMemo(() => {
    const noms = [...offres.map((o) => o.company), ...societesContacts, ...pistes.map((p) => p.organisation)]
    return [...new Set(noms.filter(Boolean))].sort((a, b) => a.localeCompare(b, 'fr'))
  }, [offres, societesContacts, pistes])

  useEffect(() => {
    const onKeyDown = (e) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  const runAction = async (nom, action) => {
    setBusy(nom)
    try { await action() } catch (err) { showToast(err.message, true) } finally { setBusy(null) }
  }

  const enregistrer = () => runAction('enregistrer', async () => {
    if (!form.organisation.trim()) {
      showToast("Indique au moins l'organisation visée (entreprise ou cabinet).", true)
      return
    }
    const corps = { ...form, next_action_note: form.next_action_note.trim() || null }
    // Dates : on n'envoie que ce qui a changé, pour ne pas écraser l'heure
    // d'une interaction enregistrée d'un clic par un simple « minuit ».
    for (const champ of ['derniere_interaction', 'next_action_date']) {
      if (form[champ] === jourISO(piste[champ])) delete corps[champ]
      else corps[champ] = form[champ] || null
    }
    for (const champ of ['id', 'historique', 'offres', 'created_at', 'updated_at']) delete corps[champ]
    const enregistree = creation ? await api.addPiste(corps) : await api.updatePiste(piste.id, corps)
    showToast(creation ? 'Piste ajoutée.' : 'Piste enregistrée.')
    onSaved(enregistree, true)
  })

  const noter = () => runAction('interaction', async () => {
    const maj = await api.pisteInteraction(piste.id, {
      type: interaction.type, texte: interaction.texte,
      // Aujourd'hui : on laisse le serveur horodater (heure réelle, pas minuit).
      ...(interaction.date && interaction.date !== aujourdhuiISO() ? { date: interaction.date } : {}),
    })
    showToast(`${PISTE_INTERACTIONS[interaction.type]} notée — elle comptera dans ton justificatif France Travail.`)
    setInteraction({ type: 'message', date: aujourdhuiISO(), texte: '' })
    setForm((f) => ({ ...f, derniere_interaction: jourISO(maj.derniere_interaction) }))
    onSaved(maj, false)
  })

  const supprimer = () => runAction('supprimer', async () => {
    if (!window.confirm(`Supprimer la piste « ${piste.organisation} » et tout son historique ?`)) return
    await api.deletePiste(piste.id)
    showToast('Piste supprimée.')
    onDeleted(piste.id)
  })

  const liees = form.offres_liees.map((id) => offres.find((o) => o.id === id) || piste.offres?.find((o) => o.id === id) || { id, title: `Offre n° ${id}`, company: '' })
  const organisation = form.organisation.trim().toLowerCase()
  // Offres ouvertes non encore liées — celles de la même entreprise d'abord.
  const candidates = offres
    .filter((o) => !form.offres_liees.includes(o.id) && !STATUTS_CLOS.includes(o.status))
    .sort((a, b) => {
      const proche = (o) => (organisation && (o.company || '').toLowerCase().includes(organisation) ? 0 : 1)
      return proche(a) - proche(b) || (a.company || '').localeCompare(b.company || '', 'fr')
    })
  const historique = [...(piste.historique || [])].reverse()

  return (
    <>
      <div className="drawer-backdrop" onClick={onClose} />
      <div className="drawer piste-fiche" role="dialog" aria-modal="true" aria-labelledby="piste-fiche-titre" style={{ width: 'min(620px, 94vw)' }}>
        <button className="close" aria-label="Fermer" onClick={onClose}>✕</button>
        <h2 id="piste-fiche-titre">{creation ? 'Nouvelle piste' : piste.organisation}</h2>
        <p className="hint">
          Une piste = une organisation visée et, si tu en as une, la personne par qui passer.
          Seule l'organisation est obligatoire : le reste se complète au fil des échanges.
        </p>

        <div className="section-title">Organisation</div>
        <div className="form-grid">
          <label htmlFor="piste-organisation">Organisation *</label>
          <input id="piste-organisation" type="text" list="piste-entreprises" required autoFocus={creation}
            placeholder="Entreprise, cabinet…" value={form.organisation}
            onChange={(e) => set('organisation', e.target.value)} />
          <datalist id="piste-entreprises">
            {entreprises.map((nom) => <option key={nom} value={nom} />)}
          </datalist>
          <label htmlFor="piste-type">Type</label>
          <select id="piste-type" value={form.type_organisation} onChange={(e) => set('type_organisation', e.target.value)}>
            {Object.entries(PISTE_TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <label htmlFor="piste-statut">Statut</label>
          <select id="piste-statut" value={form.statut} onChange={(e) => set('statut', e.target.value)}>
            {Object.entries(PISTE_STATUT_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </div>

        <div className="section-title">Personne (facultatif)</div>
        <div className="form-grid">
          <label htmlFor="piste-nom">Nom</label>
          <input id="piste-nom" type="text" value={form.personne_nom} onChange={(e) => set('personne_nom', e.target.value)} />
          <label htmlFor="piste-role">Rôle</label>
          <input id="piste-role" type="text" placeholder="ex. Directrice qualité, consultant du cabinet…" value={form.personne_role} onChange={(e) => set('personne_role', e.target.value)} />
          <label htmlFor="piste-lien">Lien</label>
          <input id="piste-lien" type="text" inputMode="url" placeholder="Profil LinkedIn, page de l'équipe…" value={form.personne_lien} onChange={(e) => set('personne_lien', e.target.value)} />
          <label htmlFor="piste-email">Email</label>
          <input id="piste-email" type="text" inputMode="email" autoComplete="off" value={form.personne_email} onChange={(e) => set('personne_email', e.target.value)} />
          <label htmlFor="piste-telephone">Téléphone</label>
          <input id="piste-telephone" type="text" inputMode="tel" autoComplete="off" value={form.personne_telephone} onChange={(e) => set('personne_telephone', e.target.value)} />
          <label htmlFor="piste-origine">Origine du contact</label>
          <input id="piste-origine" type="text" list="piste-origines" placeholder="Ancien collègue, meetup, cooptation…" value={form.origine} onChange={(e) => set('origine', e.target.value)} />
          <datalist id="piste-origines">
            {ORIGINES.map((o) => <option key={o} value={o} />)}
          </datalist>
          <label htmlFor="piste-canal">Canal</label>
          <select id="piste-canal" value={form.canal} onChange={(e) => set('canal', e.target.value)}>
            <option value="">Non précisé</option>
            {Object.entries(PISTE_CANAUX).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </div>

        <div className="section-title">Suite à donner</div>
        <div className="form-grid">
          <label htmlFor="piste-action-date">Prochaine action le</label>
          <input id="piste-action-date" type="date" value={form.next_action_date} onChange={(e) => set('next_action_date', e.target.value)} />
          <label htmlFor="piste-action-note">Quoi</label>
          <input id="piste-action-note" type="text" placeholder="ex. Rappeler, envoyer le CV, proposer un café…" value={form.next_action_note} onChange={(e) => set('next_action_note', e.target.value)} />
          <label htmlFor="piste-derniere">Dernière interaction</label>
          <input id="piste-derniere" type="date" max={aujourdhuiISO()} value={form.derniere_interaction} onChange={(e) => set('derniere_interaction', e.target.value)} />
        </div>

        <label className="section-title" htmlFor="piste-notes" style={{ display: 'block' }}>Notes</label>
        <textarea id="piste-notes" rows={4} placeholder="Contexte, ce qui a été dit, ce qu'il ne faut pas oublier…" value={form.notes} onChange={(e) => set('notes', e.target.value)} />

        <label className="section-title" htmlFor="piste-offre" style={{ display: 'block' }}>Offres liées</label>
        <div className="actions-row" style={{ margin: '4px 0' }}>
          {liees.map((o) => (
            <span key={o.id} className="chip">
              {o.title}{o.company ? ` — ${o.company}` : ''}
              <button type="button" className="piste-retirer" aria-label={`Retirer l'offre ${o.title}`}
                onClick={() => set('offres_liees', form.offres_liees.filter((id) => id !== o.id))}>✕</button>
            </span>
          ))}
          <select id="piste-offre" value="" style={{ maxWidth: '100%' }}
            onChange={(e) => e.target.value && set('offres_liees', [...form.offres_liees, Number(e.target.value)])}>
            <option value="">{candidates.length ? 'Lier une offre du suivi…' : 'Aucune offre ouverte à lier'}</option>
            {candidates.map((o) => <option key={o.id} value={o.id}>{o.company || 'Entreprise non précisée'} — {o.title}</option>)}
          </select>
        </div>

        <div className="actions-row" style={{ marginTop: 16 }}>
          <button className="primary" onClick={enregistrer} disabled={busy !== null}>
            {busy === 'enregistrer' ? (<><span className="spin" />Enregistrement…</>) : (creation ? 'Ajouter la piste' : 'Enregistrer')}
          </button>
          <button className="secondary" onClick={onClose}>Annuler</button>
          {!creation && (
            <button className="danger" style={{ marginLeft: 'auto' }} onClick={supprimer} disabled={busy !== null}>Supprimer</button>
          )}
        </div>

        {!creation && (
          <>
            <div className="section-title">Noter une interaction</div>
            <p className="hint" style={{ margin: '0 0 6px' }}>
              Chaque interaction notée est une démarche : elle apparaît dans le justificatif de recherche
              d'emploi (Sources & réglages).
            </p>
            <div className="actions-row" style={{ margin: '4px 0' }}>
              <select aria-label="Type d'interaction" value={interaction.type} onChange={(e) => setInteraction({ ...interaction, type: e.target.value })}>
                {Object.entries(PISTE_INTERACTIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select>
              <input type="date" aria-label="Date de l'interaction" max={aujourdhuiISO()} value={interaction.date} onChange={(e) => setInteraction({ ...interaction, date: e.target.value })} />
              <input type="text" aria-label="Précision (facultatif)" placeholder="Précision (facultatif)" style={{ flex: 1, minWidth: 160 }} value={interaction.texte} onChange={(e) => setInteraction({ ...interaction, texte: e.target.value })} />
              <button className="secondary" onClick={noter} disabled={busy !== null}>Noter</button>
            </div>

            <div className="section-title">Historique</div>
            <ul className="piste-historique">
              {historique.map((e, i) => (
                <li key={i}>
                  <span className="hint">{formatDate(e.date)}</span>{' '}
                  {e.statut
                    ? <>Statut : <b>{PISTE_STATUT_LABELS[e.statut] || e.statut}</b></>
                    : <><b>{PISTE_INTERACTIONS[e.interaction] || e.interaction}</b>{e.texte ? ` — ${e.texte}` : ''}</>}
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </>
  )
}

export default function Pistes() {
  const [pistes, setPistes] = useState(null)
  const [aTraiter, setATraiter] = useState([])
  const [failed, setFailed] = useState(false)
  const [filtre, setFiltre] = useState('')        // '' = toutes les pistes en cours (hors « clos »)
  const [recherche, setRecherche] = useState('')
  const [fiche, setFiche] = useState(null)
  const [busy, setBusy] = useState(null)
  const showToast = useToast()

  const load = useCallback(async () => {
    try {
      const [liste, dues] = await Promise.all([api.pistes(), api.pistesATraiter()])
      setPistes(liste)
      setATraiter(dues)
      setFailed(false)
    } catch (err) {
      setFailed(true)
      setPistes((actuelles) => actuelles || [])
      showToast(`Pistes indisponibles : ${err.message}`, true)
    }
  }, [showToast])

  useEffect(() => { load() }, [load])

  const runAction = async (nom, action) => {
    setBusy(nom)
    try { await action(); await load() } catch (err) { showToast(err.message, true) } finally { setBusy(null) }
  }

  const interaction = (piste, type) => runAction(`${type}:${piste.id}`, async () => {
    const statut = statutApres(piste, type)
    await api.pisteInteraction(piste.id, { type, ...(statut ? { statut } : {}) })
    showToast(`${PISTE_INTERACTIONS[type]} notée pour ${piste.organisation}`
      + (statut ? ` — passée en « ${PISTE_STATUT_LABELS[statut]} ».` : '.'))
  })

  const changerStatut = (piste, statut) => runAction(`statut:${piste.id}`, async () => {
    await api.updatePiste(piste.id, { statut })
    showToast(`${piste.organisation} : ${PISTE_STATUT_LABELS[statut]}.`)
  })

  const actionFaite = (piste) => runAction(`fait:${piste.id}`, async () => {
    await api.updatePiste(piste.id, { next_action_date: null, next_action_note: null })
    showToast('Action faite — pense à planifier la suivante si la piste reste ouverte.')
  })

  const comptes = useMemo(() => {
    const c = Object.fromEntries(Object.keys(PISTE_STATUT_LABELS).map((s) => [s, 0]))
    ;(pistes || []).forEach((p) => { c[p.statut] = (c[p.statut] || 0) + 1 })
    return c
  }, [pistes])

  if (pistes === null) return <Chargement texte="Chargement des pistes…" />

  const parId = Object.fromEntries(pistes.map((p) => [p.id, p]))
  const terme = recherche.trim().toLowerCase()
  const visibles = pistes.filter((p) => {
    if (filtre ? p.statut !== filtre : p.statut === 'clos') return false
    if (!terme) return true
    return [p.organisation, p.personne_nom, p.personne_role, p.origine, p.notes, PISTE_TYPES[p.type_organisation]]
      .join(' ').toLowerCase().includes(terme)
  })
  const enCours = pistes.length - comptes.clos
  const groupes = Object.keys(PISTE_STATUT_LABELS)
    .map((statut) => [statut, visibles.filter((p) => p.statut === statut)])
    .filter(([, liste]) => liste.length > 0)

  const boutonsRapides = (piste) => {
    const versMessage = statutApres(piste, 'message')
    const versEchange = statutApres(piste, 'echange')
    return (
      <>
        <button className="secondary" disabled={busy !== null} onClick={() => interaction(piste, 'message')}
          title="Met à jour la dernière interaction et ajoute une ligne d'historique">
          ✉️ Message envoyé{versMessage ? ` → ${PISTE_STATUT_LABELS[versMessage]}` : ''}
        </button>
        <button className="secondary" disabled={busy !== null} onClick={() => interaction(piste, 'echange')}
          title="Met à jour la dernière interaction et ajoute une ligne d'historique">
          💬 J'ai eu un échange aujourd'hui{versEchange ? ` → ${PISTE_STATUT_LABELS[versEchange]}` : ''}
        </button>
      </>
    )
  }

  return (
    <div>
      <h1>Pistes</h1>
      <p className="page-sub">
        Le marché caché : réseau, cabinets, approche directe, candidatures spontanées. Une seule question — qui contacter ensuite ?
      </p>

      {failed && (
        <div className="card">
          <p className="hint">Les pistes n'ont pas pu être chargées.</p>
          <button className="secondary" onClick={load}>Réessayer</button>
        </div>
      )}

      {!failed && pistes.length === 0 && (
        <div className="card etat-vide">
          <div className="etat-vide-icone" aria-hidden="true">🤝</div>
          <h2>Les postes qui ne passent pas par une annonce se suivent ici</h2>
          <p>
            Un poste de Test Manager se joue souvent avant l'annonce : un ancien collègue qui monte une équipe,
            un cabinet qui te garde en tête, un éditeur approché directement, une candidature spontanée.
          </p>
          <p>
            Note chaque piste — une organisation et, si tu en as une, la personne par qui passer — puis ce que
            tu comptes faire ensuite. L'onglet te rappelle qui relancer et quand ; il ne change jamais un statut
            à ta place, et chaque prise de contact compte dans ton justificatif France Travail.
          </p>
          <button className="primary" onClick={() => setFiche({})}>Ajouter ma première piste</button>
        </div>
      )}

      {pistes.length > 0 && (
        <>
          <section className="card pistes-a-traiter" aria-labelledby="pistes-a-traiter-titre">
            <h2 id="pistes-a-traiter-titre">À traiter aujourd'hui{aTraiter.length > 0 ? ` (${aTraiter.length})` : ''}</h2>
            {aTraiter.length === 0 && (
              <p className="hint" style={{ margin: 0 }}>
                Rien d'urgent : aucune action due, aucune relance à faire. Le bon moment pour ouvrir une nouvelle piste.
              </p>
            )}
            {aTraiter.map((item) => {
              const piste = parId[item.piste_id]
              if (!piste) return null
              const [icone, etiquette] = MOTIFS[item.motif] || ['•', item.motif]
              return (
                <div key={`${item.motif}-${item.piste_id}`} className="piste-due">
                  <div className="piste-due-texte">
                    <span className="chip">{icone} {etiquette}</span>
                    <button className="piste-lien" onClick={() => setFiche(piste)}>{item.libelle}</button>
                  </div>
                  <div className="piste-actions">
                    {item.motif === 'action' && (
                      <button className="secondary" disabled={busy !== null} onClick={() => actionFaite(piste)}>✓ C'est fait</button>
                    )}
                    {item.motif === 'relance' && (
                      <button className="secondary" disabled={busy !== null} onClick={() => interaction(piste, 'relance')}>🔁 Relance envoyée</button>
                    )}
                    {item.motif === 'reprise' && (
                      <button className="secondary" disabled={busy !== null} onClick={() => interaction(piste, 'message')}>✉️ Message envoyé</button>
                    )}
                    <button className="secondary" onClick={() => setFiche(piste)}>Ouvrir</button>
                  </div>
                </div>
              )
            })}
          </section>

          <div className="filters">
            <input type="text" aria-label="Rechercher une piste" placeholder="Rechercher (organisation, personne, notes…)"
              value={recherche} onChange={(e) => setRecherche(e.target.value)} />
            <button className="primary" onClick={() => setFiche({})}>+ Ajouter une piste</button>
            <button className="secondary" onClick={() => {
              if (DEMO) { showToast("Export CSV disponible uniquement dans l'application locale (démo en ligne).", true); return }
              downloadFile(api.pistesCsvUrl())
            }}>Exporter (CSV)</button>
          </div>

          <div className="pistes-statuts" role="group" aria-label="Filtrer par statut">
            <button className={`chip piste-filtre ${filtre === '' ? 'actif' : ''}`} aria-pressed={filtre === ''} onClick={() => setFiltre('')}>
              En cours ({enCours})
            </button>
            {Object.entries(PISTE_STATUT_LABELS).map(([statut, libelle]) => (
              <button key={statut} className={`chip piste-filtre ${filtre === statut ? 'actif' : ''}`}
                aria-pressed={filtre === statut} onClick={() => setFiltre(filtre === statut ? '' : statut)}>
                {libelle} ({comptes[statut]})
              </button>
            ))}
          </div>

          {groupes.length === 0 && (
            <div className="card">
              <p className="hint" style={{ margin: 0 }}>
                {terme
                  ? `Aucune piste ne correspond à « ${recherche.trim()} ».`
                  : filtre
                    ? `Aucune piste au statut « ${PISTE_STATUT_LABELS[filtre]} ».`
                    : 'Toutes tes pistes sont closes — ajoute-en une nouvelle pour relancer la machine.'}
              </p>
            </div>
          )}

          {groupes.map(([statut, liste]) => (
            <section className="card" key={statut} aria-labelledby={`pistes-groupe-${statut}`}>
              <h2 id={`pistes-groupe-${statut}`}>
                <span className="status-pill" style={{ background: PISTE_STATUT_COLORS[statut] }}>{PISTE_STATUT_LABELS[statut]}</span>
                <span className="hint" style={{ marginLeft: 8, fontWeight: 400 }}>{liste.length} piste{liste.length > 1 ? 's' : ''}</span>
              </h2>
              {liste.map((p) => (
                <div className="piste-row" key={p.id}>
                  <div className="piste-main">
                    <button className="piste-lien title" onClick={() => setFiche(p)}>{p.organisation}</button>
                    <span className="chip" style={{ marginLeft: 8 }}>{PISTE_TYPES[p.type_organisation] || p.type_organisation}</span>
                    {(p.personne_nom || p.origine || p.canal) && (
                      <div className="meta">
                        {[
                          p.personne_nom && `${p.personne_nom}${p.personne_role ? ` · ${p.personne_role}` : ''}`,
                          p.origine, PISTE_CANAUX[p.canal],
                        ].filter(Boolean).join(' — ')}
                        {p.personne_lien && <> · <a href={p.personne_lien} target="_blank" rel="noopener noreferrer">profil ↗</a></>}
                      </div>
                    )}
                    <div className="meta">
                      {p.derniere_interaction
                        ? `Dernière interaction ${ilYA(p.derniere_interaction)} (${formatDate(p.derniere_interaction)})`
                        : 'Aucune interaction notée'}
                    </div>
                    {p.next_action_date && (
                      <div className={`meta ${actionDue(p) ? 'warn' : ''}`}>
                        Prochaine action le {formatDate(p.next_action_date)}{p.next_action_note ? ` : ${p.next_action_note}` : ''}
                      </div>
                    )}
                    {p.offres?.length > 0 && (
                      <div className="meta">
                        {p.offres.map((o) => <span key={o.id} className="chip">🎯 {o.title}{o.company ? ` — ${o.company}` : ''}</span>)}
                      </div>
                    )}
                  </div>
                  <div className="piste-actions">
                    <select aria-label={`Statut de la piste ${p.organisation}`} value={p.statut} disabled={busy !== null}
                      onChange={(e) => changerStatut(p, e.target.value)}>
                      {Object.entries(PISTE_STATUT_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                    </select>
                    {p.statut !== 'clos' && boutonsRapides(p)}
                    <button className="secondary" onClick={() => setFiche(p)}>Modifier</button>
                  </div>
                </div>
              ))}
            </section>
          ))}
        </>
      )}

      {fiche !== null && (
        <FichePiste
          key={fiche.id || 'nouvelle'}
          piste={fiche}
          pistes={pistes}
          onClose={() => setFiche(null)}
          onSaved={(maj, fermer) => { setFiche(fermer ? null : maj); load() }}
          onDeleted={() => { setFiche(null); load() }}
        />
      )}
    </div>
  )
}
