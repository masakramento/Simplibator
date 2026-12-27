![Simplibator Studio — One studio. Three worlds.](docs/gallery/cover.svg)

[**Get Studio for Windows**](https://simplibator.com/) · [Українською](README.uk.md) · [Run from source](#start-from-source) · [License](LICENSE)

Simplibator Studio is a Windows workspace for making films, building game scenes and arranging music. Work on your PC, then use **Simplibator HUB** to review selected media on your phone.

## Try it in five minutes

1. [Register with Simplibator HUB](https://simplibator.com/), verify your email and sign in to download the Windows x64 preview.
2. Extract the entire ZIP to a local folder. Open **Studio → launch → Studio.exe**. The editor runs in your browser on your PC.
3. Create a **Film** project. Open **Music**, import a MIDI file, move a note in the piano roll and save a version. No AI model is needed for this exercise.
4. Open **Workflows** to see available tools and what each workflow requires.

## Inside Studio

[![Music sequencer with four tracks and an editable piano roll](docs/gallery/music.png)](docs/gallery/music.png)

**Music** · Import MIDI or audio, edit notes and clips, adjust channel levels and export MIDI or WAV. With the optional tools configured, request editable MIDI through Codex or generate audio with ACE-Step. You can replace a selected passage without starting the whole arrangement again.

| [Film Director](docs/gallery/film.png) | [Game effects](docs/gallery/game.png) |
| --- | --- |
| ![Timed screenplay for Northbound](docs/gallery/film.png) | ![Spark effect above a bridge in the game scene editor](docs/gallery/game.png) |
| Turn a timed script into shots. Define a shared look, compare takes and assemble the chosen clips. | Place an effect in a scene or attach it to a character. Adjust its color, size and position in the preview. |
| **[Character rigging](docs/gallery/rig.png)** | **[Workflow library](docs/gallery/workflows.png)** |
| ![Human skeleton and editable bones](docs/gallery/rig.png) | ![Searchable workflow cards and filters](docs/gallery/workflows.png) |
| Start from a skeleton template, edit joints and save a new rig version. | Search by task, filter by installed tools and open a workflow in the selected project. |

*Screenshots show the Windows preview with isolated demo projects. Some game tools currently use Ukrainian labels.*

## Simplibator HUB

[![Project selection and PC pairing in Simplibator HUB](docs/gallery/hub.png)](docs/gallery/hub.png)

Sign in on [simplibator.com](https://simplibator.com/), request a PC code and open **Simplibator HUB · Phone** in Studio. Choose the projects to share, link the PC and pair your phone. Review the selection carefully. A shared project can include drafts and future takes. Keep Studio running while you browse and download selected media.

### What runs where

| Component | Availability |
| --- | --- |
| Project library, editors and version history | Local. Projects stay on your PC by default. |
| Video and audio generation | Requires compatible runtimes, models and hardware. Some workflows use ComfyUI or FFmpeg. |
| Codex and Telegram | Optional. Connect your own accounts and review what each workflow sends. |
| Phone access | Requires an account, connectivity and the optional WebRTC components. A relay may carry traffic when direct connections fail. |

### Roadmap

Public content discovery and workflow rentals are planned. Real-money sales and payouts are unavailable. This repository includes the Studio client. The hosted HUB server, user projects, model weights and engine binaries are separate.

## Start from source

Use a fresh folder on a local disk and 64-bit CPython 3.13 for Windows. Run in PowerShell from this folder.

    py -3.13 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install filelock==4.2.4
    .\launch\Studio.cmd

The source launcher uses http://127.0.0.1:8193 and stores projects under %LOCALAPPDATA%\Simplibator\SourceStudio. Keep the local server private. Optional engines, FFmpeg, Codex and WebRTC components have separate requirements. Some workflows require a configured local environment.

## Terms

Read [LICENSE](LICENSE). Commercial redistribution and modification are permitted subject to the source-available conditions. Keep the Simplibator HUB client. [Register with Simplibator HUB](https://simplibator.com/) before production use. Account availability is controlled by the service. This preview displays the obligation without a technical login lock. Offline work is supported.

Read the [MiniMax H3 license](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE) before download, installation or use. The standard territory excludes the EU, UK, South Korea and US. [Request permission](https://platform.minimax.io/h3-license) where required. You are responsible for applicable rights. The desktop client offers a local email draft and a separate explicit download action. It never needs a mailbox password or license evidence. The H3 notice is included in supported Studio assistant prompts. No assistant is contacted just by opening Studio.

Third-party notices are included alongside the model viewer, Three.js and the ACE workflow recipe. External providers have their own terms.

## Confirm a phone on this PC

Update Studio before pairing. After normal sign-in, enter the 16-character code shown on your own phone in Studio on your PC within two minutes. Do not approve a code sent by someone else. The updated PC checks the browser certificate before sharing the catalog or media. Approval lasts at most eight hours for the current link. Reconnecting with a new certificate requires another confirmation. Older builds lack this check.

Verification: 50 Python client tests, 8 browser UI tests, a local Edge/WebRTC exercise with synthetic data, and Windows portable startup checks. Physical phone testing and independent review pending.
