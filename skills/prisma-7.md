---
name: prisma-7
description: Set up and troubleshoot Prisma 7 projects — the config moved out of schema.prisma and guess-looping on it wastes the whole turn
---
Prisma 7 changed where configuration lives. Training-data knowledge of Prisma
5/6 will mislead you. Facts below verified against Prisma 7.8 (2026-07-19).

1. The datasource `url` NO LONGER lives in schema.prisma. The datasource block
   keeps only the provider:
     datasource db { provider = "sqlite" }

2. Configuration lives in **`prisma.config.ts` in the PROJECT ROOT** (next to
   package.json). NOT `prisma/config.ts` — a file inside the prisma/ folder is
   silently ignored, and `prisma db push` will keep failing with a "missing
   url"-style error no matter how you edit it. Verified working shape:

     import { defineConfig } from "prisma/config";

     export default defineConfig({
       schema: "prisma/schema.prisma",
       datasource: {
         url: "file:./prisma/dev.db",
       },
     });

   Relative sqlite paths resolve from the config file's location (the root).
   For Postgres/MySQL use the connection string; note Prisma 7 does NOT
   auto-load `.env` — if you need env vars, load them in prisma.config.ts
   (e.g. `import "dotenv/config"` at the top).

3. Success signal: `npx prisma validate` (read-only, safe to run first) prints
   `Loaded Prisma config from prisma.config.ts.` then `The schema ... is valid`.
   If you do NOT see the "Loaded Prisma config from ..." line, your config file
   is in the wrong place or has the wrong name — fix THAT, don't edit its
   contents again.

4. Workflow: schema in prisma/schema.prisma → prisma.config.ts at root →
   `npx prisma validate` → `npx prisma generate` → `npx prisma db push`
   (creates the sqlite file). Query via `@prisma/client` as usual.

4b. RUNTIME (verified 2026-07-19): Prisma 7 removed the bundled query engine.
   `new PrismaClient()` with NO arguments crashes at import time ("please
   provide..." / fails page-data collection in Next builds). You MUST pass a
   driver adapter. For sqlite:

     npm install @prisma/adapter-better-sqlite3 better-sqlite3

     import { PrismaClient } from "@prisma/client";
     import { PrismaBetterSqlite3 } from "@prisma/adapter-better-sqlite3";

     const adapter = new PrismaBetterSqlite3({ url: "file:./prisma/dev.db" });
     const prisma = new PrismaClient({ adapter });

   CASING MATTERS: the export is `PrismaBetterSqlite3` (lowercase "qlite"),
   not PrismaBetterSQLite3. Postgres → @prisma/adapter-pg, MySQL →
   @prisma/adapter-mariadb; same `{ adapter }` constructor pattern.

   The `adapter` you pass is the FACTORY ITSELF — do NOT call `.connect()`
   on it yourself (PrismaClient connects internally). Passing a connected
   adapter fails typecheck with: `Property 'connect' is missing in type
   'SqlDriverAdapter' but required in type 'SqlDriverAdapterFactory'`
   (verified live 2026-07-19, cost a 40-step turn). The libsql adapter also
   works for local sqlite files — `@prisma/adapter-libsql`, export is
   `PrismaLibSql` (lowercase 'ql'), `new PrismaLibSql({ url: "file:..." })`
   — same factory rule applies.

4c. Cleanup: if you experimented with `prisma/config.ts` before finding the
   root location, DELETE the dead file — Next.js typecheck compiles every .ts
   in the tree and the invalid shape fails the whole build.

5. Anti-thrash rule (this exact failure burned a full 40-step turn): if the
   same command fails twice with the same error after your edit, your edit is
   NOT BEING READ. Stop editing content; question the file's NAME and LOCATION,
   and re-read the FULL error text — CLI errors usually name the exact expected
   file. PowerShell note: `head` does not exist; use `Select-Object -First N`.
