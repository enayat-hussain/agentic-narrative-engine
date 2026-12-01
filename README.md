# Agentic Narrative Engine

An interactive text adventure played by **two language models**: a Game Master that tells the story and a Player that makes every choice.

![UI Preview](https://img.shields.io/badge/UI-Modern%20Dark%20Sidebar-1e1e2e?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.8+-3776ab?style=flat-square&logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-2.3-black?style=flat-square&logo=flask&logoColor=white)

## How a game works

| | Game Master (GM) | Player |
|---|---|---|
| System prompt | `gm_prompt.txt` | `rp_prompt.txt` |
| History | its own | its own; it never sees the GM prompt |
| Receives | `Begin.`, then the chosen number | each GM message |
| Request | streamed, GM settings | not streamed, low temperature, small token limit |

1. The GM gets `Begin.` and writes the opening scene with numbered options.
2. The GM's message is added to the Player's history and the Player model is called.
3. The first standalone digit 1-5 in its reply is the choice. That digit is shown as the Player's message and sent to the GM. If the raw reply differs from the digit, the log records both.
4. If there is no such digit, the Player is asked again, up to 2 more times: *"Reply with only a single number 1-4, or 5 to finish."* If that fails too, or a model request fails, the run stops with an error in the UI and the log. No random or default choice is ever used.

**5 finishes the game.** `5` is sent to the GM, which gives its feedback (rule 9 of the prompt). The run is then complete and no further turn is played, so the GM cannot restart the game. Rule 9 also asks the GM to start again, so that one feedback reply may contain a new opening; it is logged as it is.

**The number of steps is a hard cap.** On the last step the GM gets the chosen number followed by the instruction in `final_step_prompt.txt`, so that it ends the story. This is the only instruction the app adds. A step is one Player choice; the opening scene is step 0.

## Features

* **Two independent models**: provider, model and API key for each, or one switch to use the GM's settings for the Player
* **Connection test** for both models, each on its own
* **Live streaming** of the Game Master's replies
* **Manual or automatic play**: take one step at a time, or auto-play whole games, with pause and resume
* **Several games in tabs**, each with its own settings and logs
* **Logs for comparing models**: a `.txt` and a `.json` file per game

### Supported AI Providers
* **OpenAI** (GPT)
* **Anthropic** (Claude)
* **Google** (Gemini)
* **DeepSeek**
* **Ollama** (local)
* **Groq**
* **LM Studio** (local)
* **Custom providers** (any OpenAI-compatible API)

## Quick Start

You need Python and **one** of these: [Ollama](https://ollama.com/download) with local models (free, no key), or an API key from a cloud provider.

### Installation

1. **Clone the repository**
   ```bash
   git clone https://github.com/enayat-hussain/agentic-narrative-engine.git
   cd agentic-narrative-engine
   ```

2. **Create a virtual environment and install the dependencies**
   ```bash
   python -m venv .venv
   source .venv/bin/activate        # macOS / Linux
   .venv\Scripts\activate           # Windows
   pip install -r requirements.txt
   ```
   On macOS use `python3` for the first command.

3. **For local models**, install Ollama and download the ones you want to use:
   ```bash
   ollama pull llama3.2
   ollama pull qwen2.5:1.5b
   ```

4. **For cloud models**, either paste the key into the app, or create your `.env` from the template and fill in the key(s) you need:
   ```bash
   cp .env.example .env             # Windows: copy .env.example .env
   ```

5. **Run the application**
   ```bash
   python app.py
   ```

6. **Open in the browser**
   * Navigate to [http://127.0.0.1:7860](http://127.0.0.1:7860)
   * Choose the Game Master model in the sidebar, and the Player model if it should differ
   * Add API keys if required
   * Click "Test connections", then "Start Game" or "Auto-play All Steps"

## Usage

### Setup on screen
1. **Game Master model**: provider, model (or type another name) and API key.
2. **Player model**: choose its provider, model and key, or tick "Use same settings as GM" (off by default) to use the Game Master's.
3. **Test connections** checks both models and reports each result.
4. **Steps** (1-20) and repetitions.

### Models that do not take a temperature
Newer Claude models reject `temperature` and `top_p`, so none is sent and the log says "set by the provider". Reasoning models (and these Claude models) get a token limit of at least 4096, because their thinking counts towards it.

### Settings in `.env`
These stay the same for every game until you change `.env` and restart the app, so model comparisons use identical settings. Each log header records the temperature, token limit and address used.

```env
AI_TEMPERATURE=0.7        # Game Master temperature
PLAYER_TEMPERATURE=0.2    # Player temperature
AI_MAX_TOKENS=1000        # Game Master token limit
# AI_TOP_P=0.9            # top-p of both models; see below
PLAYER_MAX_TOKENS=16      # Player token limit
DEFAULT_DELAY=3           # seconds between auto-play steps
# Only for a non-standard address; one variable per provider
# CUSTOM_API_URL=https://example.com/v1/chat/completions
# OLLAMA_API_URL=http://localhost:11434/v1/chat/completions
# LMSTUDIO_API_URL=http://localhost:1234/v1/chat/completions
```
**Top-p.** `AI_TOP_P` limits each reply to the most likely words (0.0-1.0). When set, it applies to the Game Master and the Player, except on the Game Master's final step and on Claude models, where it is not sent. When it is not set, Ollama uses 1.0 and cloud providers use their own default. To compare games, use the same value for all of them: add `AI_TOP_P=0.9` to `.env` to match runs made with 0.9. The `.json` log records the value; the `.txt` header does not.

`OPENAI_API_URL`, `ANTHROPIC_API_URL`, `GEMINI_API_URL`, `DEEPSEEK_API_URL` and `GROQ_API_URL` work the same way. The custom provider needs `CUSTOM_API_URL`. A series of several auto-play games gets a batch ID automatically.

### Controls
* **Start Game**: opening scene, then **Next Step** for each step. Every step calls the Player model.
* **Auto-play All Steps**: plays whole games on its own; repetitions add games. A failed game is reported and the series goes on with the next.
* **Pause / Resume Auto-play**
* **Reset This Game** and **New Game Tab**

Model settings changed between manual steps apply from the next step and are recorded in the logs. A running auto-play series keeps the settings it started with.

### Player call settings
| Variable | Default | Description |
|---|---|---|
| `PLAYER_TEMPERATURE` | `0.2` | Player temperature |
| `PLAYER_MAX_TOKENS` | `16` | Token limit for the Player's answer |
| `PLAYER_REASONING_MAX_TOKENS` | `2048` | Token limit for reasoning models |

Reasoning models are recognised by their name (see `is_reasoning_model` in `providers.py`). If a thinking model is not recognised and returns empty replies, raise `PLAYER_MAX_TOKENS`.

## API
`POST /api/start`, `/api/step`, `/api/autoplay` and `/api/test`:

```json
{
  "gm":     {"provider": "ollama", "model": "llama3.2", "api_url": "", "api_key": "", "temperature": 0.7},
  "player": {"same_as_gm": false, "provider": "ollama", "model": "llama3.1",
             "api_url": "", "api_key": "", "temperature": 0.2},
  "max_steps": 10, "session_id": "tab1", "batch_id": "exp1", "num_ctx": 16384
}
```
`"player": {"same_as_gm": true}` copies the GM settings. `/api/autoplay` also takes `runs`, `first_run`, `total_runs` and `delay`. Each request builds two separate clients. `/api/step` keeps the session's models if `gm` is left out. Related routes: `GET /api/options`, `GET /api/model-family?gm=&player=`.

## Session logs
Each game writes a `.txt` log and a `.json` log with the same name to `CHAT_LOG_DIR`. The `.txt` header and the JSON record the provider, model and temperature of both the GM and the Player; the JSON also holds model versions, token limits, context size, prompt hashes, git commit, final-step values and every turn with timing, finish reason and token counts where the provider returns them. Status is `running`, `completed`, `failed` or `abandoned`. Closing or refreshing the page marks its games `abandoned`; games cut off by a stopped server are marked when it next starts. Failed logs are kept. API keys are redacted.

## Ollama and context size
Ollama is called on its native `/api/chat`, because the `/v1` endpoint ignores `num_ctx`. `OLLAMA_NUM_CTX` (default 16384) applies to GM and Player. A warning is logged when a prompt uses 80% or more of the context. If the GM and the Player are different local models, Ollama may reload them on every turn.

| Variable | Default | Description |
|---|---|---|
| `OLLAMA_NUM_CTX` | `16384` | Context window for Ollama requests |
| `CHAT_LOG_DIR` | `chat_logs` | Log folder |
| `FINAL_STEP_PROMPT_FILE` | `final_step_prompt.txt` | Instruction for the last step |
| `MAX_RUNS` | `1000` | Most games in one browser batch |
| `SERVER_DEBUG` | `true` | Set to `false` for long batches, so editing a file does not restart the server |

## Tests
```bash
python -m unittest discover -s tests -t .
```
No real API is called.

## Project Structure

```
agentic-narrative-engine/
├── app.py                # Main Flask application
├── chatbot.py            # Universal AI client with auto-detection of LLMs
├── game_logic.py         # The two-model game loop and the .txt log
├── config.py             # Configuration settings (paths, constants, defaults)
├── providers.py          # Provider settings, model families, reasoning models
├── player.py             # The Player model
├── sessions.py           # Builds game sessions from web requests
├── session_log.py        # JSON session log and secret redaction
├── final_step_prompt.txt # The one instruction the app sends: end the story
├── tests/                # unittest suite
│
├── templates/            # HTML templates
│   └── index.html        # Main UI template
│
├── static/               # Static assets
│   ├── css/
│   │   └── style.css     # UI styling (dark sidebar, light chat)
│   └── js/
│       └── app.js        # Frontend JavaScript (streaming, interactions)
│
├── requirements.txt      # Python dependencies
├── .env.example          # Template for your .env (copy it; never commit .env)
│
├── gm_prompt.txt         # System prompt of the Game Master
├── rp_prompt.txt         # System prompt of the Player
│
├── chat_logs/            # Game logs (.txt and .json)
│
├── LICENSE               # MIT License
└── README.md             # Project documentation
```

## Configuration

### Default Provider URLs and Models

| Provider | Default URL | Default Model | API Key Required |
|----------|-------------|---------------|------------------|
| **OpenAI (GPT)** | `https://api.openai.com/v1/chat/completions` | `gpt-4o-mini` | Yes |
| **Anthropic (Claude)** | `https://api.anthropic.com/v1/messages` | `claude-haiku-5-5` | Yes |
| **Google (Gemini)** | `https://generativelanguage.googleapis.com/v1beta/openai/chat/completions` | `gemini-2.5-flash` | Yes |
| **DeepSeek** | `https://api.deepseek.com/chat/completions` | `deepseek-chat` | Yes |
| **Ollama (Local)** (default) | `http://localhost:11434/v1/chat/completions` | `llama3.2` | No |
| **Groq** | `https://api.groq.com/openai/v1/chat/completions` | `llama-3.1-8b-instant` | Yes |
| **LM Studio** | `http://localhost:1234/v1/chat/completions` | `local-model` | No |

### Environment Variables

| Variable            | Default          | Description                                                   |
|---------------------|------------------|---------------------------------------------------------------|
| `API_KEY`           | —                | Generic API key fallback                                      |
| `OPENAI_API_KEY`    | —                | OpenAI API key                                                |
| `ANTHROPIC_API_KEY` | —                | Anthropic API key                                             |
| `GROQ_API_KEY`      | —                | Groq API key                                                  |
| `SERVER_HOST`       | `localhost`      | Flask server host                                             |
| `SERVER_PORT`       | `7860`           | Flask server port                                             |
| `DEFAULT_MAX_STEPS` | `10`             | Default number of game steps                                  |
| `OLLAMA_MODELS`     | *(empty)*        | Comma-separated list returned by `/api/ollama/models` (the web UI does not call it) |
| `PROMPTS_DIR`       | `.`              | Directory containing prompt files                             |
| `GM_PROMPT_FILE`    | `gm_prompt.txt`  | Filename for Game Master prompt                               |
| `PLAYER_PROMPT_FILE`| `rp_prompt.txt`  | Filename for Player prompt                                    |
| `AI_TEMPERATURE`    | `0.7`            | Default GM temperature (0.0–2.0)                              |
| `AI_MAX_TOKENS`     | `1000`           | Maximum tokens per GM response                                |
| `AI_TOP_P`          | *(not set)*      | Top-p of both models (0.0–1.0)                                |

### Custom Prompts

The Game Master and Player prompts are loaded from files in the project root at startup. Edit them to change the tone, setting, or rules of the adventure:

* `gm_prompt.txt`: system prompt of the Game Master
* `rp_prompt.txt`: system prompt of the Player, used for every choice in manual and auto-play

Both files are read as UTF-8.

You can change the file locations via `.env`:
```env
PROMPTS_DIR=.
GM_PROMPT_FILE=gm_prompt.txt
PLAYER_PROMPT_FILE=rp_prompt.txt
```

If a file is missing or empty the app falls back to built-in default prompts automatically.

## Local AI Setup

### Ollama (Recommended)
```bash
# Install and setup
curl -fsSL https://ollama.ai/install.sh | sh
ollama pull llama3.1
ollama serve
```
- URL: `http://localhost:11434/v1/chat/completions`
- No API key required
- To use a model that is not in the dropdown, type its name under "Other model"

### LM Studio
1. Download LM Studio from their website
2. Load your preferred model
3. Start the local server
- URL: `http://localhost:1234/v1/chat/completions`
- No API key required

## Troubleshooting

### Common Issues

**Connection Errors**
* Verify API key is correct
* Check if local servers are running (`ollama serve`)
* Try a different provider

**Prompts not loading / falling back to defaults**
* Check that `gm_prompt.txt` and `rp_prompt.txt` exist in the project root
* Or set `PROMPTS_DIR`, `GM_PROMPT_FILE`, `PLAYER_PROMPT_FILE` in `.env`
* Restart the server after any `.env` changes

**"The Player model gave no number 1-5"**
* The log shows the raw replies. Use a model that follows short instructions, or raise `PLAYER_MAX_TOKENS` for a thinking model

**429 Too Many Requests (Google Gemini)**
* Free tier has low rate limits — wait a moment and retry
* Switch to Groq for a free, higher-rate alternative

**Provider Issues**
* Try switching providers via the sidebar dropdown
* Test different models for your provider
* Check API rate limits and billing status

### Provider-Specific Support

**OpenAI**: Check API billing and rate limits  
**Anthropic**: Verify API key and model access  
**Google Gemini**: Get API key from Google AI Studio (https://aistudio.google.com)  
**DeepSeek**: Get API key from DeepSeek platform (https://platform.deepseek.com)  
**Ollama**: Ensure `ollama serve` is running  
**Groq**: Check free tier limits (free tier available at console.groq.com)

## Requirements

* Python 3.8+
* AI provider access (local server OR cloud API key)
* Modern web browser

## Contributing

Areas for improvement:
* Additional AI provider support
* Enhanced prompt templates
* UI/UX improvements

1. Fork the repository
2. Create a feature branch
3. Test thoroughly with multiple providers
4. Submit a pull request

---

*Built with Flask - Supporting 8+ AI providers!*
