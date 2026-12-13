---
name: 复盘神器 v2 Design System
description: Colors, typography, elevation for the dashboard
---

## Color Strategy

Restrained. Tinted neutrals + one blue accent (#1890ff) ≤10%. AI insight card earns Committed purple.

| Token | Value | Usage |
|-------|-------|-------|
| --color-primary | #1890ff | Primary actions, active nav, links |
| --color-primary-light | #e6f7ff | Hover backgrounds, badges |
| --color-primary-hover | #147ad5 | Hover state |
| --color-text-primary | #1a1d23 | Headings, primary text |
| --color-text-secondary | #495057 | Body, labels |
| --color-text-muted | #868e96 | Placeholders, hints |
| --color-border | #f0f0f0 | Card borders, dividers |
| --color-border-strong | #e9ecef | Sidebar border, section dividers |
| --color-surface | #f8f9fa | Main content background |
| --color-elevated | #ffffff | Cards, sidebar, header |
| --color-purple | #9333ea | AI insight accent |
| --color-purple-light | #f3e8ff | AI insight backgrounds |

No #000, no #fff. All neutrals tinted cool.

## Typography

System font stack: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif.

| Level | Size | Weight | Usage |
|-------|------|--------|-------|
| H1 | 28px | 800 | Page title |
| H2 | 18px | 700 | Section title |
| H3 | 16px | 700 | Card title, subsection |
| Body | 14px | 400 | Body text, descriptions |
| Label | 12px | 600 | Uppercase labels, badges |
| Data | 28px | 800 | Metric values |

Scale ratio: 1.125–1.2. Tight, product-appropriate.

## Elevation

| Level | Shadow | Usage |
|-------|--------|-------|
| Shadow-1 | 0 1px 3px rgba(0,0,0,0.04) | Cards default |
| Shadow-2 | 0 4px 12px rgba(0,0,0,0.06) | Card hover |
| Shadow-3 | 0 8px 24px rgba(0,0,0,0.08) | Dropdowns, modals |

## Radius

| Token | Value |
|-------|-------|
| --radius-sm | 8px |
| --radius-md | 10px |
| --radius-lg | 12px |
| --radius-xl | 16px |

## Spacing

Base unit: 4px. Key values: 8, 12, 16, 20, 24, 32.

## Layout

Sidebar + Header + Main (familiar product pattern).
- Sidebar: 260px, white, right border
- Header: 60px, white, bottom border
- Main: #f8f9fa, scrollable

## Motion

150–250ms ease-out-quart. State changes only. No decorative motion.
