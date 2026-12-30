# DESIGN.md - Saarathi

Apple-clean direction, adapted for Saarathi. Do not copy Apple logos, product imagery, copy, or exact trade dress. Borrow only the discipline: calm, spacious, precise, content first.

## Overview
Saarathi is a job application pipeline for serious users. It should feel like a quiet professional tool, not a generic AI SaaS template. One clear task per screen. White space does the hierarchy work. Colour is rare and meaningful.

## Colors
Light: background #FBFBFD, surface #FFFFFF, text #1D1D1F, secondary #6E6E73, hairline #D2D2D7, accent #0066CC, success #248A3D, warning #B25000, danger #D70015.
Dark: background #000000, surface #1C1C1E, elevated #2C2C2E, text #F5F5F7, secondary #A1A1A6, hairline #38383A, accent #2997FF.
Accent only for primary action, links, focus, selected state. Status colours only for real status. No purple gradient, no glow, no sparkle branding.

## Typography
System sans stack: -apple-system, BlinkMacSystemFont, "SF Pro Text", Inter, sans-serif.
Display 40/44 semibold tight tracking. H1 32/36. H2 24/28. H3 19/24 semibold. Body 16/24. Small 14/20. Caption 12/16, never below AA contrast.
Tabular numerals for metrics, dates, counts, salary. Sentence case headings. Plain lay words. No em dashes. No slop words.

## Layout
Max content 1120px, reading column 720px. 8pt spacing rhythm: 4, 8, 12, 16, 24, 32, 48, 64.
Generous top spacing, one primary CTA per view, secondary actions quiet text buttons.
Tables on desktop, cards/list at 390px. Filter bars collapse on mobile. Tap targets at least 44px.
Zero state is one guided path: upload resume, add first role, connect Gmail optional. Hide table, filter, export and AI-match chrome at zero.

## Elevation and Shapes
Flat surfaces, hairline borders. Shadow only for menus, sheets, dialogs. Radius: 12 cards, 10 inputs/buttons, 999 pills only for status.
No cards inside cards. No heavy elevation on every panel.

## Components
Buttons: filled accent primary, plain text secondary, hairline tertiary. Disabled state explains why when action matters.
Inputs: large, quiet fill, clear label above, helper text below, visible focus ring.
Pills: status only, semantic colour plus text label, never colour alone.
Metrics: big number, small label, real data only. Zero progress bar must show zero.
Empty states: one explanation, one CTA, labelled sample preview if shown.
Errors: calm neutral for unavailable integrations, red only for user action required. Silent failures must be visible.

## Motion
Subtle fade/slide 150-250ms, skeleton screens matching final layout, single active nav, reduced-motion respected. No blank view changes, no decorative animation.

## Do's and Don'ts
Do: audit live first, keep identity, prove desktop and 390px, light and dark, real clicks, console and overflow checks.
Do: hide chrome that has no data, guide first step, use real pipeline shapes as imagery.
Don't: purple/blue AI gradient, glow orbs, emoji or icon soup, stock imagery, fake metrics, repeated sign-in prompts, permanent red alarms, personal data hardcoded.
Don't: change backend logic for a design pass, merge without Ramu word.
