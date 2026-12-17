# DaListener — Native UI/UX review and revamp plan

## Executive recommendation

**DaListener should feel like a premium desktop meeting companion, not a transcription dashboard or an AI configuration utility.**

The product has a compelling foundation: local speech recognition, application-specific audio capture, grounded answers, a floating assistant, and a lightweight desktop footprint. The UI should make those capabilities feel effortless rather than expose the complexity required to deliver them.

I would pursue a **Fluent 2–inspired desktop design system with a restrained indigo identity, neutral surfaces, excellent typography, and an answer-first interaction model.** Keep the implementation in Rust/Slint. Borrow the best visual hierarchy from the dashboard, but do not reproduce its web layout.

The most important design decision is to recognize that DaListener has three fundamentally different usage contexts:

| Context | What the user needs | Primary surface |
|---|---|---|
| Before a meeting | Confidence that everything is ready | Home |
| During a meeting | An immediate, readable, trustworthy suggested answer | Floating assistant |
| After a meeting | Search, understanding, and useful retained information | Meetings and Library |

The current native UI contains most of the functionality needed for these contexts. It does not yet give each context an appropriately distinct experience.

My priorities would be:

1. **Make the floating assistant the best-designed part of the product.**
2. Establish a consistent native visual system.
3. Make starting a meeting almost frictionless.
4. Simplify the Live workspace and clarify capture state.
5. Turn meeting history into a genuinely useful review experience.
6. Bring the remaining dashboard capabilities into this system incrementally.

---

# 1. Current-state analysis

> **Review basis:** The dashboard observations below are based on the four supplied screenshots and `styles.css`. The native observations are based on the actual Slint layout, component definitions, properties, conditional rendering, and documented behavior. Native rendering, clipping, platform widget appearance, and interaction timing still need to be verified in a running build.

## 1.1 The product currently has three visual identities

The materials show three somewhat different interpretations of DaListener.

| | Dark dashboard screenshots | Light dashboard screenshot and CSS | Native Slint application |
|---|---|---|---|
| Personality | Technical monitoring tool | Modern SaaS application | Custom desktop utility |
| Dominant color | Near-black | Navy and indigo | Deep teal |
| Primary action | Bright blue | Indigo | Emerald teal |
| Navigation | Tabs and toolbar | Top navigation | Permanent sidebar |
| Information presentation | Dense, bordered panels | Spacious cards | Mixed cards, labels and editors |
| Typography | Compact and technical | Large, hierarchical headings | Segoe UI with uppercase kickers |
| Ideal user | Technical operator | General productivity user | Meeting participant |

There is nothing inherently wrong with any of these directions. The problem is that they do not communicate a single recognizable product.

The native application is the opportunity to establish that identity permanently.

---

## 1.2 Dashboard: what works and what does not

### Dark dashboard — screenshots 1, 2 and 4

These screenshots have some surprisingly strong desktop UX characteristics.

#### Strengths

**Persistent operational status**

The upper-right status indicator and elapsed time are excellent. In the second screenshot:

> LISTENING　00:00:21

The user can immediately establish whether capture is active.

This is more useful than the native app's current sidebar footer, which requires looking away from the active content and does not display an elapsed duration in `desk.slint`.

**Predictable layout**

The transition from preparing the model in screenshot 1 to listening in screenshot 2 does not substantially rearrange the interface. The controls remain in familiar positions.

That stability is particularly valuable during meetings.

**Visible capture configuration**

The Audio Sources panel makes the selected devices and source mode apparent. This is a useful principle for an application handling sensitive audio.

**Timestamped transcript**

The transcript entries in screenshots 2 and 4 are straightforward to scan:

> [00:06] Yes, the new listening indicator is much clearer.

Timestamps provide orientation and make revisiting a conversation easier.

**Performance transparency**

The Expected Performance panel makes processing latency and local capability visible. This is useful for a product whose experience varies considerably by hardware.

#### Weaknesses

**It looks like an engineering utility.**

The numerous outlines, near-black label strips, uppercase headers, bright green text, and tightly packed controls create a monitoring-console aesthetic.

That may appeal to technically experienced users, but it does not communicate a polished meeting companion.

**The wrong information dominates during meetings.**

In screenshot 2, a substantial portion of the window remains dedicated to:

- Expected performance
- Hardware configuration
- Audio devices
- Audio meters
- Source testing

Those are setup concerns. Once the meeting begins, they should recede in favor of meeting content.

**Inactive features consume valuable space.**

Screenshot 4 is particularly revealing. The mode is `system`, yet the empty **MICROPHONE / ME** column occupies almost half of the transcript workspace.

The layout is organized around the implementation's available sources rather than the user's active task.

**Color communicates too much.**

Green is used for performance, system output, and listening. Blue is used for actions and microphone input. This weakens the distinction between source identity, operational state, and action hierarchy.

**The controls do not sufficiently distinguish destructive actions.**

In screenshot 2, Stop receives essentially the same bright blue treatment that preparing or starting receives elsewhere. Stopping a meeting is consequential and should be visually distinguishable from an ordinary primary action.

### Light dashboard — screenshot 3 and `styles.css`

The light dashboard is much closer to the visual quality I would use as the starting reference for the new product.

#### Strengths

**Much stronger hierarchy**

The navy header, white content surfaces, large section headings, smaller eyebrow labels, and generous spacing make the interface easier to understand.

The **Connect OpenAI** panel is especially successful at communicating one focused setup task.

**Good use of grouping**

The dashboard CSS establishes clear groupings through:

- `.panel`
- `.meeting-card`
- `.disclosure-grid`
- `.mode-toggle`
- `.activity-chip`
- `.inbox-layout`

The native application would benefit from equivalent reusable components.

**More intentional empty states**

The **No captured tabs** card explains the absence of content and gives the user a next action.

Compare that with the native application's:

> No matching recordings.

The dashboard does a better job of treating an empty state as part of the workflow.

**A recognizable brand foundation**

The navy and indigo palette is coherent:

- Navy: `#111A35`
- Indigo: `#394BD5`
- Background: `#F4F7FC`
- Text: `#15213A`

This is a stronger starting point for a long-lived brand than the native application's combination of saturated teal surfaces and platform-default controls.

#### Weaknesses

**It is a web layout, not a desktop layout.**

The large header, oversized cards, generous margins, rounded corners of up to 22px, and decorative gradients are reasonable in a browser but expensive in a desktop application.

DaListener will often share screen space with Zoom, a browser, documents, and other work applications.

**The setup experience exposes implementation details.**

In screenshot 3, the simultaneous presence of:

- Connected
- Connect OpenAI
- Pair extension
- Missing key
- No captured tabs

requires the user to interpret several different system states.

The current native product should avoid inheriting this complexity. In particular, the native default server is not equivalent to the dashboard's OpenAI setup, and the current browser workflow no longer requires an extension.

**Too much importance is given to decorative surfaces.**

The later CSS introduces `.workspace-intro` gradients, decorative radial rings, elevated panels and multiple chip styles.

These techniques create visual interest, but the meeting assistant should derive its hierarchy primarily from content, typography, spacing and state—not decoration.

### What to retain from the dashboard

| Retain | Adapt | Retire |
|---|---|---|
| Indigo brand direction | Cards into subtle desktop surfaces | Large gradient hero sections |
| Persistent listening status | Performance panel into diagnostics | Permanently visible hardware details |
| Elapsed meeting time | Status chips into compact indicators | Neon status text |
| Timestamped transcript | Empty cards into actionable empty states | Empty inactive source columns |
| Clear section hierarchy | Top bar into a slim session toolbar | Browser-style navigation |
| Setup disclosures | Provider controls into preferences | Extension-oriented terminology |
| Inbox master-detail concept | Web spacing into desktop spacing | Large-radius nested cards |

**The dashboard should become a reference library, not the implementation template.**

---

# 1.3 Native application review

## What is already good

The native app is more thoughtfully structured than its current visual presentation suggests.

### A. The underlying architecture is appropriate

The Rust shell, Slint presentation layer, and on-demand Python worker are a strong foundation.

The documented native measurements—approximately 25 MiB for Home and 28 MiB with the answer window in the referenced benchmark—are valuable product characteristics.

I would preserve that lightweight architecture. There is no compelling design reason to migrate the native product to Electron, a browser-based shell, or React.

### B. The navigation is understandable

The six existing destinations are individually comprehensible:

- Home
- Live
- Meetings
- Inbox
- Library
- Settings

This is a reasonable starting information architecture.

### C. There is a clear primary action

The Home screen includes an obvious **Start assistant** action.

Many AI productivity applications fail to provide such a clear entry point.

### D. The floating assistant is already feature-rich

The properties and controls in `desk.slint` indicate support for:

- Pinning
- Compact presentation
- Collapse
- Answer history
- Larger answers
- Copying
- Regeneration
- Shortening
- Recent speech
- Understood question
- Evidence attribution
- Context gaps

This is potentially the product's most differentiated experience.

### E. Theme support already exists

The `theme` property and `Palette.color-scheme` integration provide a useful base for System, Light and Dark modes.

### F. Some accessibility fundamentals are already present

The custom `Action` component supports:

- Accessible labels
- Accessible enabled state
- Keyboard activation
- Focus handling

The navigation items also expose keyboard interaction.

These are good foundations to extend rather than replace.

### G. Transcript following is thoughtfully considered

`SpeechLog` tracks whether the user has manually scrolled away from the bottom, and the application exposes **Jump to live**.

That is precisely the kind of interaction a real-time application needs.

---

## What needs improvement

### 1. The native application does not yet have a consistent component system

`desk.slint` mixes:

- Custom `Action` rectangles
- Standard Slint `Button` controls
- Standard `ComboBox` controls
- Default `LineEdit` and `TextEdit` widgets
- A permanent dark sidebar
- Hardcoded colors
- Theme-aware foreground colors
- Uppercase `Kicker` labels

This creates an inconsistent visual hierarchy.

For example, on Home:

- **Start assistant** is a custom `Action`.
- **Check audio** is a standard `Button`.
- **Test performance** is another `Action`.
- The audio selector is a standard `ComboBox`.

Those controls are closely related functionally, but they do not necessarily share dimensions, corner treatment, hover states or typography.

The Live screen has the same problem at a larger scale.

**Recommendation:** Create a small, deliberate desktop component system that defines appearance and behavior consistently across the entire native product.

---

### 2. The sidebar is visually heavier than necessary

The native sidebar is:

- Permanently 179px wide
- Permanently dark `#102B32`
- Text-only
- Dominated by a large centered DaListener label
- Paired with a second dark Home surface, `#133B40`

At the preferred 980px window width, the sidebar consumes approximately 18% of the application. At the minimum width, it consumes approximately 21%.

This is particularly costly on Live, where four separate reading areas compete for space.

The permanently dark sidebar also makes the System and Light themes less coherent.

**Recommendation:** Replace the saturated sidebar with a theme-aware, expandable navigation pane using restrained icons, a clear selection marker, and a subtle surface differentiation.

---

### 3. Home is organized around the application rather than the meeting

The current Home layout is effectively:

1. Meeting assistant heading
2. Large Zoom Workplace hero
3. Audio source
4. Start assistant and Check audio
5. Project input
6. Processing disclosure
7. Consent notice
8. Hardware description
9. Performance metrics
10. Test performance and AI settings

The user is implicitly expected to understand which of these are prerequisites.

The documentation also recommends testing performance before starting, but the UI gives no strong indication of whether this is necessary.

The first-time user is likely to ask:

- Do I need to configure an AI server?
- Is Zoom detected?
- Does Zoom need to be playing audio?
- Do I need to download anything?
- Can I start without answers?
- Is the microphone involved?
- What precisely will leave my computer?
- Is testing performance required?

The application has the information to answer most of these questions, but does not present it as a coherent readiness state.

**Recommendation:** Replace the promotional hero with an operational, source-aware meeting readiness panel.

---

### 4. The Live workspace has severe information-density problems

This is the most important main-window problem.

The current Live layout includes:

- Page heading
- Current topic
- Open assistant
- End meeting
- Warning
- Question
- Understood-as text
- Evidence byline
- Context gap
- What to say
- Answer editor
- Answer navigation
- Shorter
- Retry
- Copy
- Explain
- Example
- Technical
- Clarify
- Bookmark
- Manual question input
- What next?
- Pause
- Recent speech
- Current context
- Running summary
- Topic timeline
- Status message

All of this is intended to fit into a window with a preferred height of 685px and a minimum height of 615px.

The bottom of Live is especially problematic:

| Left | Right |
|---|---|
| Recent speech | Running summary |
| Current context | Topic timeline |

Each of those sections has useful content, but displaying all four simultaneously gives none enough prominence.

Additionally, the suggested answer—the most important object on the page—is presented through a read-only `TextEdit`, visually associating it with a form field.

**Recommendation:** Separate the primary meeting experience from supporting context. Do not display every generated artifact continuously.

---

### 5. The floating assistant is trying to be a miniature version of Live

The current overlay has:

- Preferred size: 490 × 550px
- Minimum width: 448px
- Minimum expanded height: 480px
- Minimum compact height: 275px
- Minimum collapsed height: 72px

At its preferred size, it is a substantial window competing with Zoom for screen space.

The overlay also contains numerous operational controls:

- Pin
- Collapse
- Compact
- Answer navigation
- Shorter
- Retry
- Copy
- What next?
- Pause
- End

As well as:

- Topic
- Question
- Understanding
- Evidence
- Context gap
- Answer
- Recent speech

This is too much for a glanceable assistant.

**The overlay should not be a smaller dashboard. It should be a reading instrument.**

The person using it is simultaneously:

- Listening to other participants
- Interpreting a question
- Maintaining eye contact
- Thinking about their answer
- Possibly preparing to speak

Every unnecessary visual element increases cognitive load.

---

### 6. Meetings, Inbox and Library are not sufficiently differentiated

The three pages share essentially the same Slint layout:

- Search
- Previous / Next
- Record list
- Transcript editor
- Notes editor
- Optional project
- Save action

The current implementation is efficient from a development perspective, but insufficiently differentiated from a user perspective.

The user must understand the distinction between:

- A completed assistant meeting
- An automatically captured item awaiting review
- A retained capture in the Library

That distinction is important because the data has different origins, lifecycle behavior and potentially different processing permissions.

The interface should communicate these differences explicitly.

There is also a terminology problem:

> No matching recordings.

The product states that raw audio is not saved. Calling stored transcripts “recordings” can create unnecessary concern about privacy.

Use **meetings**, **captures**, or **transcripts**, depending on the page.

---

### 7. Settings is a vertically compressed collection of technical controls

The current Settings screen is one continuous layout containing:

- Answer mode
- Reply style
- Evidence threshold
- Strict question detection
- Name matching
- Endpoint configuration
- Model ID
- API key
- Server validation
- Font size
- Theme
- Shortcuts
- Credits
- Save preferences

Several controls are advanced technical features:

> Tentative below 0.60  
> Evidence support, not probability

These are valuable capabilities, but they are presented at the same hierarchy as appearance settings.

The absence of a surrounding settings `ScrollView` in the supplied layout also creates a credible risk of clipping or compression at minimum size, larger text sizes and with longer localized labels.

The credit:

> DaListener · Made with Slint · slint.dev

belongs in About, subject to applicable licensing and attribution requirements, not beside the primary save action.

---

### 8. Capture state and privacy need greater consistency

The native implementation contains several strings that assume Zoom is the active source:

- `ZOOM WORKPLACE`
- `Zoom is open`
- `Zoom audio only`
- `● ZOOM`

But the application also supports arbitrary playing applications and All system audio.

That is a trust problem, not just a copy problem.

For example, a user selecting All system audio should never see an empty transcript that says “Zoom audio only.”

There are also related issues:

- Home prominently exposes the raw endpoint URL.
- The sidebar displays generic provider text rather than consistently identifying the captured source.
- The overlay's compact and collapsed conditions hide `root.warning`.
- Some answer controls are enabled based on `root.live`, while others additionally check Transcript only mode.
- The UI does not consistently distinguish the selected answer mode from the actually available answer provider.

**Capture source, capture state and processing destination must be treated as three separate pieces of information.**

---

# 1.4 First-time versus daily user experience

| Experience | First-time user | Daily user |
|---|---|---|
| Home | Unsure whether setup is complete | Repeatedly sees hardware and processing explanations |
| Audio selection | Needs reassurance about what is captured | Wants the previous safe configuration and immediate startup |
| Server setup | Encounters endpoint terminology and model discovery | Rarely needs to see these details |
| Live | Many panels and commands to understand | Wants the current answer without searching |
| Floating assistant | Must learn multiple window modes | Wants predictable size, location and shortcuts |
| Meetings | Unclear what is saved | Needs efficient retrieval, search and project organization |
| Settings | Basic and advanced controls mixed | Wants fast access to frequently changed preferences |
| Tray | Needs an explanation of application lifecycle | Wants the app available without interrupting work |

The product should not optimize for the average of these two audiences.

It should provide **progressive disclosure**:

- First run: guided readiness.
- Subsequent runs: quick start.
- During a meeting: minimal working surface.
- After a meeting: rich review tools.

---

# 1.5 Information architecture assessment

I would retain the general navigation model, but reorganize it around tasks.

### Proposed navigation

```text
 DaListener

 ▣  Home
 ◉  Live                     12:43

    HISTORY

 ◷  Meetings
 ▤  Inbox                       3
 ◫  Library

 ──────────────────────────────

 ⚙  Settings
```

Icons above are illustrative, not proposed production glyphs.

### Purpose of each destination

| Destination | Purpose |
|---|---|
| Home | Start or resume the assistant; establish readiness |
| Live | Work with the current meeting |
| Meetings | Search and review completed assistant meetings |
| Inbox | Review temporary background captures |
| Library | Organize retained captures |
| Settings | Configure the application |

Additional recommendations:

- Show a meaningful Inbox count.
- Show a live indicator and elapsed time beside Live.
- Place Settings at the bottom.
- Keep projects as a filtering and organizing concept initially, rather than adding another top-level destination.
- Do not add Uploads, Exports, Browser, Providers and Models as permanent navigation items simply because their functionality is being ported.
- Introduce future functionality through the workflows where it belongs.

For example:

- Upload → Home, **Import media**
- Export → Meeting detail, **Export**
- Browser capture → Source selection, **Browser tab**
- Model management → Settings, **Processing**
- Capture configuration → Inbox or Settings, **Background listening**

---

# 2. Proposed design direction

## 2.1 Design concept: Quiet Intelligence

The design should communicate:

- Confidence
- Privacy
- Focus
- Speed
- Readability
- Professionalism

It should avoid:

- Decorative AI gradients
- Neon recording indicators
- Excessive shadows
- Card-within-card layouts
- Oversized marketing headings
- Excessive uppercase labels
- Technical terminology in everyday workflows
- Generic chatbot presentation

DaListener is not primarily a chat application. It is a tool that helps someone participate in a live conversation.

That distinction should shape the visual language.

---

## 2.2 Proposed visual design system

### Color palette

I recommend keeping the dashboard's indigo direction while reducing its saturation and visual dominance.

| Semantic token | Light | Dark | Usage |
|---|---|---|---|
| App background | `#F5F6FA` | `#181A20` | Main window |
| Navigation background | `#EDF0F5` | `#15171C` | Sidebar |
| Surface | `#FFFFFF` | `#21242C` | Content groups |
| Elevated surface | `#FFFFFF` | `#292D37` | Menus and overlay surfaces |
| Primary text | `#1A2030` | `#F1F3F8` | Main content |
| Secondary text | `#596579` | `#AAB3C5` | Supporting information |
| Subtle border | `#DFE4EC` | `#363B47` | Separation |
| Brand accent | `#4054C7` | `#A7B4FF` | Selection, links and focus |
| Primary button fill | `#4054C7` | `#A7B4FF` | Main action |
| Primary button text | `#FFFFFF` | `#151B42` | Button content |
| Accent surface | `#EBEEFF` | `#2B3253` | Selected elements |
| Listening / success | `#08785F` | `#64DAB3` | Operational success |
| Warning | `#925700` | `#F3BC66` | Limited availability |
| Danger | `#B32637` | `#FF9099` | End, errors, destructive actions |

These are proposed design tokens, not a substitute for validating contrast in the actual rendered themes.

### Why indigo rather than the current teal?

Teal can remain an excellent semantic color for active listening and successful local processing.

Indigo provides:

- Continuity with the dashboard
- Better separation between brand and operational status
- A professional productivity-tool aesthetic
- A distinct primary action color
- A coherent light and dark identity

The danger of the current teal direction is that brand, success, navigation selection, listening state and emphasis all converge on similar colors.

### Surface treatment

Use Fluent-inspired visual hierarchy:

- One primary window background.
- Slightly differentiated navigation surface.
- Subtle grouped content surfaces.
- Thin borders where necessary.
- Minimal shadows inside the application.
- Elevation reserved for menus, dialogs and the floating window.

Do not reproduce the dashboard's 22px corner radius everywhere.

| Element | Recommended radius |
|---|---:|
| Buttons | 6px |
| Text inputs | 6px |
| Navigation selection | 6px |
| Content groups | 8px |
| Larger feature surfaces | 10–12px |
| Status chips | Pill or 6px |
| Windows | Platform-managed where possible |

Use native Windows 11 window framing and system-managed corners. Mica can be considered for the main window where supported by the backend, but it should be an enhancement, not a dependency.

Avoid making the answer text translucent over underlying windows. Readability is more important than visual novelty.

---

## 2.3 Typography

Use the platform's native UI typeface rather than bundling a web-first font.

- **Windows 11:** Segoe UI Variable where available, with Segoe UI fallback.
- **Windows 10:** Segoe UI.
- **macOS:** System font / San Francisco through the appropriate platform font integration.

### Recommended type scale

All values are logical desktop units, not physical screen pixels.

| Role | Size | Weight |
|---|---:|---:|
| Application navigation | 14 | 400–600 |
| Page title | 26 | 600 |
| Section heading | 18 | 600 |
| Group heading | 15 | 600 |
| Body text | 14 | 400 |
| Supporting text | 12–13 | 400 |
| Transcript | 15–16 | 400 |
| Detected question | 16–18 | 600 |
| Suggested answer | 19–21 | 400–500 |
| Large suggested answer | 23–25 | 400–500 |
| Caption / timestamp | 12–13 | 400 |
| Elapsed time | 13–14 | Tabular figures |

The important change is the suggested answer size.

The current native answer defaults to **16px** and increases to **21px** with the larger-answer preference.

For a user reading while speaking, I would start around **20px** by default.

Use generous answer line spacing, approximately 1.4–1.5 times the text size.

Replace most uppercase `Kicker` labels with sentence-case semibold headings.

For example:

| Current | Proposed |
|---|---|
| WHAT TO SAY | Suggested answer |
| RECENT SPEECH | Transcript |
| CURRENT CONTEXT | Context |
| RUNNING SUMMARY | Summary |
| TOPIC TIMELINE | Topics |
| OPENAI-COMPATIBLE PROVIDER | Answer server |

Reserve uppercase styling for small, infrequent categorical indicators, if used at all.

---

## 2.4 Spacing, sizing and density

Use a consistent 4px spacing foundation.

| Token | Value |
|---|---:|
| Micro spacing | 4px |
| Related elements | 8px |
| Control groups | 12px |
| Standard section padding | 16px |
| Major section separation | 24px |
| Page padding | 24–32px |
| Standard control height | 32–36px |
| Primary action height | 38–40px |
| Navigation row height | 38–40px |
| Standard icon | 16–20px |

Desktop efficiency matters.

The new UI should feel more spacious than the dark screenshots and more compact than the light dashboard.

### Window sizing

| | Current | Recommended |
|---|---:|---:|
| Main preferred size | 980 × 685 | 1120 × 760 |
| Main minimum size | 850 × 615 | Target approximately 760 × 540 |
| Expanded navigation | 179px | 192–208px |
| Collapsed navigation | Not present | 56–64px |
| Overlay default | 490 × 550 | Approximately 420 × 320 |
| Overlay compact | Minimum 448 × 275 | Approximately 360 × 220 |
| Overlay collapsed | Minimum 448 × 72 | Approximately 300 × 56 |

These are target sizes, not hard requirements that should override text accessibility or available work area.

The expanded navigation can be wider than today's sidebar because it will no longer be mandatory at every window width.

---

## 2.5 Iconography

Use a consistent line-icon family.

**Windows recommendation:** Fluent System Icons.

Use:

- Home
- Live activity / waveform
- History / clock
- Inbox
- Library
- Settings
- Pin
- Copy
- Bookmark
- Regenerate
- Pause
- Collapse
- More options

Do not use emoji as production icons.

Do not rely exclusively on glyphs from a Windows-specific system font, since that creates unnecessary macOS porting work.

Use semantic icon names so a future macOS implementation can substitute appropriate SF Symbols or another compatible native icon treatment.

Every icon-only action should have:

- An accessible name
- A tooltip
- A visible focus state
- A sufficiently large hit target
- A shortcut hint where applicable

---

# 3. Proposed native application experience

## 3.1 Home — meeting readiness, not a dashboard

### Proposed normal state

```text
┌──────────────────────────────────────────────────────────────────────┐
│ DaListener                                                ─  □  ×   │
├─────────────────┬────────────────────────────────────────────────────┤
│                 │                                                    │
│  ◈ DaListener   │  Home                                              │
│                 │                                                    │
│  ▣ Home         │  Start a meeting                                   │
│  ◉ Live         │                                                    │
│                 │  ┌──────────────────────────────────────────────┐  │
│  HISTORY        │  │                                              │  │
│                 │  │  Audio source                                │  │
│  ◷ Meetings     │  │  [ Zoom Workplace                     ▾ ]   │  │
│  ▤ Inbox     3  │  │                                              │  │
│  ◫ Library      │  │  ✓ Zoom playback detected     Check audio   │  │
│                 │  │  ✓ English transcription ready              │  │
│                 │  │  ✓ Answers available · On this PC           │  │
│                 │  │                                              │  │
│                 │  │  Project (optional)                          │  │
│                 │  │  [ Select or enter a project             ]  │  │
│                 │  │                                              │  │
│                 │  │  [ ▶ Start assistant ]                      │  │
│                 │  └──────────────────────────────────────────────┘  │
│                 │                                                    │
│                 │  Audio stays on this PC. Microphone is off.        │
│                 │  Confirm participants agree before starting.      │
│                 │                                                    │
│                 │  Recent meetings                          See all  │
│                 │  ────────────────────────────────────────────────  │
│                 │  Product planning                   Today, 10:30   │
│  ⚙ Settings     │  Engineering sync                   Yesterday      │
└─────────────────┴────────────────────────────────────────────────────┘
```

The readiness indicators above should only show successful states after the corresponding checks have actually succeeded. They must not imply that the answer server is ready merely because an endpoint is configured.

### Key changes

- Remove the large permanently dark Zoom hero.
- Make the selected source authoritative.
- Group source, readiness, project and start action.
- Move hardware configuration out of the normal Home experience.
- Add recent meetings for useful continuity.
- Display concise privacy information next to the start workflow.
- Keep consent visible.
- Offer a mode-appropriate start action.

### First-run behavior

Do not introduce a six-step onboarding wizard.

Instead, use a contextual first-run readiness flow.

#### State A — fresh installation

```text
Get ready for your first meeting

1. Choose what to listen to
   Zoom Workplace

2. Prepare English transcription
   A one-time download may be required.
   [ Prepare transcription ]

3. Choose how to get answers
   ○ Answer server
   ○ Transcript only
```

Explain that recognition is local and that the answer server is a separate component. The default endpoint does not mean a model server is bundled or running.

#### State B — server unavailable

```text
Transcription is ready

The answer server isn't available.
You can still capture a local transcript.

[ Start transcript only ]    [ Check answer settings ]
```

An unavailable answer server should not cause the user to miss the beginning of a meeting.

Do not silently switch to another answer provider.

#### State C — Zoom not detected

```text
Waiting for Zoom audio

Join a meeting with computer audio, then check again.

[ Check again ]    [ Choose another source ]
```

Do not widen capture to All system audio automatically.

#### State D — mixed output selected

```text
All system audio

Audio from other applications and notifications may
also be included.

[ Start assistant ]
```

This source needs to look meaningfully different from a single selected application.

### Performance information

Move `root.hardware`, `root.metrics`, and Test performance into:

**Settings → Processing → Diagnostics**

Keep a contextual link on Home for first-run setup and whenever performance is degraded.

The normal daily user should not repeatedly see a description of their CPU and GPU.

---

## 3.2 Live — a dedicated meeting workspace

### Recommended layout

Use a two-pane layout when enough space is available.

```text
┌──────────────────────────────────────────────────────────────────────────┐
│ ● Listening   12:43   Zoom Workplace        [ Pause ] [ End meeting ]   │
├─────────────┬────────────────────────────────┬───────────────────────────┤
│             │                                │                           │
│  Home       │ Transcript                     │ Assistant                 │
│  Live       │                                │                           │
│             │ 12:36                          │ How would you handle      │
│  Meetings   │ We should consider the impact  │ notification failures?   │
│  Inbox      │ on downstream services.        │                           │
│  Library    │                                │ Suggested answer          │
│             │ 12:39                          │                           │
│             │ How would you handle           │ I would use a durable     │
│             │ notification failures?         │ queue with bounded        │
│             │                                │ retries and a dead-letter │
│             │                                │ queue for failures that   │
│             │                                │ need investigation.       │
│             │                                │                           │
│             │                                │ Based on this meeting     │
│             │                                │                           │
│             │                                │ [ Copy ] [ Save ] [ ··· ]│
│             │                                │                           │
│             │                                │ ‹  3 of 3  ›              │
│             │                                │                           │
│             │                                │ [ Ask a question…     ↑ ] │
│             ├────────────────────────────────┴───────────────────────────┤
│  Settings   │ Transcript      Summary      Topics      Context          │
└─────────────┴────────────────────────────────────────────────────────────┘
```

The specific visual positions can be refined during prototyping. The important architectural decision is that transcript and assistant are the two primary reading surfaces.

### Proposed interaction model

**Left pane: meeting content**

Default to Transcript, with secondary views for:

- Summary
- Topics
- Context

Use a segmented or tabbed control attached to this pane rather than displaying every text surface at once.

Preserve the transcript scroll position when switching views.

**Right pane: assistant**

Always prioritize:

1. Detected question
2. Suggested answer
3. Evidence and availability
4. Common actions
5. Manual question input

The suggested answer should look like readable content, not an editable form.

### Action prioritization

| Always visible | Available from More |
|---|---|
| Copy | Explain |
| Save to notes | Give example |
| Shorten | Technical version |
| Regenerate | Clarify |
| Previous / next answer | Additional reply styles |
| Ask a question | Detailed evidence |

Use **Save to notes** or an explicitly labeled bookmark control instead of requiring first-time users to infer what Bookmark persists.

### Replace “What next?”

The current action is ambiguous.

Depending on context it could mean generating a reply, predicting a next step, or asking the assistant for a recommendation.

Use separate, explicit actions:

- **Answer now** — generate a suggestion from the latest finalized speech.
- **Ask** — submit a typed question.
- **Regenerate** — generate another answer to the same question.

These labels should reflect the actual worker behavior rather than silently changing its semantics.

### Responsive behavior

| Available main-window width | Layout |
|---|---|
| 1200px and above | Expanded sidebar, comfortable split panes |
| 1000–1199px | Expanded or user-collapsed sidebar, tighter panes |
| 850–999px | Collapsed navigation, split panes where readable |
| Below approximately 850px | Single primary pane with Transcript / Assistant switching |

Use content constraints rather than fixed breakpoints alone. Larger system text can require a narrower-layout mode even in a wide window.

### Transcript behavior

Improve `SpeechLog` with:

- Muted timestamps when available
- Visually distinct drafts and finalized text
- Selectable transcript content
- Subtle highlighting for detected questions
- A restrained name-mention indicator
- Jump to live near the bottom of the transcript itself
- In-meeting transcript search
- Clear empty states

Do not introduce fabricated speaker names or virtual avatars. The documented native capture cannot identify speakers directly.

---

## 3.3 Persistent session toolbar

A meeting's operational state should not depend on which page is open.

Move the current collection of sidebar footer labels, top-bar actions and bottom messages into a consistent session toolbar.

### Listening

```text
● Listening    12:43    Zoom Workplace      Local speech · Server answers

                                [ Open assistant ] [ Pause ] [ End meeting ]
```

### Paused

```text
Ⅱ Paused       12:43    Zoom Workplace      Audio capture stopped

                                             [ Resume ] [ End meeting ]
```

### Preparing

```text
◌ Preparing transcription         No audio is being captured      [ Cancel ]
```

### Server unavailable

```text
● Listening    12:43    Zoom Workplace      Transcript only

                        Answers unavailable                   [ Details ]
```

### Source disconnected

```text
! Zoom audio disconnected

Capture has stopped. Select an audio source to continue.

[ Check again ]    [ Choose source ]
```

This should be a first-class session state, not just another string appended to `root.message`.

### A useful state model

Capture and answers should have independent state.

| Capture state | Answer state |
|---|---|
| Idle | Not configured |
| Preparing | Checking |
| Listening | Ready |
| Paused | Generating |
| Disconnected | Unavailable |
| Ending | Transcript only |
| Error | Insufficient context |

A person should be able to understand:

> Transcription is working, but answers are currently unavailable.

without interpreting several unrelated labels.

---

# 4. Floating assistant — the flagship experience

## 4.1 Design principle

**The floating assistant should be readable in one glance and operable without taking attention away from the meeting.**

This is where I would spend the most design and usability-testing effort.

The current `Desk` component renders both the main window and overlay through the `overlay` property. Sharing state is appropriate, but the floating assistant should have its own distinct presentation component and layout.

It should not inherit the main application's density or toolbar structure.

---

## 4.2 Proposed default answer window

```text
┌───────────────────────────────────────────────┐
│ ● Listening · Zoom              ⌖   −   ···  │
│                                               │
│ How would you handle notification failures?  │
│                                               │
│ I would use a durable queue with              │
│ bounded retries and a dead-letter             │
│ queue for messages that still fail.           │
│                                               │
│ That keeps temporary failures from            │
│ disrupting the rest of the system.            │
│                                               │
│ Based on this meeting                         │
│                                               │
│ ‹   3 of 3   ›       Copy   Shorten   Save   │
└───────────────────────────────────────────────┘
```

### Recommended dimensions

- Default width: approximately 420px.
- Default height: approximately 320px.
- Resizable in both dimensions.
- Answer text: approximately 20px.
- Question text: 15–16px semibold.
- Internal margins: 16–20px.
- Status header: compact and stable.
- Opaque or near-opaque reading surface.
- Platform-appropriate window elevation.

The window should provide enough space for a short answer without becoming a second primary workspace.

### What disappears from the default presentation

- Persistent recent transcript panel
- Full context
- Topic timeline
- Repeated uppercase labels
- Permanent End button
- Separate Compact and Collapse text buttons
- Full provider details
- Unnecessary status messages

These features do not disappear from the product; they move to appropriately secondary interactions.

---

## 4.3 Three presentation states

### A. Standard — recommended default

For a normal meeting.

Includes:

- Capture status and source
- Current question
- Readable answer
- Evidence line
- History
- A few common actions
- More menu

### B. Compact — answer first

For smaller displays or meetings where maximum Zoom visibility is important.

```text
┌──────────────────────────────────────┐
│ ● Zoom                      ⌖   ···  │
│                                      │
│ Use a durable queue with bounded     │
│ retries and isolate persistent       │
│ failures in a dead-letter queue.     │
│                                      │
│ ‹ 3/3 ›                  Copy   Save │
└──────────────────────────────────────┘
```

Reduce secondary content before reducing answer readability.

The current compact design reduces the size of several elements while retaining numerous commands. I would instead remove secondary commands and preserve the answer size.

### C. Collapsed — status strip

```text
┌──────────────────────────────────────┐
│ ● Zoom   12:43    1 new answer   ▴  │
└──────────────────────────────────────┘
```

Available controls:

- Expand
- Pause or resume
- More menu

A new answer can produce a restrained indicator, but should not forcibly expand the window or interrupt the user's work.

---

## 4.4 Answer state design

Waiting, generating, unsupported and completed states need genuinely different presentations.

### Waiting

```text
● Listening to Zoom

Waiting for a question

Suggestions will appear when a question
or request is detected.
```

### Generating

```text
How should we scale this service?

Preparing a suggestion…
```

Use a small indeterminate indicator. Avoid unnecessarily animated skeletons.

### Answer ready

Use the primary reading layout.

### Insufficient context

```text
Not enough context

The conversation hasn't established enough
information to answer this reliably.

[ Ask a clarifying question ]
```

Only provide a clarifying-question action if it is supported by the selected mode and available answer service.

### Tentative answer

```text
Limited supporting context

[suggested answer]

View supporting details
```

The existing evidence threshold is a useful trust mechanism. However, avoid making a numeric support score the dominant content during a meeting.

A numerical score can be available in Details, explicitly described as **evidence support, not probability**.

### Transcript only

Do not display an inactive answer editor and a collection of disabled generation controls.

Instead:

```text
● Listening · Transcript only

Detected question

How should we scale this service?

[ Copy question ]    [ Show transcript ]
```

This turns the offline mode into a coherent experience rather than a diminished version of Server mode.

---

## 4.5 Answer history and incoming suggestions

Streaming applications frequently make the mistake of replacing content while the user is reading it.

Recommended behavior:

- If the user is viewing the latest answer, show incoming suggestions normally.
- If they have navigated to an earlier answer, preserve their position.
- Show **1 new suggestion** rather than unexpectedly replacing the old answer.
- Do not discard a visible answer while the next answer is generating without giving the user a way to retain or recover it.
- Preserve scroll position when appropriate.
- Do not move keyboard focus when an answer arrives.

The overlay and main window can share answer history while retaining independent reading and scroll positions.

---

## 4.6 Window behavior

The floating assistant should:

- Remember its last size and position.
- Remember pinning and presentation preferences.
- Restore on the correct display where possible.
- Recover safely when an external monitor disappears.
- Remain usable with different monitor scaling factors.
- Avoid stealing focus when content arrives.
- Support dragging from a clearly defined header region.
- Open its full workspace through a simple command.
- Preserve keyboard accessibility.

### Screen-sharing visibility

This is a particularly important area for DaListener.

The documentation states that the floating answers can be seen by anyone viewing the full desktop.

Make this explicit during onboarding and in the assistant's menu:

> The assistant may be visible when you share your entire screen. Share a specific application window to keep the assistant outside the shared content.

Provide a discoverable **Hide assistant** shortcut.

Do not promise screen-sharing invisibility unless that behavior has been verified for the specific platform and sharing application.

---

# 5. Meetings, Inbox and Library

## 5.1 Replace the current vertical stack with master-detail

The current list-above-transcript layout is poorly suited to reviewing substantial content.

Use the desktop master-detail pattern.

```text
┌────────────────────────────────────────────────────────────────────┐
│ Meetings                                     [ Search meetings… ] │
├─────────────────────────┬──────────────────────────────────────────┤
│                         │                                          │
│ All projects          ▾ │ Product planning                         │
│                         │ Today · 10:30 · 42 min                   │
│ TODAY                   │ Project: Notifications                   │
│                         │                                          │
│ Product planning        │ [ Transcript ] [ Notes ] [ Details ]     │
│ 10:30 · 42 min          │                                          │
│ Notifications           │ 00:12  Let's discuss the next release.   │
│                         │                                          │
│ Engineering sync        │ 00:18  We need to decide how to handle   │
│ 09:00 · 25 min          │        notifications.                    │
│                         │                                          │
│ YESTERDAY               │ 00:27  What happens when delivery fails? │
│                         │                                          │
│ Architecture review     │                                          │
│ 15:00 · 54 min          │                                          │
│                         │                                          │
│                         │                  [ Export ] [ More ··· ] │
└─────────────────────────┴──────────────────────────────────────────┘
```

Where functionality such as export or stored summaries is not yet exposed by the native worker, introduce it in the corresponding feature-port increment rather than rendering nonfunctional controls.

### Improvements

- Date-grouped lists.
- Search results with matching transcript snippets.
- Meaningful titles.
- Project labels.
- Meeting duration where available.
- Selected-row keyboard navigation.
- Persistent selection while browsing.
- Transcript and notes tabs.
- Direct navigation to bookmarks.
- A clear saved/saving/error state for edited notes.

Use a list width of approximately 280–320px when space permits.

At narrower sizes, drill into the selected item using a conventional Back action.

### Meetings

Permanent assistant meeting history.

Primary tasks:

- Find a meeting.
- Read the transcript.
- Review saved answers.
- Edit notes.
- Assign a project.
- Export when supported.

### Inbox

Temporary background captures awaiting review.

Primary tasks:

- Understand what was captured.
- Review origin and time.
- Keep or discard content.
- Understand retention.

Where expiry information is available, show it clearly:

> Expires in 3 days

The current documented default is seven days for unreviewed captures; the UI should reflect actual configured retention rather than hardcoding that duration.

### Library

Retained captures.

Primary tasks:

- Organize retained information.
- Search.
- Edit notes.
- Manage titles, tags, grouping and pinning as those capabilities are ported.

Use the dashboard's `.inbox-layout` and `.inbox-item` patterns as conceptual inspiration.

### Important privacy and product clarification

The supplied documentation contains a discrepancy that must be resolved before designing final evidence labels:

- One part of `docs/NATIVE.md` says earlier Meetings and Library content can supply grounded answer excerpts.
- Another says the native Inbox and Library cannot supply answer context.
- `desk.slint` discloses that relevant meeting excerpts, including other projects, may be sent to the server.

The UI must reflect the actual implemented retrieval boundary.

In particular, the local-only Capture Inbox must not accidentally become a source of content sent to an external answer provider.

This is a release-blocking trust issue for the redesigned privacy and evidence experience.

---

# 6. Settings and tray

## 6.1 Settings information architecture

Replace the single compressed Settings form with grouped, scrollable preferences.

```text
Settings

 General
 Audio & transcription
 Answers
 Answer window
 Keyboard shortcuts
 Privacy & storage
 Diagnostics
 About
```

These can appear as a settings sub-navigation list on Windows, rather than additional permanent application destinations.

### General

- Appearance: System / Light / Dark
- Startup behavior
- Close-to-tray preference
- Start minimized, if supported
- Language, when localization is introduced

### Audio & transcription

- Default audio source preference
- Audio detection behavior
- English transcription availability
- Speech assets
- Application-specific capture limitations
- Background listening configuration when ported

### Answers

- Answer server / Transcript only
- Reply style
- Name matching
- Answer server connection status
- Server configuration
- Test connection
- Advanced detection and evidence options

Use progressive disclosure:

```text
Answers

Get suggested answers                          [ On ]

Answer server
On this PC                                      Connected

Reply style                          [ Conversational ▾ ]

Names to listen for
[ Vlad, Vladimir                                  ]

Advanced                                      >
```

Expanding Advanced reveals:

- Endpoint URL
- Model ID
- Optional key configuration
- Strict question detection
- Evidence support threshold

The endpoint should remain accessible, but ordinary users should not have to interpret `http://127.0.0.1:8083/v1` every time they visit Home.

### Answer window

- Default presentation
- Answer text size
- Always on top
- Show detected question
- Show supporting details
- Remember position and size
- Reset position
- Screen-sharing visibility guidance

A live sample preview would be especially useful here.

### Keyboard shortcuts

The current settings display only three shortcuts even though the documentation lists additional ones.

Provide a complete list:

| Action | Windows default |
|---|---|
| Show or hide assistant | Ctrl + Alt + Space |
| Answer now | Ctrl + Alt + A |
| Pause or resume | Ctrl + Alt + P |
| Shorten answer | Ctrl + Alt + S |
| Regenerate | Ctrl + Alt + R |
| Previous suggestion | Ctrl + Alt + Left |
| Next suggestion | Ctrl + Alt + Right |

Show shortcut conflicts inline.

Do not merely report that global shortcuts are enabled while particular registrations have failed.

### Privacy & storage

Explain in plain language:

- What audio is captured.
- Whether audio leaves the PC.
- What transcript content is sent to the configured endpoint.
- Whether earlier meeting excerpts can be used.
- Whether those excerpts can cross project boundaries.
- Where text is stored.
- Whether raw audio is retained.
- Which captures expire.
- How to manage or remove stored content.

The privacy page should distinguish native assistant behavior from dashboard-backed capture and upload modes.

### Diagnostics

Move technical information here:

- Hardware detection
- Speech processing performance
- Sample answer latency
- Server connectivity
- Speech model availability
- Audio source diagnostics
- Troubleshooting information

Preserve the dark dashboard's useful performance transparency without forcing it into the primary workflow.

### About

- Application version
- Update information, when available
- Credits
- Slint attribution
- Third-party licenses
- Support links

---

## 6.2 Preference saving behavior

Use different save behavior for different classes of preferences.

| Preference | Recommended behavior |
|---|---|
| Theme | Apply immediately |
| Answer text size | Apply immediately |
| Overlay presentation | Apply immediately |
| Default reply style | Apply immediately when safe |
| Endpoint configuration | Explicit Apply / Test |
| API key | Explicit secure save |
| Global shortcuts | Apply when supported; disclose restart requirements |
| Meeting-critical settings | Clearly indicate when changes take effect |

Avoid a generic **Save preferences** button at the bottom of a long form for settings that users expect to take effect immediately.

Keep credentials within the existing Python bridge and operating-system keychain architecture.

Testing a server should state when the operation also persists a supplied credential.

---

## 6.3 Tray experience

DaListener is particularly suited to being a tray-first companion once the user is comfortable with it.

### Proposed tray menu — idle

```text
DaListener
Ready · Not listening
──────────────────────────
Open DaListener
Start assistant…
Show answer window
──────────────────────────
Settings
Quit DaListener
```

### Proposed tray menu — listening

```text
DaListener
Listening · Zoom · 12:43
──────────────────────────
Show answer window
Open live meeting
Pause listening
End meeting
──────────────────────────
Settings
Quit DaListener
```

### Tray icon states

- Idle: standard monochrome brand mark.
- Preparing: distinct progress treatment.
- Listening: active state badge.
- Paused: pause badge.
- Attention required: warning badge.

Do not rely entirely on color because Windows tray icons are small and may appear on different taskbar themes.

### Closing behavior

The current documentation distinguishes:

- Hide to tray → keeps the application available.
- Close main window → ends the application.

That behavior is defensible, but it creates a risk of terminating a meeting accidentally.

My recommendation:

- During an active meeting, closing the main window should offer to hide the application or end the meeting explicitly.
- Make the idle close behavior configurable.
- Always provide an explicit **Quit DaListener** command.
- Make hiding the answer window independent from ending a meeting.
- Explain the selected behavior the first time it occurs.

Do not silently change lifecycle behavior during the redesign without updating documentation, tray behavior and persistence tests.

---

# 7. Slint implementation architecture

The requested revamp does not require a framework change. It does require moving away from a single, increasingly conditional UI definition.

## 7.1 Break up `desk.slint`

The current `Desk` component owns nearly all presentation responsibilities.

I would retain it as the application composition root, but introduce smaller components.

### Proposed organization

```text
native/src/ui/

  design/
    Tokens
    Typography
    Icons
    Theme

  controls/
    AppButton
    IconButton
    StatusIndicator
    NavigationItem
    SectionHeader
    FieldGroup
    EmptyState
    InlineNotice
    SegmentedControl

  shell/
    AppShell
    NavigationPane
    SessionToolbar

  meeting/
    HomePage
    ReadinessPanel
    LivePage
    TranscriptView
    AssistantPanel
    AnswerContent
    EvidenceDetails

  overlay/
    AnswerWindow
    CompactAnswerView
    CollapsedAnswerView

  history/
    HistoryWorkspace
    RecordList
    MeetingDetail
    CaptureDetail

  settings/
    SettingsPage
    AnswerSettings
    AppearanceSettings
    ShortcutSettings
    PrivacySettings
    DiagnosticsPage
```

These are proposed component boundaries, not a requirement for every item to become a separate source file immediately.

### Existing-to-proposed mapping

| Current implementation | Proposed responsibility |
|---|---|
| `Label` | Semantic text styles |
| `Kicker` | Section heading and caption variants |
| `Action` | Primary, secondary, subtle and destructive button variants |
| `SpeechLog` | Reusable transcript view |
| Inline sidebar loop | Navigation pane |
| `root.warning` | Context-aware inline notice |
| `root.message` | Status or operation feedback |
| `root.live`, `root.paused`, `root.busy` | Session presentation state |
| Shared Live/overlay layout | Shared answer content, separate presentation |
| Shared Meetings/Inbox/Library condition | Reusable history workspace with distinct page configurations |
| Single Settings layout | Grouped scrollable settings sections |

## 7.2 Separate state from display strings

Several properties currently expose display-oriented strings:

- `provider`
- `message`
- `warning`
- `hardware`
- `metrics`
- `counter`
- `byline`
- `gap`
- `records`

This is expedient but limits future presentation.

To display better status, evidence and history UI, the native shell will eventually benefit from structured presentation data.

For example, the interface should know independently:

- Whether capture is active.
- Which application is being captured.
- Whether that capture is mixed output.
- Whether an answer server is available.
- Whether the endpoint is local or external.
- Whether an answer has sufficient evidence.
- Which meeting supplied supporting context.
- Which history item is selected.

This prevents the presentation layer from needing to infer meaning from human-readable strings.

It also makes localization, accessibility and future macOS adaptation substantially easier.

## 7.3 Preserve native widget behavior

I would not replace every standard Slint control with custom-drawn rectangles.

Prefer standard widgets for:

- Text input
- Selection controls
- Password fields
- Checkboxes
- Scroll views
- Text selection
- Keyboard editing

Where custom components are needed, ensure they preserve:

- Focus traversal
- Keyboard activation
- Disabled and pressed states
- Screen-reader semantics
- High-contrast support
- Text scaling
- Input-method compatibility

The current `Action` component is a good starting point. The record list, currently implemented with `TouchArea` rows, particularly needs robust keyboard selection and accessible list semantics.

---

# 8. Phased revamp plan

Each phase below should be independently shippable. Avoid spending months on a complete visual rewrite before users receive improvements.

## Phase 0 — Establish UX and state correctness

**Goal:** Ensure the redesign is based on reliable product behavior.

### Deliverables

- Capture actual native screenshots of every current page.
- Capture both themes and the three overlay modes.
- Record lifecycle and interaction behavior.
- Resolve documentation discrepancies.
- Define the source, capture and answer state model.
- Establish baseline accessibility and layout checks.
- Create synthetic meeting fixtures for visual testing.

### Resolve before finalizing UI copy

1. Whether native Auto remains an active mode. The README describes it, but the Settings `ComboBox` contains only Server and Transcript only.
2. Whether Library captures can contribute answer context.
3. How cross-project meeting excerpts are retrieved and disclosed.
4. Which worker states are reliably available for readiness checks.
5. Which actions are supported during Transcript only and paused states.

### macOS implications

Identify platform-specific responsibilities now:

- Audio capture
- Global shortcuts
- Window management
- Tray integration
- Secure credential management
- System appearance
- Storage locations

Keep these outside the shared presentation rules.

**Ship gate:** Accurate source labels, truthful processing disclosures, and no misleading capture or answer states.

---

## Phase 1 — Design system and application shell

**Goal:** Make the entire native application look like one coherent product.

### Deliverables

- Semantic color tokens.
- Light and dark themes.
- Typography hierarchy.
- Button and input consistency.
- Icon system.
- Theme-aware navigation pane.
- Collapsible sidebar.
- Consistent page headings.
- Standard inline notices.
- Keyboard and focus improvements.
- Standardized spacing.

### What changes immediately

- Replace permanent dark teal sidebar.
- Remove unnecessary uppercase headings.
- Normalize `Action` and standard button styling.
- Replace arbitrary rectangular backgrounds with semantic surfaces.
- Introduce indigo as the primary action and selection color.

### macOS implications

- Use platform font roles rather than hardcoded font assumptions.
- Introduce a swappable semantic icon system.
- Retain native title-bar handling.
- Avoid hardcoded Windows keyboard modifier names in shared controls.
- Keep appearance mapping independent of platform implementation.

**Ship gate:** Existing functionality remains intact; all six destinations share the new design language.

---

## Phase 2 — Home, onboarding and session status

**Goal:** Make joining a meeting simple, predictable and trustworthy.

### Deliverables

- Readiness-based Home.
- Source-aware copy.
- Contextual first-run preparation.
- Clearly disclosed answer destination.
- Visible fallback to transcript-only operation when answers are unavailable, subject to explicit user choice.
- Persistent meeting toolbar.
- Elapsed meeting time.
- Source reconnection experience.
- Structured preparation and failure states.
- Performance diagnostics moved out of normal Home.

### macOS implications

- Design a source selector that can support platform-specific audio-capture capabilities.
- Add appropriate permission onboarding for macOS audio capture when implemented.
- Do not encode Windows process-loopback assumptions in the shared Home flow.
- Support additional platform-specific permission or source-availability states.

**Ship gate:** A new user can establish what will be captured, where content is processed, whether answers are available, and how to start without reading the documentation.

---

## Phase 3 — Floating assistant redesign

**Goal:** Deliver the product's most important user-facing improvement.

### Deliverables

- Independent answer-window presentation.
- Readable answer typography.
- Standard, compact and collapsed views.
- Reduced visible command count.
- Clear evidence states.
- Proper Transcript only presentation.
- History preservation and new-answer indicators.
- Window position restoration.
- Monitor and DPI handling.
- Accessible shortcut and menu behavior.
- Screen-sharing guidance.

### macOS implications

- Evaluate an appropriate native floating-panel window style.
- Support macOS Spaces and full-screen behavior deliberately.
- Avoid assuming Windows always-on-top behavior maps directly to macOS.
- Establish platform-specific pinning, focus and activation behavior.
- Map shortcut commands to appropriate macOS conventions after checking system conflicts.

**Ship gate:** Answer updates do not steal focus, the window remains readable at small sizes, and no critical warning is hidden by compact mode.

---

## Phase 4 — Live meeting workspace

**Goal:** Replace the current grid of competing text areas with a focused meeting experience.

### Deliverables

- Adaptive transcript/assistant split view.
- Transcript timestamps and draft differentiation.
- Better detected-question presentation.
- Summary, context and topic views.
- Action prioritization and overflow menu.
- Improved manual question input.
- In-meeting search.
- Per-view follow and scroll behavior.
- Source-switch feedback.

### macOS implications

- Use a shared adaptive layout that can map naturally to macOS split-view conventions.
- Respect platform text selection and keyboard navigation.
- Avoid Windows-specific toolbar positioning assumptions.
- Plan native menu-bar commands for currently available meeting actions.

**Ship gate:** Transcript and suggested answer remain comfortably readable at normal desktop sizes, and all supporting information remains reachable without being permanently visible.

---

## Phase 5 — History and retained information

**Goal:** Make stored meeting information valuable after the live session ends.

### Deliverables

- Master-detail workspace.
- Date grouping.
- Search results with relevant excerpts.
- Project filtering.
- Improved notes editing.
- Bookmark navigation.
- Distinct Inbox and Library states.
- Retention information.
- Keyboard list navigation.
- Unsaved-change protection.

### macOS implications

- Align list and detail navigation with macOS sidebar/source-list conventions.
- Support native file and export dialogs when those features are added.
- Use platform-specific keyboard shortcuts for search and navigation.
- Preserve a shared storage-domain model.

**Ship gate:** Users can reliably find a past meeting, understand its origin, review text, save notes, and distinguish permanent history from temporary captures.

---

## Phase 6 — Preferences, tray and advanced configuration

**Goal:** Make DaListener feel integrated with the operating system.

### Deliverables

- Categorized preferences.
- Answer-window preview.
- Complete shortcut list and conflict states.
- Privacy and storage information.
- Processing diagnostics.
- Improved tray menus.
- Documented close and quit behavior.
- Consistent connection testing.
- About and licensing section.

### macOS implications

- Use a menu-bar status item rather than Windows tray terminology.
- Support conventional macOS Settings access, including Command-comma where appropriate.
- Respect macOS distinction between closing a window and quitting the application.
- Integrate with macOS Keychain through the existing secure backend boundary.
- Handle OS-specific shortcut permission requirements.

**Ship gate:** The user can manage the entire normal meeting lifecycle from the tray or main window without ambiguity about whether listening continues.

---

## Phase 7 — Dashboard feature migration and retirement

**Goal:** Complete the native product without rebuilding the old dashboard inside it.

### Recommended migration order

1. Native exports.
2. Media import and upload jobs.
3. Improved capture management.
4. Background listening configuration.
5. Browser-tab capture pairing.
6. Advanced provider and model management.
7. Dashboard UI retirement after feature parity and verification.

Each feature should use the established native UI system.

### Important constraints

The native application must preserve the existing behavior of the capture backend:

- Chromium's per-tab consent.
- Separate meeting and capture contexts.
- Audio-only browser transmission.
- Explicit Local, Cloud and Auto policies where those modes apply.
- Per-upload provider overrides.
- Local-only Capture Inbox.
- No silent transition from selected applications to mixed output.
- Secure credential storage.
- Existing database compatibility.
- Immutable finalized transcript content.

The native assistant's Server / Transcript only selection should not be conflated with the dashboard backend's Local / Cloud / Auto provider policies.

### macOS implications

- Keep browser consent in the browser where the APIs require it.
- Verify availability of each capture feature independently on macOS.
- Use platform-native file import and export dialogs.
- Account for macOS permissions, signing, notarization and packaging when integrating capture components.

**Ship gate:** The React UI is removed only after its required workflows are supported, tested and documented in their replacement surfaces.

---

# 9. Windows-first, macOS-ready design strategy

I would aim for approximately **80% shared product structure and 20% platform-specific presentation and operating-system behavior**.

This is a design objective, not a prediction of exact code reuse.

| Area | Windows | macOS |
|---|---|---|
| Font | Segoe UI Variable | System / SF |
| Icons | Fluent System Icons | Platform-appropriate symbols |
| Navigation | Fluent-inspired navigation pane | Source-list-style sidebar |
| Window controls | Native Windows chrome | Native macOS traffic lights |
| Settings | In-window settings navigation | Conventional Settings presentation |
| Background presence | Notification area / tray | Menu bar |
| Shortcuts | Ctrl-based conventions | Command-based conventions |
| Floating assistant | Topmost utility window | Appropriate floating panel |
| Appearance | Windows system appearance | macOS appearance |
| Close behavior | Explicitly defined tray behavior | Window close distinct from app quit |
| Audio permissions | Windows capture capabilities | macOS capture permissions and APIs |
| File dialogs | Windows native | macOS native |

### What should be shared

- Product identity
- Semantic colors
- Information architecture
- Answer hierarchy
- Evidence presentation
- Transcript and meeting data models
- Core components
- Interaction states
- Error language
- Privacy principles

### What should not be forced to look identical

- Title bars
- Window controls
- System menus
- Keyboard shortcuts
- Tray/menu-bar behavior
- Permission dialogs
- Platform-native controls
- Application lifecycle

A successful macOS port should look like the Mac version of DaListener, not the Windows version copied onto a Mac.

---

# 10. Accessibility and verification requirements

These should be part of the design system's acceptance criteria, not a final polish phase.

## Accessibility

- Target WCAG AA contrast for body text.
- Maintain distinguishable control boundaries and focus indicators.
- Support keyboard-only operation.
- Ensure icon-only actions have accessible names.
- Do not communicate listening, errors or evidence quality through color alone.
- Support Windows high-contrast preferences.
- Respect reduced-motion preferences where available.
- Ensure warning text remains accessible in compact modes.
- Avoid announcing every streaming transcription delta to screen readers.
- Announce meaningful state transitions, such as listening started, capture paused or a new answer becoming available.

## Layout testing

Test at:

- 100% scaling
- 125% scaling
- 150% scaling
- 175% scaling
- 200% scaling

Include:

- 1366 × 768 laptops
- 1920 × 1080 displays
- High-DPI monitors
- Mixed-DPI multi-monitor arrangements
- Maximum window size
- Minimum supported window size
- Large answer text
- Very long meeting names
- Long application source names
- Long server addresses
- Server and capture failure messages

## UX acceptance targets

These are proposed targets to validate, not claims about current performance.

| Metric | Target |
|---|---|
| Returning user start flow | One obvious primary action when ready |
| Determine active source | Within two seconds of viewing the interface |
| Determine whether listening is active | Immediately visible in all operating surfaces |
| Copy current suggestion | One interaction |
| Save current suggestion | One interaction |
| Switch to previous suggestion | One interaction |
| Pause capture | One interaction from Live or tray |
| Open answer window | One action or existing global shortcut |
| Recover from source disconnect | Clear recovery action without automatic capture widening |
| Overlay input interruption | No focus theft from incoming answers |
| Minimum-size usability | No unreachable primary controls |
| Idle resource cost | No material regression from measured native baseline |

---

# 11. Design decisions for the owner

These are the decisions I would obtain before implementation begins.

## Decision 1 — What should DaListener look like?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Strict Windows Fluent | Highly familiar Windows experience | Less distinctive; additional macOS adaptation |
| B. Fluent-inspired branded desktop application | Professional, recognizable and adaptable | Requires a small custom design system |
| C. Dashboard-inspired SaaS design | Strong continuity with the light dashboard | Risks feeling like a website in a desktop window |
| D. Dark technical utility | Efficient for technical users | Less approachable and less polished for general audiences |

**Recommendation: B — Fluent-inspired branded desktop application.**

Use Windows conventions for behavior and structure, with DaListener's own identity for branding, typography hierarchy and content presentation.

---

## Decision 2 — How much of the dashboard's visual language should survive?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Nearly complete visual translation | Maximum continuity | Inherits browser spacing and dashboard complexity |
| B. Retain brand, hierarchy and selected component patterns | Preserves the strongest design ideas | Requires deliberate reinterpretation |
| C. Entirely new identity | Maximum freedom | Discards existing design investment |

**Recommendation: B.**

Carry over the navy/indigo foundation, purposeful empty states, clear hierarchy, performance transparency and status indicators.

Retire the oversized panels, decorative hero gradients, extension-era setup language and browser-oriented layout.

---

## Decision 3 — What should the primary brand accent be?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Existing native teal | Distinctive; already implemented | Competes with listening and success states |
| B. Dashboard indigo | Professional; consistent with historical identity | Needs carefully balanced dark-theme values |
| C. Windows system accent | Strong OS integration | Inconsistent brand across user configurations |
| D. New blue-to-violet gradient | More overtly AI-oriented | Trend-driven and potentially distracting |

**Recommendation: B — restrained indigo.**

Use teal/green exclusively for operational success and listening where useful.

Do not use gradients for routine controls.

---

## Decision 4 — Should the application default to light or dark?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Light default | Bright and conventional productivity aesthetic | Uncomfortable in darker meeting environments |
| B. Dark default | Strong focus and contrast in many environments | May conflict with user OS preference |
| C. Follow system, with manual overrides | Platform-native and flexible | Requires equally polished themes |
| D. Dark overlay, system main window | Potentially strong answer readability | Creates two visual contexts |

**Recommendation: C.**

Support System, Light and Dark across the product. Consider a separate overlay theme override later if user testing demonstrates demand.

Design both themes from the beginning.

---

## Decision 5 — What density should the main application use?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Dense technical workstation | Many controls visible | Current Live information overload persists |
| B. Balanced desktop density | Efficient and approachable | Requires prioritization and responsive behavior |
| C. Spacious dashboard density | Visually inviting | Poor use of laptop screen space |
| D. User-selectable compact and comfortable modes | Flexible for power users | More testing and layout complexity |

**Recommendation: B.**

Use balanced desktop spacing as the default. Reserve density customization initially for the answer window, where it has a stronger use case.

---

## Decision 6 — What navigation and layout model should be used?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Permanent full sidebar | Simple and discoverable | Consumes valuable horizontal space |
| B. Collapsible sidebar with adaptive content | Good desktop scalability | Requires responsive layouts |
| C. Top-level tabs | Compact and simple | Less scalable as features migrate |
| D. Minimal menu-only navigation | Maximum content area | Features become harder to discover |

**Recommendation: B.**

Use a collapsible, theme-aware navigation pane. Support a narrow icon rail and automatic adaptation at smaller widths.

---

## Decision 7 — What typography strategy should be used?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Segoe UI everywhere | Familiar on Windows | Poor macOS identity |
| B. Bundled Inter everywhere | Consistent across platforms | Less native appearance and additional font packaging |
| C. Platform-native typography with shared semantic roles | Best platform fit and accessibility potential | Requires platform-specific font mapping |
| D. Branded font for headings, platform font for body | More distinctive identity | More visual complexity |

**Recommendation: C.**

Use Segoe UI Variable on supported Windows systems and the macOS system typeface on Mac.

Invest in text size, line spacing and hierarchy rather than a distinctive custom font.

---

## Decision 8 — What should the floating assistant fundamentally be?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Miniature Live workspace | All features immediately available | Large and distracting |
| B. Answer-first floating reading card | Highly glanceable and focused | Secondary context needs expansion |
| C. Subtitle-style horizontal strip | Minimal screen obstruction | Poor for detailed suggestions |
| D. Full-height docked side panel | Excellent for rich context and history | Occupies valuable meeting space |

**Recommendation: B — answer-first floating reading card.**

Retain standard, compact and collapsed presentations.

A docked side panel could be a future optional mode, not the primary experience.

---

## Decision 9 — Should the assistant appear automatically?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Automatically on meeting start | Highly discoverable | May obstruct Zoom unexpectedly |
| B. Automatically on first detected question | Appears only when useful | Unexpected appearance can be distracting or visible during sharing |
| C. Manual opening only | Predictable and privacy-conscious | Some users may miss the core feature |
| D. User preference, default explained during first run | Flexible and transparent | Adds one onboarding decision |

**Recommendation: D.**

During first-run setup, offer:

> Show the floating assistant when a meeting starts.

Enable this by default, with a short explanation of what the assistant looks like and how to hide it.

Users should always be able to open, hide or restore the assistant from the main application and a configurable keyboard shortcut.

Do not automatically reopen an assistant that the user has explicitly hidden during the current meeting.

---

## Decision 10 — How much information should the floating assistant display?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Answer only | Maximum readability | Difficult to verify context |
| B. Question and answer | Clear relationship between question and suggestion | Slightly more vertical space |
| C. Question, answer, transcript and supporting context | Comprehensive | Recreates Live information overload |
| D. Fully configurable content widgets | Highly flexible | Significant configuration and layout complexity |

**Recommendation: B, with progressive disclosure.**

The standard presentation should contain:

- A small meeting or listening status indicator.
- The detected question.
- The suggested answer.
- A small number of relevant actions.
- An expandable area for supporting context.

The answer should receive the strongest visual emphasis.

The transcript should not compete visually with the answer or scroll continuously inside the floating assistant.

---

## Decision 11 — How should the three assistant presentations differ?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Same content at three different scales | Simple implementation | Smaller modes become difficult to read |
| B. Different information hierarchy for each presentation | Each mode serves a clear purpose | Requires intentional layout design |
| C. Completely independent customizable layouts | Maximum flexibility | Difficult to maintain consistency |
| D. Single resizable layout | Simple mental model | Does not address the need for a discreet collapsed state |

**Recommendation: B.**

Treat standard, compact and collapsed as distinct presentations of the same assistant.

| Element | Standard | Compact | Collapsed |
|---|---|---|---|
| Meeting status | Yes | Minimal | Yes |
| Detected question | Yes | Shortened | No |
| Suggested answer | Full | Full, scrollable | No |
| Supporting context | Expandable | On demand | No |
| Answer history | Accessible | Accessible | No |
| Main actions | Visible | Reduced | Restore |
| Text size | User preference | User preference | Not applicable |

Compact mode should reduce surrounding interface elements rather than simply shrinking the text.

Collapsed mode should provide a small, recognizable indicator that the assistant is still active.

---

## Decision 12 — How should new answers be presented?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Replace the current answer immediately | Always shows the latest suggestion | Interrupts users who are still reading |
| B. Append answers to a continuous feed | Preserves all information | Requires scrolling and attention management |
| C. Replace when appropriate, preserve history and support reading lock | Balances immediacy and stability | More state management |
| D. Require manual advancement for every answer | Complete user control | Slower during active conversation |

**Recommendation: C.**

The assistant should normally advance to the latest answer.

However, if the user is reviewing an earlier answer, selecting text or has explicitly locked the current answer, new content should not interrupt them.

Display a small **New answer** indicator instead.

Provide simple previous and next navigation without turning the assistant into a complete conversation history interface.

---

## Decision 13 — How should the floating assistant behave as a desktop window?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Normal application window | Predictable operating system behavior | Easily obscured by meeting windows |
| B. Always-on-top utility window | Remains accessible throughout meetings | Can obstruct other applications |
| C. Configurable always-on-top utility window | Flexible and suitable for different workflows | Additional window state management |
| D. Window embedded into the meeting application | Strong visual integration | Fragile and dependent on third-party applications |

**Recommendation: C.**

Default to always-on-top while the assistant is visible during an active meeting.

Support:

- Dragging and resizing.
- Remembered window size and position.
- Multiple monitors.
- Optional always-on-top behavior.
- A keyboard shortcut to show or hide the assistant.
- Recovery when a previously connected monitor is unavailable.

Receiving a new answer should never bring the assistant into keyboard focus or interrupt typing in another application.

Avoid dependencies on Zoom window geometry. The assistant should work alongside Zoom and other meeting applications rather than attempt to become part of their interfaces.

---

## Decision 14 — How should screen sharing and privacy be handled?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Treat the assistant like any other desktop window | Simple and predictable | Users may accidentally share private suggestions |
| B. Automatically hide whenever screen sharing is detected | Conservative privacy behavior | Detection may be unreliable and users lose access |
| C. Explicit sharing controls with platform-supported capture exclusion | Better privacy and flexibility | Platform and capture-method differences |
| D. Require the assistant to be used on a separate monitor | Clear separation | Impractical for laptop users |

**Recommendation: C.**

Privacy should be a first-class design consideration rather than an advanced setting.

Where supported, provide an option to exclude the floating assistant from screen capture. Clearly explain the limitations of this behavior on each platform.

Also provide:

- A readily accessible hide shortcut.
- A first-run explanation of screen sharing behavior.
- An optional automatic hide preference when sharing can be reliably detected.
- Clear guidance on sharing individual application windows rather than the entire desktop.

Do not describe the assistant as invisible to screen sharing unless that behavior can be guaranteed for the relevant operating system and capture method.

---

## Decision 15 — How much appearance customization should be supported?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Fixed appearance | Consistent and straightforward | Does not accommodate different reading environments |
| B. Basic theme and text size controls | Covers common accessibility needs | Limited control over the floating experience |
| C. Curated assistant appearance controls | Supports different meeting and reading environments | Additional settings and testing |
| D. Complete visual customization | Maximum personalization | Difficult to maintain quality and accessibility |

**Recommendation: C.**

Offer more customization for the floating assistant than for the main application.

| Setting | Main application | Floating assistant |
|---|---|---|
| Light, dark and system theme | Yes | Yes |
| Independent theme override | No | Yes |
| Text size | System-aware | Adjustable |
| Density | Balanced | Standard and compact |
| Background opacity | No | Adjustable within safe limits |
| Window size | Resizable | Resizable |
| Always on top | No | Optional |

Provide a live preview in assistant appearance settings.

Avoid exposing individual colors, font families, corner radii and other low-level design properties initially.

The objective is to make the assistant comfortable to read, not to create a theme editor.

---

## Decision 16 — What should happen to the existing Live experience?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Remove Live and replace it entirely with the floating assistant | Simplifies the product | Loses valuable transcript and meeting controls |
| B. Retain Live unchanged alongside the assistant | Low migration risk | Duplicates functionality and preserves existing complexity |
| C. Redesign Live as a meeting workspace complementary to the assistant | Clear separation of responsibilities | Requires restructuring existing functionality |
| D. Merge Live into the main dashboard | Fewer navigation destinations | Mixes active meeting and general application tasks |

**Recommendation: C.**

Live should remain the full meeting workspace.

The floating assistant should be the primary interface for reading suggestions while participating in a meeting.

| Capability | Live workspace | Floating assistant |
|---|---|---|
| Meeting controls | Full | Essential only |
| Live transcript | Full | On demand |
| Current question | Yes | Yes |
| Current answer | Yes | Primary focus |
| Previous answers | Full history | Quick navigation |
| Supporting context | Full | Expandable |
| Audio and connection diagnostics | Full | Status only |
| Meeting configuration | Full | No |
| Post-meeting review | Yes | No |

Both interfaces should reflect the same underlying meeting state.

Opening or closing the floating assistant should not start, stop or otherwise alter the meeting session.

---

## Decision 17 — How should meeting status and errors be communicated?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Persistent technical status panel | Detailed and transparent | Visually distracting |
| B. Small status indicators only | Minimal visual footprint | Can be ambiguous |
| C. Simple status indicators with contextual explanations and expandable diagnostics | Clear without excessive detail | Requires a well-defined state model |
| D. Notifications for all changes | Immediately noticeable | Frequent interruptions during meetings |

**Recommendation: C.**

Use plain-language states shared by the Live workspace and floating assistant.

Examples:

| State | Suggested presentation |
|---|---|
| Ready | Ready to start |
| Listening | Listening |
| Processing | Preparing an answer… |
| Answer available | Display the answer |
| Paused | Listening paused |
| Reconnecting | Reconnecting… |
| Audio unavailable | Check microphone |
| Meeting ended | Meeting ended |

Routine state transitions should be visually quiet.

Errors requiring action should be more prominent and include a relevant recovery action.

Technical details should remain available in the main application without occupying permanent space in the floating assistant.

---

## Decision 18 — What level of animation and visual effects should be used?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. No animation | Predictable and efficient | Can make transitions feel abrupt |
| B. Restrained functional motion | Improves continuity and perceived responsiveness | Requires consistent motion standards |
| C. Rich animated transitions and effects | Strong visual personality | Distracting during meetings |
| D. Extensive platform-specific visual effects | Strong native identity | Inconsistent behavior and additional implementation complexity |

**Recommendation: B.**

Use motion to communicate changes in state rather than to decorate the interface.

Appropriate examples include:

- Expanding and collapsing the navigation pane.
- Switching assistant presentations.
- Revealing supporting context.
- Indicating that a new answer is available.
- Confirming a successful action.

Avoid continuous pulsing, animated backgrounds, bouncing indicators and elaborate answer entrance animations.

Respect operating system reduced-motion preferences.

The assistant should feel calm even when the underlying meeting activity is not.

---

## Decision 19 — How should the redesign be introduced?

| Option | Advantages | Disadvantages |
|---|---|---|
| A. Complete redesign in a single release | Consistent final experience | Highest delivery and regression risk |
| B. Main application first, assistant later | Establishes the design foundation | Delays the most important meeting experience improvement |
| C. Shared foundation, floating assistant and incremental workspace migration | Delivers user value early with controlled risk | Temporary coexistence of old and new interfaces |
| D. Separate experimental application | Isolates development risk | Duplicates infrastructure and complicates adoption |

**Recommendation: C.**

Establish the shared design foundation first, then prioritize the floating assistant and the Live workspace.

A reasonable migration sequence would be:

### Phase 1 — Design foundation

- Semantic color and typography resources.
- Light and dark themes.
- Shared spacing, sizing and corner radius standards.
- Common controls and interaction states.
- Platform-specific typography and window behavior.
- Accessibility and keyboard navigation standards.

### Phase 2 — Floating assistant

- Answer-first reading card.
- Standard, compact and collapsed presentations.
- Window positioning and visibility controls.
- Answer navigation and reading lock.
- Appearance preferences.
- Screen sharing and privacy controls.

### Phase 3 — Main application shell and Live workspace

- Collapsible navigation.
- Responsive application layout.
- Simplified Live information hierarchy.
- Shared meeting state between Live and the assistant.
- Consolidated meeting controls and diagnostics.

### Phase 4 — Remaining application surfaces

- Dashboard.
- Meeting history and review.
- Configuration and settings.
- First-run onboarding.
- Remaining dialogs and secondary workflows.

### Phase 5 — Refinement

- Windows and macOS visual review.
- Accessibility validation.
- Multi-monitor and display scaling testing.
- Long meeting and performance testing.
- Usability testing with real meeting scenarios.
- Removal of obsolete styles and controls.

---

# Recommended design direction

The application should evolve into a modern, professional desktop productivity tool with two complementary experiences.

## 1. The main application

A structured, platform-aware desktop workspace for preparing, managing and reviewing meetings.

It should feel:

- Organized.
- Familiar.
- Efficient.
- Professional.
- Consistent across platforms without ignoring platform conventions.

The main application is where users manage the product.

## 2. The floating assistant

A lightweight, independently positioned reading surface designed specifically for active meetings.

It should feel:

- Quiet.
- Immediate.
- Readable.
- Predictable.
- Unobtrusive.

The floating assistant is where users receive the core value of the product during a meeting.

These two experiences should share a visual language and underlying application state, but they should not share the same information density or layout priorities.

---

# Summary of recommended decisions

| Area | Recommended direction |
|---|---|
| Overall visual character | Restrained, modern desktop productivity application |
| Platform identity | Shared design language with platform-aware presentation |
| Main application density | Balanced desktop density |
| Navigation | Collapsible, responsive navigation pane |
| Typography | Platform-native fonts with shared semantic roles |
| Floating assistant | Answer-first reading card |
| Assistant visibility | User preference explained during first run |
| Assistant content | Question and answer with expandable context |
| Assistant presentations | Standard, compact and collapsed |
| Answer updates | Automatic advancement with reading protection |
| Window behavior | Configurable always-on-top utility window |
| Screen sharing | Explicit privacy controls and supported capture exclusion |
| Customization | Curated assistant appearance preferences |
| Live workspace | Full meeting management and transcript experience |
| Status communication | Plain-language states with expandable diagnostics |
| Animation | Restrained functional motion |
| Implementation | Shared foundation followed by incremental migration |

---

# What I would avoid

There are several directions that may look attractive during an initial visual redesign but would work against the product's intended use.

- Turning the main application into a collection of large dashboard cards.
- Making every surface translucent simply because the platform supports it.
- Reproducing the entire Live workspace inside a floating window.
- Using smaller text as the primary solution to information density.
- Giving technical diagnostics the same prominence as suggested answers.
- Introducing extensive customization before establishing strong defaults.
- Allowing new answers to interrupt users who are still reading.
- Designing exclusively around a maximized application window.
- Treating Windows and macOS differences as purely cosmetic.
- Assuming that a visually attractive static mockup will necessarily work well during an active meeting.

---

# Final recommendation

The most important design decision is not the theme, typography, navigation style or choice of visual effects.

It is the separation of the **meeting workspace** from the **meeting assistance experience**.

The existing Live interface is attempting to serve several different purposes simultaneously: monitoring the meeting, presenting a transcript, managing the session, displaying technical status and helping the user respond.

Those capabilities are valuable, but they do not all need to be visible at the same time.

The redesign should preserve that functionality while giving the user a much simpler surface to interact with during the meeting itself.

I would therefore make the **floating assistant the first major user-facing deliverable of the redesign**, supported by a shared design system that can subsequently be applied throughout the main application.

The success criterion should be straightforward:

**During a meeting, the user should be able to glance at the assistant, understand the suggested response and return their attention to the conversation without having to operate the application.**