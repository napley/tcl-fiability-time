import { NextResponse, type NextRequest } from 'next/server';
import { audiencePassword, isAudienceAuthorized } from '@/lib/audienceAuth';

/**
 * Page privée `/audience` (doc/site.md, « Mesure d'audience ») : demande le mot de passe
 * (HTTP Basic) ; sans `AUDIENCE_PASSWORD`, la page répond 404 d'elle-même. La page revérifie
 * l'accès : le proxy n'est qu'une première barrière.
 */
export function proxy(request: NextRequest) {
  const password = audiencePassword();
  if (password && !isAudienceAuthorized(request.headers.get('authorization'), password)) {
    return new NextResponse('Authentification requise.', {
      status: 401,
      headers: {
        'WWW-Authenticate': 'Basic realm="Audience", charset="UTF-8"',
        'Cache-Control': 'no-store',
        'X-Robots-Tag': 'noindex, nofollow',
      },
    });
  }
  const response = NextResponse.next();
  response.headers.set('Cache-Control', 'no-store');
  response.headers.set('X-Robots-Tag', 'noindex, nofollow');
  return response;
}

export const config = {
  matcher: ['/audience', '/audience/:path*'],
};
