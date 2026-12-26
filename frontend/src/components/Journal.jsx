import { useEffect, useState } from 'react'
import { api } from '../api.js'
import { useToast } from '../App.jsx'
import Chargement from './Chargement.jsx'

// Miroir de KINDS (backend/app/services/journal.py) : tout type journalisé
// doit y figurer, sinon son filtre manque et son icône tombe en « • ».
const KIND_META = {
  scan: ['🔎', 'Scan'],
  statut: ['📌', 'Statut'],
  ia: ['🤖', 'IA'],
  ajout: ['➕', 'Ajout'],
  entretien: ['🗣️', 'Entretien'],
  import: ['📥', 'Import'],
  cv: ['📄', 'CV'],
  restauration: ['💾', 'Restauration'],
  rappel: ['🔔', 'Rappel'],
  sauvegarde: ['🗄️', 'Sauvegarde'],
  piste: ['🤝', 'Piste'],
}

const PAGE = 100

export default function Journal() {
  const [entries, setEntries] = useState(null)
  const [failed, setFailed] = useState(false)
  const [retry, setRetry] = useState(0)
  const [kind, setKind] = useState('')
  const [limit, setLimit] = useState(PAGE)
  const [chargement, setChargement] = useState(false)
  const showToast = useToast()

  useEffect(() => {
    setEntries(null)
    setFailed(false)
    setLimit(PAGE)
  }, [kind])

  useEffect(() => {
    setChargement(true)
    api.journal(kind, limit).then(setEntries).catch((err) => {
      setFailed(true)
      setEntries([])
      showToast(`Journal indisponible : ${err.message}`, true)
    }).finally(() => setChargement(false))
  }, [kind, limit, retry, showToast])

  if (entries === null) return <Chargement />

  // Regroupe par jour.
  const byDay = entries.reduce((acc, e) => {
    const day = new Date(e.at).toLocaleDateString('fr-FR', { weekday: 'long', day: '2-digit', month: 'long' })
    ;(acc[day] = acc[day] || []).push(e)
    return acc
  }, {})

  return (
    <div>
      <h1>Journal d'activité</h1>
      <p className="page-sub">Tout ce qui s'est passé : scans, statuts, générations IA, ajouts…</p>

      <div className="filters">
        <select value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">Tous les événements</option>
          {Object.entries(KIND_META).map(([k, [, label]]) => (
            <option key={k} value={k}>{label}</option>
          ))}
        </select>
      </div>

      {failed && (
        <div className="card">
          <p className="hint">Le journal n'a pas pu être chargé.</p>
          <button className="secondary" onClick={() => setRetry((r) => r + 1)}>Réessayer</button>
        </div>
      )}
      {!failed && entries.length === 0 && (
        <div className="card"><p className="hint">Aucun événement pour l'instant — lance un scan !</p></div>
      )}

      {Object.entries(byDay).map(([day, dayEntries]) => (
        <div className="card" key={day}>
          <h2 style={{ textTransform: 'capitalize' }}>{day}</h2>
          <table className="simple">
            <tbody>
              {dayEntries.map((e) => {
                const [icon, label] = KIND_META[e.kind] || ['•', e.kind]
                return (
                  <tr key={e.id}>
                    <td style={{ whiteSpace: 'nowrap' }} className="hint">
                      {new Date(e.at).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })}
                    </td>
                    <td style={{ whiteSpace: 'nowrap' }}><span className="chip">{icon} {label}</span></td>
                    <td>{e.message}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ))}

      {!failed && entries.length > 0 && entries.length >= limit && (
        <button className="secondary" disabled={chargement} onClick={() => setLimit((l) => l + PAGE)}>
          {chargement ? 'Chargement…' : `Charger les ${PAGE} événements précédents`}
        </button>
      )}
    </div>
  )
}
