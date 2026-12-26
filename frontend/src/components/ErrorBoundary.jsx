import { Component } from 'react'

// Sans ce filet, une exception de rendu dans n'importe quel composant fait
// disparaître toute l'interface (écran blanc), sans message ni moyen d'action —
// le pire cas possible un matin stressant, et sur un téléphone en particulier.
export default class ErrorBoundary extends Component {
  state = { error: null }

  static getDerivedStateFromError(error) {
    return { error }
  }

  render() {
    if (this.state.error) {
      return (
        <div style={{ maxWidth: 480, margin: '80px auto', padding: 20, textAlign: 'center' }}>
          <h2>Une erreur inattendue est survenue</h2>
          <p className="hint">
            L'interface a rencontré un problème et ne peut plus continuer. Recharge la page —
            tes données sont dans la base, rien n'est perdu ici.
          </p>
          <button className="primary" onClick={() => window.location.reload()}>
            Recharger la page
          </button>
        </div>
      )
    }
    return this.props.children
  }
}
