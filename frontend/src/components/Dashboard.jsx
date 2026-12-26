import { useEffect, useRef, useState } from 'react'
import { api, DEMO, downloadFile, formatDate, GEM_SCORE, scoreColor, SOURCE_LABELS, STATUS_LABELS } from '../api.js'
import { useToast } from '../App.jsx'
import Chargement from './Chargement.jsx'

function OfferLine({ offer }) {
  return (
    <tr>
      <td>
        <span className="score-badge" style={{ background: scoreColor(offer.final_score), minWidth: 38, height: 26, fontSize: 13 }}>
          {Math.round(offer.final_score)}
        </span>
      </td>
      <td>
        <a href={offer.url} target="_blank" rel="noreferrer" style={{ fontWeight: 600 }}>
          {offer.title}
        </a>
        <div className="hint">
          {offer.company || 'Entreprise non précisée'} — {offer.location || 'Lieu non précisé'}
          {offer.remote ? ' · télétravail' : ''}
        </div>
      </td>
      <td>{offer.contract_type || '—'}</td>
      <td>{SOURCE_LABELS[offer.source] || offer.source}</td>
    </tr>
  )
}

// Ligne « statut + offre + score », partagée par les cartes de relance et de suivi.
function StatusRow({ offer }) {
  return (
    <tr>
      <td style={{ whiteSpace: 'nowrap' }}>
        <span className="chip">{STATUS_LABELS[offer.status] || offer.status}</span>
      </td>
      <td>
        <a href={offer.url} target="_blank" rel="noreferrer" style={{ fontWeight: 600 }}>{offer.title}</a>
        <div className="hint">{offer.company} — {offer.location}</div>
      </td>
      <td>{Math.round(offer.final_score)}</td>
    </tr>
  )
}

export default function Dashboard({ scanning, goToOffers, goToSources }) {
  const [digest, setDigest] = useState(null)
  const [error, setError] = useState(null)
  const [semaine, setSemaine] = useState(null)
  const [bilan, setBilan] = useState(null)
  const [bilanDate, setBilanDate] = useState(null)
  const [bilanEnCours, setBilanEnCours] = useState(false)
  const showToast = useToast()

  const load = async () => {
    try {
      api.weeklySummary().then(setSemaine).catch((e) => showToast(e.message, true))
      // Dernier bilan déjà généré, affiché tel quel : avant, il ne survivait
      // ni à un changement d'onglet ni à un rechargement de la page (issue #31).
      api.lastWeeklyReview().then((dernier) => {
        if (dernier) { setBilan(dernier.bilan); setBilanDate(dernier.created_at) }
      }).catch(() => {})
      setDigest(await api.digestToday())
      setError(null)
    } catch (err) {
      setError(err.message)
    }
  }

  // Au montage puis quand un scan se termine (pas à son démarrage : le digest
  // n'a pas changé et sa reconstruction côté backend est coûteuse).
  const premierRendu = useRef(true)
  useEffect(() => {
    if (premierRendu.current || !scanning) load()
    premierRendu.current = false
  }, [scanning])

  if (error) return <p className="error-text">Erreur : {error}</p>
  if (!digest) return <Chargement />

  const p = digest.payload
  const counts = p.status_counts || {}
  const scan = p.last_scan

  return (
    <div>
      <h1>Tableau de bord</h1>
      <p className="page-sub">Point du {digest.date} — état des lieux de ta recherche</p>

      {p.sources_en_panne?.length > 0 && (
        <div className="card" role="alert" style={{ borderColor: '#f1aeb5', borderLeft: '4px solid #cf222e', padding: '10px 14px' }}>
          {p.sources_en_panne.map((s) => (
            <div key={s.name} className="error-text">
              <b>🚨 {s.label} en panne depuis {s.scans} scans (depuis le {s.depuis})</b> — {s.derniere_erreur}
            </div>
          ))}
          <p className="hint" style={{ margin: '4px 0 0' }}>
            Tant qu'une source est en panne, ses offres te manquent sans bruit : {p.sources_en_panne[0].conseil}.
          </p>
          <div style={{ marginTop: 8 }}>
            <button className="secondary" onClick={goToSources}>Ouvrir Sources & réglages →</button>
          </div>
        </div>
      )}

      <div className="cards-row">
        <div className="stat"><div className="value">{p.total_offers}</div><div className="label">Offres suivies</div></div>
        <div className="stat"><div className="value" style={{ color: '#0969da' }}>{p.new_count}</div><div className="label">Nouvelles (depuis hier)</div></div>
        <div className="stat" title="Statut « Nouvelle » — indépendant du temps, ne disparaît jamais tout seul">
          <div className="value" style={{ color: '#0969da' }}>{counts.nouvelle || 0}</div>
          <div className="label">Jamais ouvertes</div>
        </div>
        <div className="stat"><div className="value" style={{ color: '#8250df' }}>{counts.a_postuler || 0}</div><div className="label">À postuler</div></div>
        <div className="stat"><div className="value" style={{ color: '#9a6700' }}>{counts.postulee || 0}</div><div className="label">Postulées</div></div>
        <div className="stat"><div className="value" style={{ color: '#1a7f37' }}>{counts.entretien || 0}</div><div className="label">Entretiens</div></div>
      </div>

      {p.focus?.length > 0 && (
        <div className="card" style={{ borderLeft: '4px solid #1f6feb' }}>
          <h2>🎯 Focus du jour</h2>
          <table className="simple">
            <tbody>
              {p.focus.map((f, i) => (
                <tr key={f.id}>
                  <td style={{ whiteSpace: 'nowrap', fontWeight: 700, color: '#1f6feb' }}>{i + 1}.</td>
                  <td>
                    <b>{f.label}</b>
                    <div className="hint">
                      <a href={f.url} target="_blank" rel="noreferrer">{f.title}</a> — {f.company}
                    </div>
                  </td>
                  <td>
                    <span className="score-badge" style={{ background: scoreColor(f.final_score), minWidth: 38, height: 26, fontSize: 13 }}>
                      {Math.round(f.final_score)}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {p.todo_today?.length > 0 && (
        <div className="card" style={{ borderColor: '#b6d3f7' }}>
          <h2 style={{ color: '#0969da' }}>🗓️ À faire aujourd'hui ({p.todo_today.length})</h2>
          <table className="simple">
            <tbody>
              {p.todo_today.map((a) => (
                <tr key={a.id}>
                  <td style={{ whiteSpace: 'nowrap' }}>
                    {a.overdue
                      ? <span className="chip offline">⚠️ en retard</span>
                      : <span className="chip">aujourd'hui</span>}
                  </td>
                  <td>
                    <b>{a.action_note || 'Action prévue'}</b>
                    <div className="hint">
                      <a href={a.url} target="_blank" rel="noreferrer">{a.title}</a> — {a.company}
                    </div>
                  </td>
                  <td>{STATUS_LABELS[a.status] || a.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {p.interviews?.length > 0 && (
        <div className="card" style={{ borderColor: '#aceebb' }}>
          <h2 style={{ color: '#1a7f37' }}>🗣️ Prochains entretiens ({p.interviews.length})</h2>
          <button
            className="secondary" style={{ float: 'right', marginTop: -34 }}
            title="Télécharge un fichier .ics (entretiens et actions datées) à ouvrir dans ton agenda : Google, Outlook, téléphone"
            onClick={() => {
              if (DEMO) {
                showToast("Export agenda disponible uniquement dans l'application locale (démo en ligne).", true)
                return
              }
              downloadFile('/api/exports/agenda.ics')
            }}
          >
            📅 Mettre dans mon agenda
          </button>
          <table className="simple">
            <tbody>
              {p.interviews.map((e, i) => (
                <tr key={i}>
                  <td style={{ whiteSpace: 'nowrap' }}>
                    <b>{new Date(e.date).toLocaleDateString('fr-FR', { weekday: 'short', day: '2-digit', month: 'short' })}</b>
                    {' '}
                    {new Date(e.date).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })}
                    {e.aujourdhui && <span className="chip" style={{ marginLeft: 6 }}>aujourd'hui</span>}
                  </td>
                  <td>
                    <a href={e.url} target="_blank" rel="noreferrer" style={{ fontWeight: 600 }}>{e.title}</a>
                    <div className="hint">
                      {e.company}{e.format ? ` · ${e.format}` : ''}{e.interlocuteur ? ` · ${e.interlocuteur}` : ''}
                    </div>
                  </td>
                  <td>{Math.round(e.final_score)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {p.weekly?.goal > 0 && (
        <div className="card">
          <h2>Objectif de la semaine</h2>
          <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
            <div style={{ flex: 1, background: '#cde2fb', borderRadius: 8, height: 14, overflow: 'hidden' }}>
              <div
                style={{
                  width: `${Math.min(100, (p.weekly.sent / p.weekly.goal) * 100)}%`,
                  background: '#2a78d6', height: '100%', borderRadius: 8,
                  transition: 'width .3s',
                }}
              />
            </div>
            <b style={{ whiteSpace: 'nowrap' }}>
              {p.weekly.sent} / {p.weekly.goal} candidature{p.weekly.goal > 1 ? 's' : ''}
              {p.weekly.sent >= p.weekly.goal ? ' ✅' : ''}
            </b>
          </div>
          <p className="hint" style={{ marginBottom: 0 }}>
            Candidatures envoyées depuis lundi. Objectif réglable dans Profil & CV.
          </p>
        </div>
      )}

      {semaine && (
        <div className="card">
          <h2>Bilan de la semaine</h2>
          <div className="actions-row" style={{ flexWrap: 'wrap', marginBottom: 8 }}>
            <span className="chip">Candidatures : <b>{semaine.candidatures_envoyees}</b> / {semaine.objectif_hebdo}</span>
            <span className="chip">Relances : <b>{semaine.relances}</b></span>
            <span className="chip">Entretiens obtenus : <b>{semaine.entretiens_obtenus}</b></span>
            <span className="chip">Offres collectées : <b>{semaine.nouvelles_offres_collectees}</b></span>
            {semaine.relances_en_retard > 0 && (
              <span className="chip offline">Relances en retard : <b>{semaine.relances_en_retard}</b></span>
            )}
            {semaine.actions_en_retard > 0 && (
              <span className="chip offline">Actions en retard : <b>{semaine.actions_en_retard}</b></span>
            )}
          </div>
          <button
            className="secondary" disabled={bilanEnCours}
            onClick={async () => {
              setBilanEnCours(true)
              try {
                const r = await api.weeklyReview()
                setBilan(r.bilan)
                setBilanDate(new Date().toISOString())
              } catch (err) {
                showToast(err.message, true)
              } finally {
                setBilanEnCours(false)
              }
            }}
          >
            {bilanEnCours
              ? (<><span className="spin" style={{ borderTopColor: '#57606a' }} />Analyse de la semaine…</>)
              : (bilan ? '🔄 Régénérer le bilan commenté' : '🧭 Demander le bilan commenté à Claude')}
          </button>
          {bilan && (
            <div className="desc" style={{ marginTop: 10, maxHeight: 'none' }}>
              {bilanDate && (
                <p className="hint" style={{ marginTop: 0 }}>
                  Généré le {new Date(bilanDate).toLocaleString('fr-FR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })}
                </p>
              )}
              {bilan}
            </div>
          )}
        </div>
      )}

      {p.gems?.length > 0 && (
        <div className="card" style={{ borderColor: '#aceebb' }}>
          <h2 style={{ color: '#1a7f37' }}>💎 Pépites à regarder en priorité ({p.gems.length})</h2>
          <p className="hint" style={{ marginTop: 0 }}>Score ≥ {GEM_SCORE}, pas encore traitées.</p>
          <table className="simple">
            <tbody>{p.gems.map((o) => <OfferLine key={o.id} offer={o} />)}</tbody>
          </table>
        </div>
      )}

      {scan && (
        <div className="card">
          <h2>Dernier scan</h2>
          <p className="hint" style={{ marginTop: 0 }}>
            {scan.finished_at ? `Terminé le ${formatDate(scan.finished_at)} (${scan.trigger})` : 'En cours…'} —{' '}
            <b>{scan.new_count}</b> nouvelle(s) offre(s)
            {scan.error_count > 0 && <span className="warn"> · {scan.error_count} erreur(s) de source (voir Sources & réglages)</span>}
          </p>
        </div>
      )}

      <div className="card">
        <h2>Nouvelles offres ({p.new_count})</h2>
        {p.new_offers?.length ? (
          <table className="simple">
            <tbody>{p.new_offers.map((o) => <OfferLine key={o.id} offer={o} />)}</tbody>
          </table>
        ) : (
          <p className="hint">Aucune nouvelle offre depuis hier. Lance un scan ou attends le scan quotidien.</p>
        )}
      </div>

      <div className="card">
        <h2>Top 10 des offres ouvertes</h2>
        {p.top_overall?.length ? (
          <table className="simple">
            <tbody>{p.top_overall.map((o) => <OfferLine key={o.id} offer={o} />)}</tbody>
          </table>
        ) : (
          <p className="hint">Pas encore d'offres. Configure tes sources puis lance un premier scan.</p>
        )}
        <div style={{ marginTop: 10 }}>
          <button className="secondary" onClick={goToOffers}>Voir toutes les offres →</button>
        </div>
      </div>

      {p.to_relaunch?.length > 0 && (
        <div className="card" style={{ borderColor: '#f0b37e' }}>
          <h2 style={{ color: '#bc4c00' }}>⏰ Candidatures à relancer ({p.to_relaunch.length})</h2>
          <p className="hint" style={{ marginTop: 0 }}>
            Postulées ou relancées il y a plus de 7 jours, sans changement depuis.
          </p>
          <table className="simple">
            <tbody>{p.to_relaunch.map((o) => <StatusRow key={o.id} offer={o} />)}</tbody>
          </table>
        </div>
      )}

      {p.to_follow?.length > 0 && (
        <div className="card">
          <h2>
            Candidatures à suivre
            {p.to_follow_total > p.to_follow.length && ` (${p.to_follow.length} sur ${p.to_follow_total})`}
          </h2>
          {p.to_follow_total > p.to_follow.length && (
            <p className="hint">
              + {p.to_follow_total - p.to_follow.length} autre(s) à moins bon score, non affichée(s) ici —
              voir la page Offres.
            </p>
          )}
          <table className="simple">
            <tbody>{p.to_follow.map((o) => <StatusRow key={o.id} offer={o} />)}</tbody>
          </table>
        </div>
      )}
    </div>
  )
}
