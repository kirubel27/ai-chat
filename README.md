# AI Chat

A private chat page for your own computer, in the style of ChatGPT, whose model can use the terminal.
The model runs on a [molab](https://molab.marimo.io) GPU notebook. The page only listens on 127.0.0.1.

## What it does

- Streams answers, keeps every chat, and sums up older messages when a chat gets long.
- Runs terminal commands. It asks before each one, unless you turn that off for a chat.
- Has up to two terminals of your own in each chat, beside the messages or pinned to the left.
- Remembers lasting facts and follows your own instructions in every chat. You can read and edit both.
- Recovers by itself: if the internet drops or the GPU stops, the answer waits and then continues.
  It starts the GPU again by itself at most 3 times an hour.

## Folders

| Folder | What is in it |
|---|---|
| `app/` | The page and its server. Plain Python and JavaScript, nothing to install |
| `gpu/` | Turns the GPU on and off, loads the model there, and the relay that connects to it |
| `launchd/` | Keeps the app and the relay running on a Mac |
| `tests/` | `tests/run.sh` tests everything against a stand-in model |

## Set up on a Mac

You need Python 3.11 or newer, Google Chrome, a molab account with GPU access, and a `molab` command-line tool
installed with `uv` as `molab-cli`. That tool is a separate project and is not included here.

1. Copy the files:
   ```sh
   cp -r app ~/ai-chat && mkdir -p ~/molab && cp gpu/* ~/molab/
   ```
2. Sign in with `molab login`, create a notebook with a GPU, and save its id:
   ```sh
   echo nb_YOUR_NOTEBOOK_ID > ~/molab/notebook
   ```
3. Start both parts, now and after every restart. If your `python3` is somewhere else, change its path in
   `launchd/local.ai-chat.plist` first.
   ```sh
   for p in local.ai-chat local.molab-relay; do
     sed "s#HOME_FOLDER#$HOME#g" launchd/$p.plist > ~/Library/LaunchAgents/$p.plist
     launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/$p.plist
   done
   ```
4. Open it with `~/ai-chat/open`. The GPU starts when you send your first message. Loading takes about 5 minutes.

## Before you use it

- **The model can change and delete files on your computer.** Keep "ask before each command" on unless you trust the task.
- The model that is set up here has had most of its refusals removed. To use another one, change `MODELS` in
  `gpu/setup_llama.py` and in `app/server.py`.
- Read [molab's restrictions](https://molab.marimo.io/pages/molab/restrictions) and ask molab before you run a model this way.
  Notebooks can be stopped without warning, and accounts can be banned.

## Other people's work in here

`app/web/lib/` holds [highlight.js](https://github.com/highlightjs/highlight.js) (BSD-3-Clause),
[marked](https://github.com/markedjs/marked) (MIT), [DOMPurify](https://github.com/cure53/DOMPurify) (Apache-2.0 or MPL-2.0)
and [xterm.js](https://github.com/xtermjs/xterm.js) (MIT).
