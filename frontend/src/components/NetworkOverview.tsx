import { cachedNetwork } from '@/lib/network';
import type { NetworkKind, NetworkView } from '@/lib/networkSummary';
import NetworkCards from './NetworkCards';

/** Accueil, tant qu'aucune ligne n'est choisie : ponctualité du réseau. Facultatif, rien en cas d'erreur. */
export default async function NetworkOverview({ kind }: { kind: NetworkKind }) {
  let views: NetworkView[] = [];
  try {
    views = await cachedNetwork();
  } catch (error) {
    console.error('Failed to load network overview:', error);
  }
  if (views.length === 0) return null;
  return (
    <section className="line-summary network-overview" aria-labelledby="network-title">
      <h2 id="network-title">Le réseau TCL ces 7 derniers jours</h2>
      <NetworkCards views={views} initialKind={kind} />
    </section>
  );
}
