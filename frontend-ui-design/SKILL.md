---
name: frontend-ui-design
description: "General-purpose frontend UI design skill for designing, building, or reviewing web interfaces: pages, components, layouts, CSS, design systems, responsive breakpoints, accessibility, visual polish, and browser-based verification. Use this whenever the user mentions frontend UI, landing pages, dashboards, web components, styling, CSS, Tailwind, design tokens, responsive layout, accessibility/WCAG, or asks to review or improve how a web page looks, even if they don't explicitly say UI design."
---

# Frontend UI Design

Build and review interfaces that are clear, accessible, responsive, and visually intentional. Prefer a small set of deliberate decisions over many decorative ones, and verify the result in a browser instead of assuming it works.

## Workflow

### 1. Clarify the brief
Identify, in one sentence each:
- **Audience and goal**: who uses this screen and what task must they finish quickly?
- **Primary action**: the one thing the page should drive the eye toward.
- **Content reality**: real text, data shapes, and edge cases (long names, zero results, errors), not lorem ipsum.
- **Constraints**: framework, existing design system, brand assets, browser targets, performance budget.

If the brief is silent on these, state your assumption and proceed; don't block on questions when a reasonable default exists.

### 2. Define design tokens first
Before styling components, choose:
- **Color**: one surface scale (background, card, border), one text scale (primary, secondary, muted), one accent, and semantic colors (success/warning/danger). Derive shades instead of inventing unrelated hex values.
- **Typography**: one or two families max, a modular type scale (e.g. 12/14/16/20/24/32/48), line heights (body 1.5, headings 1.15–1.25), and measure under 80 characters.
- **Spacing**: a 4px or 8px base scale (4, 8, 12, 16, 24, 32, 48, 64). Use it consistently for padding, gaps, and section rhythm.
- **Radius, border, shadow**: 1–2 radius values, subtle borders, and at most two elevation levels.
- **Motion**: durations 120–200ms for micro-interactions, 250–400ms for larger transitions, standard ease-out; honor `prefers-reduced-motion`.

Prefer CSS custom properties or framework tokens so light/dark themes and future changes stay cheap.

### 3. Lay out and make it responsive
- Structure with semantic landmarks (`header`, `nav`, `main`, `aside`, `footer`, headings in order; skip links where useful).
- Mobile-first CSS: base styles for small screens, then breakpoints. Verify at **375px, 768px, and 1440px** widths at minimum.
- Use fluid grids, `minmax()`, `clamp()` for type, and `aspect-ratio` for media. Avoid fixed pixel widths that cause horizontal scroll.
- Keep tap targets at least 44x44px on touch layouts.
- Ensure reading order and focus order match visual order.

### 4. Design every component state
For every interactive component (button, input, card, menu, modal, table row, link):
- default, hover, focus-visible, active/pressed, disabled, selected/checked, loading.
- Also design page-level states: **empty** (helpful message + next action), **loading** (skeleton or spinner without layout shift), **error** (what went wrong, how to recover), **partial/long content** (truncation, wrapping, overflow).
- Don't rely on color alone to convey state; pair with text, icon, or underline.

### 5. Accessibility (WCAG 2.1 AA baseline)
- Text contrast at least 4.5:1; large text and UI borders/icons at least 3:1. Check actual token combinations, including muted text on card surfaces.
- Full keyboard operation: tab order, visible `:focus-visible` ring, Escape closes overlays, focus trapped in dialogs and restored on close.
- Use native elements (`button`, `a`, `input`, `label`) before ARIA; label every control; associate errors with fields (`aria-describedby`, `aria-invalid`).
- Provide alt text for meaningful images and empty alt for decorative ones.
- Respect `prefers-reduced-motion`; avoid autoplay audio/video and flashing content.
- Ensure zoom to 200% and text spacing overrides don't break layout.

### 6. Visual craft and restraint
- Establish clear hierarchy: one primary focal point per view, consistent alignment, deliberate whitespace. If everything is bold or colorful, nothing stands out.
- Limit the palette; use saturation for meaning or the primary action, not decoration. Avoid default framework look unless the project already uses it.
- Typography does most of the work: clear scale, consistent weights, comfortable line length.
- Use motion to explain change (open, expand, confirm), not as constant ambient decoration. One purposeful entrance beats animated everything.
- Prefer real content and realistic data; placeholder blocks hide layout bugs.
- Make copy concrete and concise; labels should say what happens ("Save changes", not "Submit").

### 7. Performance and implementation hygiene
- Reuse existing components, tokens, and utilities before adding new ones.
- Avoid layout thrash: reserve space for images/media (`width`/`height` or `aspect-ratio`), use `loading="lazy"` for below-fold images, subset fonts with `font-display: swap`.
- Keep CSS specificity low; prefer utility classes or component-scoped styles consistent with the codebase.
- No secrets or credentials in frontend code; sanitize/escape user content.

### 8. Verify in a browser
Don't declare done from source alone when a rendered page is available:
- Run/preview the app locally and open it with the built-in-browser or artifact-emulator screenshot flow (or the project's Playwright setup).
- Check **375px, 768px, 1440px** widths for overflow, awkward wrapping, and alignment.
- Exercise keyboard navigation (Tab/Shift+Tab, Enter/Space, Escape) and inspect the focus ring.
- Test empty, loading, and error states where possible; toggle dark mode if supported.
- Read console errors and network failures for the page.
- For visual regressions, compare against the expected design or previous screenshot.

## Review checklist

Use when reviewing an existing UI or before shipping:

- [ ] Audience, primary action, and content are clear at a glance.
- [ ] Consistent tokens for color, type, spacing, radius, and shadows; no stray one-off values.
- [ ] Responsive at 375 / 768 / 1440px with no horizontal scroll or clipped controls.
- [ ] Semantic landmarks and heading order; keyboard reaches every control with visible focus.
- [ ] Contrast verified (4.5:1 text, 3:1 large/UI); state not conveyed by color alone.
- [ ] Interactive states present (hover, focus-visible, active, disabled, loading).
- [ ] Empty, loading, and error states designed and tested.
- [ ] Media dims reserved; images lazy where appropriate; no layout shift.
- [ ] Motion restrained and respects `prefers-reduced-motion`.
- [ ] Copy is specific, labels name the action, errors explain recovery.
- [ ] Rendered page screenshot-checked at multiple widths; console clean.
- [ ] No project-specific secrets or hardcoded credentials.

## Boundaries
- This is general-purpose guidance. For Bioscope-specific impact indicators and the Bioscope design system, use the `bq-impact` skill instead; don't copy its project-specific content here.
- Browser screenshot verification relies on whatever browser tooling the session provides (e.g. built-in-browser, Chrome extension, or artifact-emulator); if none is available, say so and fall back to static checks plus asking the user to confirm visually.
- Don't install external UI libraries or redesign an established product design system without user approval; adapt to existing conventions first.
