import ScheduleGrid from './components/ScheduleGrid';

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
      <ScheduleGrid />
    </main>
  );
}