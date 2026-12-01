// Agentic Narrative Engine - Flask Frontend JavaScript
//
// "+ New Game" adds a new tab INSIDE the page. Every tab is its own game with its own
// session id, chat, settings and buttons state, so several games can run at the same time.
// With only one tab the tab bar stays hidden.

const MAX_TABS = 6; // browsers allow about 6 parallel connections per server
const DEFAULT_STATUS = 'Choose a provider and model, then start a story.';
const REQUEST_FAILED_STATUS = 'The model request failed. Check the provider, API key and URL, then try again or reset this game.';

const tabs = [];
let activeTabId = null;
let tabCounter = 0;
let settingsLoadToken = 0;
const providerCache = new Map();

// DOM Elements
const providerSelect = document.getElementById('providerSelect');
const modelSelect = document.getElementById('modelSelect');
const apiKeyInput = document.getElementById('apiKey');
const stepsSlider = document.getElementById('stepsSlider');
const stepsValue = document.getElementById('stepsValue');
const repetitionsSlider = document.getElementById('repetitionsSlider');
const repetitionsValue = document.getElementById('repetitionsValue');
const chatbox = document.getElementById('chatbox');
const statusBar = document.getElementById('statusBar');
const modelBadge = document.getElementById('modelBadge');
const tabBar = document.getElementById('tabBar');
const startBtn = document.getElementById('startBtn');
const nextBtn = document.getElementById('nextBtn');
const autoplayBtn = document.getElementById('autoplayBtn');
const stopBtn = document.getElementById('stopBtn');
const resumeBtn = document.getElementById('resumeBtn');
const newGameBtn = document.getElementById('newGameBtn');
const resetBtn = document.getElementById('resetBtn');
const apiKeyField = document.getElementById('apiKeyField');
const gameTitle = document.getElementById('gameTitle');
const progress = document.getElementById('progress');
const progressText = document.getElementById('progressText');
const progressFill = document.getElementById('progressFill');
const sidebar = document.getElementById('sidebar');
const sidebarOpen = document.getElementById('sidebarOpen');
const sidebarClose = document.getElementById('sidebarClose');
const scrim = document.getElementById('scrim');

const modelCustom = document.getElementById('modelCustom');
const playerSameAsGm = document.getElementById('playerSameAsGm');
const playerFields = document.getElementById('playerFields');
const playerProvider = document.getElementById('playerProvider');
const playerModel = document.getElementById('playerModel');
const playerModelCustom = document.getElementById('playerModelCustom');
const playerKeyField = document.getElementById('playerKeyField');
const playerApiKey = document.getElementById('playerApiKey');
const familyWarning = document.getElementById('familyWarning');
const testBtn = document.getElementById('testBtn');
const testResults = document.getElementById('testResults');
let familyToken = 0;
let testToken = 0;
let autoplayDelay = 3;               // seconds between auto-play steps, set in .env

// ---------------------------------------------------------------------------
// Initialize
// ---------------------------------------------------------------------------
document.addEventListener('DOMContentLoaded', async () => {
    setupEventListeners();
    updateSliderLabels();
    // Closing or refreshing the page ends its games, so their logs say "abandoned"
    window.addEventListener('pagehide', (e) => {
        if (e.persisted) return; // the page is kept and may come back
        tabs.forEach(tab => fetch('/api/reset', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: tab.id }),
            keepalive: true, // the request is still sent while the page goes away
        }));
    });

    const config = await getProviderConfig(providerSelect.value);
    if (config) populateModels(config, null);
    await loadOptions();
    const playerConfig = await getProviderConfig(playerProvider.value);
    if (playerConfig) populatePlayerModels(playerConfig, null);
    updatePlayerFields();

    const first = createTab(readSettingsFromUI());
    activeTabId = first.id;
    updateBadge(first);
    renderTabs();
    setStatus(first, first.statusHtml);
    refreshControls();
});

function setupEventListeners() {
    // Provider change
    providerSelect.addEventListener('change', async () => {
        modelCustom.value = '';
        const config = await getProviderConfig(providerSelect.value);
        if (!config) return;
        populateModels(config, null);
        syncSettingsFromUI();
    });

    // Sidebar settings belong to the tab you are looking at
    modelSelect.addEventListener('change', syncSettingsFromUI);
    apiKeyInput.addEventListener('input', syncSettingsFromUI);
    stepsSlider.addEventListener('input', () => { updateSliderLabels(); syncSettingsFromUI(); });
    repetitionsSlider.addEventListener('input', () => { updateSliderLabels(); syncSettingsFromUI(); });

    // Player settings
    [modelCustom, playerApiKey, playerModelCustom].forEach(el => {
        el.addEventListener('input', syncSettingsFromUI);
    });
    [playerSameAsGm, playerModel].forEach(el => el.addEventListener('change', syncSettingsFromUI));
    testBtn.addEventListener('click', () => testConnections(activeTab()));
    playerProvider.addEventListener('change', async () => {
        playerApiKey.value = ''; // a key typed for one provider must not go to another
        playerModelCustom.value = '';
        const config = await getProviderConfig(playerProvider.value);
        if (!config) return;
        populatePlayerModels(config, null);
        syncSettingsFromUI();
    });

    // Buttons (always act on the tab you are looking at)
    startBtn.addEventListener('click', () => startGame(activeTab()));
    nextBtn.addEventListener('click', () => nextStep(activeTab()));
    autoplayBtn.addEventListener('click', () => autoplay(activeTab()));
    stopBtn.addEventListener('click', () => stopAutoplay(activeTab()));
    resumeBtn.addEventListener('click', () => resumeAutoplay(activeTab()));
    newGameBtn.addEventListener('click', addTab);            // "+ New Game" = new tab in the app
    resetBtn.addEventListener('click', () => resetGame(activeTab()));

    // Tab bar (event delegation)
    tabBar.addEventListener('click', (e) => {
        if (e.target.closest('.tab-add')) {
            addTab();
            return;
        }
        const tabEl = e.target.closest('.game-tab');
        if (!tabEl) return;
        if (e.target.closest('.tab-close')) {
            closeTab(tabEl.dataset.id);
        } else {
            switchTab(tabEl.dataset.id);
        }
    });

    // Escape closes the setup drawer
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && document.body.classList.contains('sidebar-visible')) setSidebar(false);
    });

    // Tabs from the keyboard
    tabBar.addEventListener('keydown', async (e) => {
        if (!e.target.classList.contains('game-tab')) return; // e.g. the close button
        const ids = tabs.map(t => t.id);
        let id = e.target.dataset.id;
        if (e.key === 'ArrowRight') id = ids[(ids.indexOf(id) + 1) % ids.length];
        else if (e.key === 'ArrowLeft') id = ids[(ids.indexOf(id) - 1 + ids.length) % ids.length];
        else if (e.key !== 'Enter' && e.key !== ' ') return;
        e.preventDefault();
        await switchTab(id);
        const el = tabBar.querySelector(`.game-tab[data-id="${id}"]`);
        if (el) el.focus();
    });

    // Setup drawer (small screens)
    sidebarOpen.addEventListener('click', () => setSidebar(true));
    sidebarClose.addEventListener('click', () => setSidebar(false));
    scrim.addEventListener('click', () => setSidebar(false));
    newGameBtn.addEventListener('click', () => {
        if (document.body.classList.contains('sidebar-visible')) setSidebar(false);
    });
}

function setSidebar(open) {
    document.body.classList.toggle('sidebar-visible', open);
    sidebarOpen.setAttribute('aria-expanded', String(open));
    if (open) {
        sidebarClose.focus();
    } else if (sidebar.contains(document.activeElement)) {
        sidebarOpen.focus();
    }
}

// ---------------------------------------------------------------------------
// Tab management
// ---------------------------------------------------------------------------
function readSettingsFromUI() {
    return {
        provider: providerSelect.value,
        model: modelSelect.value,
        apiKey: apiKeyInput.value,
        steps: parseInt(stepsSlider.value),
        repetitions: parseInt(repetitionsSlider.value) || 0,
        modelCustom: modelCustom.value,
        playerSameAsGm: playerSameAsGm.checked,
        playerProvider: playerProvider.value,
        playerModel: playerModel.value,
        playerModelCustom: playerModelCustom.value,
        playerApiKey: playerApiKey.value,
    };
}

// ---------------------------------------------------------------------------
// Player settings
// ---------------------------------------------------------------------------
function gmModelName(s) {
    return (s.modelCustom || '').trim() || s.model;
}

function playerModelName(s) {
    return (s.playerModelCustom || '').trim() || s.playerModel;
}

async function loadOptions() {
    try {
        const response = await fetch('/api/options');
        const options = await response.json();
        autoplayDelay = options.delay;
    } catch (error) {
        console.error('Error loading options:', error);
    }
}

function populatePlayerModels(config, preferredModel) {
    playerModel.innerHTML = '';
    config.models.forEach(model => {
        const option = document.createElement('option');
        option.value = model;
        option.textContent = model;
        playerModel.appendChild(option);
    });
    playerModel.value = preferredModel && config.models.includes(preferredModel)
        ? preferredModel
        : config.default_model;
    playerKeyField.hidden = !config.requires_key;
}

function updatePlayerFields() {
    playerFields.hidden = playerSameAsGm.checked;
}

// Ask the server whether player and GM models are from the same family
async function updateFamilyWarning(s) {
    const token = ++familyToken;
    let warning = null;
    if (!s.playerSameAsGm) {
        try {
            const query = new URLSearchParams({ gm: gmModelName(s), player: playerModelName(s) });
            warning = (await (await fetch(`/api/model-family?${query}`)).json()).warning;
        } catch (error) {
            console.error('Error checking model families:', error);
        }
    }
    if (token !== familyToken) return;
    familyWarning.hidden = !warning;
    familyWarning.textContent = warning || '';
}

function clearTestResults() {
    testToken++;                 // a test still running belongs to the old settings
    testBtn.disabled = false;
    testResults.hidden = true;
    testResults.replaceChildren();
}

function showTestResults(lines) {
    testResults.replaceChildren(...lines.map(({ text, ok }) => {
        const li = document.createElement('li');
        li.textContent = text;
        if (!ok) li.className = 'failed';
        return li;
    }));
    testResults.hidden = false;
}

// The server tests the Game Master client and the Player client separately
async function testConnections(tab) {
    if (!tab) return;
    clearTestResults();
    const token = testToken;
    testBtn.disabled = true;
    showTestResults([{ text: 'Testing…', ok: true }]);
    let lines;
    try {
        const response = await fetch('/api/test', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(getRequestData(tab))
        });
        const results = await response.json();
        if (!response.ok) throw new Error(results.error || `Server returned HTTP ${response.status}`);
        lines = [['Game Master', results.gm], ['Player', results.player]].map(([label, r]) => ({
            ok: r.connected,
            text: `${label} (${r.model}): ${r.status}${r.error ? ` - ${r.error}` : ''}`,
        }));
    } catch (error) {
        lines = [{ text: error.message, ok: false }];
    }
    if (token !== testToken) return;
    testBtn.disabled = false;
    showTestResults(lines);
}

function createTab(settings) {
    tabCounter++;
    const tab = {
        id: 'session_' + Date.now() + '_' + Math.random().toString(36).slice(2, 8),
        title: 'Game ' + tabCounter,
        holder: document.createElement('div'), // keeps this tab's messages while it is in the background
        settings: { ...settings },
        isProcessing: false,
        gameStarted: false,
        isAutoPlaying: false,
        storyComplete: false,
        autoplayStopped: false,
        hasError: false,
        abortController: null,
        currentStep: 0,
        totalRuns: 1,                 // games in the current auto-play series (1 + repetitions)
        currentRun: 1,                // game of the series that is running / was running last
        runsFinished: 0,              // games of the series that are completely finished
        epoch: 0,                     // bumped on reset/close so stale async code can detect it
        batch: {},                    // batch ID the server gave the current series
        frozen: null,                 // request settings kept for a running auto-play series
        ended: false,                 // the Player finished the game with 5
        gameFailed: false,            // the server stopped this game with an error
        stepStart: null,              // chat position where the unfinished step begins
        failedRuns: 0,
        statusHtml: DEFAULT_STATUS,
    };
    tabs.push(tab);
    return tab;
}

function getTab(id) {
    return tabs.find(t => t.id === id) || null;
}

function activeTab() {
    return getTab(activeTabId);
}

function isActive(tab) {
    return tab.id === activeTabId;
}

// The element that currently holds this tab's messages
function messageBox(tab) {
    return isActive(tab) ? chatbox : tab.holder;
}

function addTab() {
    const current = activeTab();
    if (tabs.length >= MAX_TABS) {
        if (current) setStatus(current, `<strong>Status:</strong> Maximum of ${MAX_TABS} game tabs reached. Close one to open another.`);
        return;
    }
    // New game: same models and keys as the current tab, but a fresh 10-step game
    const base = current ? current.settings : readSettingsFromUI();
    const tab = createTab({ ...base, steps: 10, repetitions: 0 });
    switchTab(tab.id);
}

async function switchTab(id) {
    if (id === activeTabId) return;
    const next = getTab(id);
    if (!next) return;

    // Move the visible messages into the outgoing tab's holder and bring in the new tab's.
    // Synchronous, so streaming callbacks can never interleave with it.
    const prev = activeTab();
    if (prev) {
        while (chatbox.firstChild) prev.holder.appendChild(chatbox.firstChild);
    }
    activeTabId = id;
    while (next.holder.firstChild) chatbox.appendChild(next.holder.firstChild);
    chatbox.scrollTop = chatbox.scrollHeight;

    renderStatus(next);
    renderTabs();
    refreshControls();
    await applySettingsToUI(next);
}

async function closeTab(id) {
    const tab = getTab(id);
    if (!tab) return;

    if (tab.isProcessing && !confirm(`"${tab.title}" is still running. Close it anyway?`)) {
        return;
    }

    // Closing the only tab just resets it
    if (tabs.length === 1) {
        await resetGame(tab);
        return;
    }

    tab.epoch++;
    if (tab.abortController) tab.abortController.abort();
    fetch('/api/reset', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: tab.id })
    }).catch(() => {});

    const idx = tabs.indexOf(tab);
    tabs.splice(idx, 1);

    if (id === activeTabId) {
        chatbox.innerHTML = ''; // these messages belonged to the closed tab
        activeTabId = null;
        await switchTab(tabs[Math.min(idx, tabs.length - 1)].id);
    } else {
        renderTabs();
    }
}

function renderTabs() {
    // With a single game the bar stays hidden.
    // The tabs are rebuilt here, so remember which one had keyboard focus.
    const focusedId = document.activeElement && document.activeElement.classList.contains('game-tab')
        ? document.activeElement.dataset.id : null;
    tabBar.style.display = tabs.length > 1 ? 'flex' : 'none';
    document.body.classList.toggle('multi-game', tabs.length > 1);
    tabBar.innerHTML = '';

    tabs.forEach(tab => {
        const el = document.createElement('div');
        el.className = 'game-tab'
            + (isActive(tab) ? ' active' : '')
            + (tab.isProcessing ? ' running' : '')
            + (tab.storyComplete && !tab.isProcessing ? ' done' : '')
            + (tab.hasError || showsFailure(tab) ? ' error' : '');
        el.dataset.id = tab.id;
        el.setAttribute('role', 'tab');
        el.setAttribute('aria-selected', String(isActive(tab)));
        el.tabIndex = isActive(tab) ? 0 : -1;
        const state = tab.isProcessing ? 'running' : tab.hasError || showsFailure(tab) ? 'error' : tab.storyComplete ? 'complete' : '';
        el.title = state ? `${tab.title} (${state})` : tab.title;

        const dot = document.createElement('span');
        dot.className = 'tab-dot';

        const title = document.createElement('span');
        title.className = 'tab-title';
        title.textContent = tab.title;

        const close = document.createElement('button');
        close.className = 'tab-close';
        close.type = 'button';
        close.title = 'Close tab';
        close.setAttribute('aria-label', `Close ${tab.title}`);
        close.innerHTML = '&times;';

        el.append(dot, title, close);
        tabBar.appendChild(el);
    });

    const add = document.createElement('button');
    add.className = 'tab-add';
    add.type = 'button';
    add.title = 'New game tab';
    add.textContent = '+';
    add.setAttribute('aria-label', 'New game tab');
    add.disabled = tabs.length >= MAX_TABS;
    tabBar.appendChild(add);

    // keep the active tab in view when the strip is wider than the screen
    const current = tabBar.querySelector('.game-tab.active');
    if (current) {
        const left = current.offsetLeft - tabBar.offsetLeft;
        const right = left + current.offsetWidth;
        if (left < tabBar.scrollLeft) tabBar.scrollLeft = left;
        else if (right > tabBar.scrollLeft + tabBar.clientWidth) tabBar.scrollLeft = right - tabBar.clientWidth;
    }

    if (focusedId) {
        const el = tabBar.querySelector(`.game-tab[data-id="${focusedId}"]`);
        if (el) el.focus();
    }
}

// ---------------------------------------------------------------------------
// Sidebar <-> tab settings
// ---------------------------------------------------------------------------
async function getProviderConfig(provider) {
    if (providerCache.has(provider)) return providerCache.get(provider);
    try {
        const response = await fetch(`/api/provider/${encodeURIComponent(provider)}`);
        const config = await response.json();
        providerCache.set(provider, config);
        return config;
    } catch (error) {
        console.error('Error loading provider config:', error);
        return null;
    }
}

function populateModels(config, preferredModel) {
    modelSelect.innerHTML = '';
    config.models.forEach(model => {
        const option = document.createElement('option');
        option.value = model;
        option.textContent = model;
        modelSelect.appendChild(option);
    });

    const wanted = preferredModel && config.models.includes(preferredModel)
        ? preferredModel
        : config.default_model;
    modelSelect.value = wanted;

    // Show/hide API key based on requirement
    apiKeyField.hidden = !config.requires_key;
}

async function applySettingsToUI(tab) {
    const token = ++settingsLoadToken;
    const s = tab.settings;

    providerSelect.value = s.provider;
    const config = await getProviderConfig(s.provider);
    if (token !== settingsLoadToken || !config) return; // user switched again meanwhile

    populateModels(config, s.model);
    s.model = modelSelect.value;
    apiKeyInput.value = s.apiKey;
    modelCustom.value = s.modelCustom;
    playerSameAsGm.checked = s.playerSameAsGm;
    playerProvider.value = s.playerProvider;
    const playerConfig = await getProviderConfig(s.playerProvider);
    if (token !== settingsLoadToken || !playerConfig) return;
    populatePlayerModels(playerConfig, s.playerModel);
    s.playerModel = playerModel.value;
    playerModelCustom.value = s.playerModelCustom;
    playerApiKey.value = s.playerApiKey;
    updatePlayerFields();
    updateFamilyWarning(s);
    clearTestResults();
    stepsSlider.value = s.steps;
    repetitionsSlider.value = s.repetitions || 0;
    updateSliderLabels();
    updateBadge(tab);
}

function syncSettingsFromUI() {
    const tab = activeTab();
    if (!tab) return;
    tab.settings = { ...tab.settings, ...readSettingsFromUI() };
    clearTestResults();
    updatePlayerFields();
    updateFamilyWarning(tab.settings);
    updateBadge(tab);
}

function updateBadge(tab) {
    if (isActive(tab)) {
        const s = tab.settings;
        const player = s.playerSameAsGm ? '' : ` · Player: ${playerModelName(s)}`;
        modelBadge.textContent = `${s.provider} · ${gmModelName(s)}${player}`;
        updateOverview(tab);
    }
}

function updateSliderLabels() {
    stepsValue.textContent = stepsSlider.value;
    repetitionsValue.textContent = repetitionsSlider.value;
    // filled part of each slider track
    [stepsSlider, repetitionsSlider].forEach(slider => {
        const min = Number(slider.min) || 0;
        const share = (slider.value - min) / ((Number(slider.max) - min) || 1);
        slider.style.setProperty('--fill', `${share * 100}%`);
    });
}

function setTabSteps(tab, steps) {
    tab.settings.steps = steps;
    if (isActive(tab)) {
        stepsSlider.value = steps;
        updateSliderLabels();
        updateOverview(tab);
    }
}

// ---------------------------------------------------------------------------
// Per-tab UI helpers
// ---------------------------------------------------------------------------
function setStatus(tab, message) {
    tab.statusHtml = message;
    if (isActive(tab)) {
        renderStatus(tab);
        updatePhase(tab);
        updateOverview(tab);
    }
}

// The latest reply was a failure message and nothing is running any more
function showsFailure(tab) {
    // (an explicit error from the server, with its reason, takes precedence)
    return Boolean(tab.requestFailed) && !tab.isProcessing && !tab.hasError;
}

function renderStatus(tab) {
    // The label in front of the line (drawn by CSS) replaces the "Status:" / "Error:" prefix
    const text = document.createElement('span');
    text.className = 'status-text';
    const html = showsFailure(tab) ? REQUEST_FAILED_STATUS : tab.statusHtml;
    text.innerHTML = html.replace(/^\s*<strong>(Status|Error):<\/strong>\s*/, '');
    statusBar.replaceChildren(text);
}

// One word for what the visible game is doing; the stylesheet uses it for the dock
function updatePhase(tab) {
    let phase = 'idle';
    if (tab.isAutoPlaying) phase = 'autoplay';
    else if (tab.isProcessing) phase = 'busy';
    else if (tab.hasError || showsFailure(tab)) phase = 'error';
    else if (tab.storyComplete) phase = 'complete';
    else if (tab.autoplayStopped) phase = 'paused';
    else if (tab.gameStarted) phase = 'started';
    document.body.dataset.phase = phase;
}

// Header title, step progress and the "next game" line on the welcome page
function updateOverview(tab) {
    const s = tab.settings;
    gameTitle.textContent = tab.title;

    const underway = tab.gameStarted || tab.isProcessing;
    progress.hidden = !underway;
    if (!underway) return;
    const steps = tab.frozen ? tab.frozen.max_steps : s.steps; // a running series keeps its length
    const step = Math.min(tab.currentStep, steps);
    const run = tab.totalRuns > 1 ? `Game ${tab.currentRun}/${tab.totalRuns} · ` : '';
    progressText.textContent = run + (step ? `Step ${step} of ${steps}` : 'Opening');
    progressFill.style.width = `${(step / steps) * 100}%`;
}

function setProcessing(tab, processing) {
    tab.isProcessing = processing;
    renderTabs();
    if (isActive(tab)) {
        renderStatus(tab);
        refreshControls();
        updateOverview(tab);
    }
}

// Update the button row to reflect the tab you are looking at
function refreshControls() {
    const tab = activeTab();
    if (!tab) return;

    startBtn.disabled = tab.isProcessing || tab.gameStarted;
    nextBtn.disabled = tab.isProcessing || !tab.gameStarted || tab.storyComplete || tab.gameFailed;
    autoplayBtn.disabled = tab.isProcessing || tab.gameStarted;

    // Show/hide stop button based on auto-play state ('' = let the stylesheet lay it out)
    stopBtn.style.display = tab.isAutoPlaying ? '' : 'none';

    // Show resume button when auto-play was stopped (and not complete)
    resumeBtn.style.display = (tab.autoplayStopped && !tab.storyComplete && !tab.isAutoPlaying) ? '' : 'none';

    updatePhase(tab);
}

// Follow new text only while the reader is already at the end of the story,
// so scrolling back to re-read is not interrupted.
function isNearEnd(box) {
    return box.scrollHeight - box.scrollTop - box.clientHeight < 80;
}

// "Opening" or "Step N" for the next Game Master message: counts the finished scenes
// of the game on screen. Interrupted attempts do not count.
function sceneLabel(box) {
    let scenes = 0;
    for (let el = box.lastElementChild; el && !el.classList.contains('game-divider'); el = el.previousElementSibling) {
        if (el.classList.contains('bot') && !el.classList.contains('interrupted')) scenes++;
    }
    return scenes ? `Step ${scenes}` : 'Opening';
}

function addMessage(tab, role, content) {
    const box = messageBox(tab);
    const follow = isActive(tab) && (!box.firstChild || isNearEnd(box));
    const messageDiv = document.createElement('div');
    messageDiv.className = `message ${role}`;
    if (role === 'bot') messageDiv.dataset.label = sceneLabel(box);
    messageDiv.innerHTML = role === 'user' ? formatChoice(content) : formatContent(content);
    box.appendChild(messageDiv);
    if (follow) box.scrollTop = box.scrollHeight;
    return messageDiv;
}

function updateLastBotMessage(tab, content) {
    const box = messageBox(tab);
    const messages = box.querySelectorAll('.message.bot');
    if (messages.length > 0) {
        const follow = isActive(tab) && isNearEnd(box);
        messages[messages.length - 1].innerHTML = formatContent(content);
        tab.requestFailed = isRequestError(content); // display only: the game flow is unchanged
        if (follow) box.scrollTop = box.scrollHeight;
    }
}

function escapeHtml(text) {
    return String(text)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

// Quoted speech: only complete pairs ("…", “…”, „…“), so a half-streamed quote stays
// plain until it closes. Single quotes are left alone because of apostrophes.
const SPEECH = /&quot;(?:(?!&quot;).)+&quot;|„[^„“”]+[“”]|“[^“”]+”/g;

function formatInline(text) {
    return escapeHtml(text)
        .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
        .replace(/\*(.*?)\*/g, '<em>$1</em>')
        .replace(SPEECH, '<span class="speech">$&</span>');
}

// Basic markdown-like formatting. Lines starting "1." to "4." (or "1)") become the
// list of options; everything else becomes paragraphs. Safe on half-streamed text.
// The server delivers a failed model request as story text; these are its wordings
function isRequestError(text) {
    return /^(Error: (Both streaming|HTTP \d{3}|Could not extract|the model sent an empty)|Error parsing response:|Request failed:|HTTP \d{3}:)/.test(text);
}

function formatContent(content) {
    if (isRequestError(content)) {
        return `<p class="request-error"><b>The model request failed.</b><br>${escapeHtml(content)}</p>`;
    }

    const option = /^\s*(\*\*)?([1-4])[.)](\*\*)?\s+(.*)$/;
    let html = '';
    let paragraph = [];
    let options = [];

    const flushParagraph = () => {
        if (paragraph.length) html += `<p>${paragraph.map(formatInline).join('<br>')}</p>`;
        paragraph = [];
    };
    const flushOptions = () => {
        if (options.length) {
            html += '<ol class="choices">'
                  + options.map(o => `<li data-n="${o.n}"><span>${formatInline(o.text)}</span></li>`).join('')
                  + '</ol>';
        }
        options = [];
    };

    for (const line of content.split('\n')) {
        const match = line.match(option);
        if (match) {
            flushParagraph();
            // "**1. Go north**" keeps its bold; "**1.** Go north" had it on the number only
            const bold = match[1] && !match[3] ? match[1] : '';
            options.push({ n: match[2], text: bold + match[4] });
        } else if (!line.trim()) {
            flushParagraph(); // blank lines between options keep them in one list
        } else {
            flushOptions();
            paragraph.push(line);
        }
    }
    flushParagraph();
    flushOptions();
    return html;
}

function formatChoice(choice) {
    const text = Number(choice) === 5 ? 'Player has selected 5 and finished the game'
                                      : `Player has selected option ${escapeHtml(choice)}`;
    return `<p class="choice-line">${text}</p>`;
}

// Highlight the option that was taken, in the scene it was offered in.
// Returns that option's text, or '' when the scene has no such option.
function markChoice(box, choice) {
    let el = box.lastElementChild;
    while (el && !(el.classList.contains('bot') && !el.classList.contains('loading')
                   && !el.classList.contains('interrupted'))) {
        el = el.previousElementSibling;
    }
    if (!el) return '';
    const item = el.querySelector(`.choices li[data-n="${Number(choice)}"]`);
    if (!item) return '';
    item.classList.add('chosen');
    item.setAttribute('aria-current', 'true');
    item.parentNode.classList.add('decided');
    return item.textContent;
}

// A line of the app's own in the chat, e.g. where a new game starts or why one stopped
function addNote(tab, className, text) {
    const box = messageBox(tab);
    const follow = isActive(tab) && isNearEnd(box);
    const note = document.createElement('div');
    note.className = className;
    note.textContent = text;
    box.appendChild(note);
    if (follow) box.scrollTop = box.scrollHeight;
}

// Paused before the step was finished: the server will take it again, so its messages
// stay in the chat but are labelled, and the choice is unmarked in the scene above.
function markInterrupted(tab) {
    removeLoader(tab);
    if (tab.stepStart === null) return;
    const all = Array.from(messageBox(tab).children);
    const unfinished = all.slice(tab.stepStart).filter(el => el.classList.contains('message'));
    unfinished.forEach(el => el.classList.add('interrupted'));
    if (unfinished.length) {
        const scene = all.slice(0, tab.stepStart).reverse()
            .find(el => el.classList.contains('bot') && !el.classList.contains('interrupted'));
        if (scene) {
            scene.querySelectorAll('.chosen, .decided').forEach(el => {
                el.classList.remove('chosen', 'decided');
                el.removeAttribute('aria-current');
            });
        }
    }
    tab.stepStart = null;
}

function clearChat(tab) {
    removeLoader(tab);
    tab.stepStart = null;
    messageBox(tab).innerHTML = '';
    tab.requestFailed = false;
}

// ---------------------------------------------------------------------------
// Loader: animated dots shown while we wait for a model, so it is clear whose
// turn it is: the Player choosing, or the Game Master writing.
// ---------------------------------------------------------------------------
const LOADER_TEXT = 'The Game Master is writing the next scene...';
const LOADER_SLOW_TEXT = 'Still working... the model is taking a while (normal for local models or the first request).';
const CHOOSING_TEXT = 'Player is choosing an option...';
const MIN_CHOOSING_MS = 1200; // a fast Player model would otherwise only flash by
const PLAYER_STATUS = '<strong>Status:</strong> The Player is choosing…';
const GM_STATUS = '<strong>Status:</strong> The Game Master is writing the next scene…';

function showLoader(tab, text) {
    if (tab.loaderEl && tab.loaderEl.parentNode) return tab.loaderEl;   // already showing
    return fillLoader(tab, addMessage(tab, 'bot', ''), text || LOADER_TEXT);
}

function fillLoader(tab, el, text) {
    el.classList.add('loading');
    el.innerHTML = '<span class="typing"><span class="typing-dots"><span></span><span></span><span></span></span>'
                 + '<span class="typing-text"></span></span>';
    const label = el.querySelector('.typing-text');
    label.textContent = text;
    tab.loaderEl = el;
    tab.loaderTimer = setTimeout(() => { label.textContent = LOADER_SLOW_TEXT; }, 20000);
    return el;
}

// The Player's turn: its own entry, not a Game Master one
function showChoosing(tab) {
    removeLoader(tab);
    tab.stepStart = messageBox(tab).children.length;
    const el = fillLoader(tab, addMessage(tab, 'user', ''), CHOOSING_TEXT);
    el.classList.add('choosing');
    tab.choosingSince = Date.now();
}

// The Player's choice arrives before the Game Master's text: replace "choosing" with
// the selection, then wait for the Game Master.
async function showChoice(tab, choice) {
    if (!choice) return;
    const el = tab.loaderEl;
    if (el && el.classList.contains('choosing')) {
        const wait = MIN_CHOOSING_MS - (Date.now() - tab.choosingSince);
        if (wait > 0) await new Promise(resolve => setTimeout(resolve, wait));
        // paused or reset meanwhile
        if (tab.loaderEl !== el || (tab.abortController && tab.abortController.signal.aborted)) return;
    }
    removeLoader(tab);
    const picked = markChoice(messageBox(tab), choice);
    const message = addMessage(tab, 'user', String(choice));
    if (picked) {   // what the Player did, in words
        message.insertAdjacentHTML('beforeend', `<p class="choice-text">${escapeHtml(picked)}</p>`);
    }
    showLoader(tab);
    setStatus(tab, GM_STATUS);
}

// The reply text has started: turn the loader bubble into the real Game Master bubble.
function takeLoader(tab) {
    const el = (tab.loaderEl && tab.loaderEl.parentNode) ? tab.loaderEl : null;
    clearTimeout(tab.loaderTimer);
    tab.loaderEl = null;
    if (el) {
        el.classList.remove('loading');
        el.innerHTML = '';
        return el;
    }
    return addMessage(tab, 'bot', '');
}

function removeLoader(tab) {
    clearTimeout(tab.loaderTimer);
    if (tab.loaderEl && tab.loaderEl.parentNode) tab.loaderEl.remove();
    tab.loaderEl = null;
}

function getRequestData(tab) {
    const s = tab.settings;
    const player = { same_as_gm: s.playerSameAsGm };
    if (!s.playerSameAsGm) {
        Object.assign(player, {
            provider: s.playerProvider,
            model: playerModelName(s),
            api_key: s.playerApiKey,
        });
    }
    return {
        gm: {
            provider: s.provider,
            model: gmModelName(s),
            api_key: s.apiKey,
        },
        player,
        max_steps: s.steps,
        session_id: tab.id,
        batch_id: tab.batch.id,   // set by the server for a series of games
    };
}

// Games in one auto-play series
function plannedRuns(s) {
    return 1 + (s.repetitions || 0);
}

// ---------------------------------------------------------------------------
// SSE reader: buffers network chunks and only parses COMPLETE events.
// A network chunk can end in the middle of a JSON payload; parsing it directly
// causes "Unterminated string in JSON". Events end with a blank line (\n\n).
// Only JSON.parse is inside try/catch, so errors thrown by onEvent (for example
// a server-reported error) still propagate to the caller.
// ---------------------------------------------------------------------------
async function readSSE(response, onEvent) {
    if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(body.error || `Server returned HTTP ${response.status}`);
    }
    if (!response.body) {
        throw new Error('No response body from server');
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    const dispatch = async (rawEvent) => {
        for (const line of rawEvent.split('\n')) {
            if (!line.startsWith('data: ')) continue;

            let data;
            try {
                data = JSON.parse(line.slice(6));
            } catch (e) {
                console.error('Bad SSE payload:', e, line.slice(0, 200));
                continue;
            }
            await onEvent(data);
        }
    };

    while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });

        let idx;
        while ((idx = buffer.indexOf('\n\n')) !== -1) {
            const rawEvent = buffer.slice(0, idx);
            buffer = buffer.slice(idx + 2);
            await dispatch(rawEvent);
        }
    }

    // Flush anything left over at end of stream
    buffer += decoder.decode();
    if (buffer.trim()) {
        await dispatch(buffer);
    }
}

// ---------------------------------------------------------------------------
// Game actions
// ---------------------------------------------------------------------------
async function startGame(tab) {
    if (!tab || tab.isProcessing) return;

    const epoch = tab.epoch;
    tab.storyComplete = false;
    tab.autoplayStopped = false;
    tab.hasError = false;
    tab.ended = false;
    tab.gameFailed = false;
    tab.currentStep = 0;
    tab.totalRuns = 1; tab.currentRun = 1; tab.runsFinished = 0;
    tab.batch = {}; tab.frozen = null; tab.failedRuns = 0;

    setProcessing(tab, true);
    clearChat(tab);
    setStatus(tab, '<strong>Status:</strong> Starting adventure...');
    updateBadge(tab);

    let currentContent = '';
    showLoader(tab, 'The Game Master is setting the scene...');

    try {
        const response = await fetch('/api/start', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(getRequestData(tab))
        });

        await readSSE(response, (data) => {
            if (data.type === 'chunk') {
                if (data.content && tab.loaderEl) takeLoader(tab);
                currentContent += data.content;
                updateLastBotMessage(tab, currentContent);
            } else if (data.type === 'done') {
                tab.gameStarted = true;
                setStatus(tab, '<strong>Status:</strong> The scene is set. Take the next step.');
            } else if (data.type === 'error') {
                removeLoader(tab);
                tab.hasError = true;
                setStatus(tab, `<strong>Error:</strong> ${escapeHtml(data.message)}`);
            }
        });
    } catch (error) {
        tab.hasError = true;
        setStatus(tab, `<strong>Error:</strong> ${escapeHtml(error.message)}`);
    }

    if (tab.epoch !== epoch) return; // tab was reset or closed meanwhile
    removeLoader(tab);
    setProcessing(tab, false);
}

async function nextStep(tab) {
    if (!tab || tab.isProcessing || !tab.gameStarted) return;

    const epoch = tab.epoch;
    // Clear the autoplayStopped flag when manually stepping
    tab.autoplayStopped = false;
    tab.hasError = false;

    setProcessing(tab, true);
    setStatus(tab, PLAYER_STATUS);

    let currentContent = '';
    showChoosing(tab);
    if (isActive(tab)) chatbox.scrollTop = chatbox.scrollHeight;

    try {
        const response = await fetch('/api/step', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(getRequestData(tab))
        });

        let messageAdded = false;

        await readSSE(response, async (data) => {
            if (data.type === 'chunk') {
                if (!messageAdded) {
                    messageAdded = true;
                    await showChoice(tab, data.choice);
                }
                if (data.content) {
                    if (tab.loaderEl) takeLoader(tab);
                    currentContent += data.content;
                    updateLastBotMessage(tab, currentContent);
                }
            } else if (data.type === 'done') {
                tab.currentStep = data.step;
                tab.stepStart = null;
                if (data.complete) {
                    tab.storyComplete = true;
                    tab.ended = data.ended;
                    setStatus(tab, data.ended
                        ? '<strong>Status:</strong> The Player finished the game with 5.'
                        : '<strong>Status:</strong> The adventure has ended. Reset to start a new one.');
                } else {
                    setStatus(tab, '<strong>Status:</strong> Ready for the next step.');
                }
            } else if (data.type === 'error') {
                removeLoader(tab);
                tab.hasError = true;
                tab.gameFailed = Boolean(data.failed);
                setStatus(tab, `<strong>Error:</strong> ${escapeHtml(data.message)}`);
            }
        });
    } catch (error) {
        tab.hasError = true;
        setStatus(tab, `<strong>Error:</strong> ${escapeHtml(error.message)}`);
    }

    if (tab.epoch !== epoch) return;
    removeLoader(tab);
    setProcessing(tab, false);
}

function runLabel(tab) {
    return tab.totalRuns > 1 ? `Game ${tab.currentRun}/${tab.totalRuns} · ` : '';
}

async function autoplay(tab) {
    if (!tab || tab.isProcessing) return;

    const epoch = tab.epoch;
    tab.isAutoPlaying = true;
    tab.storyComplete = false;
    tab.autoplayStopped = false;
    tab.hasError = false;
    tab.ended = false;
    tab.gameFailed = false;
    tab.currentStep = 0;
    tab.totalRuns = plannedRuns(tab.settings);   // repetitions = extra games after the first
    tab.batch = {}; tab.frozen = null; tab.failedRuns = 0;
    // Changing the sidebar while paused must not change the models of a running series
    tab.frozen = getRequestData(tab);
    tab.currentRun = 1;
    tab.runsFinished = 0;
    tab.abortController = new AbortController();

    setProcessing(tab, true);
    clearChat(tab);
    setStatus(tab, '<strong>Status:</strong> Auto-play starting...');
    updateBadge(tab);
    showLoader(tab, 'Starting the adventure...');

    await streamAutoplay(tab, epoch, tab.totalRuns, 1);
}

// Plays `runs` complete games in a row on the server (each one reset + started fresh).
// Used by Auto-play and by Resume when whole games are still left.
async function streamAutoplay(tab, epoch, runs, firstRun) {
    let currentContent = '';
    let currentStep = 0;

    try {
        const response = await fetch('/api/autoplay', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                ...(tab.frozen || getRequestData(tab)),
                ...(tab.batch.id ? { batch_id: tab.batch.id } : {}),
                runs, first_run: firstRun, total_runs: tab.totalRuns,
            }),
            signal: tab.abortController.signal
        });

        let bubbleOpen = false;   // true while a reply bubble is being filled
        let choiceShown = false;  // the player's pick of the current step is already on screen

        await readSSE(response, async (data) => {
            if (data.type === 'run_start') {
                // A new game of the series: earlier games stay in the chat
                tab.currentRun = data.run;
                tab.totalRuns = data.total_runs;
                tab.batch = { id: data.batch_id };
                tab.hasError = false;
                tab.ended = false;
                tab.gameFailed = false;
                tab.currentStep = 0;
                currentStep = 0;
                tab.gameStarted = false;
                bubbleOpen = false;
                choiceShown = false;
                currentContent = '';
                removeLoader(tab);
                tab.requestFailed = false;
                if (data.total_runs > 1) addNote(tab, 'game-divider', `Game ${data.run} of ${data.total_runs}`);
                tab.stepStart = messageBox(tab).children.length;
                showLoader(tab, 'Starting the adventure...');
                setStatus(tab, '<strong>Status:</strong> Starting adventure...');
                renderTabs();
            } else if (data.type === 'status') {
                if (/^Step \d/.test(data.message)) {   // a new step starts with the Player
                    setStatus(tab, PLAYER_STATUS);
                    showChoosing(tab);
                } else {
                    setStatus(tab, `<strong>Status:</strong> ${data.message}`);
                    if (!bubbleOpen) showLoader(tab);
                }
            } else if (data.type === 'chunk') {
                if (!choiceShown) { choiceShown = true; await showChoice(tab, data.choice); }
                if (data.content) {
                    if (!bubbleOpen) { takeLoader(tab); currentContent = ''; bubbleOpen = true; }
                    currentContent += data.content;
                    updateLastBotMessage(tab, currentContent);
                }
            } else if (data.type === 'step_done') {
                currentStep = data.step;
                tab.currentStep = currentStep;
                tab.stepStart = null;
                setStatus(tab, '<strong>Status:</strong> The story is playing itself.');
                bubbleOpen = false;
                choiceShown = false;
                currentContent = '';
                tab.gameStarted = true;
            } else if (data.type === 'run_complete') {
                tab.runsFinished = data.run;
                tab.ended = data.ended;
            } else if (data.type === 'run_failed') {
                tab.runsFinished = data.run;   // kept in the logs, never run again
                tab.failedRuns++;
            } else if (data.type === 'complete') {
                if (tab.failedRuns) {
                    tab.hasError = true;
                    setStatus(tab, `<strong>Error:</strong> Series finished: ${tab.failedRuns} of ${tab.totalRuns} games failed. See the session logs.`);
                } else {
                    tab.storyComplete = true;
                    const games = tab.totalRuns > 1 ? `All ${tab.totalRuns} games complete` : 'Auto-play complete';
                    const next = tab.ended ? 'The Player finished the last game with 5.'
                                           : 'Reset to start a new one.';
                    setStatus(tab, `<strong>Status:</strong> ${games}. ${next}`);
                }
            } else if (data.type === 'error') {
                removeLoader(tab);
                tab.hasError = true;
                tab.gameFailed = Boolean(data.failed);
                addNote(tab, 'chat-note', `${runLabel(tab)}${data.message}`);
                setStatus(tab, `<strong>Error:</strong> ${runLabel(tab)}${escapeHtml(data.message)}`);
            }
        });
    } catch (error) {
        if (tab.epoch !== epoch) return; // tab was reset/closed
        if (wasPaused(tab, error)) {
            markInterrupted(tab);
            tab.autoplayStopped = true;
            setStatus(tab, '<strong>Status:</strong> Resume auto-play, or take the next step yourself.');
        } else {
            tab.hasError = true;
            setStatus(tab, `<strong>Error:</strong> ${escapeHtml(error.message)}`);
        }
    }

    if (tab.epoch !== epoch) return;
    removeLoader(tab);
    tab.isAutoPlaying = false;
    tab.abortController = null;
    setProcessing(tab, false);
}

function wasPaused(tab, error) {
    return error.name === 'AbortError'
        || Boolean(tab.abortController && tab.abortController.signal.aborted);
}

function stopAutoplay(tab) {
    if (tab && tab.abortController) {
        tab.abortController.abort();
        tab.isAutoPlaying = false;
        setStatus(tab, '<strong>Status:</strong> Stopping auto-play...');
        renderTabs();
        if (isActive(tab)) refreshControls();
    }
}

// Used by Resume to finish the paused game: take /api/step until targetSteps.
// Returns false when the tab was reset/closed while it was running.
async function runStepLoop(tab, targetSteps) {
    const epoch = tab.epoch;
    let currentContent = '';

    try {
        while (tab.currentStep < targetSteps) {
            // paused during the delay between steps: handled like a paused request
            if (tab.abortController.signal.aborted) throw new DOMException('Paused', 'AbortError');

            showChoosing(tab);
            setStatus(tab, PLAYER_STATUS);
            const response = await fetch('/api/step', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ...(tab.frozen || getRequestData(tab)), max_steps: targetSteps }),
                signal: tab.abortController.signal
            });

            let messageAdded = false;
            currentContent = '';

            await readSSE(response, async (data) => {
                if (data.type === 'chunk') {
                    if (!messageAdded) {
                        messageAdded = true;
                        await showChoice(tab, data.choice);
                    }
                    if (data.content) {
                        if (tab.loaderEl) takeLoader(tab);
                        currentContent += data.content;
                        updateLastBotMessage(tab, currentContent);
                    }
                } else if (data.type === 'done') {
                    tab.currentStep = data.step;
                    tab.stepStart = null;
                    if (data.complete) {
                        tab.storyComplete = true;
                        tab.ended = data.ended;
                    } else {
                        setStatus(tab, '<strong>Status:</strong> Finishing this game…');
                    }
                } else if (data.type === 'error') {
                    removeLoader(tab);
                    tab.hasError = true;
                    tab.gameFailed = Boolean(data.failed);
                    setStatus(tab, `<strong>Error:</strong> ${escapeHtml(data.message)}`);
                    throw new Error(data.message);
                }
            });

            // Check if we've reached the max or story is complete
            if (tab.currentStep >= targetSteps || tab.storyComplete) {
                tab.storyComplete = true;
                setStatus(tab, tab.ended
                    ? '<strong>Status:</strong> The Player finished the game with 5.'
                    : '<strong>Status:</strong> Auto-play complete. Reset to start a new one.');
                break;
            }

            // Delay between steps
            const delay = autoplayDelay * 1000;
            if (delay > 0) {
                await new Promise(resolve => setTimeout(resolve, delay));
            }
        }
    } catch (error) {
        if (tab.epoch !== epoch) return false;
        if (wasPaused(tab, error)) {
            markInterrupted(tab);
            tab.autoplayStopped = true;
            setStatus(tab, '<strong>Status:</strong> Resume auto-play, or take the next step yourself.');
        } else {
            tab.hasError = true;
            setStatus(tab, `<strong>Error:</strong> ${escapeHtml(error.message)}`);
        }
    }
    if (tab.epoch === epoch) removeLoader(tab);
    return tab.epoch === epoch;
}

async function resumeAutoplay(tab) {
    if (!tab || tab.isProcessing) return;

    const epoch = tab.epoch;
    tab.autoplayStopped = false;
    tab.hasError = false;
    tab.isAutoPlaying = true;
    tab.abortController = new AbortController();
    setProcessing(tab, true);
    setStatus(tab, `<strong>Status:</strong> ${runLabel(tab)}Resuming auto-play...`);

    const gameUnfinished = tab.runsFinished < tab.currentRun;
    if (gameUnfinished && tab.gameStarted) {
        // Finish the game that was paused, step by step
        const steps = tab.frozen ? tab.frozen.max_steps : tab.settings.steps;
        if (!(await runStepLoop(tab, steps))) return;
        if (tab.gameFailed && tab.totalRuns > tab.currentRun) {
            tab.failedRuns++;
        } else if (tab.autoplayStopped || tab.hasError) {
            tab.isAutoPlaying = false;
            tab.abortController = null;
            setProcessing(tab, false);
            return;
        }
        tab.runsFinished = tab.currentRun;
    }

    // Whole games still to play: the paused one if it never got going, then the remaining repetitions
    const firstRun = tab.runsFinished + 1;
    if (firstRun <= tab.totalRuns) {
        await streamAutoplay(tab, epoch, tab.totalRuns - firstRun + 1, firstRun);
        return;
    }

    tab.isAutoPlaying = false;
    tab.abortController = null;
    setProcessing(tab, false);
}

async function resetGame(tab) {
    if (!tab) return;

    // Invalidate in-flight work for this tab, then stop it
    tab.epoch++;
    if (tab.abortController) {
        tab.abortController.abort();
    }

    try {
        await fetch('/api/reset', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: tab.id })
        });
    } catch (e) {
        // Ignore reset errors
    }

    clearChat(tab);
    tab.gameStarted = false;
    tab.isAutoPlaying = false;
    tab.isProcessing = false;
    tab.storyComplete = false;
    tab.autoplayStopped = false;
    tab.hasError = false;
    tab.ended = false;
    tab.gameFailed = false;
    tab.abortController = null;
    tab.currentStep = 0;

    // Reset slider to default
    setTabSteps(tab, 10);
    tab.settings.repetitions = 0;
    tab.totalRuns = 1; tab.currentRun = 1; tab.runsFinished = 0;
    tab.batch = {}; tab.frozen = null; tab.failedRuns = 0;
    if (isActive(tab)) { repetitionsSlider.value = 0; updateSliderLabels(); }

    setStatus(tab, DEFAULT_STATUS);
    setProcessing(tab, false);
}