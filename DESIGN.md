# DESIGN.md - Saarathi

Warm ledger direction for Saarathi: warm paper, espresso ink, one restrained oxide/terracotta accent, and Fraunces paired with Inter. Calm, spacious, precise, content first. Do not copy generic AI SaaS templates or stock system palettes.

## Overview
Saarathi is a job application pipeline for serious users. It should feel like a quiet editorial ledger, not a flashy dashboard. One clear task per screen. White space does the hierarchy work. Colour is rare and meaningful.

## Colors
Light: background #F5F1E8, surface #FFFCF5, sunken #ECE6DA, text #1D1A15, secondary #4B4438, muted #6D6456, hairline rgba(29,26,21,0.13), control border #7D7466 (3.70:1+ on sunken, 4.49:1 on surface), accent #9A3D29 (ink #FFF9F2, 6.53:1), success #1E6A48, warning #84560F, danger #A3352F.
Dark: background #12100D, surface #171410, raised #1A1713, elevated #201C16, text #F4EFE6, secondary #C9C0B2, muted #A19888, hairline rgba(244,239,230,0.13), control border #746C60 (3.55:1+ on surface), accent #E28B6C (ink #24120B, 6.98:1), success #7BCFA6, warning #E3B25F, danger #F2938B.
Accent only for primary action, links, focus, selected state. Status colours only for real status. No purple gradient, no glow, no sparkle branding. Legacy `--purple` and `--cyan` tokens stay neutral.

## Typography
Display and headings: "Fraunces", Georgia, "Times New Roman", serif (self-hosted via `@fontsource/fraunces`).
UI and body: "Inter", system-ui, -apple-system, "Segoe UI", sans-serif (self-hosted via `@fontsource/inter`).
Monospace metadata: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace.
Display 40/44 semibold tight tracking. H1 32/36. H2 24/28. H3 19/24 semibold. Body 16/24. Small 14/20. Caption 12/16, never below AA contrast.
Tabular numerals for metrics, dates, counts, salary. Sentence case headings. Plain lay words. No em dashes. No slop words.

## Layout
Max content 1120px across all five views (Overview, Opportunities, Applications, Job Scraper, Profile) so switching tabs never shifts the left edge. Reading column 720px. 8pt spacing rhythm: 4, 8, 12, 16, 24, 32, 48, 64.
Generous top spacing, one primary CTA per view, secondary actions quiet text buttons.
Tables on desktop, cards/list at 390px. Filter bars collapse on mobile. Tap targets at least 44px.
Zero state is one guided path: upload resume, add first role, connect Gmail optional. Hide table, filter, export, Gmail review, and AI-match chrome at zero/guest state.

## Elevation and Shapes
Flat surfaces, hairline borders. Shadow only for menus, sheets, dialogs. Radius: 12px cards, 10px inputs/buttons (including Sign In), 999px pills only for status.
Form inputs use `--border-control` (minimum 3:1 UI boundary contrast in both light and dark).
No cards inside cards. No heavy elevation on every panel.

## Components
Buttons: filled accent primary, plain text secondary, hairline tertiary. Disabled state explains why when action matters.
Inputs: 44px height, quiet fill, clear label above, helper text below, visible focus ring, `--border-control` border.
Pills: status only, semantic colour plus text label, never colour alone.
Metrics: big number, small label, real data only. Zero progress bar must show zero.
Empty states: one explanation, one CTA, labelled sample preview if shown.
Errors: calm neutral for unavailable integrations, red only for user action required. Silent failures must be visible. Guest views must never fire authenticated API calls.

## Motion
Subtle fade/slide 150-250ms, skeleton screens matching final layout, single active nav, reduced-motion respected. No blank view changes, no decorative animation.

## Do's and Don'ts
Do: audit live first, keep warm ledger identity, prove desktop and 390px, light and dark, real clicks, console and overflow checks.
Do: hide chrome that has no data, guide first step, use real pipeline shapes as imagery.
Don't: purple/blue AI gradient, glow orbs, emoji or icon soup, stock imagery, fake metrics, repeated sign-in prompts, permanent red alarms, personal data hardcoded.
Don't: change backend logic for a design pass, merge without Ramu word.
