"""Cas limites propres à cv_parser — jusqu'ici testé seulement par ricochet
(scoring, marché). Aucune donnée personnelle : textes de CV inventés."""
import io

from app.services.cv_parser import extract_skills, extract_text


def test_accents_et_casse_n_empechent_pas_de_reconnaitre_une_competence():
    assert extract_skills("Secteur SANTÉ, démarche d'Accessibilité, e-santé") == [
        "accessibilite", "e-sante",
    ]


def test_la_variante_longue_absorbe_la_courte_mais_pas_un_simple_prefixe():
    # « gitlab ci » contient le mot « gitlab » : une seule compétence.
    assert extract_skills("Pipelines GitLab CI") == ["gitlab ci"]
    # « javascript » ne contient PAS le mot « java » : les deux restent.
    assert extract_skills("Java et JavaScript") == ["java", "javascript"]
    assert extract_skills("SoapUI puis SOAP") == ["soap", "soapui"]


def test_un_mot_qui_contient_une_competence_n_en_est_pas_une():
    # « ia » dans « fiabilité », « git » dans « digital », « sql » dans « nosql ».
    assert extract_skills("Fiabilité du digital, base NoSQL, diagnostic") == []


def test_cv_sans_aucune_competence_connue_et_cv_vide():
    assert extract_skills("Boulanger pâtissier, dix ans de fournil.") == []
    assert extract_skills("") == []


def test_le_resultat_est_trie_et_sans_doublon():
    resultat = extract_skills("Jira, JIRA, jira. Selenium ; Cypress. Jira encore.")
    assert resultat == ["cypress", "jira", "selenium"]


def test_competence_avec_ponctuation_interne():
    assert extract_skills("Chaîne CI/CD, norme ISO 13485, risk-based testing") == [
        "ci/cd", "iso 13485", "risk-based testing",
    ]


def test_texte_brut_mal_encode_ne_leve_pas():
    texte = extract_text("cv.txt", "Testeur confirm\xe9".encode("latin-1"))
    assert texte.startswith("Testeur confirm")


def test_docx_reel_lu_paragraphe_par_paragraphe():
    import docx

    document = docx.Document()
    document.add_paragraph("Test Manager")
    document.add_paragraph("Selenium, Jira")
    tampon = io.BytesIO()
    document.save(tampon)

    texte = extract_text("CV.DOCX", tampon.getvalue())   # extension en majuscules
    assert texte == "Test Manager\nSelenium, Jira"
    assert extract_skills(texte) == ["jira", "selenium"]
