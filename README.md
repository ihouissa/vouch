<p align="center"><img src="docs/brand/vouch.svg" width="112" height="112" alt="Vouch icon: a tick in a square on an orange tile"></p>

<h1 align="center">Vouch</h1>

<p align="center"><b>Change the building. See what it costs.</b></p>

<p align="center">Ask for a change in plain words. Vouch shows what it does to the model, the drawings, the quantities, the cost and the dates, before you save it.</p>

<p align="center">
  <img alt="status: in development" src="https://img.shields.io/badge/status-in%20development-c9620c?style=flat-square">
  <img alt="runs on: your own computer" src="https://img.shields.io/badge/runs%20on-your%20own%20computer-c9620c?style=flat-square">
  <img alt="exports: IFC · Excel · PDF" src="https://img.shields.io/badge/exports-IFC%20%C2%B7%20Excel%20%C2%B7%20PDF-c9620c?style=flat-square">
  <img alt="account: not needed" src="https://img.shields.io/badge/account-not%20needed-c9620c?style=flat-square">
  <img alt="licence: MIT" src="https://img.shields.io/badge/licence-MIT-c9620c?style=flat-square">
</p>

<p align="center"><a href="https://github.com/ihouissa/all-hands-build"><img src="docs/brand/allhandsbuild.svg" width="18" height="18" align="center" alt=""></a> Part of <a href="https://github.com/ihouissa/all-hands-build"><b>All Hands Build</b></a>: open-source construction software, built together.</p>

<p align="center"><a href="#a-tour">A tour</a> · <a href="#start-it">Start it</a> · <a href="#build-it-with-us">Build it with us</a> · <a href="#limits">Limits</a> · <a href="#how-it-works">How it works</a></p>

<p align="center"><img src="docs/images/preview.png" alt="A warehouse with a proposed extra bay in green, the chat, and the changes in cost and quantity"></p>

<p align="center"><sub><b>“Add another bay.”</b> The new part is green. The changes in quantity, cost and dates are on the right.</sub></p>

> [!NOTE]
> **Vouch is for everybody who has to stand behind a number.** Estimators, quantity surveyors, engineers, drafters, students. You do not need to write code to help. [Come and say hello](https://github.com/ihouissa/vouch/discussions).

## What you can do

- [Check a drawing against a specification or spreadsheet](docs/sources.md) and read the source lines.
- [Ask for a change](docs/changes.md) and compare the two models before saving.
- [Inspect plans and sections](docs/drawings.md) from the same revision.
- [Review quantities and sample costs](docs/estimate.md) or [step through the programme](docs/programme.md).
- [Check a frame calculation](docs/analysis.md) or [try the two-storey office](docs/office.md).
- [Export a review package](docs/export.md) with the model and supporting files.

## A tour

<table>
  <tr>
    <td width="50%" valign="top"><img src="docs/images/sources.png" alt="Check the sources"><br><b>Check the sources.</b> Compare what the documents say, and read the lines.</td>
    <td width="50%" valign="top"><img src="docs/images/drawings.png" alt="Drawings"><br><b>Drawings.</b> Plans and sections, made from the same model.</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><img src="docs/images/estimate.png" alt="Quantities and cost"><br><b>Quantities and cost.</b> Every line can be traced back to the parts.</td>
    <td width="50%" valign="top"><img src="docs/images/programme.png" alt="Programme"><br><b>Programme.</b> Step through how it is built.</td>
  </tr>
</table>

Everything in the pictures is made up: people, companies, sites and prices.

## Status

In development. You can run the workspace locally. The warehouse and office are training examples. Their drawings, rates and programme assumptions are fictional. Use only test files.

## Start it

Use Ubuntu 24.04 with Python 3.12, Node.js 22.23 and npm, and a browser with WebGL 2. Install Node.js 22 from the official Node.js distribution if needed. Install the system tools once with `sudo apt-get install python3.12-venv poppler-utils fonts-urw-base35 tesseract-ocr tesseract-ocr-eng`. Poppler reads and renders PDFs, with the URW fonts for drawings that do not include their own. Tesseract reads scanned text.

From the folder that contains this README, run the following commands. The first installation downloads free packages. No account, API key or paid service is required.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
(cd ui && npx --yes pnpm@11.8.0 install --frozen-lockfile --ignore-scripts)
./run workspace
```

On this computer, open `http://127.0.0.1:7842/`. The first visit opens the warehouse. In **Project chat**, ask “How much slab concrete?” Expect 90 m³. Select **Add another bay** or type it. The preview shows 108 m³. Select **Discard** to keep the original. Stop the server with Ctrl+C.

The command builds the interface each time. For another port, use `./run workspace --port 7843` and change the port in the address too. See [settings](docs/settings.md) for storage and optional tools, [dependencies](LICENCES.md) for the full list and [contributing](CONTRIBUTING.md) for tests.

## Build it with us
Vouch is free and open source, and it is at an early stage. It gets better with help from estimators, quantity surveyors, engineers and drafters. **You do not need to write code.**

- **Tell us how you work.** [Share an idea](https://github.com/ihouissa/vouch/issues/new/choose), or talk about it in [Discussions](https://github.com/ihouissa/vouch/discussions).
- **Report what goes wrong.** A short [bug report](https://github.com/ihouissa/vouch/issues/new/choose) with a picture is a real help.
- **Improve the words.** Clearer guides and translations are as welcome as code.
- **Write code.** [CONTRIBUTING.md](CONTRIBUTING.md) shows how to set up, test and propose a change.

Good places to start:

- If you measure or price work: check a quantity by hand and tell us **where the result is wrong or unclear**.
- Make a small made-up drawing that Vouch cannot read yet, and add it as a test.
- Try the start steps on a Mac or on Windows. Only Ubuntu was tried.

New here, or not sure? Ask. Simple questions are welcome, and we follow a short [code of conduct](CODE_OF_CONDUCT.md).

## Limits

Chat recognises specific questions and edits. It can miss labels, scans and free text. The model reader supports a limited set of metric drawing conventions. It does not turn any set of PDFs into a complete building. Check every source, rate and missing item. An estimate is not a quote. Calculations and drawings are for review only. Obtain independent engineering approval before use.

Keep this app on your own computer. It has no user accounts or production access controls. Read [security](SECURITY.md) before loading any files.

## How it works

Vouch checks drawing labels and dimensions, creates a model and calculates the outputs from a saved revision. A preview only becomes a revision when you approve it. [See the steps](docs/how-it-works.md).

## All Hands Build

[All Hands Build](https://github.com/ihouissa/all-hands-build) is a family of six open-source apps for people who build things. They share one look, and each works alone.

<table>
  <tr>
    <td width="33%" align="center" valign="top"><img src="docs/brand/unclash.svg" width="56" height="56" alt=""><br><a href="https://github.com/ihouissa/unclash"><b>Unclash</b></a><br>Finds where the trades of a building clash, and helps you decide what to do</td>
    <td width="33%" align="center" valign="top"><img src="docs/brand/barrow.svg" width="56" height="56" alt=""><br><a href="https://github.com/ihouissa/barrow"><b>Barrow</b></a><br>Notes, issues, news and chat for a building site</td>
    <td width="33%" align="center" valign="top"><img src="docs/brand/yardwright.svg" width="56" height="56" alt=""><br><a href="https://github.com/ihouissa/yardwright"><b>Yardwright</b></a><br>Plans the work of a boatyard</td>
  </tr>
  <tr>
    <td width="33%" align="center" valign="top"><img src="docs/brand/vouch.svg" width="56" height="56" alt=""><br><b>Vouch</b><br>Shows what a building change does to drawings, quantities, cost and dates</td>
    <td width="33%" align="center" valign="top"><img src="docs/brand/sitehand.svg" width="56" height="56" alt=""><br><a href="https://github.com/ihouissa/sitehand"><b>Sitehand</b></a><br>From the first visit to the last payment, for small trade businesses</td>
    <td width="33%" align="center" valign="top"><img src="docs/brand/goodrepair.svg" width="56" height="56" alt=""><br><a href="https://github.com/ihouissa/goodrepair"><b>Goodrepair</b></a><br>Every room, its condition and its history, in one place</td>
  </tr>
</table>

## Contributing, licence and credits

See [how to contribute](CONTRIBUTING.md). Vouch has the [MIT licence](LICENSE). [Credits and third-party terms](LICENCES.md) cover the interface, fonts, icons, libraries and test examples.

Started by [Ibrahim Houissa](https://github.com/ihouissa). Everybody who helps is welcome.
