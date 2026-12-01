"""Flask-based RPG Chatbot Application"""
import atexit
import json
import time
from contextlib import closing
from datetime import datetime
import requests as http_requests
from flask import Flask, render_template, request, jsonify, Response, stream_with_context
from config import Config
from game_logic import ConversationFormatter
from prompts import PromptManager
from providers import PROVIDERS, get_provider_config, same_family_warning
from session_log import Redactor, close_unfinished
from sessions import MAX_STEPS, create_game, gm_settings, number, player_settings

app = Flask(__name__)

# Store game states per session (in production, use proper session management)
game_sessions = {}

STEP_WAIT = 300  # seconds to wait for an interrupted request of the same session to end


@app.route('/api/ollama/models')
def get_ollama_models():
    """Return installed Ollama models, with .env override support"""
    if Config.OLLAMA_MODELS:
        models = [m.strip() for m in Config.OLLAMA_MODELS.split(',') if m.strip()]
        return jsonify({'models': models, 'default_model': models[0] if models else ''})
    try:
        resp = http_requests.get('http://localhost:11434/api/tags', timeout=3)
        resp.raise_for_status()
        data = resp.json()
        models = [m['name'] for m in data.get('models', [])]
        return jsonify({'models': models, 'default_model': models[0] if models else ''})
    except Exception as e:
        return jsonify({'models': [], 'default_model': '', 'error': str(e)})


@app.route('/')
def index():
    """Serve the main page"""
    return render_template('index.html', providers=PROVIDERS)


@app.route('/api/provider/<provider_name>')
def get_provider(provider_name):
    """Get provider configuration"""
    return jsonify(get_provider_config(provider_name))


@app.route('/api/options')
def get_options():
    """Settings from .env that the page needs or may show"""
    return jsonify({
        'delay': Config.DEFAULT_DELAY,
        'gm_temperature': Config.get_ai_settings().get('temperature'),
        'player_temperature': Config.PLAYER_TEMPERATURE,
    })


@app.route('/api/model-family')
def model_family_warning():
    """Warning (or null) when the player model is from the GM model's family"""
    return jsonify({'warning': same_family_warning(request.args.get('gm', ''),
                                                   request.args.get('player', ''))})


def sse(payload):
    return f"data: {json.dumps(payload)}\n\n"


def stream(generator):
    return Response(stream_with_context(generator), mimetype='text/event-stream')


def read_models(data):
    """The `gm` and `player` objects of a request. Raises ValueError for the user."""
    gm = gm_settings(data.get('gm'), data.get('num_ctx'))
    return gm, player_settings(data.get('player'), gm, data.get('num_ctx'))


def read_steps(data, default):
    return number(data.get('max_steps'), 'Steps', 1, MAX_STEPS, default=default)


@app.route('/api/test', methods=['POST'])
def test_connections():
    """Test the Game Master client and the Player client, each on its own"""
    data = request.json
    try:
        gm, player = read_models(data)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    results = {}
    for name, settings in (('gm', gm), ('player', player)):
        redactor = Redactor([settings.api_key])
        result = settings.client().test_connection()
        results[name] = {
            'connected': result['connected'],
            'status': result['status'],
            'model': settings.model,
            'error': redactor.error(result.get('error', '')),
        }
    return jsonify(results)


@atexit.register
def abandon_all():
    """On a normal server stop, record unfinished games as abandoned."""
    for game in list(game_sessions.values()):
        game.abandon()


def replace_session(session_id, game):
    old = game_sessions.get(session_id)
    if old:
        old.abandon()
    game_sessions[session_id] = game


def start_events(game, extra):
    """Chunks of the opening scene. Returns False if it failed."""
    with closing(game.start_game_streaming()) as parts:
        for success, conversation, response in parts:
            if not success:
                yield sse({'type': 'error', 'message': response, **extra,
                           'failed': game.status == 'failed'})
                return False
            yield sse({'type': 'chunk', 'content': response, **extra,
                       'conversation': ConversationFormatter.to_gradio_format(conversation)})
    return True


def step_events(game, max_steps, extra):
    """Chunks of one step. Returns False if it failed."""
    with closing(game.take_step_streaming(max_steps=max_steps)) as parts:
        for success, conversation, choice, response in parts:
            if not success:
                yield sse({'type': 'error', 'message': response, **extra,
                           'failed': game.status == 'failed'})
                return False
            yield sse({'type': 'chunk', 'content': response, 'choice': choice, **extra,
                       'conversation': ConversationFormatter.to_gradio_format(conversation)})
    return True


@app.route('/api/start', methods=['POST'])
def start_game():
    """Start a new game and stream the initial response"""
    data = request.json
    session_id = data.get('session_id', 'default')
    try:
        gm, player = read_models(data)
        steps = read_steps(data, Config.DEFAULT_MAX_STEPS)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    def generate():
        try:
            game = create_game(gm, player, steps, data.get('batch_id') or None,
                               client_session_id=session_id)
            replace_session(session_id, game)
            with game.lock:
                if not (yield from start_events(game, {})):
                    return
            yield sse({'type': 'done', 'step': game.step_count})

        except Exception as e:
            yield sse({'type': 'error', 'message': str(e)})

    return stream(generate())


@app.route('/api/step', methods=['POST'])
def next_step():
    """Take the next step: the Player LLM chooses and the GM LLM answers.

    `gm` and `player` apply from this step on; a change is recorded in the logs.
    Without them the models of the session are kept."""
    data = request.json
    session_id = data.get('session_id', 'default')

    game = game_sessions.get(session_id)
    if not game:
        return jsonify({'error': 'No active game. Start a new game first.'}), 400

    try:
        max_steps = read_steps(data, game.max_steps)
        if game.status == 'failed':
            raise ValueError(f'This run failed. {game.failure_reason} Reset to start a new one.')
        if game.ended:
            raise ValueError('The Player finished the game with 5. Reset to start a new one.')
        models = read_models(data) if data.get('gm') else None
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    def generate():
        if not game.lock.acquire(timeout=STEP_WAIT):
            yield sse({'type': 'error', 'message': 'The previous step is still running.'})
            return
        try:
            if models:
                game.use_clients(models[0].client(), models[1].client())
            if (yield from step_events(game, max_steps, {})):
                yield sse({'type': 'done', 'step': game.step_count,
                           'complete': game.complete, 'ended': game.ended})

        except Exception as e:
            yield sse({'type': 'error', 'message': str(e)})
        finally:
            game.lock.release()

    return stream(generate())


@app.route('/api/autoplay', methods=['POST'])
def autoplay():
    """Auto-play `runs` games starting at number `first_run`.
    Each game is a new session with its own log. A failed game is reported
    and the series goes on with the next one."""
    data = request.json
    delay = data.get('delay', Config.DEFAULT_DELAY)
    session_id = data.get('session_id', 'default')
    try:
        gm, player = read_models(data)
        max_steps = read_steps(data, 5)
        first_run = number(data.get('first_run'), 'first_run', 1, Config.MAX_RUNS, default=1)
        runs = number(data.get('runs'), 'Runs', 1, Config.MAX_RUNS, default=1)
        last_run = first_run + runs - 1
        total_runs = max(last_run, number(data.get('total_runs'), 'total_runs', 1,
                                          Config.MAX_RUNS, default=last_run))
        if total_runs > Config.MAX_RUNS:
            raise ValueError(f'A batch can have at most {Config.MAX_RUNS} games')
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    batch_id = data.get('batch_id') or None
    if not batch_id and total_runs > 1:
        batch_id = 'batch-' + datetime.now().strftime('%Y%m%d-%H%M%S')

    def play_one_game(run_no):
        """Plays one complete game. Returns False if an error stopped it."""
        game = create_game(gm, player, max_steps, batch_id, client_session_id=session_id,
                           run_number=run_no, total_runs=total_runs)      # fresh game = reset
        replace_session(session_id, game)
        extra = {'run': run_no}

        with game.lock:
            yield sse({'type': 'run_start', 'run': run_no, 'total_runs': total_runs,
                       'batch_id': batch_id, 'warnings': game.log.data['warnings']})
            yield sse({'type': 'status', 'message': 'Starting adventure...', 'run': run_no})

            if not (yield from start_events(game, extra)):
                return False

            yield sse({'type': 'step_done', 'step': 0, 'run': run_no})

            if delay > 0:
                time.sleep(delay)

            while not game.complete:
                yield sse({'type': 'status', 'message': f'Step {game.step_count + 1}/{max_steps}...',
                           'run': run_no})

                if not (yield from step_events(game, max_steps, extra)):
                    return False

                yield sse({'type': 'step_done', 'step': game.step_count, 'run': run_no})

                if game.complete:
                    break
                if delay > 0:
                    time.sleep(delay)

        yield sse({'type': 'run_complete', 'run': run_no, 'total_runs': total_runs,
                   'step': game.step_count, 'ended': game.ended})
        return True

    def generate():
        try:
            failed = 0
            for run_no in range(first_run, last_run + 1):
                if not (yield from play_one_game(run_no)):
                    failed += 1
                    yield sse({'type': 'run_failed', 'run': run_no, 'total_runs': total_runs})
                if run_no < last_run and delay > 0:
                    time.sleep(delay)
            yield sse({'type': 'complete', 'step': max_steps, 'runs': last_run - first_run + 1,
                       'failed': failed})
        except Exception as e:
            yield sse({'type': 'error', 'message': str(e)})

    return stream(generate())


@app.route('/api/reset', methods=['POST'])
def reset_game():
    """Reset the game"""
    data = request.json
    session_id = data.get('session_id', 'default')

    game = game_sessions.pop(session_id, None)
    if game:
        game.abandon()

    return jsonify({'status': 'reset'})


if __name__ == '__main__':
    print("Starting Flask RPG Chatbot...")
    # Stop here, naming the file, if a prompt is missing or empty
    PromptManager.load_all_prompts()
    PromptManager.load_final_step_prompt()
    print(f"Prompts: {Config.PROMPTS_DIR}")
    close_unfinished(Config.CHAT_LOG_DIR)   # e.g. after the server was killed
    print(f"Server running at http://{Config.SERVER_HOST}:{Config.SERVER_PORT}")
    app.run(
        host=Config.SERVER_HOST,
        port=Config.SERVER_PORT,
        debug=Config.SERVER_DEBUG,
        threaded=True
    )
