"""GET /api/sources : signal informatif sur une source muette depuis longtemps (issue #3)."""
from datetime import timedelta

from app.models import ScanRun, local_now


def _run(db, il_y_a, fetched_wttj):
    db.add(ScanRun(
        status="termine",
        started_at=local_now() - timedelta(days=il_y_a),
        finished_at=local_now() - timedelta(days=il_y_a),
        source_stats={"wttj": {"label": "Welcome to the Jungle", "fetched": fetched_wttj,
                                "new": 0, "seen": 0, "errors": []}},
    ))
    db.commit()


def test_source_muette_depuis_longtemps_est_signalee(client, db):
    """WTTJ en panne depuis 40 jours (aucun `fetched > 0` dans la fenêtre observée)
    ne doit jamais avoir été balayée (still_online) — mais ça, c'est scan.py.
    Ici : /api/sources doit quand même dire depuis quand elle est muette."""
    _run(db, il_y_a=45, fetched_wttj=12)   # dernière fois où elle a réussi
    _run(db, il_y_a=5, fetched_wttj=0)     # scans récents : toujours à vide
    resp = client.get("/api/sources")
    wttj = next(s for s in resp.json()["sources"] if s["name"] == "wttj")
    assert wttj["dernier_resultat"]["il_y_a_jours"] == 45


def test_source_qui_vient_de_reussir_n_est_pas_signalee(client, db):
    _run(db, il_y_a=1, fetched_wttj=8)
    resp = client.get("/api/sources")
    wttj = next(s for s in resp.json()["sources"] if s["name"] == "wttj")
    assert wttj["dernier_resultat"]["il_y_a_jours"] == 1


def test_source_jamais_vue_dans_la_fenetre_observee_renvoie_none(client, db):
    _run(db, il_y_a=2, fetched_wttj=0)
    resp = client.get("/api/sources")
    wttj = next(s for s in resp.json()["sources"] if s["name"] == "wttj")
    assert wttj["dernier_resultat"] is None


# --- Panne durable (issue #76) ---------------------------------------------------

def _scan(db, il_y_a, **sources):
    """Un scan terminé ; chaque source vaut "ok", "ko", "saute", "sans_cle" ou un dict brut."""
    formes = {
        "ok": {"fetched": 5, "new": 1, "seen": 4, "errors": [], "configured": True},
        "ko": {"fetched": 0, "new": 0, "seen": 0, "configured": True,
               "errors": [f"HTTP 403 il y a {il_y_a} j"]},
        "saute": {"skipped": True},
        "sans_cle": {"fetched": 0, "new": 0, "seen": 0, "configured": False,
                     "errors": ["Clé absente du .env"]},
    }
    quand = local_now() - timedelta(days=il_y_a)
    db.add(ScanRun(
        status="termine", started_at=quand, finished_at=quand,
        source_stats={nom: formes[f] if isinstance(f, str) else f for nom, f in sources.items()},
    ))
    db.commit()
    return quand


def test_trois_echecs_consecutifs_font_une_panne_durable(db):
    from app.services.diagnostic import sources_en_panne

    _scan(db, 4, wttj="ok", apec="ok")
    debut = _scan(db, 3, wttj="ko", apec="ok")
    _scan(db, 2, wttj="ko", apec="ko")
    _scan(db, 1, wttj="ko", apec="ko")
    assert sources_en_panne(db) == [{
        "name": "wttj", "label": "Welcome to the Jungle", "scans": 3,
        "depuis": debut.strftime("%d/%m"),
        "derniere_erreur": "HTTP 403 il y a 1 j",
        "conseil": "désactive cette source dans Sources & réglages ou corrige sa clé",
    }]


def test_deux_echecs_ne_suffisent_pas_et_le_seuil_se_regle(db):
    from app.services.diagnostic import sources_en_panne

    _scan(db, 2, apec="ko")
    _scan(db, 1, apec="ko")
    assert sources_en_panne(db) == []
    assert [p["name"] for p in sources_en_panne(db, seuil=2)] == ["apec"]
    assert sources_en_panne(db, seuil=3) == []


def test_un_scan_reussi_remet_le_compteur_a_zero(db):
    from app.services.diagnostic import sources_en_panne

    for jour in (9, 8, 7, 6):
        _scan(db, jour, wttj="ko")
    _scan(db, 5, wttj="ok")
    _scan(db, 2, wttj="ko")
    _scan(db, 1, wttj="ko")
    assert sources_en_panne(db) == []
    debut = _scan(db, 0, wttj="ko")
    (panne,) = sources_en_panne(db)
    assert panne["scans"] == 3 and panne["depuis"] != debut.strftime("%d/%m")


def test_scans_sans_la_source_ne_comptent_ni_n_interrompent(db):
    from app.services.diagnostic import sources_en_panne

    debut = _scan(db, 6, wttj="ko")
    _scan(db, 5, wttj="saute")       # désactivée ce jour-là
    _scan(db, 4, apec="ok")          # absente des statistiques
    _scan(db, 3, wttj="ko")
    _scan(db, 2, wttj="sans_cle")    # clé retirée ce jour-là
    _scan(db, 1, wttj="ko")
    (panne,) = sources_en_panne(db)
    assert panne["scans"] == 3 and panne["depuis"] == debut.strftime("%d/%m")


def test_source_jamais_configuree_n_est_pas_une_panne(db):
    from app.services.diagnostic import sources_en_panne

    for jour in (4, 3, 2, 1):
        _scan(db, jour, adzuna="sans_cle")
    assert sources_en_panne(db) == []


def test_erreurs_partielles_avec_des_offres_ne_sont_pas_un_echec(db):
    from app.services.diagnostic import scan_en_echec, sources_en_panne

    partiel = {"fetched": 3, "new": 0, "seen": 3, "errors": ["page 2 : HTTP 500"], "configured": True}
    for jour in (3, 2, 1):
        _scan(db, jour, hellowork=partiel)
    assert sources_en_panne(db) == []
    assert scan_en_echec(partiel) is False
    # Zéro offre SANS erreur : pas compté non plus (c'est le « suspect » du diagnostic).
    assert scan_en_echec({"fetched": 0, "errors": []}) is False
    assert scan_en_echec({"errors": ["HTTP 403"]}) is True
    assert scan_en_echec({"fetched": 0, "errors": ["HTTP 403"], "configured": True}) is True
    assert scan_en_echec(None) is None and scan_en_echec({}) is None
    assert scan_en_echec({"skipped": True, "errors": ["x"]}) is None
    assert scan_en_echec({"configured": False, "errors": ["x"]}) is None


def test_source_desactivee_n_alerte_plus(db):
    from app.models import Profile
    from app.services.diagnostic import sources_en_panne

    for jour in (4, 3, 2, 1):
        _scan(db, jour, wttj="ko", apec="ko")
    assert [p["name"] for p in sources_en_panne(db)] == ["wttj", "apec"]
    profil = db.get(Profile, 1)
    profil.sources_enabled = {"wttj": False, "apec": True}
    db.commit()
    assert [p["name"] for p in sources_en_panne(db)] == ["apec"]


def test_seuls_les_scans_termines_comptent_et_les_runs_fournis_sont_utilises(db):
    from app.services.diagnostic import sources_en_panne

    for jour in (3, 2, 1):
        _scan(db, jour, wttj="ko")
    # Un scan planté (statut « erreur ») au milieu : ignoré.
    db.add(ScanRun(status="erreur", started_at=local_now(), source_stats={"wttj": {"fetched": 9, "errors": []}}))
    db.commit()
    assert len(sources_en_panne(db)) == 1
    assert sources_en_panne(db, runs=[]) == []


def test_sans_profil_toutes_les_sources_sont_considerees_actives(db):
    from app.models import Profile
    from app.services.diagnostic import sources_en_panne

    for jour in (3, 2, 1):
        _scan(db, jour, wttj="ko")
    db.delete(db.get(Profile, 1))
    db.commit()
    assert [p["name"] for p in sources_en_panne(db)] == ["wttj"]


def test_api_sources_porte_la_panne_sur_la_source_concernee(client, db):
    for jour in (3, 2, 1):
        _scan(db, jour, wttj="ko", apec="ok")
    sources = {s["name"]: s for s in client.get("/api/sources").json()["sources"]}
    assert sources["wttj"]["en_panne"]["scans"] == 3
    assert sources["wttj"]["en_panne"]["derniere_erreur"] == "HTTP 403 il y a 1 j"
    assert sources["apec"]["en_panne"] is None


def test_digest_porte_les_pannes_et_l_email_les_affiche_en_rouge(db):
    from app.services.digest import build_digest, digest_html

    for jour in (3, 2, 1):
        _scan(db, jour, wttj="ko")
    payload = build_digest(db).payload
    assert [p["name"] for p in payload["sources_en_panne"]] == ["wttj"]
    html = digest_html(payload)
    assert "Welcome to the Jungle en panne depuis 3 scans" in html
    assert "HTTP 403 il y a 1 j" in html and "désactive cette source" in html
    assert "color:#cf222e;font-weight:bold" in html


def test_email_sans_panne_n_affiche_aucune_alerte(db):
    from app.services.digest import build_digest, digest_html

    _scan(db, 1, wttj="ok")
    payload = build_digest(db).payload
    assert payload["sources_en_panne"] == []
    assert "en panne" not in digest_html(payload)
    # Un digest enregistré avant cette version n'a pas la clé : l'email reste rendu.
    del payload["sources_en_panne"]
    assert "en panne" not in digest_html(payload)


def test_l_historique_relu_est_borne_a_120_scans(db):
    from app.services.diagnostic import sources_en_panne

    quand = local_now() - timedelta(days=200)
    db.add_all([
        ScanRun(status="termine", started_at=quand + timedelta(days=i), finished_at=quand + timedelta(days=i),
                source_stats={"wttj": {"fetched": 0, "errors": ["HTTP 403"], "configured": True}})
        for i in range(125)
    ])
    db.commit()
    (panne,) = sources_en_panne(db)
    assert panne["scans"] == 120
    assert panne["depuis"] == (quand + timedelta(days=5)).strftime("%d/%m")
