import { Fragment, useEffect, useRef, useState } from 'react'
import { api, formatDate } from '../api.js'
import { useToast } from '../App.jsx'
import Chargement from './Chargement.jsx'

function TagEditor({ values, onChange, placeholder }) {
  const [input, setInput] = useState('')
  const add = () => {
    const v = input.trim()
    if (v && !values.includes(v)) onChange([...values, v])
    setInput('')
  }
  return (
    <div className="tag-editor">
      {values.map((v) => (
        <span className="tag" key={v}>
          {v}
          <button aria-label={`Retirer « ${v} »`} onClick={() => onChange(values.filter((x) => x !== v))}>✕</button>
        </span>
      ))}
      <input
        type="text"
        value={input}
        placeholder={placeholder}
        onChange={(e) => setInput(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); add() } }}
        onBlur={add}
      />
    </div>
  )
}

// Libellés des critères ; les valeurs par défaut viennent de l'API (source unique : le backend).
const WEIGHT_LABELS = [
  ['titre', 'Adéquation du poste'],
  ['competences', 'Compétences du CV'],
  ['seniorite', 'Niveau / séniorité'],
  ['localisation', 'Localisation'],
  ['contrat', 'Contrat'],
  ['secteur', 'Secteur'],
]

export default function ProfilePage() {
  const [rescoring, setRescoring] = useState(false)
  const [profile, setProfile] = useState(null)
  const [weightDefaults, setWeightDefaults] = useState(null)
  const [saving, setSaving] = useState(false)
  const [showCv, setShowCv] = useState(false)
  const [modifie, setModifie] = useState(false)
  const fileRef = useRef(null)
  const showToast = useToast()

  useEffect(() => {
    api.profile().then(setProfile).catch((err) => showToast(err.message, true))
    api.scoringDefaults().then(setWeightDefaults).catch(() => {})
  }, [showToast])

  // La lettre type est le texte le plus long de l'appli, et un seul bouton
  // « Enregistrer » vit tout en bas : sans ce garde, fermer l'onglet ou
  // recharger la page emportait tout sans un mot.
  useEffect(() => {
    if (!modifie) return undefined
    const prevenir = (e) => { e.preventDefault(); e.returnValue = '' }
    window.addEventListener('beforeunload', prevenir)
    return () => window.removeEventListener('beforeunload', prevenir)
  }, [modifie])

  if (!profile) return <Chargement />

  const set = (key, value) => {
    setModifie(true)
    setProfile((p) => ({ ...p, [key]: value }))
  }

  const save = async () => {
    setSaving(true)
    try {
      const body = {
        letter_template: profile.letter_template,
        target_titles: profile.target_titles,
        skills: profile.skills,
        location_label: profile.location_label,
        location_keywords: profile.location_keywords,
        radius_km: Number(profile.radius_km) || 40,
        remote_ok: profile.remote_ok,
        contracts: profile.contracts,
        excluded_keywords: profile.excluded_keywords,
        sector_bonus: profile.sector_bonus,
        scan_hour: profile.scan_hour,
        scoring_weights: profile.scoring_weights || null,
        weekly_goal: profile.weekly_goal ?? 5,
        search_queries: profile.search_queries || [],
      }
      setProfile(await api.updateProfile(body))
      setModifie(false)
      showToast('Profil enregistré — les scores des offres ont été recalculés.')
    } catch (err) {
      showToast(err.message, true)
    } finally {
      setSaving(false)
    }
  }

  const uploadCv = async (file) => {
    if (!file) return
    try {
      // Fusion, pas remplacement : importer un CV pendant qu'on retouche le
      // profil écrasait silencieusement toutes les retouches non enregistrées.
      // Tant qu'il y a des modifications en attente, on ne reprend du serveur
      // que ce que l'import vient réellement de produire.
      const retour = await api.uploadCv(file)
      const issuDuCv = ['cv_text', 'cv_filename', 'cv_updated_at', 'skills']
      setProfile((p) => (modifie
        ? { ...p, ...Object.fromEntries(issuDuCv.map((champ) => [champ, retour[champ]])) }
        : retour))
      showToast('CV importé : texte extrait, compétences détectées et scores recalculés.')
    } catch (err) {
      showToast(`Import impossible : ${err.message}`, true)
    }
  }

  const toggleContract = (label) => {
    const has = profile.contracts.includes(label)
    set('contracts', has ? profile.contracts.filter((c) => c !== label) : [...profile.contracts, label])
  }

  return (
    <div>
      <h1>Profil & CV</h1>
      <p className="page-sub">C'est sur cette base que les offres sont classées.</p>

      <div className="card">
        <h2>CV</h2>
        <p className="hint" style={{ marginTop: 0 }}>
          Fichier actuel : <b>{profile.cv_filename || 'aucun'}</b>
          {profile.cv_updated_at && ` (importé le ${formatDate(profile.cv_updated_at)})`}
          {' · '}{profile.skills?.length || 0} compétence(s) détectée(s)
        </p>
        <div className="actions-row" style={{ margin: '6px 0' }}>
          <input
            ref={fileRef}
            type="file"
            accept=".pdf,.docx,.txt"
            style={{ display: 'none' }}
            onChange={(e) => uploadCv(e.target.files[0])}
          />
          <button className="primary" onClick={() => fileRef.current.click()}>
            Importer un nouveau CV (PDF / DOCX / TXT)
          </button>
          <button className="secondary" onClick={() => setShowCv(!showCv)}>
            {showCv ? 'Masquer le texte extrait' : 'Voir le texte extrait'}
          </button>
        </div>
        {showCv && <div className="desc" style={{ maxHeight: 260 }}>{profile.cv_text}</div>}
      </div>

      <div className="card">
        <h2>Compétences prises en compte dans le score</h2>
        <TagEditor values={profile.skills || []} onChange={(v) => set('skills', v)} placeholder="Ajouter une compétence…" />
      </div>

      <div className="card">
        <h2>Postes recherchés (score maximal)</h2>
        <p className="hint" style={{ marginTop: 0 }}>
          Les offres dont le titre correspond à l'un de ces intitulés obtiennent la note maximale d'adéquation.
        </p>
        <TagEditor values={profile.target_titles || []} onChange={(v) => set('target_titles', v)} placeholder="Ajouter un intitulé…" />
      </div>

      <div className="card">
        <h2>Requêtes de scan</h2>
        <p className="hint" style={{ marginTop: 0 }}>
          Les recherches envoyées à chaque site d'emploi lors d'un scan (autour de Lyon + variantes
          télétravail automatiques). Les 8 premières sont envoyées à l'APEC, à HelloWork et à
          Free-Work ; les sources à clé (quotas) n'en prennent que 2 à 4. L'ordre compte : mets
          les plus importantes en tête. Vide = requêtes QA par défaut.
        </p>
        <TagEditor
          values={profile.search_queries || []}
          onChange={(v) => set('search_queries', v)}
          placeholder="Ajouter une requête (ex. « test automation »)…"
        />
      </div>

      <div className="card">
        <h2>Critères de recherche</h2>
        <div className="form-grid">
          <label>Zone de recherche</label>
          <input type="text" value={profile.location_label} onChange={(e) => set('location_label', e.target.value)} />

          <label>Villes / mots-clés de zone</label>
          <TagEditor values={profile.location_keywords || []} onChange={(v) => set('location_keywords', v)} placeholder="Ajouter une ville…" />

          <label>Rayon (km)</label>
          <input type="number" min="5" max="200" value={profile.radius_km} onChange={(e) => set('radius_km', e.target.value)} style={{ width: 100 }} />

          <label>Full remote accepté</label>
          <input type="checkbox" checked={profile.remote_ok} onChange={(e) => set('remote_ok', e.target.checked)} />

          <label>Contrats</label>
          <div>
            {['CDI', 'Freelance / Portage', 'CDD', 'Intérim / Mission'].map((c) => (
              <label key={c} style={{ marginRight: 16 }}>
                <input type="checkbox" checked={profile.contracts.includes(c)} onChange={() => toggleContract(c)} /> {c}
              </label>
            ))}
          </div>

          <label>Secteurs bonus (déjà pratiqués)</label>
          <TagEditor values={profile.sector_bonus || []} onChange={(v) => set('sector_bonus', v)} placeholder="Ajouter un secteur…" />

          <label>Mots-clés exclus</label>
          <TagEditor values={profile.excluded_keywords || []} onChange={(v) => set('excluded_keywords', v)} placeholder="ex. une entreprise à éviter…" />

          <label>Heure du scan quotidien</label>
          <input type="time" value={profile.scan_hour} onChange={(e) => set('scan_hour', e.target.value)} style={{ width: 120 }} />

          <label>Objectif de candidatures / semaine</label>
          <input
            type="number" min="0" max="50" value={profile.weekly_goal ?? 5} style={{ width: 100 }}
            onChange={(e) => set('weekly_goal', Math.max(0, Number(e.target.value) || 0))}
          />
        </div>
      </div>

      <div className="card">
        <h2>Pondérations du score</h2>
        <p className="hint" style={{ marginTop: 0 }}>
          Le poids de chaque critère dans le classement. Le total est libre : le score est
          toujours ramené sur 100. Enregistrer recalcule toutes les offres.
        </p>
        {!weightDefaults && <Chargement texte="Chargement des pondérations…" />}
        {weightDefaults && (
          <>
            <div className="form-grid" style={{ maxWidth: 480 }}>
              {WEIGHT_LABELS.map(([key, label]) => {
                const weights = profile.scoring_weights || {}
                const def = weightDefaults[key] ?? 0
                const value = weights[key] ?? def
                return (
                  <Fragment key={key}>
                    <label>{label}</label>
                    <div>
                      <input
                        type="number" min="0" max="100" value={value} style={{ width: 80 }}
                        onChange={(e) => set('scoring_weights', {
                          ...Object.fromEntries(WEIGHT_LABELS.map(([k]) => [k, weights[k] ?? (weightDefaults[k] ?? 0)])),
                          [key]: Math.max(0, Number(e.target.value) || 0),
                        })}
                      />
                      <span className="hint" style={{ marginLeft: 8 }}>défaut : {def}</span>
                    </div>
                  </Fragment>
                )
              })}
            </div>
            <p className="hint">
              Total actuel :{' '}
              <b>{WEIGHT_LABELS.reduce((sum, [k]) => sum + ((profile.scoring_weights || {})[k] ?? (weightDefaults[k] ?? 0)), 0)}</b>
              {' '}· <button className="secondary" style={{ padding: '3px 10px', fontSize: 12 }}
                onClick={() => set('scoring_weights', null)}>Revenir aux défauts</button>
              {' '}· <button className="secondary" style={{ padding: '3px 10px', fontSize: 12 }}
                disabled={rescoring}
                title="Recalcule le score de toutes les offres avec le profil actuel"
                onClick={async () => {
                  setRescoring(true)
                  try {
                    const r = await api.rescore()
                    showToast(`${r.rescored} offre(s) recalculée(s).`)
                  } catch (err) {
                    showToast(err.message, true)
                  } finally {
                    setRescoring(false)
                  }
                }}>{rescoring ? 'Recalcul…' : 'Recalculer toutes les offres'}</button>
            </p>
          </>
        )}
      </div>

      <div className="card">
        <h2>Lettre de motivation type</h2>
        <p className="hint" style={{ marginTop: 0 }}>
          Base utilisée par Claude pour générer une lettre adaptée à chaque offre.
        </p>
        <textarea rows={14} value={profile.letter_template} onChange={(e) => set('letter_template', e.target.value)} />
      </div>

      <div className="actions-row">
        <button className="primary" onClick={save} disabled={saving}>
          {saving ? (<><span className="spin" />Enregistrement…</>) : 'Enregistrer le profil (et recalculer les scores)'}
        </button>
      </div>
    </div>
  )
}
