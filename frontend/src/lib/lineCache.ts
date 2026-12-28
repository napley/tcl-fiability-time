/**
 * Résultat par ligne gardé une heure en mémoire du serveur : la requête lit plusieurs semaines
 * de courses alors que le résultat ne change qu'au calcul quotidien. Oublié en cas d'erreur ;
 * nombre d'entrées borné, le paramètre `line` étant libre.
 */
const TTL_MS = 60 * 60 * 1000;
const MAX_ENTRIES = 300;

export function cachedByLine<T>(load: (lineId: string) => Promise<T>): (lineId: string) => Promise<T> {
  const entries = new Map<string, { expires: number; response: Promise<T> }>();
  return (lineId) => {
    const known = entries.get(lineId);
    if (known && known.expires > Date.now()) return known.response;
    entries.delete(lineId);
    if (entries.size >= MAX_ENTRIES) entries.delete(entries.keys().next().value as string);
    const entry = { expires: Date.now() + TTL_MS, response: load(lineId) };
    entries.set(lineId, entry);
    entry.response.catch(() => {
      if (entries.get(lineId) === entry) entries.delete(lineId);
    });
    return entry.response;
  };
}
