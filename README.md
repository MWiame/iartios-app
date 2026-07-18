# iArtios Desk

An intelligent desktop assistant for macOS, built with Python and PyQt6.

iArtios turns natural-language requests into helpful desktop actions: it can chat, open apps and websites, create files and folders, draft documents, and assist with on-screen tasks—all from one animated desktop interface.

> The human stays in control: sensitive or irreversible actions should always be reviewed before they are confirmed.

## Highlights

- Modern PyQt6 interface with light and dark themes
- Text chat, voice dictation, and a floating mini-assistant
- Natural-language desktop actions: open apps, websites, files, and folders
- File and folder creation, search, and document workflows
- AI-powered chat with local Ollama and optional cloud providers
- Optional visual assistance for understanding what is on screen
- Touchless interaction and macOS-native integrations
- Conversation history and animated Lottie-based UI details

## Tech Stack

- Python 3
- PyQt6
- Ollama
- Groq API and Google Gemini API (optional)
- SpeechRecognition and sounddevice
- PyAutoGUI
- Apple Vision and AVFoundation frameworks

## Getting Started

### 1. Clone the repository

```bash
git clone https://github.com/your-username/iartios-desk.git
cd iartios-desk
```

### 2. Create and activate a virtual environment

```bash
python3 -m venv venv
source venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure optional AI services

Create a `.env` file in the project root if you want to use cloud chat, document generation, or visual assistance:

```env
GROQ_API_KEY=your_groq_api_key
GOOGLE_API_KEY=your_google_api_key
```

You can also customize the selected models:

```env
IARTIOS_CHAT_MODEL=llama-3.1-8b-instant
GEMINI_CHAT_MODEL=gemini-2.0-flash
```

For local AI, install and run [Ollama](https://ollama.com/), then download the default model:

```bash
ollama pull llama3.2:3b
```

### 5. Run the app

```bash
python3 main.py
```

## macOS Permissions

Some features require macOS permissions. When prompted, allow access to:

- **Microphone** for voice dictation
- **Camera** for touchless hand interaction
- **Screen Recording** for on-screen visual assistance
- **Accessibility** when controlling other applications

## Project Structure

```text
.
├── main.py             # PyQt6 application and interface
├── agent.py            # Assistant logic and desktop tools
├── vision_agent.py     # On-screen visual assistance
├── touchless.py        # Touchless interaction support
├── requirements.txt    # Python dependencies
├── assets/             # Fonts and visual assets
└── *.json / *.mp3      # Lottie animations and UI sounds
```

## Status

This is an actively evolving personal project. The current version is designed primarily for macOS.

## License

No license has been added yet. All rights reserved unless stated otherwise.
