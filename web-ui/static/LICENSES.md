# Vendored Libraries & Assets (`comm/web/static/`)

All runtime dependencies below are vendored locally and served directly by `web_ui.py` under `/static/` (no external CDN requests at runtime).

| Name | Version | Licence | Source URL | Local File(s) | Purpose |
|---|---|---|---|---|---|
| **Preact + htm** (`htm/preact/standalone`) | htm 3.1.1 (bundles Preact) | Apache-2.0 (htm) / MIT (Preact) | https://github.com/developit/htm · https://github.com/preactjs/preact | `htm-preact-standalone.mjs` | Zero-build reactive UI components & DOM diffing |
| **Marked** | 15.0.7 | MIT | https://github.com/markedjs/marked | `marked.min.js` | GFM Markdown rendering in chat bubbles |
| **DOMPurify** | 3.2.4 | Apache-2.0 / MPL-2.0 | https://github.com/cure53/DOMPurify | `purify.min.js` | HTML sanitization of rendered chat Markdown |
| **uPlot** | 1.6.31 | MIT | https://github.com/leeoniya/uPlot | `uPlot.iife.min.js`, `uPlot.min.css` | Lightweight canvas chart for quota & telemetry |
| **Lucide** | 0.475.0 | ISC | https://github.com/lucide-icons/lucide | `lucide.min.js` | Navigation, header, and UI icons (inline SVG via Lucide definitions) |
| **DaisyUI Chat Pattern** (CSS adapted) | 4.x pattern | MIT | https://github.com/saadeghi/daisyui | Inlined CSS (`.chat`, `.chat-start`, `.chat-end`, `.chat-bubble`, `.chat-header`) | Chat bubble layout & speech-tail geometry |
| **Kenney Tiny Town** | 1.0 | CC0 1.0 Universal | https://kenney.nl/assets/tiny-town (via https://github.com/shorepine/kenney) | `assets/tiles/town_*.png` | CC0 16x16 pixel art trees, roofs, and village props |
| **Kenney Tiny Dungeon** | 1.0 | CC0 1.0 Universal | https://kenney.nl/assets/tiny-dungeon (via https://github.com/shorepine/kenney) | `assets/tiles/dung_*.png` | CC0 16x16 pixel art villager sprites per agent role |
