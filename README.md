# Simplibator Studio

Windows source preview for local Film, Game and Music projects. Includes the Simplibator HUB client. No hosted server, project library, engine binaries, model weights, paid marketplace or credentials are included.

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
