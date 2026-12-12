# Visual review • 12 December 2026

The local evidence is under frontend/qa/output, outside version control. These captures are synthetic and only for this workstation.

|Pass|Evidence|Review|
|---|---|---|
|Baseline|before|Heavy containers, unlabelled inputs, publishing below account administration|
|First|before2, pass1|Checked the sample against the old dashboard, then checked the complete split studio, settings, calendar, billing, auth and history. A stacked phone editor required scrolling to preview. Cancellation was visually too strong in billing. A blank week made the next queued item difficult to locate.|
|Second|final, flows|Added mobile Write and Preview controls, compact navigation on marketing pages, Next post week navigation, payment rows with headings, quieter destructive actions and text area growth. Reviewed authentication and empty/error states, dark approval, scheduling and account screens.|

Widths examined were 360, 390, 768, 1024, 1280, 1440 and 1920 CSS pixels. The final capture command produced 110 images before local contact sheets. Examples include home-1440.png, night-1440.png, studio-1280.png, dark-1440.png, proof-390.png, signup-390.png and approval-390.png. Flow captures include the local consent and deletion dialogs. The capture script reported no horizontal page overflow or browser console exceptions in the final pass. It uses a new browser context and permits only the selected simulator origin.

## Measurements

- Chromium headless shell 160.0.8195.19 and Playwright 1.66.0. Automated axe WCAG checks cover 15 URLs in two color schemes. Keyboard checks cover mobile navigation, Escape and focus return. Two same-session screenshot comparisons check immediate rendering stability. These are not cross-release baselines or screen reader certification.
- Mobile Lighthouse 13.8.0 against the loopback landing page scored 100 performance, 100 accessibility and 100 best practices. FCP 0.8 s, LCP 1.0 s, cumulative layout shift 0.002, total blocking time 0 ms, transfer 128 KiB. This is one local lab run. SEO was excluded because indexing remains gated.
- Vite built 10.87 kB JS (4.67 kB gzip) and 13.10 kB CSS (4.12 kB gzip). The three Latin WOFF2 files total 97.25 kB. Compiled assets and notices total 139,795 bytes. A separate Windows clean install produced byte-identical files. No Node process is required to serve them.
- The restarted Windows web process sampled 118.5 MiB working set and 100.6 MiB private compared with the earlier 124.8 and 103.1 MiB samples. Differences reflect process timing and cache state. No controlled server-memory improvement is inferred. The change adds a small static payload and build-time requirements. Linux ARM64 production capacity and real network latency remain unmeasured.

## Limits

Native date and modal controls vary by OS. Test Safari, Firefox, physical mobile devices, zoom and assistive technology before public release. Repeat production measurements behind Caddy after both native images clear review. No public host, external LinkedIn, payment service or live ChatGPT client was used.
