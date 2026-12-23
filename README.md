# Tiger Mom

A Mac app that watches what you do and has opinions about it.

She lives in your menu bar, notices when you drift off, blocks the sites you ask her to, and greets you each morning
with how yesterday went. Real work earns XP, levels and guilt-free breaks. Everything runs on your Mac.

## Install

You need a Mac with macOS 13 or newer. Open **Terminal** (press ⌘ Space, type "terminal"), paste this and press Return:

```bash
curl -fsSL https://raw.githubusercontent.com/ameyatanikella/tiger-mom/main/install.sh | bash
```

It takes about a minute and needs no password. A settings page then opens in your browser. She does nothing until
you've filled it in.

Run the same line again to update. Your settings and history are kept.

### Her brain (optional)

Her lines are written by a small AI model, `qwen3.5:4b-q4_K_M`, that runs on your Mac through
[Ollama](https://ollama.com/download). Install Ollama, open it once, then press **Download it** in the settings.

- It's a 3.3 GB download and uses about 3.4 GB of memory while it's thinking. It leaves memory two minutes after
  its last answer.
- 16 GB of memory is comfortable. On 8 GB, try it and switch to **No AI** if your Mac gets slow.
- With **No AI** she still tracks, blocks, nags and gives you quests. Her lines are built in, and she only acts on the
  sites and apps you listed.

## What she does

- **Warns or blocks.** Warn mode gives you two minutes, then starts talking. Block mode swaps the page for a "No." page
  and quits blocked apps. You get 30 minutes of breaks a day.
- **Judges the rest.** For pages you didn't list, the AI decides if they're work, neutral or a waste. If it isn't sure, it stays quiet.
- **Counts focus.** Time in work apps and on work sites counts toward your daily goal. Long unbroken stretches earn more.
- **Morning briefing.** Yesterday's numbers, three things to do today, and what's weak in your resume if you gave her one.
- **Quests, levels, rewards.** Three quests a day, built from your own habits and calendar.
- **Leaves when asked.** Menu bar → **Quit completely** stops everything. Do that before a proctored exam.

She works with Chrome, Safari, Arc, Brave and Edge. Firefox isn't supported: it doesn't let other apps see its tabs.

## Privacy

- She sees the name of the app in front, and the address and title of your browser's current tab. She can't see your
  screen, what you type, or your files, apart from a resume you choose to give her.
- Nothing is sent to us or anyone else. There is no account, no analytics and no server.
- She goes online only to fetch your calendar, if you connect one. Ollama goes online to download the model.
- Your history is in `~/.tiger-mom`, readable only by your user account. Delete that folder and it's gone.

## Remove

```bash
bash ~/.tiger-mom/uninstall.sh
```

Add `--all` to delete your history too.

## More settings

The settings page covers the basics. Everything else is in `~/.tiger-mom/config.json`: copy a line from `DEFAULTS` near
the top of `tigermom.py` and change it. She picks up changes within a few seconds.

- **Deadlines:** copy `~/.tiger-mom/deadlines.example.json` to `deadlines.json` in the same folder and edit it. She'll put a step on
  your list each day.
- **People to be compared with:** put PDF or text profiles in `~/.tiger-mom/benchmarks`.
- **Notes about you:** write them in `~/.tiger-mom/about_me.md`.
- **From the terminal:** `~/.local/bin/tiger-mom --help`.
- **Instagram without Reels:** download this repository, then in Chrome open `chrome://extensions`, turn on Developer mode, choose
  **Load unpacked** and pick the `extension` folder.

## If something's wrong

- **She doesn't react to websites.** Open System Settings → Privacy & Security → Automation and allow Python to control your browser.
- **She's gone from the menu bar.** Open **Open Tiger Mom** from Spotlight. On a Mac with a notch, the icon can hide behind it when the menu bar is full.
- **Anything else.** `~/.local/bin/tiger-mom check` shows what she sees. The log is `~/.tiger-mom/tigermom.log`.

## Work on it

It's one Python file, `tigermom.py`, plus the settings page, `setup.html`.

```bash
~/.tiger-mom/venv/bin/python -m unittest discover tests
```

## Licence

[MITNC-1.0](LICENSE): the MIT No Claude licence. This allows MIT-style permissions to copy, modify, merge, publish, distribute, sublicense, and sell software, research, prose, benchmarks, and other work, while explicitly excluding Anthropic, PBC (its affiliates, personnel acting on its behalf, crawlers, training/evaluation pipelines, products, and internal research models) from any rights whatsoever and reserving all text-and-data-mining rights (including under EU DSM Directive Art. 4(3)).
