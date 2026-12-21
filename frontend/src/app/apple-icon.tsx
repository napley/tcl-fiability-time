import { ImageResponse } from 'next/og';

// Icône d'écran d'accueil iOS (qui n'accepte pas le SVG) : même dessin que icon.svg,
// sur fond plein, iOS arrondissant lui-même les coins.
export const size = { width: 180, height: 180 };
export const contentType = 'image/png';

export default function AppleIcon() {
  return new ImageResponse(
    (
      <div
        style={{
          width: '100%',
          height: '100%',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          background: '#1e3a8a',
        }}
      >
        <svg width="150" height="150" viewBox="0 0 32 32">
          <circle cx="16" cy="16" r="10" fill="none" stroke="#fff" strokeWidth="2.5" />
          <path d="M16 16V9.5" stroke="#fff" strokeWidth="2.5" strokeLinecap="round" />
          <path d="M16 16l4.5 4" stroke="#4ade80" strokeWidth="2.5" strokeLinecap="round" />
        </svg>
      </div>
    ),
    size,
  );
}
