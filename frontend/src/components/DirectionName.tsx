/** Terminus d'un sens de la ligne, précédé d'une flèche bleue : même présentation partout sur le site. */
export default function DirectionName({ name }: { name: string }) {
  return (
    <span className="direction-name">
      <svg className="direction-name-icon" viewBox="0 0 20 20" aria-hidden="true">
        <path d="M3 10h13m-5-5 5 5-5 5" />
      </svg>
      <span><span className="visually-hidden">vers </span>{name}</span>
    </span>
  );
}
