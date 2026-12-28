/** Attributions des cartes, sous la carte : toujours visibles, sans la recouvrir. */
export default function MapCredits() {
  return (
    <p className="trip-map-note trip-map-credits">
      Fond{' '}
      <a href="https://openfreemap.org" target="_blank" rel="noreferrer">OpenFreeMap</a>
      {' '}© <a href="https://www.openmaptiles.org/" target="_blank" rel="noreferrer">OpenMapTiles</a>
      {' '}© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">contributeurs OpenStreetMap</a>
      {' '}· tracés SYTRAL Mobilités (Licence Ouverte). Le fond est chargé depuis OpenFreeMap,
      qui reçoit votre adresse IP.
    </p>
  );
}
