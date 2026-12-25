# Bina: a local voice AI assistant

Bina runs entirely on your own PC. The language model runs through [Ollama](https://ollama.com/), speech is synthesized locally, and history and memory live in plain files next to the program. It has a chat-style desktop window, document and spreadsheet loading, a personal memory, and safe read-only tools.

> Bina speaks Russian; the interface and commands are in Russian too. The full documentation is in Russian: [README.md](README.md). This file is a shorter English guide.

## Features

- **Local by default.** The model, voice, archive and memory stay on your machine. The internet is used only to download models for the `/поиск` (web search) command and for multi-step tasks that need the web.
- **Multi-step tasks** (`/задача`): sorts folders, researches a topic, turns PDFs into an Excel table, explains why the PC is slow. Shows every step, moves, trashes or closes things only after your "да"; `/журнал` lists changes, `/отмени` reverts file moves and trashing.
- **Desktop window** with a sidebar of past chats, streaming replies, code highlighting and light/dark themes.
- **Russian voice** (Silero); separate models for conversation and for code.
- **Personalization without editing code:** assistant name, how to address you, facts about you, your own character prompt.
- **Memory:** saved facts, a conversation archive with search, the topic of the previous chat in the greeting.
- **Self-learning:** Bina notices what you say about yourself and how you want her to talk to you, saves it to `memory.txt` and follows it from the next reply. Each change is shown in the chat with a one-command undo (`/забудь N`); toggle with `/обучение вкл|выкл`.
- **Bina.exe:** double-click `build_exe.bat` (internet and Python 3.12 needed once) to build a standalone program in `BinaApp` with a desktop shortcut; your history and settings are copied over. Ollama is still installed separately.
- **Start with Windows:** a checkbox in Settings (or `/автозапуск вкл|выкл`), no admin rights; runs without a console window, opens the window at once and waits for Ollama in the background, logs to `bina.log`, and never starts twice.
- **Data safety:** atomic writes and a daily copy in `backups` (seven days); deleted chats and facts are erased from the copies too. The local server answers only Bina's own window.
- **Files:** txt, md, docx, text-based pdf (ask questions about the content) and csv, xlsx (exact table search without the model).
- **Two audio outputs:** for example, the startup greeting on a speaker and the conversation on headphones.
- **Read-only tools** (`/система`, `/папки`, `/файлы`).

## Requirements

- Windows 11 (other systems were not tested), Python 3.12 recommended (3.12 and 3.13 tested).
- [Ollama](https://ollama.com/download) running locally.
- An NVIDIA GPU with 8 GB or more is recommended for 7-8B models (16 GB for 12-14B models). CPU-only works but is slow.
- About 15 GB of free disk space.

## Installation

**Ready-made program (no Python needed):** install Ollama, run `ollama pull qwen3:8b`, download `Bina-windows.zip` from **Releases**, unpack it to a normal folder and start `Bina.exe`. The program is unsigned, so Windows may show a warning.

**From source:**

1. Install Python 3.12 and Ollama.
2. Pull models:
   ```powershell
   ollama pull qwen2.5:7b-instruct     # main model
   ollama pull qwen2.5-coder:7b        # code mode (/coder)
   ```
   You can pick any other Ollama models later in **Settings** (one for conversation and one for code).
3. Install dependencies:
   ```powershell
   py -3.12 -m pip install -r requirements.txt
   ```
4. Run `start_bina.bat` (or `py -3.12 bina.py`). The Silero voice is downloaded on the first run.

If `pywebview` is missing, the interface opens in your browser instead of a separate window.

## Usage

- **Settings (⚙):** voice, models, audio devices, personalization.
- **Attach a file** with the paperclip or by dragging it into the window.
- Type `/помощь` to see all commands.

| Command | Description |
|---|---|
| `/поиск <query>` | web search, answer from the results |
| `/вспомни <topic>` | use memory, profile and archive |
| `/история [N]`, `/найди <word>` | show or search the archive |
| `/память`, `/запомни <text>`, `/забудь <n>` | manage saved facts |
| `/обучение вкл\|выкл` | self-learning on/off |
| `/автозапуск вкл\|выкл` | start with Windows on/off |
| `/забудь последние <N>`, `/очистить история`, `/подтверди` | delete archive entries (with confirmation) |
| `/тема` | suggest a conversation topic |
| `/новый` | new chat |
| `/голос <name>` | choose a voice (aidar, baya, kseniya, xenia, eugene) |
| `/coder`, `/бина` | code mode and normal mode |
| `/таблица`, `/ищи <value>`, `/ищи Column: value`, `/закрыть` | work with an attached table or file |
| `/система`, `/папки`, `/файлы <name>` | read-only tools |

## Personalization

Open **Settings → Personalization** or edit `personalization.json` (see `personalization.example.json`): assistant name, how to address you, facts about you (one per line), and an optional custom character. Rules about answer format and safety are kept whatever character you choose.

## Privacy and security

- Conversations, memory, profile and settings are stored as **plain text** next to the program. These files are listed in `.gitignore` so they are not published by accident.
- The only network traffic: model downloads (Ollama, `torch.hub` for Silero) and web search (`/поиск`, multi-step tasks) through the `ddgs` library, including opening the pages it finds.
- The web server listens on `127.0.0.1` only.
- Tools are **read-only** and pass through a permission dispatcher (`bts_dispatcher.py`, `bts_permissions.json`); file search is limited to the folders in `bina_tools_roots.txt`.
- Small models can be misled by text inside loaded documents or web results. Do not load untrusted files.

## Troubleshooting

| Symptom | What to do |
|---|---|
| No answer or "model error" | Is Ollama running (`ollama list`)? Is the selected model pulled? |
| Very slow answers | `ollama ps` should show `100% GPU`; otherwise the model does not fit in VRAM |
| No sound | Check the output device in Settings and use the "Проверить" (test) button |
| `.xlsx` / `.pdf` fail | `pip install openpyxl pypdf` |

## Development

```powershell
py -3.12 -m unittest discover -s tests -v
```

The tests need neither Ollama nor a GPU.

## Backstory

Bina ships with a neutral backstory (`story_bina.json`). On first launch she offers to let you write your own; you can change it later in Settings. Yours is stored in `story.json` in the data folder and is excluded from Git.

## License and notes

- The code is under the [MIT License](LICENSE). It does not cover third-party parts, see [THIRD_PARTY.md](THIRD_PARTY.md).
- The Silero voice is CC-NC-BY: non-commercial use only, with attribution.
- The components used (Ollama, the models, Silero and the libraries in `requirements.txt`) have their own licenses; check their terms, especially for commercial use.
- Bina is generated by a language model and can be wrong; verify anything important.
