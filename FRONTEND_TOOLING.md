# Frontend tooling
Windows PowerShell with Codex CLI 0.142.5, Git 2.53.0.windows.1, Node 24.12.0 and npm 11.6.2. This repository had Python-built HTML and no frontend package manager or browser build. Reused the installed Node and Python environments. No global npm or administrator install.

## Design and browser workflow
The session catalog included Product Design, image generation, documentation, plugin management and other specialist skills. Connected tools included Notion, Pages, Sites, Supabase and Vercel. None was needed to host this app. No standalone Playwright, Context7 or Chrome DevTools server was configured for this work.

Inspected [Anthropic frontend-design](https://github.com/anthropics/skills/tree/c82f95bc9d46711013adb11f692bcd915f559ce0/skills/frontend-design). The pinned directory contained SKILL.md and Apache-2.0 license text only. Installed to the user's Codex skills directory. Used the typography, subject-specific interaction, layout planning and two-pass critique guidance.

~~~powershell
.\.venv\Scripts\python.exe "$HOME/.codex/skills/.system/skill-installer/scripts/install-skill-from-github.py" --repo anthropics/skills --ref c82f95bc9d46711013adb11f692bcd915f559ce0 --path skills/frontend-design --method download
~~~

Reviewed the MIT [UI UX Pro Max](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) Codex option, `uipro init --ai codex`, and Python 3 standard library search guidance. Applied its focus, touch target and validation principles directly. Avoided another CLI, executable search scripts and overlapping global instructions.

Reviewed [Playwright MCP](https://github.com/microsoft/playwright-mcp), [Chrome DevTools MCP](https://github.com/ChromeDevTools/chrome-devtools-mcp) and [Context7](https://github.com/upstash/context7). The pinned Playwright runner, Chromium and Lighthouse cover local navigation, console, rendering, network and performance without a persistent browser bridge or personal debugging profile. Used [Vite's backend documentation](https://vite.dev/guide/backend-integration) directly. No MCP server installed, remote documentation queries containing project files, or changes to Codex MCP configuration.

## Installation
The registry source and integrity hashes are in frontend/package-lock.json. Exact versions are devDependencies. Recreate from the repository root.

~~~powershell
npm.cmd --prefix frontend ci --ignore-scripts
Push-Location frontend
npx.cmd playwright install chromium --only-shell
npm.cmd audit
npm.cmd run build
Pop-Location
~~~

Initial selection used npm install -D -E --ignore-scripts followed by the package names below and @types/node@24. Browser binaries live in the user's ms-playwright cache. Vite configuration disables env file loading. See frontend/tsconfig.json, eslint.config.js, playwright.config.ts and vite.config.ts.

|Tool or resource|Version|License|
|---|---|---|
|Vite / Vitest|8.4.2 / 5.1.2|MIT|
|TypeScript / @types/node|6.0.3 / 24.19.5|Apache-2.0 / MIT|
|ESLint / typescript-eslint / Prettier|10.17.0 / 8.75.0 / 3.10.2|MIT|
|@playwright/test / Lighthouse|1.66.0 / 13.8.0|Apache-2.0|
|@axe-core/playwright|4.14.1|MPL-2.0|
|Lucide|1.91.0|ISC and included icon notices|
|@fontsource-variable/manrope / newsreader|5.3.2 / 5.3.1|OFL-1.1|
|@fontsource/ibm-plex-mono|5.3.2|OFL-1.1|

No React, React DOM, Router, Query, Table, React Hook Form, Zod, Tailwind, Base UI, React Aria, Motion, Recharts or date-fns dependency. Server navigation, CSS variables, native inputs, dialog, fieldset, disclosure, table, UTC week arithmetic and server time zone parsing cover the workflows. No imported Origin UI components. Storybook and Testing Library would require another environment to represent Jinja forms. Browser tests exercise their real CSRF and markup instead.
