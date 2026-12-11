import type { ChangelogDay, ChangelogInline } from '@/types';

export const REPOSITORY_URL = 'https://github.com/napley/tcl-fiability-time';

/** Lien vers un fichier du dépôt public (README.md → sa page GitHub) ; URL absolue inchangée. */
function resolveLink(href: string): string {
  if (/^https?:\/\//.test(href)) {
    return href;
  }
  return `${REPOSITORY_URL}/blob/main/${href.replace(/^\.\//, '')}`;
}

/** Gras (**texte**), liens ([texte](cible)) et code (`texte`) d'une ligne du CHANGELOG. */
export function parseInline(text: string): ChangelogInline[] {
  const parts: ChangelogInline[] = [];
  const pattern = /\*\*(.+?)\*\*|\[(.+?)\]\((.+?)\)|`(.+?)`/g;
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    if (match.index > last) {
      parts.push({ kind: 'text', text: text.slice(last, match.index) });
    }
    if (match[1] !== undefined) {
      parts.push({ kind: 'strong', text: match[1] });
    } else if (match[2] !== undefined) {
      parts.push({ kind: 'link', text: match[2], href: resolveLink(match[3]) });
    } else {
      parts.push({ kind: 'code', text: match[4] });
    }
    last = match.index + match[0].length;
  }
  if (last < text.length) {
    parts.push({ kind: 'text', text: text.slice(last) });
  }
  return parts;
}

/**
 * Journées du CHANGELOG (« ## JJ/MM/AAAA », rubriques « ### », lignes « - »), de la plus
 * récente à la plus ancienne comme dans le fichier. Le texte avant la première date est ignoré.
 */
export function parseChangelog(markdown: string): ChangelogDay[] {
  const days: ChangelogDay[] = [];
  for (const rawLine of markdown.split('\n')) {
    const line = rawLine.trimEnd();
    const day = /^## (.+)$/.exec(line);
    if (day) {
      days.push({ date: day[1].trim(), sections: [] });
      continue;
    }
    const current = days.at(-1);
    if (!current) {
      continue;
    }
    const section = /^### (.+)$/.exec(line);
    if (section) {
      current.sections.push({ title: section[1].trim(), items: [] });
      continue;
    }
    const item = /^- (.+)$/.exec(line);
    if (item) {
      if (current.sections.length === 0) {
        current.sections.push({ title: '', items: [] });
      }
      current.sections.at(-1)!.items.push(parseInline(item[1].trim()));
    }
  }
  return days;
}
