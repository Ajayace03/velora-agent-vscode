import * as vscode from 'vscode';
import * as crypto from 'crypto';

/**
 * The Velora form. Uses VS Code theme colours so it matches light, dark and
 * high-contrast themes, and a strict Content-Security-Policy: only this page's own
 * nonce-tagged script and style run.
 */
export function getWebviewContent(webview: vscode.Webview): string {
    const nonce = crypto.randomBytes(16).toString('base64');
    const csp = [
        `default-src 'none'`,
        `img-src ${webview.cspSource} data:`,
        `style-src 'nonce-${nonce}'`,
        `script-src 'nonce-${nonce}'`,
    ].join('; ');

    return /* html */ `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Velora AI Agent</title>
<style nonce="${nonce}">
    :root {
        --accent: var(--vscode-button-background);
        --radius: 6px;
    }
    * { box-sizing: border-box; }
    body {
        margin: 0;
        padding: 24px 16px 40px;
        font-family: var(--vscode-font-family);
        font-size: var(--vscode-font-size);
        color: var(--vscode-foreground);
        background: var(--vscode-editor-background);
    }
    main { max-width: 640px; margin: 0 auto; }
    header {
        padding-bottom: 16px;
        margin-bottom: 24px;
        border-bottom: 1px solid var(--vscode-widget-border, var(--vscode-panel-border, transparent));
    }
    h1 { font-size: 1.6em; font-weight: 600; margin: 0 0 4px; }
    .subtitle { margin: 0; color: var(--vscode-descriptionForeground); }
    .field { margin-bottom: 20px; }
    label { display: block; font-weight: 600; margin-bottom: 6px; }
    .hint { margin-top: 4px; font-size: 0.9em; color: var(--vscode-descriptionForeground); }
    select, textarea {
        width: 100%;
        padding: 8px 10px;
        font: inherit;
        color: var(--vscode-input-foreground);
        background: var(--vscode-input-background);
        border: 1px solid var(--vscode-input-border, var(--vscode-widget-border, transparent));
        border-radius: var(--radius);
    }
    select {
        color: var(--vscode-dropdown-foreground);
        background: var(--vscode-dropdown-background);
        border-color: var(--vscode-dropdown-border, transparent);
    }
    textarea { min-height: 72px; resize: vertical; line-height: 1.4; }
    textarea::placeholder { color: var(--vscode-input-placeholderForeground); }
    select:focus, textarea:focus, button:focus-visible {
        outline: 1px solid var(--vscode-focusBorder);
        outline-offset: -1px;
    }
    button {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        gap: 8px;
        width: 100%;
        padding: 10px 16px;
        font: inherit;
        font-weight: 600;
        color: var(--vscode-button-foreground);
        background: var(--accent);
        border: none;
        border-radius: var(--radius);
        cursor: pointer;
        transition: background-color 150ms ease;
    }
    button:hover:not(:disabled) { background: var(--vscode-button-hoverBackground); }
    button:disabled { opacity: 0.6; cursor: not-allowed; }
    .shortcut { font-weight: 400; opacity: 0.8; }
    .status {
        display: none;
        margin-top: 20px;
        padding: 12px 14px;
        border-radius: var(--radius);
        border-left: 3px solid var(--vscode-focusBorder);
        background: var(--vscode-textBlockQuote-background, transparent);
    }
    .status.visible { display: flex; gap: 10px; align-items: flex-start; }
    .status.success { border-left-color: var(--vscode-testing-iconPassed, #2ea043); }
    .status.error {
        border-left-color: var(--vscode-inputValidation-errorBorder, #f14c4c);
        background: var(--vscode-inputValidation-errorBackground, transparent);
    }
    .spinner {
        flex: none;
        width: 14px;
        height: 14px;
        margin-top: 2px;
        border: 2px solid var(--vscode-descriptionForeground);
        border-top-color: transparent;
        border-radius: 50%;
        animation: spin 0.8s linear infinite;
    }
    @keyframes spin { to { transform: rotate(360deg); } }
    @media (prefers-reduced-motion: reduce) { .spinner { animation-duration: 2.4s; } button { transition: none; } }
</style>
</head>
<body>
<main>
    <header>
        <h1>Velora AI Agent</h1>
        <p class="subtitle">Restructures and documents your Python project. Your original files are not changed.</p>
    </header>

    <form id="agent-form" novalidate>
        <div class="field">
            <label for="persona">Who are you?</label>
            <select id="persona" name="persona">
                <option value="Developer">Developer</option>
                <option value="Data Scientist">Data Scientist</option>
                <option value="Researcher">Researcher</option>
                <option value="Student">Student</option>
            </select>
            <div class="hint">Shapes the folder layout Velora proposes.</div>
        </div>

        <div class="field">
            <label for="painPoints">What are your main pain points?</label>
            <textarea id="painPoints" name="painPoints" maxlength="2000"
                placeholder="e.g. messy code structure, no clear organization, missing documentation"></textarea>
            <div class="hint">Separate items with commas.</div>
        </div>

        <div class="field">
            <label for="useCases">What do you want to achieve?</label>
            <textarea id="useCases" name="useCases" maxlength="2000"
                placeholder="e.g. better code organization, clear documentation, a src/ layout"></textarea>
            <div class="hint">Separate items with commas.</div>
        </div>

        <div class="field">
            <label for="successMetrics">How will you measure success?</label>
            <textarea id="successMetrics" name="successMetrics" maxlength="2000"
                placeholder="e.g. new developers can find their way around in minutes"></textarea>
        </div>

        <button type="submit" id="start">
            <span id="start-label">Start Velora</span><span class="shortcut" id="start-shortcut">Ctrl+Enter</span>
        </button>
    </form>

    <div class="status" id="status" role="status" aria-live="polite">
        <span id="status-icon"></span><span id="status-text"></span>
    </div>
</main>

<script nonce="${nonce}">
(function () {
    const vscode = acquireVsCodeApi();
    const form = document.getElementById('agent-form');
    const startButton = document.getElementById('start');
    const startLabel = document.getElementById('start-label');
    const status = document.getElementById('status');
    const statusIcon = document.getElementById('status-icon');
    const statusText = document.getElementById('status-text');
    const fieldIds = ['persona', 'painPoints', 'useCases', 'successMetrics'];
    const fields = fieldIds.map(id => document.getElementById(id));
    let running = false;

    document.getElementById('start-shortcut').textContent =
        navigator.platform.toUpperCase().includes('MAC') ? 'Cmd+Enter' : 'Ctrl+Enter';

    // Restore the last answers (kept per panel by VS Code).
    const saved = vscode.getState() || {};
    fields.forEach(field => { if (saved[field.id]) { field.value = saved[field.id]; } });

    function saveState() {
        const state = {};
        fields.forEach(field => { state[field.id] = field.value; });
        vscode.setState(state);
    }

    function autoResize(textarea) {
        textarea.style.height = 'auto';
        textarea.style.height = textarea.scrollHeight + 'px';
    }
    document.querySelectorAll('textarea').forEach(textarea => {
        textarea.addEventListener('input', () => { autoResize(textarea); saveState(); });
        autoResize(textarea);
    });
    document.getElementById('persona').addEventListener('change', saveState);

    function showStatus(kind, text) {
        status.className = 'status visible' + (kind === 'running' ? '' : ' ' + kind);
        statusIcon.className = kind === 'running' ? 'spinner' : '';
        statusIcon.textContent = kind === 'success' ? '✅' : kind === 'error' ? '⚠️' : kind === 'info' ? 'ℹ️' : '';
        statusText.textContent = text;
    }

    function setRunning(value) {
        running = value;
        startButton.disabled = value;
        startLabel.textContent = value ? 'Velora is running…' : 'Start Velora';
        fields.forEach(field => { field.disabled = value; });
        if (value) {
            showStatus('running', 'Working on your project. Follow along in the "Velora AI Agent" output panel.');
        }
    }

    function submit() {
        if (running) { return; }
        const data = {};
        fields.forEach(field => { data[field.id] = field.value.trim(); });
        if (!data.painPoints || !data.useCases || !data.successMetrics) {
            showStatus('error', 'Please fill in all fields.');
            return;
        }
        saveState();
        vscode.postMessage({ command: 'submit', data });
    }

    form.addEventListener('submit', event => { event.preventDefault(); submit(); });
    document.addEventListener('keydown', event => {
        if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
            event.preventDefault();
            submit();
        }
    });

    window.addEventListener('message', event => {
        const message = event.data;
        if (message.command === 'set-running') {
            setRunning(message.running);
        } else if (message.command === 'validation-error') {
            showStatus('error', message.message);
        } else if (message.command === 'run-finished') {
            setRunning(false);
            const outcome = message.outcome;
            if (outcome.status === 'success') {
                const issues = outcome.issues.length ? ' Smoke tests reported ' + outcome.issues.length + ' issue(s).' : '';
                const health = outcome.health
                    ? ' Health score ' + outcome.health.before + ' → ' + outcome.health.after + '.' : '';
                const ai = outcome.offline ? ' No AI was used.'
                    : (outcome.usage ? ' AI usage: ' + outcome.usage.totalTokens + ' tokens.' : '');
                showStatus('success', 'Done! Your restructured project is in "structured_project".' + health + issues + ai);
            } else if (outcome.status === 'cancelled') {
                showStatus('info', 'Cancelled.');
            } else if (outcome.status === 'error') {
                showStatus('error', outcome.message);
            }
        }
    });

    vscode.postMessage({ command: 'ready' });
}());
</script>
</body>
</html>`;
}
