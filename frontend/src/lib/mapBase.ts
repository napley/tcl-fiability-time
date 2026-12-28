/** Réglages communs aux cartes du site (`TripMap`, `SlowSegmentsMap`) ; navigateur seulement. */
import type { ExpressionSpecification } from 'maplibre-gl';

// Fond de carte (doc/archives/plan-v4.md, § 4) : plan OpenFreeMap, gratuit et sans clé. Attributions
// (OpenFreeMap, OpenMapTiles, OpenStreetMap, tracés SYTRAL) en légende sous la carte plutôt
// que sur elle (`MapCredits`) : toujours visibles, sans recouvrir le plan d'un petit panneau.
export const MAP_STYLE_URL = 'https://tiles.openfreemap.org/styles/liberty';
// Traits et pastilles grossissent entre ces deux zooms : sur une longue ligne vue en entier
// (environ 50 m par pixel à 10), des pastilles de taille fixe se toucheraient et cacheraient
// la dérive des tronçons.
const OVERVIEW_ZOOM = 10;
const FULL_SIZE_ZOOM = 12.5;
export const FIT_OPTIONS = { padding: 32, maxZoom: 16 };

export type SizeValue = number | ExpressionSpecification;

/** Taille selon le zoom : `far` sur la course entière d'une longue ligne, `near` de près. */
export function sizeByZoom(far: SizeValue, near: SizeValue): ExpressionSpecification {
  return ['interpolate', ['linear'], ['zoom'], OVERVIEW_ZOOM, far, FULL_SIZE_ZOOM, near] as ExpressionSpecification;
}

export const NO_WEBGL = 'Carte indisponible sur ce navigateur (WebGL désactivé ou non pris en charge).';

export function webglAvailable(): boolean {
  try {
    const canvas = document.createElement('canvas');
    return Boolean(canvas.getContext('webgl2') ?? canvas.getContext('webgl'));
  } catch {
    return false;
  }
}

export const FRENCH_LOCALE = {
  'CooperativeGesturesHandler.WindowsHelpText': 'Ctrl + molette pour zoomer',
  'CooperativeGesturesHandler.MacHelpText': '⌘ + molette pour zoomer',
  'CooperativeGesturesHandler.MobileHelpText': 'Deux doigts pour déplacer la carte',
  'FullscreenControl.Enter': 'Agrandir la carte',
  'FullscreenControl.Exit': 'Réduire la carte',
  'Map.Title': 'Carte de la course',
  'NavigationControl.ZoomIn': 'Zoomer',
  'NavigationControl.ZoomOut': 'Dézoomer',
  'NavigationControl.ResetBearing': 'Remettre le nord en haut',
};
