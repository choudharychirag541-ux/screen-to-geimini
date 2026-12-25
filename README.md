# SnipAI v3.3

A fast, Matte Obsidian desktop screen-snip AI assistant built with PyQt6 and the Google Gemini API. Press **Shift twice** anywhere on your screen, drag to capture a region, and get instant multi-turn visual answers with inline Gemini-style code cards.

## Features
- **Double-Shift Global Hotkey:** Trigger a screen snip from any window using `pynput`.
- **Multi-turn Live Chat Thread:** Ask follow-up questions in the same window without losing context (in-session only; no history is saved to disk).
- **Gemini-Style Inline Code Cards:** Automatically renders code blocks inside dark rounded cards with language headers and clickable **SVG Download** and **Copy** icons (`snipai://` URL actions).
- **Matte Obsidian UI:** Frameless, translucent dark theme with rounded pill buttons, a custom vector send button, and a pin-on-top toggle.
- **Quick Action Chips:** One-click `Explain`, `Solve`, `Extract Text`, and `Translate` buttons.
- **Single-Instance & Startup Ready:** Uses `QLockFile` to prevent duplicate instances and includes an optional Windows startup shortcut toggle in Settings.

## Requirements
- Python 3.10+
- Windows (recommended for startup shortcut & `pythonw` background mode)
- A Google Gemini API key

## Setup & Run

1. Clone the repository:
   ```bash
   git clone [https://github.com/choudharychirag541-ux/screen-to-geimini.git](https://github.com/choudharychirag541-ux/screen-to-geimini.git)
   cd screen-to-geimini
   ```

2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

3. Run the app:
   ```bash
   python app.py
   ```
   *(Or run silently in the background with `pythonw app.py`)*

4. Right-click the **SnipAI** system tray icon → **Settings…** to add your Gemini API key and choose your preferred model (saved locally in `~/.snipai/config.json`).

## Usage
- **Double-tap `Shift`** — Open the snip overlay and drag to select an area.
- **`Esc`** — Cancel snip / close the result window.
- **`Ctrl + R`** — Start a new snip.
- **Click card icons** — Copy or download any code/text block directly from its top-right header.

## Configuration
Settings are stored locally at `~/.snipai/config.json` and are never uploaded or shared.