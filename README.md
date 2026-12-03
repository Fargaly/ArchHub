<div align="center">
  <img src="11.ARCHHUB-APP/01.APP/nodelang/data/website/favicon.svg" alt="ArchHub Logo" width="120" />
  <h1>ArchHub</h1>
  <p><b>Visual node workspace where people and AI agents wire workflows across Revit, AutoCAD, Excel, PDFs, and desktop tools.</b></p>
  <p>
    <a href="https://github.com/Fargaly/ArchHub/releases/latest"><img src="https://img.shields.io/github/v/release/Fargaly/ArchHub?style=flat-square&color=black" alt="Latest Release" /></a>
    <a href="https://archhub.io"><img src="https://img.shields.io/badge/Website-archhub.io-black?style=flat-square" alt="Website" /></a>
  </p>
</div>

<br />

ArchHub is a provider-agnostic visual node application where you can wire parametric workflows that coordinate desktop software, data, and leading AI models. Instead of typing into a chatbox, you drop agents (Claude Code, Codex, Cursor, OpenCode, Gemini CLI, Copilot, Goose/BABOOM) onto a canvas, wire them to desktop files or applications, and orchestrate complex tasks with human-in-the-loop Approve cards.

> **Local-first**. Save and share Canvas workflows as `.archhub` files. Private settings and Workshop conversation history live in your ArchHub profile.

<img src="11.ARCHHUB-APP/01.APP/nodelang/data/website/og.png" alt="ArchHub Canvas Preview" width="100%" />

---

## What you can do

- **Visual Parametric Nodes**: Wire together everything from basic file processing to deep integrations with Revit and AutoCAD. The entire app is parametric—pure nodes resolve instantly, while effect nodes run when triggered.
- **Provider-Agnostic AI Agents**: Mix and match the best tools for the job. Drop Claude, Gemini, or local models onto the canvas and wire their outputs to your host programs.
- **Human-in-the-Loop Execution**: Effect nodes pause for your explicit approval, making it safe to automate edits across your files and desktop apps.

## Download & Install

Install the latest stable release for Windows. [Download the Windows installer](https://github.com/Fargaly/ArchHub/releases/latest).

On stable, sign-in is optional for local Canvas work. ArchHub cloud model routes require sign-in. Previews marked **account-required** require an internet connection and a verified ArchHub account to open the desktop. [Getting started](https://archhub.io/docs/getting-started/) · [Your account](https://archhub.io/docs/account-web/).

Use the composer to draft changes on the same Canvas you edit by hand. The Canvas and composer share the node catalogue. Review a draft on the Canvas before running it. [Canvas and composer guide](https://archhub.io/docs/composer-canvas/).

## Quick start from source

ArchHub is built with a clean separation of concerns. To run the desktop app from source:

1. Clone the repository:
   ```bash
   git clone https://github.com/Fargaly/ArchHub.git
   ```
2. Navigate to the desktop application source:
   ```bash
   cd ArchHub/11.ARCHHUB-APP/01.APP/nodelang
   ```
3. Read the [Source Documentation](14.DOCS/README.md) for environment setup and commands.

### Repository Structure

- **[11.ARCHHUB-APP](11.ARCHHUB-APP/)** — Desktop app: source (01.APP), tests (02.TESTS), build and compiler tools (03.TOOLS), evidence (05.EVIDENCE)
- **[12.WEBSITE](12.WEBSITE/)** — The archhub.io website generator
- **[13.COCKPIT-CLOUD](13.COCKPIT-CLOUD/)** — Cockpit and cloud backend services
- **[14.DOCS](14.DOCS/)** — Product documentation, specification and decisions
- **[15.RELEASES](15.RELEASES/)** — Installer, release tooling and the changelog

## Documentation & Contributing

- [Contribution Guidelines](CONTRIBUTING.md)
- [Security Policy](SECURITY.md)
- [ArchHub license and commercial use](LICENSE.md)
- [Node Catalogue Reference](14.DOCS/CATALOGUE.md)
- [Desktop App Source Documentation](14.DOCS/README.md)

### Important Links

<!-- PUBLIC LINKS:BEGIN -->
- **GitHub repository**: [https://github.com/Fargaly/ArchHub](https://github.com/Fargaly/ArchHub)
- **Latest release**: [https://github.com/Fargaly/ArchHub/releases/latest](https://github.com/Fargaly/ArchHub/releases/latest)
- **Website**: [https://archhub.io](https://archhub.io)
- **Getting started**: [https://archhub.io/docs/getting-started/](https://archhub.io/docs/getting-started/)
- **Community**: [https://archhub.io/community/](https://archhub.io/community/)
- **BABOOM**: [https://baboom.archhub.io](https://baboom.archhub.io)
- **Report a problem**: [https://github.com/Fargaly/ArchHub/issues](https://github.com/Fargaly/ArchHub/issues)
- **GitHub Discussions**: [https://github.com/Fargaly/ArchHub/discussions](https://github.com/Fargaly/ArchHub/discussions)
- **Font licence**: [https://openfontlicense.org](https://openfontlicense.org)
- **JetBrains Mono source**: [https://github.com/JetBrains/JetBrainsMono](https://github.com/JetBrains/JetBrainsMono)
<!-- PUBLIC LINKS:END -->
