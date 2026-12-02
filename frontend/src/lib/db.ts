import { Pool } from 'pg';

const globalForPostgres = globalThis as typeof globalThis & {
  postgresPool?: Pool;
};

export const pool = globalForPostgres.postgresPool ?? new Pool({
  host: process.env.DB_HOST ?? 'localhost',
  port: Number(process.env.DB_PORT ?? 5432),
  user: process.env.DB_USER ?? process.env.POSTGRES_USER ?? 'tcluser',
  password: process.env.DB_PASSWORD ?? process.env.POSTGRES_PASSWORD ?? 'tclpass',
  database: process.env.DB_NAME ?? process.env.POSTGRES_DB ?? 'tclfiability',
  max: 10,
  // Une requête bloquée (verrou pendant un import) échoue au lieu d'attendre
  // sans fin : l'erreur est alors visible dans les logs du frontend.
  statement_timeout: 15_000,
  connectionTimeoutMillis: 5_000,
});

if (process.env.NODE_ENV !== 'production') {
  globalForPostgres.postgresPool = pool;
}