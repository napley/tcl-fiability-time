/**
 * Accès à la page privée `/audience` (doc/site.md, « Mesure d'audience ») : authentification
 * HTTP Basic, nom d'utilisateur libre, mot de passe `AUDIENCE_PASSWORD`. Exécuté tel quel par
 * `node --test` : seulement des modules de Node.
 */
import { createHash, timingSafeEqual } from 'node:crypto';

/** Mot de passe de la page, vide si elle n'existe pas (404). */
export function audiencePassword(): string {
  return process.env.AUDIENCE_PASSWORD?.trim() ?? '';
}

function digest(value: string): Buffer {
  return createHash('sha256').update(value, 'utf8').digest();
}

/**
 * Vrai si l'en-tête `Authorization` (`Basic base64(utilisateur:mot de passe)`) porte le mot de
 * passe attendu ; comparaison en temps constant (empreintes de même longueur). Mot de passe
 * attendu vide : toujours faux.
 */
export function isAudienceAuthorized(header: string | null, password: string): boolean {
  if (!password || !header) return false;
  const match = /^Basic\s+([A-Za-z0-9+/=]+)\s*$/i.exec(header);
  if (!match) return false;
  const decoded = Buffer.from(match[1], 'base64').toString('utf8');
  const separator = decoded.indexOf(':');
  if (separator < 0) return false;
  return timingSafeEqual(digest(decoded.slice(separator + 1)), digest(password));
}
