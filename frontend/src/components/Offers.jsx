import { useCallback, useEffect, useState } from 'react'
import { actionDue, api, checklistAvancement, DEMO, downloadFile, formatDate, GEM_SCORE, scoreColor, SOURCE_LABELS, STATUS_COLORS, STATUS_LABELS, STATUTS_NON_TRAITES } from '../api.js'
import { useToast } from '../App.jsx'
import Chargement from './Chargement.jsx'
import Comparateur from './Comparateur.jsx'
import OfferDetail from './OfferDetail.jsx'
import TriDuMatin from './TriDuMatin.jsx'

function AddOfferModal({ onClose, onCreated }) {
  const [form, setForm] = useState({ url: '', title: '', company: '', location: '', raw_text: '' })
  const [saving, setSaving] = useState(false)
  const showToast = useToast()
  const set = (k, v) => setForm((f) => ({ ...f, [k]: v }))

  const submit = async () => {
    if (!form.title.trim() && !form.raw_text.trim() && !form.url.trim()) {
      showToast('Colle au moins le texte de l’annonce, ou donne un titre ou une URL.', true)
      return
    }
    setSaving(true)
    try {
      const offer = await api.addManualOffer(form)
      showToast(`Offre ajoutée et scorée : ${Math.round(offer.final_score)}/100.`)
      onCreated(offer)
    } catch (err) {
      showToast(err.message, true)
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <div className="drawer-backdrop" onClick={onClose} />
      <div className="drawer" style={{ width: 'min(560px, 94vw)' }}>
        <button className="close" aria-label="Fermer" onClick={onClose}>✕</button>
        <h2>Ajouter une offre à la main</h2>
        <p className="hint">
          Vue sur LinkedIn, Indeed ou ailleurs ? Colle l'annonce ici : elle sera scorée par rapport
          à ton CV et suivie comme les autres. Titre et entreprise sont détectés depuis les deux
          premières lignes si tu les laisses vides.
        </p>
        <div className="section-title">Lien de l'offre</div>
        <input type="text" style={{ width: '100%' }} placeholder="https://…" value={form.url} onChange={(e) => set('url', e.target.value)} />
        <div className="section-title">Texte de l'annonce (collé)</div>
        <textarea rows={10} placeholder={'Titre du poste\nEntreprise\nDescription…'} value={form.raw_text} onChange={(e) => set('raw_text', e.target.value)} />
        <div className="section-title">Titre (optionnel)</div>
        <input type="text" style={{ width: '100%' }} value={form.title} onChange={(e) => set('title', e.target.value)} />
        <div className="section-title">Entreprise / Lieu (optionnels)</div>
        <div style={{ display: 'flex', gap: 8 }}>
          <input type="text" style={{ flex: 1 }} placeholder="Entreprise" value={form.company} onChange={(e) => set('company', e.target.value)} />
          <input type="text" style={{ flex: 1 }} placeholder="Lieu" value={form.location} onChange={(e) => set('location', e.target.value)} />
        </div>
        <div className="actions-row" style={{ marginTop: 16 }}>
          <button className="primary" onClick={submit} disabled={saving}>
            {saving ? (<><span className="spin" />Analyse…</>) : 'Ajouter et scorer'}
          </button>
          <button className="secondary" onClick={onClose}>Annuler</button>
        </div>
      </div>
    </>
  )
}

export default function Offers({ scanning }) {
  const PAGE_SIZE = 50
  const [data, setData] = useState({ total: 0, items: [] })
  const [page, setPage] = useState(0)
  const [filters, setFilters] = useState({
    status: '', source: '', min_score: '', search: '', company: '', sort: 'score', favorite: '',
    still_online: '',
  })
  const [selectedId, setSelectedId] = useState(null)
  const [showAdd, setShowAdd] = useState(false)
  const [showTri, setShowTri] = useState(false)
  const [loading, setLoading] = useState(false)
  const [recherches, setRecherches] = useState([])
  const [nomRecherche, setNomRecherche] = useState(null)
  const [aComparer, setAComparer] = useState([])
  const [comparaison, setComparaison] = useState(null)
  const [rejectSeuil, setRejectSeuil] = useState('')
  const [rejecting, setRejecting] = useState(false)
  const showToast = useToast()

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const params = { ...filters, limit: PAGE_SIZE, offset: page * PAGE_SIZE }
      if (params.favorite === '') delete params.favorite
      setData(await api.offers(params))
    } catch (err) {
      showToast(`Chargement impossible : ${err.message}`, true)
    } finally {
      setLoading(false)
    }
  }, [filters, page, showToast])

  const fermerTri = useCallback(() => { setShowTri(false); load() }, [load])

  const rejectEnMasse = async () => {
    const seuil = Number(rejectSeuil)
    if (!seuil) return
    if (!window.confirm(
      `Rejeter (statut « Fermée ») les offres jamais triées (nouvelle / vue / à postuler) sous `
      + `score ${seuil}, parmi celles correspondant aux filtres actuels (statut, source, entreprise, `
      + `recherche, en ligne). Les candidatures déjà engagées (postulée, relancée, entretien) ne `
      + `sont jamais fermées par cet outil. Action irréversible depuis cet écran.`
    )) return
    setRejecting(true)
    try {
      const { status, source, search, company, still_online } = filters
      const r = await api.bulkReject({ max_score: seuil, status, source, search, company, still_online })
      showToast(`${r.rejected} offre(s) rejetée(s).`)
      setRejectSeuil('')
      setPage(0)
      load()
    } catch (err) {
      showToast(err.message, true)
    } finally {
      setRejecting(false)
    }
  }

  useEffect(() => {
    api.profile().then((p) => setRecherches(p.saved_searches || [])).catch(() => {})
  }, [])

  // Au montage, à chaque changement de filtre/page, et à chaque bascule de scan
  // (recharger au démarrage est voulu ici : requête légère, liste à jour).
  useEffect(() => { load() }, [load, scanning])

  const enregistrerRecherche = async (nom) => {
    const filtres = Object.fromEntries(Object.entries(filters).filter(([, v]) => v !== '' && v !== null))
    const liste = [...recherches.filter((r) => r.nom.toLowerCase() !== nom.toLowerCase()), { nom, filtres }]
    try {
      const p = await api.updateProfile({ saved_searches: liste })
      setRecherches(p.saved_searches || [])
      setNomRecherche(null)
      showToast(`Recherche « ${nom} » enregistrée.`)
    } catch (err) { showToast(err.message, true) }
  }

  const supprimerRecherche = async (nom) => {
    // Ce menu est collé à celui qui RAPPELLE une recherche : un clic dans le
    // mauvais et le filtrage patiemment réglé était perdu sans un mot.
    if (!window.confirm(`Supprimer définitivement la recherche « ${nom} » ?`)) return
    try {
      const p = await api.updateProfile({ saved_searches: recherches.filter((r) => r.nom !== nom) })
      setRecherches(p.saved_searches || [])
      showToast(`Recherche « ${nom} » supprimée.`)
    } catch (err) { showToast(err.message, true) }
  }

  const setFilter = (key, value) => { setPage(0); setFilters((f) => ({ ...f, [key]: value })) }
  const pageCount = Math.max(1, Math.ceil(data.total / PAGE_SIZE))

  const updateStatus = async (offer, status) => {
    try {
      await api.updateOffer(offer.id, { status })
      setData((d) => ({
        ...d,
        items: d.items.map((o) => (o.id === offer.id ? { ...o, status } : o)),
      }))
    } catch (err) {
      showToast(err.message, true)
    }
  }

  const toggleFavorite = async (offer) => {
    try {
      await api.updateOffer(offer.id, { favorite: !offer.favorite })
      setData((d) => ({
        ...d,
        items: d.items.map((o) => (o.id === offer.id ? { ...o, favorite: !o.favorite } : o)),
      }))
    } catch (err) {
      showToast(err.message, true)
    }
  }

  return (
    <div>
      <h1>Offres</h1>
      <p className="page-sub">
        {data.total} offre(s) — classées par pertinence par rapport à ton CV.
        Aucune offre n'est fermée sans ton accord.
      </p>

      <div className="filters">
        <input
          type="text"
          placeholder="Rechercher (titre, entreprise, description)…"
          value={filters.search}
          onChange={(e) => setFilter('search', e.target.value)}
        />
        <select value={filters.status} onChange={(e) => setFilter('status', e.target.value)}>
          <option value="">Tous les statuts</option>
          {Object.entries(STATUS_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select value={filters.source} onChange={(e) => setFilter('source', e.target.value)}>
          <option value="">Toutes les sources</option>
          {Object.entries(SOURCE_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select value={filters.min_score} onChange={(e) => setFilter('min_score', e.target.value)}>
          <option value="">Score min.</option>
          <option value="70">≥ 70 — excellent</option>
          <option value="50">≥ 50 — bon</option>
          <option value="30">≥ 30</option>
        </select>
        <select value={filters.favorite} onChange={(e) => setFilter('favorite', e.target.value)}>
          <option value="">Favoris ou non</option>
          <option value="true">★ Favoris</option>
        </select>
        <select value={filters.still_online} onChange={(e) => setFilter('still_online', e.target.value)}>
          <option value="">En ligne ou pas</option>
          <option value="true">Toujours en ligne</option>
          <option value="false">Plus en ligne ?</option>
        </select>
        <input
          type="text"
          style={{ maxWidth: 160 }}
          placeholder="Entreprise…"
          value={filters.company}
          onChange={(e) => setFilter('company', e.target.value)}
        />
        <select value={filters.sort} onChange={(e) => setFilter('sort', e.target.value)}>
          <option value="score">Tri : score</option>
          <option value="date">Tri : date de collecte</option>
          <option value="published">Tri : date de publication</option>
        </select>
        {recherches.length > 0 && (
          <select
            value=""
            title="Rappeler une recherche enregistrée"
            onChange={(e) => {
              const trouvee = recherches.find((r) => r.nom === e.target.value)
              if (!trouvee) return
              setPage(0)
              setFilters({
                status: '', source: '', min_score: '', search: '', company: '', sort: 'score',
                favorite: '', still_online: '', ...trouvee.filtres,
              })
              showToast(`Recherche « ${trouvee.nom} » appliquée.`)
            }}
          >
            <option value="">⭐ Mes recherches…</option>
            {recherches.map((r) => <option key={r.nom} value={r.nom}>{r.nom}</option>)}
          </select>
        )}
        {nomRecherche === null ? (
          <button className="secondary" title="Enregistrer les filtres actuels"
            onClick={() => setNomRecherche('')}>💾 Enregistrer la recherche</button>
        ) : (
          <>
            <input
              type="text" autoFocus placeholder="Nom de la recherche" style={{ maxWidth: 180 }}
              value={nomRecherche} onChange={(e) => setNomRecherche(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' && nomRecherche.trim()) enregistrerRecherche(nomRecherche.trim()) }}
            />
            <button className="primary" disabled={!nomRecherche.trim()}
              onClick={() => enregistrerRecherche(nomRecherche.trim())}>OK</button>
            <button className="secondary" onClick={() => setNomRecherche(null)}>Annuler</button>
          </>
        )}
        {recherches.length > 0 && (
          <select
            value="" title="Supprimer une recherche enregistrée" style={{ maxWidth: 44 }}
            onChange={(e) => e.target.value && supprimerRecherche(e.target.value)}
          >
            <option value="">🗑️</option>
            {recherches.map((r) => <option key={r.nom} value={r.nom}>{r.nom}</option>)}
          </select>
        )}
        <button className="primary" onClick={() => setShowTri(true)}
          title="Passer les nouvelles offres en revue, une par une, une touche par décision">
          ⚡ Trier les nouvelles
        </button>
        <button className="secondary" onClick={() => setShowAdd(true)}>
          + Ajouter une offre
        </button>
        <button
          className="secondary"
          title="Exporter toutes les offres et leur suivi dans un classeur Excel"
          onClick={() => {
            if (DEMO) {
              showToast("Export Excel disponible uniquement dans l'application locale (démo en ligne).", true)
              return
            }
            downloadFile('/api/offers/export.xlsx')
          }}
        >
          📊 Exporter en Excel
        </button>
      </div>

      <div className="actions-row" style={{ marginBottom: 8, alignItems: 'center' }}>
        <span className="hint">
          Rejeter en masse les offres sous un score (selon les filtres ci-dessus) :
        </span>
        <input
          type="number" min="1" max="99" style={{ maxWidth: 80 }}
          placeholder="Score"
          value={rejectSeuil}
          onChange={(e) => setRejectSeuil(e.target.value)}
        />
        <button className="secondary" disabled={!rejectSeuil || rejecting} onClick={rejectEnMasse}>
          {rejecting ? 'Rejet en cours…' : '🗑️ Rejeter'}
        </button>
      </div>

      {aComparer.length > 0 && (
        <div className="actions-row" style={{ marginBottom: 8 }}>
          <span className="hint">{aComparer.length} offre(s) sélectionnée(s) pour comparaison</span>
          <button className="primary" disabled={aComparer.length !== 2}
            onClick={() => setComparaison(aComparer)}>⚖️ Comparer</button>
          <button className="secondary" onClick={() => setAComparer([])}>Annuler</button>
        </div>
      )}

      <div className="card" style={{ padding: '4px 14px' }}>
        {loading && <Chargement />}
        {!loading && data.items.length === 0 && (
          <p className="hint" style={{ padding: '14px 0' }}>
            Aucune offre pour ces filtres. Lance un scan depuis la barre latérale pour collecter des offres.
          </p>
        )}
        {data.items.map((offer) => (
          <div
            className="offer-row"
            key={offer.id}
            role="button"
            tabIndex={0}
            onClick={() => setSelectedId(offer.id)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSelectedId(offer.id) }
            }}
          >
            <span className="score-badge" style={{ background: scoreColor(offer.final_score) }}>
              {Math.round(offer.final_score)}
            </span>
            <div>
              <div className="title">
                {offer.final_score >= GEM_SCORE && STATUTS_NON_TRAITES.includes(offer.status) && (
                  <span title={`Pépite : score ≥ ${GEM_SCORE}, pas encore traitée`}>💎 </span>
                )}
                {offer.title}
              </div>
              <div className="meta">
                {offer.company || 'Entreprise non précisée'} · {offer.location || 'Lieu non précisé'} · {formatDate(offer.published_at || offer.collected_at)}
              </div>
              <div style={{ marginTop: 5 }}>
                <span className="chip">{SOURCE_LABELS[offer.source] || offer.source}</span>
                {offer.contract_type && <span className="chip">{offer.contract_type}</span>}
                {offer.remote && <span className="chip remote">Télétravail</span>}
                {!offer.still_online && <span className="chip offline">Plus en ligne ?</span>}
                {actionDue(offer) && <span className="chip offline">⏰ action due</span>}
                {checklistAvancement(offer).faites > 0 && (
                  <span className="chip" title="Avancement de la checklist de candidature">
                    ✓ {checklistAvancement(offer).faites}/{checklistAvancement(offer).total}
                  </span>
                )}
                {offer.salary_text && <span className="chip">{offer.salary_text}</span>}
              </div>
            </div>
            <div className="right" onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}>
              <label className="hint" title="Comparer cette offre" style={{ cursor: 'pointer', display: 'block', marginBottom: 4 }}>
                <input
                  type="checkbox"
                  checked={aComparer.includes(offer.id)}
                  onChange={() => setAComparer((liste) => {
                    if (liste.includes(offer.id)) return liste.filter((id) => id !== offer.id)
                    // Deux offres au maximum : la plus ancienne sélection laisse sa place.
                    return [...liste, offer.id].slice(-2)
                  })}
                /> comparer
              </label>
              <button
                className={`fav ${offer.favorite ? 'active' : ''}`}
                title={offer.favorite ? 'Retirer des favoris' : 'Mettre en favori'}
                aria-label={offer.favorite ? 'Retirer des favoris' : 'Mettre en favori'}
                aria-pressed={offer.favorite}
                onClick={() => toggleFavorite(offer)}
              >★</button>
              <div style={{ marginTop: 6 }}>
                <select
                  value={offer.status}
                  onChange={(e) => updateStatus(offer, e.target.value)}
                  // Couleur de BORDURE seulement : le texte reste `color` par défaut
                  // (var(--text)) — le colorer avec STATUS_COLORS tombait sous le seuil
                  // de contraste AA en mode sombre (2,96 à 4,16:1 selon le statut, mesuré).
                  style={{ borderColor: STATUS_COLORS[offer.status], fontWeight: 600 }}
                >
                  {Object.entries(STATUS_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
              </div>
            </div>
          </div>
        ))}
      </div>

      {pageCount > 1 && (
        <div className="actions-row" style={{ justifyContent: 'center', marginTop: 4 }}>
          <button className="secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>← Précédent</button>
          <span className="hint">Page {page + 1} / {pageCount} · {data.total} offres</span>
          <button className="secondary" disabled={page >= pageCount - 1} onClick={() => setPage(page + 1)}>Suivant →</button>
        </div>
      )}

      {showTri && <TriDuMatin onClose={fermerTri} />}
      {showAdd && (
        <AddOfferModal
          onClose={() => setShowAdd(false)}
          onCreated={(offer) => { setShowAdd(false); load(); setSelectedId(offer.id) }}
        />
      )}

      {comparaison && (
        <Comparateur idA={comparaison[0]} idB={comparaison[1]} onClose={() => setComparaison(null)} />
      )}

      {selectedId && (
        <OfferDetail
          offerId={selectedId}
          onClose={() => { setSelectedId(null); load() }}
        />
      )}
    </div>
  )
}
