import Dashboard from '@/components/Dashboard';

export default function HomePage() {
  return (
    <main className="page-shell">
      <header className="page-header">
        <p className="eyebrow">Mobilité lyonnaise · V1 locale</p>
        <h1>Fiabilité des lignes TCL</h1>
        <p className="page-intro">
          Consultez les retards et le nombre de courses par heure, direction et jour.
        </p>
      </header>
      <Dashboard />
      <footer className="page-footer">
        Données : SYTRAL Mobilités et Métropole de Lyon,{' '}
        <a href="https://data.grandlyon.com" rel="noreferrer">data.grandlyon.com</a>.
        {' '}Projet indépendant, sans lien avec SYTRAL Mobilités, Keolis Lyon ou TCL.
      </footer>
    </main>
  );
}