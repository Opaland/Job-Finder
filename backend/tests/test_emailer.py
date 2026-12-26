"""emailer.py n'avait aucun test direct : `texte_html` n'était exercée que via
l'envoi réel du digest, jamais isolée. Le commentaire du code raconte une
régression réelle (un titre contenant « & » ou « <H/F> » cassait la mise en
page du message) sans qu'aucune assertion ne vérifie que `html.escape()`
s'applique toujours — fonction pure, pas besoin de réseau."""
from app.services.emailer import smtp_configured, texte_html


def test_echappe_les_caracteres_html_dangereux():
    assert texte_html("Testeur <H/F> & QA") == "Testeur &lt;H/F&gt; &amp; QA"


def test_valeur_none_devient_chaine_vide():
    assert texte_html(None) == ""


def test_entier_est_converti_en_texte():
    assert texte_html(42) == "42"


def test_texte_sans_caractere_special_inchange():
    assert texte_html("Lyon") == "Lyon"


def test_smtp_configured_faux_si_un_reglage_manque(monkeypatch):
    import app.services.emailer as emailer_module

    monkeypatch.setattr(emailer_module.settings, "smtp_user", "")
    monkeypatch.setattr(emailer_module.settings, "smtp_password", "motdepasse")
    monkeypatch.setattr(emailer_module.settings, "digest_email_to", "cedric@example.com")
    assert smtp_configured() is False


def test_smtp_configured_vrai_si_les_trois_reglages_presents(monkeypatch):
    import app.services.emailer as emailer_module

    monkeypatch.setattr(emailer_module.settings, "smtp_user", "appli@example.com")
    monkeypatch.setattr(emailer_module.settings, "smtp_password", "motdepasse")
    monkeypatch.setattr(emailer_module.settings, "digest_email_to", "cedric@example.com")
    assert smtp_configured() is True
