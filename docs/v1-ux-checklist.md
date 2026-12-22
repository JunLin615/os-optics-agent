# OS Optics v1.0 pre-release UX: implementation checklist

> **Historical record; current theme decision (note added Dec 16, 2026).** OS Optics switches between Light and
> Dark, and each theme covers the whole surface: the workbench, the Kit Live page with its 3D stage, the classic page
> and its engine-owned 3D view. Every "dark-only" or "stage stays dark" line below (the key fact that follows, the
> Dec 13 kit bullet, section 1) describes the audit and plans of Dec 12-13, 2026, not the product; the owner's
> correction is in [Update (Dec 15, 2026)](#update-dec-15-2026-owner-review-corrections). The broadcast
> presentation look stays the Dark look, and exported scientific figures never follow the UI theme. Which pinned Kit
> and Engine deliver this is recorded in `versions.lock.json`; [limitations](en/limitations.md) states any gap of the
> pinned builds. The dated text below is kept as written.

Audit of main on Dec 12, 2026: kit 2091642, harness 2a73a45, agent 5daecab.
Status key: EXISTS (already shipped), PLAN (this round), DONE (merged and checked), LEFT (not this round, with reason).

Key fact from the audit: the workbench embeds the Kit **Live** page (`view --live --embed`), which is
dark-only and English-only. The classic/audit page is light-only but fully EN/zh. The engine-owned 3D
iframe on the classic page is outside Kit and Harness.

## Outcome (Dec 12, 2026)

Merged after an independent review and green CI: kit #163 (11ee45d), harness #17 (04a5dc5), agent #9 (92b83bc);
pins moved in the repin PR that carries this section.

Acceptance follow-up (Dec 13, 2026), after the acceptance report of Dec 12: kit #164 (Live page Light/Dark/System),
#165 (the embedded Viewer can be probed by the workbench, so the real Viewer connects), #166 (listen backlog for
Windows, Chinese render-source labels); agent #13 (the launcher opens its workspace on first start) and #11 (the
packaged-GUI check, the zh-CN install guide, kit pinned at 788d021). The packaged-GUI check drives the built app
headlessly with a scripted mock model; a real model, OS display scaling, clean machines and macOS stay unverified.

Final revision (Dec 13, 2026), after an intermittent Windows Viewer disconnect in the packaged-GUI check and hidden
theme/language controls on narrow Live pages:

- Root cause: on a CPU-starved Windows runner (software WebGL) every request to the Viewer took tens of seconds,
  although the Viewer itself answers in milliseconds. The workbench treated two 2.5 s probe timeouts as a dead
  Viewer, showed the disconnected overlay and reloaded the frame, which on that machine took 30-56 s and fed the
  next timeout; the Viewer's bridge also started a new config request every second while earlier ones were still
  waiting; and the check clicked the tree button without waiting for the Viewer to reconnect.
- DONE harness #18 (05c7d46): a slow answer is not a dead Viewer (three timeouts plus a 15 s grace before the overlay;
  a refused connection still counts at once); recovery first re-challenges the same frame with a fresh nonce, so the
  design, selection, camera, conversation and running task stay as they were; a reload only if that fails. Auth,
  origin, instance and workspace checks are unchanged.
- DONE kit #168 (c30e571): the bridge sends one config request at a time with a 10 s timeout, and a message still goes
  to the parent only after a request started after it names the authenticated instance.
- DONE kit #167 (f73c2df): a compact Settings menu (Appearance, Language) on Live pages at 900 px and narrower, keyboard
  accessible; hidden when embedded, where the workbench sets both; browser tests at 375-1920 px in all four combinations.
- DONE agent: the packaged-GUI check waits for the Viewer to reconnect by itself after each preference change (no forced
  clicks, no longer timeouts) and records the reconnect time, frame reloads, the Viewer log tail and the busiest
  processes; pins kit c30e571 and harness 05c7d46.
- Acceptance (pending when this section was written): five consecutive Windows packaged-GUI runs and a Linux run on
  one final build of main; the run links and results go in the completion report.

- DONE kit: classic page Light/Dark/System (stored, applied before first paint by `prefs.js`, visible focus ring,
  reduced motion); Live page in Simplified Chinese and English, switched in place, standalone 中文/EN button; Live
  stage stays dark; WebGL-unavailable message; reduced motion starts the camera fixed wide; `os-optics.locale`
  bridge message; host values applied but never stored.
- DONE harness: sends `os-optics.locale` with the theme (after the proof, on change, reconnect and focus switch);
  plain-language en/zh refusal messages with the raw code kept small; Reset layout; About panel with redacted
  Copy diagnostics; floating-card keyboard resize and Escape-to-minimize.
- DONE agent: launcher messages in English and Simplified Chinese (`OSO_LANG`, else system language), progress lines
  for real steps, plain errors with what to try, Windows window waits after a failed double-click start
  (`OSO_NO_PAUSE=1` turns it off); workspace answers in the user's language; bilingual Quick Start, model setup,
  troubleshooting, upgrade/uninstall, limitations, workspace layout, glossary and examples.
- SKIPPED: elapsed time on a running turn (no real start time exists in the plugin or DSH data; showing one would be
  invented). The LEFT items below stay left for the reasons given.
- NOT VERIFIED here: the real workbench switching the Viewer's language (CI checks the message with a stub Viewer and
  the Viewer's handling with a stub parent), Windows/macOS consoles and display scaling, Gatekeeper/SmartScreen on
  clean machines, a real model end to end, screenshots on a real display. CI covers headless Chromium tests, and the
  distribution workflow builds and smoke-tests the four native bundles.

## 1. Theme
- EXISTS: harness reads DSH theme service, sends authenticated `os-optics.theme {light|dark}` to the Viewer.
- EXISTS: kit bridge accepts it and sets `data-os-optics-theme`, but no CSS/JS uses it (no effect).
- EXISTS: classic page tokens (light only); live page tokens (dark only); figure exports default light (print friendly).
- PLAN kit: classic page dark theme on the existing tokens; Light/Dark/System for standalone, persisted; no flash
  (pre-paint script); embedded theme from Harness wins.
- PLAN kit: live page keeps its dark 3D stage by design (checklist allows an independent dark viewport); stop the
  light theme from flipping native controls to light on the dark page.
- LEFT: full light HUD for the live broadcast page (about 190 hardcoded colours, canvas/GLSL); low user value vs risk.

## 2. Localization
- EXISTS: classic page EN/zh (162 keys), harness workbench strings EN/zh via DSH locale service.
- PLAN kit: live page EN/zh string table, Follow System detection, runtime switch, persistence.
- PLAN contract: authenticated `os-optics.locale {locale: "en"|"zh-CN"}` bridge message (kit receives, harness sends).
- PLAN harness: localize refused-reason overlay text.
- PLAN agent: launcher messages EN/zh by system locale; agent answers in the user's language.
- PLAN: shared bilingual optical glossary (docs, one copy per repo, same content).
- LEFT: engine-owned 3D iframe strings (lives in os-optics engine; classic page already pushes its language there).

## 3. Cross-repo settings
- PLAN: Harness is authoritative in embedded mode (theme + locale sent on auth, ready, change, reconnect, focus switch).
- PLAN: standalone Kit keeps its own stored preference; embedded messages are not persisted.
- PLAN agent: bump kit/harness pins after merges.

## 4. Identity
- EXISTS: agent identity overlay renames DSH web title/manifest, swaps favicon and the install/home-screen PNG icons (harness brand files), hides preview notice and brand row.
- PLAN kit: live page favicon + localized title; classic title localized.
- PLAN harness: About / diagnostics panel in the workbench (versions, viewer status, copy redacted diagnostics).

## 5-6. First launch, model configuration
- EXISTS: DSH onboarding (account-free), Settings -> Models, Fetch available models; LAN profile; telemetry off.
- LEFT: Test Connection and a custom first-run wizard inside DSH Settings (needs DSH source changes; pinned rc).
- PLAN agent: launcher startup progress lines, readable errors with next steps, Windows console stays open on error.

## 7. Examples
- EXISTS: kit validated cases (beam-expander, achromatic-imaging, sonnar-telephoto-lens, aspheric-lens,
  three-group-zoom ...) that open in the Viewer with no model; agent benchmarks (10 briefs, English only).
- PLAN agent: ship bilingual example briefs (requirement templates) in the workspace; `examples` index pointing to
  the Kit cases that open without a model.

## 8. Task feedback
- EXISTS: live page shows commands, activity, rate, attempts, met/total; harness shows run status badge.
- PLAN harness: elapsed time on the run status; Reset Layout action.
- LEFT: stage taxonomy from events.jsonl (no producer emits stage events yet; would be invented progress).

## 9. Viewer
- PLAN kit live: prefers-reduced-motion (no drifting camera/blinking), WebGL-unavailable message instead of a
  black page, connection-lost notice.

## 10-11. Data presentation, deliverables
- EXISTS: classic page formatting helpers and text+tone pass/fail; live page met/total + glyphs.
- PLAN kit live: met/partial wording, not colour alone.

## 13. Errors
- PLAN harness: localized, actionable overlays with a Retry/Reload action.
- PLAN agent: launcher error codes with plain-language next steps (EN/zh).

## 14. Install/start/stop
- EXISTS: duplicate-launch detection, owned-process shutdown, Unicode-path smoke, Windows path check, glibc check.
- PLAN agent: startup progress, pause on error (Windows), uninstall + upgrade docs.

## 16. Accessibility
- PLAN kit: classic focus-visible styles, aria-pressed language toggle.
- PLAN harness: Escape restores from floating, keyboard move for the floating card, resize handle a11y.

## 17. Diagnostics
- PLAN harness: diagnostics in the About panel, secrets redacted, no prescriptions or conversation.

## 18. Docs
- PLAN agent: bilingual Quick Start, model configuration (cloud/local/LAN), troubleshooting, uninstall/upgrade,
  limitations (execution vs verified compliance), workspace layout; zh-CN install.

## 19. Acceptance
- PLAN: kit browser tests for locale switching, theme, reduced motion; harness unit/e2e; agent native smoke on all
  four targets with the final pins.
- LEFT (Li or a real machine): Windows 125/150/200 % scaling, Gatekeeper/SmartScreen on clean machines, real model
  end to end with Li's key, screenshots on real displays.

## 20. Release
- No tags, no published releases, no paid signing. A release candidate is prepared only as a dev distribution run.

## Update (Dec 15, 2026): owner review corrections

The owner's review of Dec 15 supersedes the lines named below; the dated sections above stay as they were written.

- Theme. Supersedes "dark-only" in the key fact at the top, "Live stage stays dark" in the Dec 13 kit bullet, and the
  section 1 lines "live page keeps its dark 3D stage by design" and "LEFT: full light HUD for the live broadcast page".
  The owner requires the workbench hub to switch between light and dark ("中台要支持明暗主题切换"): Light and Dark each
  theme the whole surface, the Live page's 3D stage included. The dark-stage exception came from an earlier plan line,
  not from a user requirement. The broadcast presentation look stays the Dark look. Exported scientific figures never
  follow the UI theme. The Kit and Engine changes reach OS Optics with their next pins; until then
  [limitations](en/limitations.md) states what the pinned Kit does.
- Release. Supersedes section 20 "No tags, no published releases": v1.0.0 was published on Dec 14, 2026. What a
  release ships is `release` in `versions.lock.json` (portable archives and desktop apps, per platform), and the draft
  fails when an artifact of it is missing; "four native bundles" and "all four targets" above describe the selection
  of that time. Linux desktop is not a release target; Linux CI and the portable Linux archive continue. The
  packaged-GUI check also runs on macOS (Apple silicon).
- Versions. The pinned runtime, Node.js and Python move with the project ("到底锁定哪个版本，这个也应该是随着项目推进要调整的"):
  the checks compare every place that states a version with the lock and the installed bundle, never with a fixed
  version.
