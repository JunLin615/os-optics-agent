# Known limitations

[OS Optics Agent](../../README.md) · English · [简体中文](../zh-CN/limitations.md)

## What a delivered design means

- **Verified against models, not certified.** `DELIVERED` means that a current run of the delivered Project, with the
  bundled optical engine, assessed every declared requirement as `MET`. The engine models what it models: ray tracing,
  Gaussian beam propagation, the glass data it is given. It does not prove manufacturability, mechanical mounting,
  coatings, stray light, thermal behaviour, laser damage or anything else outside those models. Review the design and
  its evidence, and have it checked as you would any design before you build it.
- **Only declared requirements are checked.** A requirement that is not in the brief, or that the agent could not
  express as a Project target, is not verified. Write every number that matters into the brief.
- **Not every assessment is a pass.** `INDETERMINATE`, `UNKNOWN`, `OUT_OF_MODEL` and `PARTIAL` mean that the engine
  could not confirm a requirement. The outcome lists them; they are not hidden passes.
- **Assumptions are choices, not facts.** Where the brief leaves something open (glass, spacing, a tolerance), the
  agent picks a value and records it in `deliverable/outcome.json`. Check them.
- **The result depends on the model.** A capable model with tool calling and a large context is needed for real
  design work; a small local model may stop early, finish as `BLOCKED` or produce a weaker design.

## Platforms and start

<!-- oso-release:limitations begin: generated from versions.lock.json by `python tools/oso_bundle.py docs --write` -->
- Portable archives for: Windows x64 (Windows 10 or newer); Linux x86_64 (glibc 2.28 or newer); macOS, Apple silicon (macOS 13.5 or newer); macOS, Intel (macOS 13.5 or newer). Not available yet: Linux aarch64 (Kylin, UOS).
- The desktop app is available for: Windows x64. With a portable archive, OS Optics runs as a web workbench in your browser.
<!-- oso-release:limitations end -->
- The workbench and the 3D viewer need the IPv4 loopback address `127.0.0.1`; an IPv6-only loopback is not supported.
- The macOS build is not notarized and the Windows launcher and desktop installer are not signed: Gatekeeper and SmartScreen ask once.
- On Windows, extract into a short folder such as `C:\OSO\`: each version has a folder-length limit (the launcher's
  message names it) that long paths do not lift for Windows' own Extract All ([Troubleshooting](troubleshooting.md#windows-paths)).
- When a parent folder can be changed by other users, OS Optics starts without the 3D viewer
  ([Troubleshooting](troubleshooting.md#the-3d-viewer-is-off)).

## Language and appearance

- The launcher's messages, these documents and the agent's answers are in English or Simplified Chinese.
<!-- oso-release:appearance begin: generated from versions.lock.json by `python tools/oso_bundle.py docs --write` -->
- The 3D viewer page inside the workbench follows the workbench's language (English or Simplified Chinese) and its Light or Dark appearance, the Live page's 3D stage and the classic page's 3D scene included. Saved and exported figures keep their document look whatever the theme.
<!-- oso-release:appearance end -->

## Models and network

- **Test connection** (in the Start view and on each provider in **Settings -> Models**) checks that the model
  answers; it does not check that the model handles OS Optics' tool calls well, which only a real design run shows.
- A custom model API needs a non-empty key even when the server checks none.
- [Offline mode](../install.md#catalog-access-and-offline-mode) disables automatic catalog and 3D downloads,
  web tools and the default DeepSeek cloud route. Explicit sync, custom models, plugins and terminal commands
  can still use the network. Enforce strict isolation with firewall rules or a network without an internet route.
- Real vLLM, Ollama, SGLang and gateway servers, their tool-call and reasoning parsers, and behaviour on a real
  air-gapped network are tested per deployment, not by the automated tests of this release.

## Design team and progress

- **Review isolation is best effort.** An independent review starts from a fresh helper with your request and the
  facts, and the workbench keeps the team's earlier conclusions from it where it can, but this is not a sandbox: a
  reviewer that runs commands in the workspace can still find the team's record. The outcome's `review` block
  reports what the reviews covered; it is not a certificate.
- **Progress updates depend on the model.** The lead is asked to write a short update in your language between its
  steps; how often it does, and how much it says, varies with the model.
- **Team role names.** The portable web workbench shows the team presets' names (OS Optics lead, staff, commander,
  secretary) in English, also when the workbench is in Chinese; the desktop app shows them in its language.

## Command line and metered jobs

- **Metering is opt-in.** Only a command-line run with a run manifest has a CPU budget for its numerical jobs. It runs on
  Linux, not on Windows, and has not been run on macOS.
- **A job is charged as a whole.** The charge is not divided between its commands: the nominal check that a tolerance
  command makes by itself has no charge of its own.
- **Measured, not contained.** On an ordinary system the CPU limits are passed on and measured. The operating system does
  not enforce them, and nothing contains a job that wants to escape.

## Bundled runtime

- On Windows, the runtime's computer-use helpers use System.Text.Json 11.0.0, which has denial-of-service advisories.
  They parse only the app's own local messages
  ([os-optics-harness issue 30](https://github.com/JunLin615/os-optics-harness/issues/30)).

## Workspace

- One OS Optics folder runs one instance at a time.
- `--workspace DIR` uses `DIR` as it is: copy the starter workspace into a new folder first
  ([Workspace layout](workspace.md#more-than-one-workspace)).
