# Design language — "Nebula"

The reference for keeping this app visually coherent as it grows. Read it before
touching `style.css`, `fonts.css`, `index.html`, or any DOM-building code in
`main.js`. Every rule here is already live in the codebase — this file explains
the *why* so changes extend the system instead of drifting from it.

---

## The thesis: a living, luminous canvas

This is a voice app, and the orb is still the hero — but Nebula is deliberately
vivid, not monochrome. Two things carry colour now:

- **The aurora.** A slow, drifting nebula (layered radial blooms in violet, cyan
  and pink) sits behind everything, painted on `body::before` / `body::after`.
  It's alive but quiet, and it never competes with the orb.
- **The orb.** A luminous plasma sphere with a rotating iridescent halo. Its
  core hue is the *state colour* (`--glow`), and it reacts, live, to **both
  voices** (see Motion).

Everything else is **frosted glass over that canvas** — translucent surfaces
with a backdrop blur, hairline borders, and a signature gradient reserved for
the primary actions. Where the old design forbade colour outside the orb, Nebula
uses a controlled palette of it as a system. The discipline now is *restraint in
saturation*, not *absence of colour*: chrome stays glassy and near-neutral;
saturated colour appears as the aurora, the orb, the signature gradient on
primary CTAs, and word-sized role echoes in the transcript.

---

## Colour tokens

All defined in `:root` in `style.css`. Use the variables, never raw hex in rules.

### Canvas (the glass world)
| Token | Value | Use |
|---|---|---|
| `--bg` / `--bg-2` / `--bg-3` | `#070510` → `#100c22` | Page base and the deep glass fills behind blur |
| `--surface` / `--surface-2` / `--surface-3` | `rgba(255,255,255,.045 / .075 / .11)` | Translucent glass surfaces (buttons, pills, panels) |
| `--solid` / `--solid-2` | `#140f28` / `#1b1536` | Opaque fills for native controls (inputs, selects) that can't be see-through |
| `--border` / `--border-strong` | `rgba(255,255,255,.09 / .2)` | Hairlines |
| `--text` / `--text-dim` / `--text-faint` | `#f4f2ff` and alphas | Text |

### The signature gradient (the pop of colour on chrome)
| Token | Value | Use |
|---|---|---|
| `--c-violet` `--c-indigo` `--c-cyan` `--c-pink` `--c-amber` | brand hues | Building blocks |
| `--grad` | violet → indigo → cyan | Primary buttons, join CTA, switches, sign-in pill, avatar fallback |
| `--grad-hot` | pink → violet → cyan | Modal top-edge sheen |
| `--grad-text` | soft violet → cyan → pink | Gradient-clipped display text (the wordmark) |

Reach for `--grad` only on the **one primary action** in a view. Two gradient
fills competing in the same panel is a smell — demote one to glass (`.btn`).

### Voice (the orb's per-state hues)
| Token | Value | Meaning |
|---|---|---|
| `--speaking` / `--accent` | `#9a6bff` violet | Assistant speaking |
| `--listening` / `--accent-2` | `#22d3ee` cyan | You / listening |
| `--processing` | `#fbbf24` amber | Thinking / tool call |
| `--error` | `#ff6a86` | Error |
| `--success` | `#34d399` | Ready / connected |

### Role echoes (semantic aliases — use these in chat code)
`--voice-user` = cyan, `--voice-assistant` = violet, `--voice-tool` = amber.
They mirror the orb exactly (you = cyan, assistant = violet, working = amber), so
the transcript is a quiet replay of the orb's colour story. They appear as the
mono role label and a thin side-border on the bubble — never as a tinted fill.

### Orb state → glow (`.circle.state-*` → `--glow`)
`idle`/`signed-out` → violet · `authenticated`/`ready` → green · `connecting`/
`connected`/`auto-selecting`/`starting` → yellow · `queued` → slate · `your-turn`
→ violet · `listening`/`user-speaking` → cyan · `processing` → amber ·
`ai-speaking` → violet · `error` → red. Adding a state? Give it a `--glow`, and if
it surfaces in the transcript add a matching `--voice-*` alias.

---

## Typography

Three faces, self-hosted (see below). Never reach for a fourth.

- **Space Grotesk** (`--font-display`) — display. The wordmark (gradient-clipped),
  modal/panel titles, the limit-modal title. Geometric and characterful; it sets
  the tone. Used sparingly, for headings only.
- **Inter** (`--font`) — body and UI. Buttons, inputs, prose, message bodies. The
  neutral workhorse.
- **Geist Mono** (`--font-mono`) — the **machine voice**. Status caption, role
  eyebrows (`YOU` / `ASSISTANT` / `TOOL CALL`), tool names + JSON, transport tag,
  model IDs, usernames. Never human prose.

Mono is set uppercase with `letter-spacing ~0.1–0.14em`, weight `500`, so it reads
as a typed status line. Display is `600–700`. Body copy stays Inter.

### Fonts are offline — no CDN
Fonts are **self-hosted**: `fonts.css` declares three `@font-face` rules pointing
at variable woff2 files in `fonts/` (latin subset). `index.html` loads `fonts.css`
before `style.css`; there is **no Google Fonts link**. The app renders correctly
air-gapped. If you add a weight, the variable files already cover `100–900`
(Space Grotesk `300–700`) — just use it; don't add a CDN link back.

---

## Layout

- **One continuous canvas** floating over the aurora. Topbar and footer float with
  no separators; the orb is dead-centre on the stage with mic/stop flanking it.
- **Glass, not boxes.** Separation comes from translucency + `backdrop-filter`
  blur + hairlines, not heavy fills. Elevated things (modals, panels, bubbles,
  the cam PiP) get a soft low shadow.
- **Radii:** `--radius-sm: 10px` (buttons, inputs, chips), `--radius-md: 16px`
  (bubbles, message bodies, pills), `--radius-lg: 24px` (modals). Pick by element
  size; don't invent values.
- **Two transcript surfaces:** ephemeral glass bubbles top-right (desktop) that log
  and fade, and the conversation panel — a docked right sidebar on desktop
  (`--dock-width`), a slide-in drawer / full-screen sheet on phones.

---

## Components

- **Buttons.** `.btn` is glass. `.btn.primary` (and the join-queue CTA, sign-in
  pill) is the **signature gradient** with a soft glow — the highest-emphasis
  thing on the page that isn't the orb. One gradient action per view.
- **Icon buttons** (`.icon-btn`) are glass, lift on hover. Side controls
  (`.side-btn`) are circular glass, collapse to zero until the session is live.
- **Switches** fill with `--grad` when checked.
- **Chat bubbles & history** share one glass surface, distinguished by **side**
  (you = left, assistant = right), the **mono role label** in the role-echo hue,
  and a thin coloured side-border — not by tinted fills.
- **Focus** is a cyan ring (`--c-cyan`); inputs also get a soft cyan glow. The orb
  uses a `--glow`-coloured outline.

---

## Motion — the orb reacts to BOTH voices

This is the signature, and it is audio-reactive, not timer-driven. The JS writes
two live scalars on `:root`:

- **`--bar0..--bar4`** — the five-band mic spectrum. `style.css` averages them into
  **`--user-level`**, which scales the core, opens the rings, and swells the glow
  while you speak (`state-listening` / `state-user-speaking`). Every syllable *you*
  say moves the orb.
- **`--ai-audio-level`** — the assistant's output level, which drives the same
  core/ring/glow reaction while it replies (`state-ai-speaking`). Every syllable
  *it* says moves the orb.

Both are removed when audio stops, so **always** reference them with a `,0`
fallback (`var(--ai-audio-level, 0)`) — the orb must rest calmly at zero.

Ambient motion is slow and low-contrast: the aurora drifts (~26s), the halo and
core sheen rotate (~9–14s), rings breathe (1.4–2.6s). Keep new motion subordinate
to the audio reaction. **First paint is frozen** (`body.booting` kills all
transitions/animations until the first rAF, stripped in `main.js`). Honor
`prefers-reduced-motion` — it already stills the aurora, halo and sheen.

---

## Responsive floor (non-negotiable)

- Works down to a `360px` phone. The `@media (max-width: 600px)` block owns the
  phone layout (stacked controls, full-screen conversation) — extend it.
- Visible keyboard focus on every interactive element.
- `prefers-reduced-motion` respected.
- Tap targets ≥ `44px`; `touch-action: manipulation` on anything tappable.

---

## The load-bearing contract (do not break)

The JS drives the UI through specific hooks. When restyling, preserve:
- `.circle` + every `.state-*` class; the `--glow`, `--bar0..4`, `--ai-audio-level`
  hooks (with `,0` fallbacks).
- `.orb-wrap.live`, `.circle-caption.{empty,error,muted}`, `#mic-btn.muted`.
- Body classes: `booting`, `wake-gating`, `wake-sleeping`, `wake-woke`, `cam-on`.
- `.cam-pip.flash` must carry a keyframe (JS restarts it via reflow).
- Bubble exit transitions ≤ ~400ms; `.bubble.in` / `.bubble.out`.
- `[hidden]` must keep winning (`[hidden] { display: none !important }`).

---

## Before you ship — the mirror check

1. Is saturated colour confined to the aurora, the orb, one gradient CTA, and
   word-sized role echoes? A tinted panel fill or a second gradient button is a
   smell — demote it to glass.
2. Is mono only machine/system text, display only headings, Inter everything human?
3. Does any new state have a `--glow` and (if it shows in chat) a `--voice-*` alias?
4. Does any new orb motion reference `--user-level` / `--ai-audio-level` with a `,0`
   fallback, and stay quieter than the audio reaction?
5. Are separations glass + hairlines + spacing, not heavy boxes?
6. Did you add a font weight or family? It's covered by the offline variable files —
   you did **not** add a CDN link.
7. Remove one accessory. The look survives on precision, not addition.
