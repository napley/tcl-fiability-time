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
});

if (process.env.NODE_ENV !== 'production') {
  globalForPostgres.postgresPool = pool;
}