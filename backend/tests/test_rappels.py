"""Sprint 35 : rappel de la veille (entretien ou action datée prévus demain)."""
from datetime import timedelta

from app.models import Offer, local_now
from app.services.rappels import echeances_de_demain, rappel_html


def _offre(db, source_id="r1", **kw):
    offer = Offer(fingerprint=f"fp-{source_id}", source="apec", source_id=source_id,
                  title="Test Manager", company="Éditeur santé", url="https://exemple.fr",
                  final_score=90.0, **kw)
    db.add(offer)
    db.commit()
    return offer


def test_entretien_de_demain_repere(client, db):
    demain = (local_now() + timedelta(days=1)).replace(hour=14, minute=30, second=0, microsecond=0)
    _offre(db, interviews=[{"date": demain.isoformat(), "format": "Visio", "interlocuteur": "Claire"}])

    echeances = echeances_de_demain(db)
    assert len(echeances["entretiens"]) == 1
    entretien = echeances["entretiens"][0]
    assert entretien["heure"] == "14:30"
    assert entretien["interlocuteur"] == "Claire"
    assert entretien["fiche_prete"] is False      # aucune fiche générée


def test_fiche_preparee_signalee(client, db):
    demain = (local_now() + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    _offre(db, interview_prep="Pitch, points forts…",
           interviews=[{"date": demain.isoformat(), "format": "Sur site"}])
    assert echeances_de_demain(db)["entretiens"][0]["fiche_prete"] is True


def test_aujourdhui_et_apres_demain_ignores(client, db):
    aujourdhui = local_now().replace(hour=11, minute=0, second=0, microsecond=0)
    apres_demain = (local_now() + timedelta(days=2)).replace(hour=11, minute=0, second=0, microsecond=0)
    _offre(db, source_id="r2", interviews=[
        {"date": aujourdhui.isoformat()}, {"date": apres_demain.isoformat()},
    ])
    echeances = echeances_de_demain(db)
    assert echeances["entretiens"] == []


def test_action_datee_de_demain(client, db):
    demain = (local_now() + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
    _offre(db, next_action_date=demain, next_action_note="Relancer Claire")
    echeances = echeances_de_demain(db)
    assert len(echeances["actions"]) == 1
    assert echeances["actions"][0]["note"] == "Relancer Claire"


def test_entretiens_tries_par_heure(client, db):
    base = (local_now() + timedelta(days=1)).replace(second=0, microsecond=0)
    _offre(db, interviews=[
        {"date": base.replace(hour=16, minute=0).isoformat()},
        {"date": base.replace(hour=9, minute=15).isoformat()},
    ])
    heures = [e["heure"] for e in echeances_de_demain(db)["entretiens"]]
    assert heures == ["09:15", "16:00"]


def test_email_mentionne_la_fiche_manquante(client, db):
    demain = (local_now() + timedelta(days=1)).replace(hour=14, minute=0, second=0, microsecond=0)
    _offre(db, interviews=[{"date": demain.isoformat(), "format": "Visio"}])
    html = rappel_html(echeances_de_demain(db))
    assert "Éditeur santé" in html
    assert "fiche de préparation non générée" in html


def test_route_de_test_sans_smtp(client, db):
    """Sans SMTP configuré, la route répond quand même avec le contenu prévu."""
    demain = (local_now() + timedelta(days=1)).replace(hour=14, minute=0, second=0, microsecond=0)
    _offre(db, interviews=[{"date": demain.isoformat()}])
    resp = client.post("/api/digests/reminder")
    assert resp.status_code == 200
    data = resp.json()
    assert data["envoye"] is False          # pas de SMTP dans les tests
    assert len(data["entretiens"]) == 1


# --- Sprint du 26/12 : rappel sans l'appli web, sans double envoi -----------

def _smtp_factice(monkeypatch):
    """SMTP « configuré » dont les envois sont comptés au lieu de partir."""
    from app.services import rappels

    sujets = []
    monkeypatch.setattr(rappels, "smtp_configured", lambda: True)
    monkeypatch.setattr(rappels, "send_email", lambda sujet, corps: sujets.append(sujet))
    return sujets


def _entretien_demain(db, heure=14, source_id="idem"):
    demain = (local_now() + timedelta(days=1)).replace(hour=heure, minute=0, second=0, microsecond=0)
    return _offre(db, source_id=source_id, interviews=[{"date": demain.isoformat()}])


def test_rappel_une_fois_n_envoie_pas_deux_fois_le_meme_jour(db, monkeypatch):
    """Le scan du matin (CLI) puis l'appli web à 18 h : un seul email."""
    from app.services.rappels import envoyer_rappel_une_fois

    sujets = _smtp_factice(monkeypatch)
    _entretien_demain(db)

    assert envoyer_rappel_une_fois(db) is True
    assert envoyer_rappel_une_fois(db) is False
    assert sujets == ["Job Finder — demain : 1 entretien(s)"]


def test_rappel_renvoye_si_les_echeances_de_demain_ont_change(db, monkeypatch):
    """Une action ajoutée dans la journée pour demain mérite un nouveau rappel à 18 h."""
    from app.services.rappels import envoyer_rappel_une_fois

    sujets = _smtp_factice(monkeypatch)
    _entretien_demain(db)
    assert envoyer_rappel_une_fois(db) is True

    demain = (local_now() + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
    _offre(db, source_id="ajout", next_action_date=demain, next_action_note="Relancer Claire")
    assert envoyer_rappel_une_fois(db) is True
    assert envoyer_rappel_une_fois(db) is False
    assert len(sujets) == 2


def test_rappel_d_hier_ne_bloque_pas_celui_d_aujourd_hui(db, monkeypatch):
    """La mémoire porte sur la date des échéances, pas sur « un rappel a déjà été envoyé »."""
    from app.services import rappels

    sujets = _smtp_factice(monkeypatch)
    _entretien_demain(db)
    assert rappels.envoyer_rappel_une_fois(db) is True

    # Le lendemain, une autre offre a exactement le même entretien, un jour plus tard.
    vrai_maintenant = local_now()
    monkeypatch.setattr(rappels, "local_now", lambda: vrai_maintenant + timedelta(days=1))
    apres_demain = (vrai_maintenant + timedelta(days=2)).replace(hour=14, minute=0, second=0, microsecond=0)
    offre = db.query(Offer).one()
    offre.interviews = [{"date": apres_demain.isoformat()}]
    db.commit()
    assert rappels.envoyer_rappel_une_fois(db) is True
    assert len(sujets) == 2


def test_rappel_non_memorise_si_l_envoi_echoue(db, monkeypatch):
    """Un envoi raté le matin doit pouvoir être retenté à 18 h."""
    from app.services import rappels

    _entretien_demain(db)
    monkeypatch.setattr(rappels, "smtp_configured", lambda: True)
    monkeypatch.setattr(rappels, "send_email",
                        lambda *a: (_ for _ in ()).throw(RuntimeError("SMTP en panne")))
    assert rappels.envoyer_rappel_une_fois(db) is False

    sujets = _smtp_factice(monkeypatch)
    assert rappels.envoyer_rappel_une_fois(db) is True
    assert len(sujets) == 1


def test_rappel_une_fois_sans_echeance_n_envoie_ni_ne_memorise_rien(db, monkeypatch):
    from app.models import ActivityLog
    from app.services.rappels import envoyer_rappel_une_fois

    sujets = _smtp_factice(monkeypatch)
    assert envoyer_rappel_une_fois(db) is False
    assert sujets == []
    assert db.query(ActivityLog).count() == 0


def test_envoi_memorise_dans_le_journal_d_activite(db, monkeypatch):
    from app.models import ActivityLog
    from app.services.rappels import envoyer_rappel_une_fois

    _smtp_factice(monkeypatch)
    _entretien_demain(db)
    envoyer_rappel_une_fois(db)
    entree = db.query(ActivityLog).one()
    demain = (local_now() + timedelta(days=1)).date()
    assert entree.kind == "rappel"
    assert f"pour le {demain:%d/%m/%Y}" in entree.message
    assert "1 entretien(s), 0 action(s)" in entree.message


def test_route_de_test_manuel_renvoie_meme_si_deja_envoye(client, db, monkeypatch):
    """Le bouton « envoyer le rappel maintenant » reste un envoi forcé."""
    from app.services.rappels import envoyer_rappel_une_fois

    sujets = _smtp_factice(monkeypatch)
    _entretien_demain(db)
    assert envoyer_rappel_une_fois(db) is True
    assert client.post("/api/digests/reminder").json()["envoye"] is True
    assert len(sujets) == 2


def test_tache_de_18h_de_l_appli_web_passe_par_l_envoi_unique(db, monkeypatch):
    from app.services import scheduler

    sujets = _smtp_factice(monkeypatch)
    _entretien_demain(db)
    monkeypatch.setattr(scheduler, "SessionLocal", lambda: db)
    scheduler._rappel_job()
    scheduler._rappel_job()
    assert len(sujets) == 1
