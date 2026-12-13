# Design: a weather observation log

Mode: Operate / Read. The page is a tool for looking up one place, not a landing page. It should read like a page from a station log book: paper, ink, ruled lines, columns of figures, and charts drawn the way a chart recorder draws them.

## Principles

1. Figures first. Every number is tabular, right aligned and carries its unit in the column head.
2. One accent. The accent colour means "Zeus" and nothing else. IFS is muted ink, observed weather is plain ink. Series are also told apart by line style, not by colour alone (observed solid thin, IFS dashed, Zeus solid heavy).
3. Rules, not boxes. Structure comes from thin rules and a double rule above each section. No cards, no shadows, no gradients, no blur, no decorative backgrounds.
4. Plain sentences. Headings are sentences that say what is below. No slogans.
5. Honest by layout. The lead-hour-0 error sits in the first row of the error table, above the lead-day rows; the same-runs table and the debiased columns sit next to raw MAE.

## Colour tokens

Contrast ratios are WCAG 2.x relative luminance, computed from the hex values.

| Token | Hex | Use | On paper | On band |
|---|---|---|---|---|
| `--paper` | `#F4F0E6` | page background | - | - |
| `--band` | `#EAE4D4` | table header band, selected row | - | - |
| `--ink` | `#1C1B18` | text, observed series, selected state | 15.13 | 13.57 |
| `--ink-muted` | `#524F46` | secondary text, IFS series | 7.19 | 6.45 |
| `--accent` | `#A52E0E` | Zeus series, Zeus values in tables and the readout, and Zeus column heads | 6.16 | 5.52 |
| `--rule-strong` | `#857E69` | axes, chart ticks, input borders (non-text, needs 3:1) | 3.56 | 3.19 |
| `--rule` | `#CFC7B3` | grid lines and row separators (decorative) | 1.48 | 1.33 |

All text tokens are at least 4.5:1 on both backgrounds. Interactive borders use `--rule-strong` (at least 3:1). `--rule` is used only for decoration that carries no information alone.

Focus: 2 px solid `--ink` outline with 2 px offset on every interactive element, never removed. Map dots are not in the tab order (the place list offers the same choices); they stay clickable.

## Type

- Prose and headings: Newsreader (serif), fallback Georgia, serif.
- Figures, labels, tables, chart text: IBM Plex Mono, fallback ui-monospace, Consolas, monospace. `font-variant-numeric: tabular-nums` everywhere figures appear.
- Loaded by one stylesheet link; the page works with the fallbacks.

| Role | Size | Line height | Weight |
|---|---|---|---|
| h1 | clamp(1.75rem, 4.2vw, 2.5rem) | 1.15 | 600 |
| h2 | 1.5rem | 1.25 | 600 |
| h3 | 1.1875rem | 1.3 | 600 |
| body | 1.0625rem (17 px) | 1.55 | 400 |
| table text | 0.8125rem (13 px) | 1.4 | 400, 500 for heads |
| chart axis text | 11 px (map labels 10 px, selected place 12 px) | - | 400 |
| small print | 0.8125rem | 1.45 | 400 |

Measure for prose: at most 68 characters.

## Spacing and rules

Spacing scale: 4, 8, 12, 16, 24, 40, 64 px. Page column max 1080 px, side padding 16 px (mobile) / 24 px.

- Section: `border-top: 3px double var(--ink)`, 40 px above the heading.
- Table: 1 px `--ink` rule above the head and below the head, 1 px `--rule` between rows, no vertical rules, no zebra.
- Chart: plot frame is a bottom and left axis in `--rule-strong`; grid lines are 1 px `--rule`; data lines 1.25 px (observed), 1.5 px dashed (IFS), 2 px (Zeus). Ticks at fixed steps, labelled in mono.
- Radius: 0 everywhere, except form inputs at 2 px.

## Components

- Place picker: a search input, a list of place buttons grouped by region, and an equirectangular map of dots with 30 degree latitude and longitude rules. No tiles, no coastlines. Dots carry the lead-day-1 result: accent circle (Zeus closer), grey diamond (IFS closer, a different shape so colour is not the only cue), hollow circle (interval includes 0). The selected place has a ring and its name next to it.
- Tables: scroll inside a labelled region (`role="region"`, keyboard focusable) when wider than the screen; the run ledger turns into stacked rows below 640 px.
- Charts: inline SVG with `role="img"` and a generated summary sentence, plus a data table in a `details` element.
- Zeus and IFS figures share one cell ("Zeus / IFS"), so a figure and its partner are never split. In the lead table the debiased gap and the debiased pair come first; the raw MAE and the Zeus-closer share follow and scroll inside the table region at 390 px.
- Buttons: text on a 1 px `--rule-strong` border, no fill; pressed state is an ink fill with paper text.

## Responsive

Touch targets: below 640 px every button, select, search input and summary is at least 44 px high.

Breakpoints: 640 px and 960 px. At 390 px nothing may widen the page: wide tables scroll inside their own region; the map scales with the container.

## Not allowed

Icon-title-text card triplets, a row of large stat cards, gradients, purple, glass or blurred shapes, dot or grid backgrounds, emoji, checkmark lists, testimonials, "not X but Y" copy, hero slogans, pill-shaped everything.

## Round 2 additions

- Verdict: a one-sentence result per set between two thin ink rules at the top, in the serif body face, with a mono line under it for the rule of the gap and a disclosure for the other offset choices.
- Sample selector: three text buttons, the pressed one an ink fill (the existing pressed state).
- Scored window: the part of the hourly chart that has ERA5 is a `--band` tint with a plain label; the unscored part is untinted and labelled.
- The limits sit in a `details` whose summary is the one-sentence version.

## Round 3 additions

- The sample selector sits above the verdict it controls. Each set gets one short serif sentence (result at lead day 1) and a mono line with the supporting numbers; the seasonal set is stated as its raw gap. A mono line of commitment counts follows.
- Map and place list: a hollow square means the two sets disagree (Both sets view only). The word for an interval that includes 0 is "undecided" everywhere.
- Where an offset makes a gap wider than the raw gap by more than 0.05 degC, the page says so (place verdict, overview cell, map note).
- Disclosure summaries keep their expand marker at every width (a list-item display with padding to reach 44 px); opened definition lists wrap long hashes and file names, so no opened disclosure widens the page.
- Chart band labels carry a paper halo.

## Round 4 additions

- First screen: title, a one-sentence verdict between two thin rules, three figures (day 1 and lead hour 0 on the same measure, then the other day-1 gap, each with its interval) as a ruled row of mono figures, a labelled place select and the sample buttons, and the chosen place's lead-day chart. At 960 px and wider the text and controls sit left and the chart right; below that they stack (superseded by Round 5 for the first-screen order and height at 390 x 844).
- Longer statistical prose lives under "Numbers in full" (a disclosure) and in the limits.
- Reproduction strip: one row per miner key (marker shape: circle seasonal, square recent, triangle spot check) plus a tick row for "header hash equals chain". Filled ink is "recipe reproduces the hash", hollow ink outline is "does not"; shape and fill carry the state, not colour. The time axis is broken where the recent set starts so that its runs do not overlap.
- Touch targets: every control is at least 24 x 24 CSS px, primary controls 44 px high below 640 px; map hit circles are 26 px across.

## Round 5 additions

- First screen order: title; a one-line verdict (a generated sentence at 1.25 to 1.375 rem in the serif face between the two thin rules, inside the `aria-live` node, which holds nothing else); a scope line (mono, muted: set, runs, dates, places, and that ERA5 is a reanalysis Zeus is trained on); the three figures; one mono note (gap sign, 90% intervals, and one visible clause for the start-date resampling check); a ruled proof block with the hash line and the commitments line (mono, one thin rule above, no card, outside the live region). The place select and the sample buttons moved above the chart, in the right-hand column, so the left column is text only and the controls keep their place when the notes change.
- The verdict line follows fixed branches, never the word "even": the day 1 gap with each model's offset removed is always followed by lead hour 0 on the same measure; "already" only when the lead hour 0 interval excludes 0 on the same side; "the runs do not show which model is closer" when the day 1 interval includes 0; "no offset removed" when the file has no offset-removed value.
- The hash line names its two groups (scored runs, spot checks) and always carries "goes together with dates and miner keys; cause not established". It makes no statement about dates.
- The commitments line reads the subnet 19 fields of the overview ledger when they are present and says where each commitment was read from; without them it states the archive-node-only wording.
- The statistical notes sit in one collapsed block after the chart (`#hero-more`): the earlier long sentence, the raw lead-hour-0 gap, the full start-date resampling sentence, the other set, the reproduced-runs-only figures. Its summary names them.
- Masthead: "Scored <date> · newest run started <date> · ERA5 to <date time> UTC"; the second and third parts are hidden below 640 px as before.
- Map and text-list counts read "(n of N places)" and the note says they are counts of places, not wins.
- Height: the added proof lines make the first screen taller. At 390 x 844 the first screen now ends after the place select and sample buttons, and the chart starts just above the bottom edge instead of ending there. The prose outside the figures and the chart is about 140 words at the default view, above the aim of about 110; the hash line is the largest part and the scope line, the figures note and the commitments line follow.
