"""Fiabilité du digest et de l'email du matin (audit du 26/12/2026).

Chaque test porte un défaut constaté : suggestion d'offres disparues, relances
sans fin, actions « en retard » sur des offres closes, entretiens absents de
l'email, deux comptages différents des candidatures de la semaine.
"""
from datetime import timedelta

import app.services.digest as digest_module
from app.models import Offer, local_now
from app.services.digest import (
    MAX_RELANCES,
    RELAUNCH_AFTER_DAYS,
    SANS_REPONSE_APRES_JOURS,
    actions_due,
    applications_this_week,
    build_digest,
    classer_en_attente,
    daily_focus,
    debut_de_semaine,
    digest_html,
    gems,
    offers_to_relaunch,
    resume_semaine,
    sujet_digest,
)
from app.services.libelles import libelle_source

_compteur = iter(range(10_000))


def _offre(db, titre, status="nouvelle", score=90.0, historique=None, **kw):
    n = next(_compteur)
    kw.setdefault("ai_score", 90.0)   # score confirmé : sans cela, jamais une pépite
    offer = Offer(
        fingerprint=f"fp-matin-{n}", source=kw.pop("source", "apec"), source_id=f"matin-{n}",
        title=titre, company="ACME", url=f"https://exemple.fr/{n}", status=status,
        final_score=score, status_history=historique or [], **kw,
    )
    db.add(offer)
    db.commit()
    return offer


def _il_y_a(jours, status):
    return {"status": status, "date": (local_now() - timedelta(days=jours)).isoformat(), "par": "u"}


# --- 1. Une offre disparue du site ne se suggère plus ----------------------

def test_pepite_hors_ligne_exclue_des_pepites_et_du_focus(db):
    _offre(db, "Pépite disparue", score=95, still_online=False)
    _offre(db, "Pépite en ligne", score=85)

    assert [o.title for o in gems(db)] == ["Pépite en ligne"]
    payload = build_digest(db).payload
    assert [o["title"] for o in payload["gems"]] == ["Pépite en ligne"]
    assert "Pépite disparue" not in [f["title"] for f in payload["focus"]]


def test_top_10_ecarte_le_hors_ligne_non_traite_mais_garde_la_candidature_envoyee(db):
    _offre(db, "Disparue jamais traitée", status="vue", score=99, still_online=False)
    _offre(db, "Disparue mais postulée", status="postulee", score=98, still_online=False)
    _offre(db, "En ligne", score=60)

    titres = [o["title"] for o in build_digest(db).payload["top_overall"]]
    assert titres == ["Disparue mais postulée", "En ligne"]


def test_focus_objectif_ne_propose_pas_de_postuler_a_une_offre_disparue(db):
    _offre(db, "Disparue", score=70, still_online=False)
    _offre(db, "Encore en ligne", score=50)

    focus = daily_focus(db)
    assert [(f["type"], f["title"]) for f in focus] == [("objectif", "Encore en ligne")]


def test_focus_vide_si_la_seule_offre_en_attente_a_disparu(db):
    _offre(db, "Disparue", score=70, still_online=False)
    assert daily_focus(db) == []


# --- 2. Relances : la plus ancienne d'abord, et pas à vie -------------------

def test_relances_triees_par_anciennete_pas_par_score(db):
    _offre(db, "Récente, gros score", "postulee", 95, [_il_y_a(8, "postulee")])
    _offre(db, "Ancienne, petit score", "postulee", 40, [_il_y_a(20, "postulee")])
    _offre(db, "Entre les deux", "postulee", 70, [_il_y_a(12, "postulee")])

    assert [o.title for o in offers_to_relaunch(db)] == [
        "Ancienne, petit score", "Entre les deux", "Récente, gros score",
    ]
    focus = build_digest(db).payload["focus"]
    assert [f["title"] for f in focus if f["type"] == "relance"] == ["Ancienne, petit score"]


def test_relances_a_date_egale_departagees_par_id(db, monkeypatch):
    maintenant = local_now()
    monkeypatch.setattr(digest_module, "local_now", lambda: maintenant)
    quand = (maintenant - timedelta(days=10)).isoformat()
    a = _offre(db, "A", "postulee", 50, [{"status": "postulee", "date": quand}])
    b = _offre(db, "B", "postulee", 90, [{"status": "postulee", "date": quand}])
    assert [o.id for o in offers_to_relaunch(db)] == [a.id, b.id]


def test_apres_deux_relances_la_candidature_passe_en_sans_reponse(db):
    assert MAX_RELANCES == 2
    # Seules les entrées « relancée » comptent, pas la longueur de l'historique.
    une = _offre(db, "Une relance", "relancee", historique=[
        _il_y_a(27, "nouvelle"), _il_y_a(26, "vue"), _il_y_a(25, "postulee"), _il_y_a(10, "relancee"),
    ])
    deux = _offre(db, "Deux relances", "relancee", historique=[
        _il_y_a(28, "postulee"), _il_y_a(20, "relancee"), _il_y_a(19, "postulee"),
        _il_y_a(10, "relancee"),
    ])

    a_relancer, sans_reponse = classer_en_attente(db)
    assert [o.id for o in a_relancer] == [une.id]
    assert [o.id for o in sans_reponse] == [deux.id]
    # Suggestion seulement : aucun statut n'a bougé.
    db.refresh(deux)
    assert deux.status == "relancee" and len(deux.status_history) == 4


def test_deux_relances_passees_mais_candidature_renvoyee_reste_a_relancer(db):
    """Le plafond ne vaut que pour une offre actuellement « relancée »."""
    offre = _offre(db, "Repostulée", "postulee", historique=[
        _il_y_a(60, "relancee"), _il_y_a(50, "relancee"), _il_y_a(10, "postulee"),
    ])
    a_relancer, sans_reponse = classer_en_attente(db)
    assert [o.id for o in a_relancer] == [offre.id] and sans_reponse == []


def test_deux_relances_dont_la_derniere_recente_n_est_pas_encore_signalee(db):
    _offre(db, "Relancée hier", "relancee", historique=[
        _il_y_a(20, "relancee"), _il_y_a(19, "postulee"), _il_y_a(1, "relancee"),
    ])
    assert classer_en_attente(db) == ([], [])


def test_trente_jours_sans_changement_frontiere_exacte(db, monkeypatch):
    assert SANS_REPONSE_APRES_JOURS == 30
    maintenant = local_now()
    monkeypatch.setattr(digest_module, "local_now", lambda: maintenant)
    limite = maintenant - timedelta(days=SANS_REPONSE_APRES_JOURS)
    pile = _offre(db, "Pile 30 jours", "postulee",
                  historique=[{"status": "postulee", "date": limite.isoformat()}])
    juste_avant = _offre(db, "29 jours 23 h", "postulee", historique=[
        {"status": "postulee", "date": (limite + timedelta(hours=1)).isoformat()},
    ])

    a_relancer, sans_reponse = classer_en_attente(db)
    assert [o.id for o in a_relancer] == [juste_avant.id]
    assert [o.id for o in sans_reponse] == [pile.id]


def test_sans_reponse_la_plus_ancienne_d_abord(db):
    _offre(db, "40 jours", "postulee", 99, [_il_y_a(40, "postulee")])
    _offre(db, "90 jours", "relancee", 10, [_il_y_a(90, "relancee")])
    assert [o.title for o in classer_en_attente(db)[1]] == ["90 jours", "40 jours"]


def test_candidature_sans_historique_lisible_n_est_classee_nulle_part(db):
    _offre(db, "Sans historique", "postulee")
    _offre(db, "Date illisible", "postulee", historique=[{"status": "postulee", "date": "??"}])
    assert classer_en_attente(db) == ([], [])


def test_payload_separe_relances_et_sans_reponse_avec_les_jours_d_attente(db, monkeypatch):
    maintenant = local_now()
    monkeypatch.setattr(digest_module, "local_now", lambda: maintenant)
    _offre(db, "À relancer", "postulee", historique=[
        {"status": "postulee", "date": (maintenant - timedelta(days=9, hours=5)).isoformat()},
    ])
    _offre(db, "Silence", "relancee", historique=[
        {"status": "relancee", "date": (maintenant - timedelta(days=45)).isoformat()},
    ])

    payload = build_digest(db).payload
    assert [(o["title"], o["status"], o["jours_attente"]) for o in payload["to_relaunch"]] == [
        ("À relancer", "postulee", 9),
    ]
    assert [(o["title"], o["status"], o["jours_attente"]) for o in payload["sans_reponse"]] == [
        ("Silence", "relancee", 45),
    ]
    resume = resume_semaine(db)
    assert resume["relances_en_retard"] == 1
    assert resume["sans_reponse_a_classer"] == 1


def test_email_range_les_sans_reponse_dans_leur_propre_section(db):
    _offre(db, "Silence radio", "postulee", historique=[_il_y_a(45, "postulee")])
    payload = build_digest(db).payload
    html = digest_html(payload)
    assert "Candidatures à relancer" not in html
    assert "Sans réponse — à classer ? (1)" in html
    assert "Silence radio" in html
    assert f"relancées {MAX_RELANCES} fois" in html
    assert f"plus de {SANS_REPONSE_APRES_JOURS} jours" in html
    # Sans candidature à classer, la section disparaît.
    assert "Sans réponse" not in digest_html({**payload, "sans_reponse": []})
    assert RELAUNCH_AFTER_DAYS == 7


# --- 3. Une offre close n'a plus d'action « en retard » ---------------------

def test_action_datee_d_une_offre_close_ne_reste_pas_en_retard(db):
    hier = local_now() - timedelta(days=1)
    _offre(db, "Refusée", "refusee", next_action_date=hier, next_action_note="Relancer")
    _offre(db, "Fermée", "fermee", next_action_date=hier, next_action_note="Relancer")
    _offre(db, "En cours", "postulee", next_action_date=hier, next_action_note="Rappeler")

    assert [a["title"] for a in actions_due(db)] == ["En cours"]
    assert resume_semaine(db)["actions_en_retard"] == 1


# --- 4. Email : entretiens en tête, objet utile, libellé de la source -------

def test_email_affiche_les_entretiens_avant_le_focus(db):
    aujourdhui = local_now().replace(hour=23, minute=30, second=0, microsecond=0)
    _offre(db, "Test Manager <H/F>", "entretien", interviews=[
        {"date": aujourdhui.isoformat(), "format": "Visio", "interlocuteur": "Claire & Paul"},
    ], next_action_date=local_now(), next_action_note="Préparer")

    payload = build_digest(db).payload
    html = digest_html(payload)
    assert "Entretiens à venir (1)" in html
    assert "Aujourd&#x27;hui à 23:30" in html
    assert "Test Manager &lt;H/F&gt;" in html
    assert "(Visio · Claire &amp; Paul)" in html
    assert html.index("Entretiens à venir") < html.index("Focus du jour")


def test_email_entretien_futur_date_en_clair_sans_details_vides():
    payload = {
        "date": "2026-12-26", "new_count": 0,
        "interviews": [{
            "title": "QA Lead", "company": "ACME", "url": "https://exemple.fr",
            "date": "2026-12-29T09:05:00", "format": "", "interlocuteur": "", "aujourdhui": False,
        }],
    }
    html = digest_html(payload)
    assert "<b>mar. 29/12 à 09:05</b>" in html
    assert "ACME</span>" in html          # pas de parenthèses vides


def test_email_entretien_a_date_illisible_ne_plante_pas():
    payload = {"date": "2026-12-26", "new_count": 0, "interviews": [{
        "title": "QA Lead", "company": "ACME", "url": "u", "date": "bientôt", "aujourdhui": False,
    }]}
    assert "<b>bientôt</b>" in digest_html(payload)
    payload["interviews"][0]["date"] = None
    assert "<b></b>" in digest_html(payload)


def test_email_sans_entretien_n_a_pas_de_section():
    assert "Entretiens" not in digest_html({"date": "2026-12-26", "new_count": 0, "interviews": []})


def test_objet_n_affiche_que_les_segments_non_nuls():
    payload = {
        "date": "2026-12-26", "new_count": 4,
        "interviews": [{"aujourdhui": True}, {"aujourdhui": False}],
        "todo_today": [{}, {}], "gems": [{}], "to_relaunch": [{}, {}, {}],
    }
    assert sujet_digest(payload) == (
        "Job Finder — 1 entretien aujourd'hui · 2 actions · 1 pépite · 3 relances · 4 nouvelles"
    )
    assert sujet_digest({"date": "2026-12-26", "new_count": 1, "todo_today": [{}]}) == (
        "Job Finder — 1 action · 1 nouvelle"
    )
    assert sujet_digest({
        "interviews": [{"aujourdhui": True}, {"aujourdhui": True}], "gems": [{}, {}],
        "to_relaunch": [{}],
    }) == "Job Finder — 2 entretiens aujourd'hui · 2 pépites · 1 relance"


def test_objet_reste_sense_quand_il_n_y_a_rien():
    assert sujet_digest({"date": "2026-12-26", "new_count": 0, "interviews": [], "gems": []}) == (
        "Job Finder — rien de nouveau ce 2026-12-26"
    )
    assert sujet_digest({}) == "Job Finder — rien de nouveau ce matin"


def test_envoi_utilise_l_objet_detaille(db, monkeypatch):
    _offre(db, "Nouvelle du jour", score=50, collected_at=local_now())
    monkeypatch.setattr(digest_module, "smtp_configured", lambda: True)
    sujets = []
    monkeypatch.setattr(digest_module, "send_email", lambda sujet, corps: sujets.append(sujet))
    assert digest_module.send_digest_email(db, build_digest(db)) is True
    assert sujets == ["Job Finder — 1 nouvelle"]


def test_libelle_de_la_source_et_non_son_code(db):
    assert libelle_source("apec") == "APEC"
    assert libelle_source("hellowork") == "HelloWork"
    assert libelle_source("freework") == "Free-Work"
    assert libelle_source("manuelle") == "Ajout manuel"
    assert libelle_source("inconnue") == "inconnue"
    assert libelle_source(None) == ""

    _offre(db, "Ajoutée à la main", source="manuelle", collected_at=local_now())
    html = digest_html(build_digest(db).payload)
    assert ">Ajout manuel</td>" in html
    assert ">manuelle</td>" not in html


# --- 6. Un seul comptage des candidatures de la semaine ---------------------

def test_les_deux_cartes_comptent_les_memes_candidatures(db):
    lundi = debut_de_semaine()
    cette_semaine = (lundi + timedelta(minutes=1)).isoformat()
    avant = (lundi - timedelta(days=3)).isoformat()
    # Postulée puis relancée la même semaine : UNE candidature, pas deux.
    _offre(db, "Postulée puis relancée", "relancee", historique=[
        {"status": "postulee", "date": cette_semaine}, {"status": "relancee", "date": cette_semaine},
    ])
    # Passée directement en entretien (cooptation) : c'est une candidature.
    _offre(db, "Entretien direct", "entretien", historique=[
        {"status": "entretien", "date": cette_semaine},
    ])
    # Postulée la semaine passée, relancée cette semaine : pas une nouvelle candidature.
    _offre(db, "Relance d'une ancienne", "relancee", historique=[
        {"status": "postulee", "date": avant}, {"status": "relancee", "date": cette_semaine},
    ])
    # Postulée cette semaine puis déjà refusée : elle a bien été envoyée.
    _offre(db, "Refus express", "refusee", historique=[
        {"status": "postulee", "date": cette_semaine}, {"status": "refusee", "date": cette_semaine},
    ])
    # Clic par erreur corrigé : revenue à « vue », ce n'est pas une candidature.
    _offre(db, "Erreur corrigée", "vue", historique=[
        {"status": "postulee", "date": cette_semaine}, {"status": "vue", "date": cette_semaine},
    ])
    # Fermée sans jamais avoir postulé.
    _offre(db, "Écartée", "fermee", historique=[{"status": "fermee", "date": cette_semaine}])

    assert applications_this_week(db) == 3
    assert build_digest(db).payload["weekly"]["sent"] == 3
    resume = resume_semaine(db)
    assert resume["candidatures_envoyees"] == 3
    assert resume["relances"] == 2
    assert resume["entretiens_obtenus"] == 1


def test_bilan_compte_la_relance_faite_pile_lundi_a_minuit(db):
    lundi = debut_de_semaine()
    _offre(db, "Relancée lundi 00h00", "relancee", historique=[
        {"status": "postulee", "date": (lundi - timedelta(days=9)).isoformat()},
        {"status": "relancee", "date": lundi.isoformat()},
    ])
    resume = resume_semaine(db)
    assert resume["relances"] == 1
    assert resume["candidatures_envoyees"] == 0
    assert resume["entretiens_obtenus"] == 0


# --- 7. « Nouvelles » : pas les offres déjà closes ---------------------------

def test_nouvelles_offres_excluent_les_closes(db):
    _offre(db, "Nouvelle ouverte", score=50, collected_at=local_now())
    _offre(db, "Déjà fermée", "fermee", score=90, collected_at=local_now())
    _offre(db, "Déjà refusée", "refusee", score=90, collected_at=local_now())
    _offre(db, "Déjà postulée", "postulee", score=40, collected_at=local_now())

    payload = build_digest(db).payload
    assert payload["new_count"] == 2
    assert [o["title"] for o in payload["new_offers"]] == ["Nouvelle ouverte", "Déjà postulée"]


# --- Marché caché : les pistes à traiter entrent dans le point du jour --------

def test_les_pistes_a_traiter_sont_dans_le_digest_et_l_email(db):
    from app.models import Piste
    from app.services.digest import build_digest, digest_html, sujet_digest

    db.add(Piste(organisation="Éditeur Exemple SAS", personne_nom="Camille Exemple",
                 statut="a_contacter", next_action_date=local_now() - timedelta(days=1),
                 next_action_note="Envoyer le message"))
    db.commit()

    payload = build_digest(db).payload
    assert [p["motif"] for p in payload["pistes_a_traiter"]] == ["action"]
    assert "1 piste réseau" in sujet_digest(payload)
    html = digest_html(payload)
    assert "Réseau à entretenir (1)" in html and "Éditeur Exemple SAS" in html


def test_sans_piste_a_traiter_ni_section_ni_segment(db):
    from app.services.digest import build_digest, digest_html, sujet_digest

    payload = build_digest(db).payload
    assert payload["pistes_a_traiter"] == []
    assert "piste" not in sujet_digest(payload)
    assert "Réseau à entretenir" not in digest_html(payload)


# --- Constats de la chasse aux bugs du 27/12 ----------------------------------

def test_une_seconde_relance_se_consigne_et_finit_par_sortir_des_relances(db, client):
    """Le bouton « Relancée » du tableau de bord sur une offre DÉJÀ relancée ne
    faisait rien (statut identique) tout en annonçant un succès."""
    from app.services.digest import classer_en_attente

    offre = _offre(db, "Déjà relancée", status="relancee",
                   historique=[_il_y_a(20, "postulee"), _il_y_a(10, "relancee")])
    assert [o.id for o in classer_en_attente(db)[0]] == [offre.id]

    reponse = client.patch(f"/api/offers/{offre.id}", json={"status": "relancee", "nouvelle_relance": True})
    assert reponse.status_code == 200
    db.refresh(offre)
    assert [h["status"] for h in offre.status_history] == ["postulee", "relancee", "relancee"]
    assert offre.status == "relancee"
    # Relancée à l'instant : plus rien à faire pendant 7 jours.
    a_relancer, sans_reponse = classer_en_attente(db)
    assert a_relancer == [] and sans_reponse == []


def test_sans_le_drapeau_un_statut_identique_ne_touche_pas_l_historique(db, client):
    offre = _offre(db, "Relancée", status="relancee", historique=[_il_y_a(10, "relancee")])
    client.patch(f"/api/offers/{offre.id}", json={"status": "relancee"})
    db.refresh(offre)
    assert len(offre.status_history) == 1


def test_le_drapeau_seul_ne_change_aucun_statut(db, client):
    offre = _offre(db, "Postulée", status="postulee", historique=[_il_y_a(10, "postulee")])
    client.patch(f"/api/offers/{offre.id}", json={"nouvelle_relance": True})
    db.refresh(offre)
    assert offre.status == "postulee" and len(offre.status_history) == 1


def test_le_digest_du_scan_ne_lit_pas_des_objets_perimes(db, monkeypatch):
    """Statut changé par un autre processus pendant le scan : l'email ne doit
    pas annoncer « à relancer » une offre que la session du scan croit ancienne."""
    from sqlalchemy.orm import Session

    import app.services.scan as scan_module
    from app.models import Offer, ScanRun

    offre = _offre(db, "Postulée il y a longtemps", status="postulee", historique=[_il_y_a(11, "postulee")])

    def scan_pendant_lequel_l_utilisateur_agit(session, trigger="manuel"):
        with Session(bind=session.get_bind()) as autre:
            ligne = autre.get(Offer, offre.id)
            ligne.status = "entretien"
            ligne.status_history = [*ligne.status_history, _il_y_a(0, "entretien")]
            autre.commit()
        run = ScanRun(status="termine", trigger=trigger)
        session.add(run)
        session.commit()
        return run

    monkeypatch.setattr(scan_module, "run_scan", scan_pendant_lequel_l_utilisateur_agit)
    _, digest, _ = scan_module.run_full_scan(db, trigger="manuel", send_email=False)
    assert digest.payload["to_relaunch"] == []
    assert [o["status"] for o in digest.payload["to_follow"]] == ["entretien"]


def test_deux_creations_simultanees_du_digest_du_jour_ne_plantent_pas(db, monkeypatch):
    from sqlalchemy.orm import Session

    import app.services.digest as digest_module
    from app.models import Digest

    vrai = digest_module.pistes_a_traiter

    def l_autre_processus_cree_le_digest_juste_avant(session):
        with Session(bind=session.get_bind()) as autre:
            autre.add(Digest(date=local_now().strftime("%Y-%m-%d"), payload={"ancien": True}))
            autre.commit()
        return vrai(session)

    # Entrelacement forcé : l'autre écrit pendant la construction du contenu,
    # mais la session courante a déjà… non : elle relit après. On force donc la
    # collision au moment de l'insertion.
    monkeypatch.setattr(digest_module, "pistes_a_traiter", vrai)
    original = db.query

    etat = {"fait": False}

    def query(*args, **kw):
        q = original(*args, **kw)
        if args and args[0] is Digest and not etat["fait"]:
            etat["fait"] = True
            resultat = q.filter(Digest.date == local_now().strftime("%Y-%m-%d")).one_or_none()
            l_autre_processus_cree_le_digest_juste_avant(db)

            class Vide:
                def filter(self, *a, **k): return self
                def one_or_none(self): return resultat
            return Vide()
        return q

    monkeypatch.setattr(db, "query", query)
    digest = digest_module.build_digest(db)
    assert "ancien" not in digest.payload
    monkeypatch.undo()
    assert db.query(Digest).count() == 1
