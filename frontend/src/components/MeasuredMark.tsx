/** Écart mesuré par la position GPS du véhicule (V2), plutôt qu'estimé par le flux. */
export default function MeasuredMark() {
  return (
    <>
      <span className="trip-measured" aria-hidden="true" title="Donnée issue des relevés GPS du véhicule">◉</span>
      <span className="visually-hidden"> mesuré par GPS</span>
    </>
  );
}
