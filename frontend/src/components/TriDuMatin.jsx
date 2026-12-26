import { useCallback, useEffect, useRef, useState } from 'react'
import { api, formatDate, scoreColor, SOURCE_LABELS } from '../api.js'
import { useToast } from '../App.jsx'
import Chargement from './Chargement.jsx'

// Le geste quotidien : passer en revue les offres « Nouvelles », une par une,
// et décider en une touche. Avant, il fallait ouvrir chaque ligne et changer
// son statut au menu déroulant — 4 à 5 gestes par offre, tous les matins.
const DECISIONS = [
  { touche: 'p', statut: 'a_postuler', libelle: 'À postuler', classe: 'primary', verbe: 'rangée dans « À postuler »' },
  { touche: 'v', statut: 'vue', libelle: 'Vue, à revoir', classe: 'secondary', verbe: 'marquée « Vue »' },
  { touche: 'x', statut: 'fermee', libelle: 'Écarter', classe: 'secondary', verbe: 'écartée (« Fermée »)' },
]
const LOT = 50

export default function TriDuMatin({ onClose }) {
  const [file, setFile] = useState(null)        // offres à trier (résumés)
  const [total, setTotal] = useState(0)
  const [rang, setRang] = useState(0)
  const [detail, setDetail] = useState(null)
  const [busy, setBusy] = useState(false)
  const [derniere, setDerniere] = useState(null) // { id, titre, rang } pour annuler
  const [bilan, setBilan] = useState({ a_postuler: 0, vue: 0, fermee: 0 })
  const showToast = useToast()
  const boite = useRef(null)

  useEffect(() => {
    api.offers({ status: 'nouvelle', sort: 'score', limit: LOT, offset: 0 })
      .then((r) => { setFile(r.items); setTotal(r.total) })
      .catch((err) => { showToast(`Chargement impossible : ${err.message}`, true); onClose() })
  }, [showToast, onClose])

  const courante = file && rang < file.length ? file[rang] : null

  useEffect(() => {
    setDetail(null)
    if (!courante) return undefined
    let actif = true
    api.offer(courante.id).then((o) => { if (actif) setDetail(o) }).catch(() => {})
    return () => { actif = false }
  }, [courante])

  const decider = useCallback(async (decision) => {
    if (!courante || busy) return
    setBusy(true)
    try {
      await api.updateOffer(courante.id, { status: decision.statut })
      setBilan((b) => ({ ...b, [decision.statut]: b[decision.statut] + 1 }))
      setDerniere({ id: courante.id, titre: courante.title, rang, statut: decision.statut })
      setRang((r) => r + 1)
    } catch (err) {
      showToast(err.message, true)
    } finally {
      setBusy(false)
    }
  }, [courante, busy, rang, showToast])

  const annuler = useCallback(async () => {
    if (!derniere || busy) return
    setBusy(true)
    try {
      await api.updateOffer(derniere.id, { status: 'nouvelle' })
      setBilan((b) => ({ ...b, [derniere.statut]: Math.max(0, b[derniere.statut] - 1) }))
      setRang(derniere.rang)
      setDerniere(null)
      showToast('Décision annulée : l’offre est de nouveau « Nouvelle ».')
    } catch (err) {
      showToast(err.message, true)
    } finally {
      setBusy(false)
    }
  }, [derniere, busy, showToast])

  // Phase de capture + arrêt de la propagation : les raccourcis globaux de
  // l'appli (D, O, K… = changer de page) ne doivent pas se déclencher ici.
  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return
      e.stopImmediatePropagation()
      const touche = e.key.toLowerCase()
      if (touche === 'escape') { e.preventDefault(); onClose(); return }
      const decision = DECISIONS.find((d) => d.touche === touche)
      if (decision) { e.preventDefault(); decider(decision); return }
      if (touche === 'arrowright' || touche === 's') { e.preventDefault(); setRang((r) => r + 1) }
      if (touche === 'z') { e.preventDefault(); annuler() }
      if (touche === 'o' && courante?.url) { e.preventDefault(); window.open(courante.url, '_blank', 'noopener') }
    }
    window.addEventListener('keydown', onKeyDown, true)
    return () => window.removeEventListener('keydown', onKeyDown, true)
  }, [decider, annuler, courante, onClose])

  useEffect(() => { boite.current?.focus() }, [file])

  const traitees = bilan.a_postuler + bilan.vue + bilan.fermee

  return (
    <>
      <div className="drawer-backdrop" onClick={onClose} />
      <div
        className="drawer tri" style={{ width: 'min(680px, 96vw)' }}
        role="dialog" aria-modal="true" aria-label="Tri des nouvelles offres" tabIndex={-1} ref={boite}
      >
        <button className="close" aria-label="Fermer le tri" onClick={onClose}>✕</button>
        <h2>Tri des nouvelles offres</h2>
        {file === null && <Chargement />}

        {file !== null && !courante && (
          <div className="tri-fin">
            <p style={{ fontSize: 16, fontWeight: 600 }}>
              {file.length === 0 ? 'Aucune nouvelle offre à trier. 🎉' : 'Tri terminé pour ce lot.'}
            </p>
            {traitees > 0 && (
              <p className="hint">
                {bilan.a_postuler} à postuler · {bilan.vue} à revoir · {bilan.fermee} écartée(s).
                {total > file.length && ` Il en reste ${total - file.length} — rouvre le tri pour le lot suivant.`}
              </p>
            )}
            <div className="actions-row">
              {derniere && <button className="secondary" onClick={annuler} disabled={busy}>↩ Annuler la dernière (Z)</button>}
              <button className="primary" onClick={onClose}>Fermer</button>
            </div>
          </div>
        )}

        {courante && (
          <>
            <p className="hint" aria-live="polite" style={{ marginTop: 0 }}>
              Offre {rang + 1} sur {file.length}{total > file.length ? ` (lot de ${LOT} sur ${total})` : ''} — les mieux notées d'abord.
            </p>
            <div className="tri-carte">
              <div style={{ display: 'flex', gap: 12, alignItems: 'flex-start' }}>
                <span className="score-badge" style={{ background: scoreColor(courante.final_score) }}>
                  {Math.round(courante.final_score)}
                </span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 700, fontSize: 17 }}>{courante.title}</div>
                  <div className="company" style={{ marginBottom: 4 }}>
                    {courante.company || 'Entreprise non précisée'} · {courante.location || 'Lieu non précisé'}
                  </div>
                  <div className="hint">
                    {[courante.contract_type, courante.salary_text, courante.remote && 'Télétravail complet',
                      SOURCE_LABELS[courante.source] || courante.source,
                      courante.published_at && `publiée le ${formatDate(courante.published_at)}`,
                      !courante.still_online && 'plus en ligne ?',
                    ].filter(Boolean).join(' · ')}
                  </div>
                </div>
              </div>
              {detail?.ai_reason && <p className="tri-avis"><strong>Avis IA :</strong> {detail.ai_reason}</p>}
              <div className="desc tri-desc">
                {detail ? (detail.description || 'Pas de description.') : 'Chargement de l’annonce…'}
              </div>
              {courante.url && (
                <a href={courante.url} target="_blank" rel="noopener noreferrer">Ouvrir l'annonce sur le site (O) ↗</a>
              )}
            </div>
            <div className="actions-row tri-actions">
              {DECISIONS.map((d) => (
                <button key={d.statut} className={d.classe} disabled={busy} onClick={() => decider(d)}>
                  {d.libelle} <kbd>{d.touche.toUpperCase()}</kbd>
                </button>
              ))}
              <button className="secondary" disabled={busy} onClick={() => setRang((r) => r + 1)}>
                Passer <kbd>→</kbd>
              </button>
              {derniere && (
                <button className="secondary" disabled={busy} onClick={annuler} title={`Annuler : « ${derniere.titre} »`}>
                  ↩ Annuler <kbd>Z</kbd>
                </button>
              )}
            </div>
            <p className="hint">
              « Écarter » passe l'offre en « Fermée » : c'est toi qui décides, jamais le scan. Échap pour quitter.
            </p>
          </>
        )}
      </div>
    </>
  )
}
