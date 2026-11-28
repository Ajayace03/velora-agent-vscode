import * as vscode from 'vscode';
import * as crypto from 'crypto';

/**
 * The Velora panel: form -> plan review -> result. Uses VS Code theme colours (light,
 * dark, high contrast) and a strict Content-Security-Policy: only this page's own
 * nonce-tagged script and style run. Project file names are inserted with
 * textContent, never as HTML.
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
    :root { --accent: var(--vscode-button-background); --radius: 6px; }
    * { box-sizing: border-box; }
    body {
        margin: 0; padding: 24px 16px 40px;
        font-family: var(--vscode-font-family); font-size: var(--vscode-font-size);
        color: var(--vscode-foreground); background: var(--vscode-editor-background);
    }
    main { max-width: 820px; margin: 0 auto; }
    header { padding-bottom: 16px; margin-bottom: 20px;
        border-bottom: 1px solid var(--vscode-widget-border, var(--vscode-panel-border, transparent)); }
    h1 { font-size: 1.6em; font-weight: 600; margin: 0 0 4px; }
    h2 { font-size: 1.2em; font-weight: 600; margin: 0 0 8px; }
    .subtitle, .hint, .muted { color: var(--vscode-descriptionForeground); }
    .subtitle { margin: 0; }
    .hint { margin-top: 4px; font-size: 0.9em; }
    .field { margin-bottom: 18px; }
    label.block { display: block; font-weight: 600; margin-bottom: 6px; }
    select, textarea, input[type=text] {
        width: 100%; padding: 6px 8px; font: inherit;
        color: var(--vscode-input-foreground); background: var(--vscode-input-background);
        border: 1px solid var(--vscode-input-border, var(--vscode-widget-border, transparent));
        border-radius: var(--radius);
    }
    select { color: var(--vscode-dropdown-foreground); background: var(--vscode-dropdown-background);
        border-color: var(--vscode-dropdown-border, transparent); }
    textarea { min-height: 72px; resize: vertical; line-height: 1.4; }
    input:disabled { opacity: 0.6; }
    select:focus, textarea:focus, input:focus, button:focus-visible, summary:focus-visible {
        outline: 1px solid var(--vscode-focusBorder); outline-offset: -1px; }
    button {
        display: inline-flex; align-items: center; justify-content: center; gap: 8px;
        padding: 8px 14px; font: inherit; font-weight: 600; cursor: pointer;
        color: var(--vscode-button-foreground); background: var(--accent);
        border: none; border-radius: var(--radius); transition: background-color 150ms ease;
    }
    button:hover:not(:disabled) { background: var(--vscode-button-hoverBackground); }
    button.secondary { color: var(--vscode-button-secondaryForeground); background: var(--vscode-button-secondaryBackground); }
    button.secondary:hover:not(:disabled) { background: var(--vscode-button-secondaryHoverBackground); }
    button:disabled { opacity: 0.6; cursor: not-allowed; }
    button.wide { width: 100%; padding: 10px 16px; }
    .actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 16px; }
    .actions .spacer { flex: 1; }
    .shortcut { font-weight: 400; opacity: 0.8; }
    [hidden] { display: none !important; }

    .status { display: none; margin-top: 16px; padding: 10px 12px; border-radius: var(--radius);
        border-left: 3px solid var(--vscode-focusBorder); background: var(--vscode-textBlockQuote-background, transparent); }
    .status.visible { display: flex; gap: 10px; align-items: flex-start; }
    .status.success { border-left-color: var(--vscode-testing-iconPassed, #2ea043); }
    .status.error { border-left-color: var(--vscode-inputValidation-errorBorder, #f14c4c);
        background: var(--vscode-inputValidation-errorBackground, transparent); }
    .spinner { flex: none; width: 14px; height: 14px; margin-top: 2px; border: 2px solid var(--vscode-descriptionForeground);
        border-top-color: transparent; border-radius: 50%; animation: spin 0.8s linear infinite; }
    @keyframes spin { to { transform: rotate(360deg); } }
    @media (prefers-reduced-motion: reduce) { .spinner { animation-duration: 2.4s; } button { transition: none; } }

    .chips { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0 12px; }
    .chip { padding: 2px 8px; border-radius: 10px; font-size: 0.9em;
        background: var(--vscode-badge-background); color: var(--vscode-badge-foreground); }
    .messages { margin: 8px 0 12px; padding-left: 18px; }
    .messages li { margin-bottom: 4px; }
    .messages li.warn::marker { color: var(--vscode-editorWarning-foreground); }
    fieldset { border: 1px solid var(--vscode-widget-border, transparent); border-radius: var(--radius); margin: 0 0 12px; padding: 8px 12px; }
    legend { font-weight: 600; padding: 0 4px; }
    .mode { display: flex; gap: 8px; align-items: flex-start; margin: 6px 0; }
    .mode small { display: block; color: var(--vscode-descriptionForeground); }
    .toolbar { display: flex; gap: 12px; align-items: center; margin: 8px 0; }
    .toolbar input[type=text] { flex: 1; }
    .toolbar label { white-space: nowrap; }
    details.folder { border: 1px solid var(--vscode-widget-border, transparent); border-radius: var(--radius); margin-bottom: 6px; }
    details.folder > summary { cursor: pointer; padding: 6px 10px; font-weight: 600; list-style-position: inside; }
    details.folder > summary .muted { font-weight: 400; }
    .row { display: grid; grid-template-columns: auto minmax(0, 1fr) auto minmax(0, 1.3fr); gap: 8px; align-items: center;
        padding: 3px 10px; }
    .row:nth-child(even) { background: var(--vscode-list-hoverBackground, transparent); }
    .row .from { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-family: var(--vscode-editor-font-family); }
    .row input[type=text] { font-family: var(--vscode-editor-font-family); padding: 3px 6px; }
    .row.edited input[type=text] { border-color: var(--vscode-inputValidation-warningBorder, var(--vscode-focusBorder)); }
    .arrow { color: var(--vscode-descriptionForeground); }
    .done-details { padding-left: 18px; }
    .status.warn { border-left-color: var(--vscode-editorWarning-foreground, #cca700); }
    .verify { margin: 12px 0; }
    .verify h3 { display: flex; gap: 8px; align-items: center; margin: 0 0 6px; font-size: 1.05em; }
    .verify table { border-collapse: collapse; width: 100%; margin: 6px 0; }
    .verify th, .verify td { text-align: left; padding: 3px 8px;
        border-bottom: 1px solid var(--vscode-widget-border, transparent); }
    .verify td.num, .verify th.num { text-align: right; font-variant-numeric: tabular-nums; }
    .verify tr.failed td:first-child::before { content: "✕ "; color: var(--vscode-errorForeground, #f14c4c); }
    .verify tr.warning td:first-child::before { content: "! "; color: var(--vscode-editorWarning-foreground, #cca700); }
    .verify tr.passed td:first-child::before { content: "✓ "; color: var(--vscode-testing-iconPassed, #2ea043); }
    .verify tr.skipped td { color: var(--vscode-descriptionForeground); }
    .verify tr.skipped td:first-child::before { content: "– "; }
    .chip.ok { background: var(--vscode-testing-iconPassed, #2ea043); color: var(--vscode-editor-background); }
    .chip.bad { background: var(--vscode-inputValidation-errorBorder, #f14c4c); color: var(--vscode-editor-background); }
    button.link { background: none; color: var(--vscode-textLink-foreground); padding: 0; border: 0;
        font-family: var(--vscode-editor-font-family); text-align: left; cursor: pointer; }
    button.link:hover:not(:disabled) { background: none; text-decoration: underline; }
</style>
</head>
<body>
<main>
    <header>
        <h1>Velora AI Agent</h1>
        <p class="subtitle">Restructures and documents your Python project. You review the plan before anything changes.</p>
    </header>

    <!-- 1. Form -->
    <section id="form-screen">
        <form id="agent-form" novalidate>
            <div class="field">
                <label class="block" for="persona">Who are you?</label>
                <select id="persona" name="persona">
                    <option value="Developer">Developer</option>
                    <option value="Data Scientist">Data Scientist</option>
                    <option value="Researcher">Researcher</option>
                    <option value="Student">Student</option>
                </select>
                <div class="hint">Shapes the folder layout Velora proposes.</div>
            </div>
            <div class="field">
                <label class="block" for="painPoints">What are your main pain points?</label>
                <textarea id="painPoints" name="painPoints" maxlength="2000"
                    placeholder="e.g. messy code structure, no clear organization, missing documentation"></textarea>
                <div class="hint">Separate items with commas.</div>
            </div>
            <div class="field">
                <label class="block" for="useCases">What do you want to achieve?</label>
                <textarea id="useCases" name="useCases" maxlength="2000"
                    placeholder="e.g. better code organization, clear documentation, a src/ layout"></textarea>
                <div class="hint">Separate items with commas.</div>
            </div>
            <div class="field">
                <label class="block" for="successMetrics">How will you measure success?</label>
                <textarea id="successMetrics" name="successMetrics" maxlength="2000"
                    placeholder="e.g. new developers can find their way around in minutes"></textarea>
            </div>
            <button type="submit" id="start" class="wide">
                <span id="start-label">Plan the restructure</span><span class="shortcut" id="start-shortcut">Ctrl+Enter</span>
            </button>
        </form>
    </section>

    <!-- 2. Plan review -->
    <section id="review-screen" hidden>
        <h2>Review the plan</h2>
        <p class="muted">Nothing has changed yet. Edit any destination, keep files where they are, then apply.</p>
        <div class="chips" id="review-chips"></div>
        <ul class="messages" id="review-messages"></ul>
        <fieldset>
            <legend>Where should the result go?</legend>
            <label class="mode"><input type="radio" name="mode" value="copy" checked>
                <span>Copy to <code>structured_project/</code><small>Your original files stay untouched.</small></span></label>
            <label class="mode"><input type="radio" name="mode" value="git" id="mode-git">
                <span>Restructure in place on a new git branch<small id="git-note">Moves keep their history; one commit; undo deletes the branch.</small></span></label>
        </fieldset>
        <div class="toolbar">
            <input type="text" id="filter" placeholder="Filter files…" aria-label="Filter files">
            <label><input type="checkbox" id="show-unchanged"> Show files that stay in place</label>
        </div>
        <div id="plan-table"></div>
        <div class="actions">
            <button type="button" class="secondary" id="back">Back</button>
            <span class="spacer"></span>
            <button type="button" id="apply">Apply plan</button>
        </div>
    </section>

    <!-- 3. Result -->
    <section id="done-screen" hidden>
        <h2 id="done-title">Done</h2>
        <div class="chips" id="done-chips"></div>
        <ul class="done-details" id="done-details"></ul>
        <div class="verify" id="verify">
            <h3>Verification <span class="chip" id="verify-badge"></span></h3>
            <p class="muted" id="verify-summary"></p>
            <table id="verify-table" hidden>
                <thead><tr><th>Check</th><th class="num">Before</th><th class="num">After</th><th class="num">New</th></tr></thead>
                <tbody id="verify-rows"></tbody>
            </table>
            <ul class="messages" id="verify-problems"></ul>
            <ul class="messages" id="verify-repairs"></ul>
        </div>
        <div class="actions">
            <button type="button" id="review-changes">Review changes</button>
            <button type="button" class="secondary" id="reveal">Reveal in Explorer</button>
            <button type="button" class="secondary" id="undo">Undo</button>
            <span class="spacer"></span>
            <button type="button" class="secondary" id="restart">Start over</button>
        </div>
    </section>

    <div class="status" id="status" role="status" aria-live="polite">
        <span id="status-icon"></span><span id="status-text"></span>
    </div>
</main>

<script nonce="${nonce}">
(function () {
    const vscode = acquireVsCodeApi();
    const $ = id => document.getElementById(id);
    const screens = { form: $('form-screen'), review: $('review-screen'), done: $('done-screen') };
    const fieldIds = ['persona', 'painPoints', 'useCases', 'successMetrics'];
    const fields = fieldIds.map(id => $(id));
    let running = false;
    let plan = null;
    let rows = [];   // {source, planned, input, keep, row}

    $('start-shortcut').textContent = navigator.platform.toUpperCase().includes('MAC') ? 'Cmd+Enter' : 'Ctrl+Enter';

    // Restore the last answers (kept per panel by VS Code).
    const saved = vscode.getState() || {};
    fields.forEach(field => { if (saved[field.id]) { field.value = saved[field.id]; } });
    function saveState() {
        const state = {};
        fields.forEach(field => { state[field.id] = field.value; });
        vscode.setState(state);
    }
    function autoResize(textarea) { textarea.style.height = 'auto'; textarea.style.height = textarea.scrollHeight + 'px'; }
    document.querySelectorAll('textarea').forEach(t => {
        t.addEventListener('input', () => { autoResize(t); saveState(); });
        autoResize(t);
    });
    $('persona').addEventListener('change', saveState);

    function el(tag, props, children) {
        const node = document.createElement(tag);
        Object.entries(props || {}).forEach(([k, v]) => {
            if (k === 'text') { node.textContent = v; }
            else if (k === 'className') { node.className = v; }
            else { node.setAttribute(k, v); }
        });
        (children || []).forEach(c => node.appendChild(c));
        return node;
    }
    function show(name) { Object.entries(screens).forEach(([k, s]) => { s.hidden = k !== name; }); }
    function showStatus(kind, text) {
        const status = $('status');
        status.className = 'status visible' + (kind === 'running' ? '' : ' ' + kind);
        $('status-icon').className = kind === 'running' ? 'spinner' : '';
        $('status-icon').textContent = kind === 'success' ? '✅' : kind === 'error' || kind === 'warn' ? '⚠️' : kind === 'info' ? 'ℹ️' : '';
        $('status-text').textContent = text;
    }
    function hideStatus() { $('status').className = 'status'; }
    function setRunning(value, step) {
        running = value;
        document.querySelectorAll('button, input, select, textarea').forEach(n => { n.disabled = value; });
        if (value) { showStatus('running', (step || 'Working') + '… Follow along in the "Velora AI Agent" output panel.'); }
        else if (plan) { refreshGitOption(); }
    }

    // --- 1. Form ---------------------------------------------------------------
    function submit() {
        if (running || screens.form.hidden) { return; }
        const data = {};
        fields.forEach(field => { data[field.id] = field.value.trim(); });
        if (!data.painPoints || !data.useCases || !data.successMetrics) {
            showStatus('error', 'Please fill in all fields.');
            return;
        }
        saveState();
        vscode.postMessage({ command: 'submit', data });
    }
    $('agent-form').addEventListener('submit', e => { e.preventDefault(); submit(); });
    document.addEventListener('keydown', e => {
        if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); submit(); }
    });

    // --- 2. Review -------------------------------------------------------------
    function refreshGitOption() {
        const git = plan.git || {};
        const gitRadio = $('mode-git');
        gitRadio.disabled = !git.clean;
        $('git-note').textContent = git.clean
            ? 'Creates a new branch from "' + git.branch + '"; moves keep their history; one commit; undo deletes the branch.'
            : 'Not available: ' + (git.reason || 'not a git repository.');
        if (!git.clean && gitRadio.checked) { document.querySelector('input[name=mode][value=copy]').checked = true; }
    }

    function renderPlan(p) {
        plan = p;
        const chips = $('review-chips');
        chips.textContent = '';
        const moving = Object.entries(p.fileMapping).filter(([s, d]) => s !== d).length;
        const items = [
            moving + ' of ' + Object.keys(p.fileMapping).length + ' files move',
            p.healthBefore ? 'Health now ' + p.healthBefore.score + '/100' : null,
            p.source === 'ai' ? 'Planned with AI (' + p.usage.totalTokens + ' tokens)'
                : p.source === 'rules' ? 'Placed by rules (no AI needed)' : 'Planned offline (no AI)',
            p.gitignored ? p.gitignored + ' gitignored file(s) not copied' : null,
        ];
        items.filter(Boolean).forEach(text => chips.appendChild(el('span', { className: 'chip', text })));

        const messages = $('review-messages');
        messages.textContent = '';
        (p.warnings || []).forEach(w => messages.appendChild(el('li', { className: 'warn', text: w + ' Velora will update this path.' })));
        (p.notes || []).forEach(n => messages.appendChild(el('li', { text: n })));

        refreshGitOption();
        buildRows();
        show('review');
        hideStatus();
    }

    function buildRows() {
        const table = $('plan-table');
        table.textContent = '';
        rows = [];
        const byFolder = {};
        Object.entries(plan.fileMapping).sort().forEach(([source, dest]) => {
            const folder = dest.includes('/') ? dest.slice(0, dest.lastIndexOf('/')) : '(project root)';
            (byFolder[folder] = byFolder[folder] || []).push([source, dest]);
        });
        Object.keys(byFolder).sort().forEach(folder => {
            const reason = (plan.reasons || {})[folder] || '';
            const summary = el('summary', {}, [document.createTextNode(folder + '/ '),
                el('span', { className: 'muted', text: '(' + byFolder[folder].length + ')' + (reason ? ' — ' + reason : '') })]);
            const details = el('details', { className: 'folder', open: '' }, [summary]);
            byFolder[folder].forEach(([source, dest]) => {
                const keep = el('input', { type: 'checkbox', title: 'Keep in its current place' });
                const input = el('input', { type: 'text', value: dest, 'aria-label': 'New path for ' + source });
                const row = el('div', { className: 'row' }, [keep, el('span', { className: 'from', text: source, title: source }),
                    el('span', { className: 'arrow', text: '→' }), input]);
                const entry = { source, planned: dest, input, keep, row, details };
                keep.addEventListener('change', () => {
                    input.value = keep.checked ? source : dest;
                    input.disabled = keep.checked;
                    markEdited(entry);
                });
                input.addEventListener('input', () => markEdited(entry));
                rows.push(entry);
                details.appendChild(row);
            });
            table.appendChild(details);
        });
        applyFilter();
    }

    function markEdited(entry) { entry.row.classList.toggle('edited', entry.input.value.trim() !== entry.planned); }

    function applyFilter() {
        const query = $('filter').value.trim().toLowerCase();
        const showUnchanged = $('show-unchanged').checked;
        rows.forEach(r => {
            const matches = !query || r.source.toLowerCase().includes(query) || r.input.value.toLowerCase().includes(query);
            const moves = r.source !== r.planned || r.row.classList.contains('edited');
            r.row.hidden = !(matches && (showUnchanged || moves));
        });
        document.querySelectorAll('details.folder').forEach(d => {
            d.hidden = !Array.from(d.querySelectorAll('.row')).some(r => !r.hidden);
        });
    }
    $('filter').addEventListener('input', applyFilter);
    $('show-unchanged').addEventListener('change', applyFilter);

    $('back').addEventListener('click', () => { show('form'); hideStatus(); });
    $('apply').addEventListener('click', () => {
        if (running || !plan) { return; }
        const mapping = {};
        for (const r of rows) {
            const value = r.input.value.trim();
            if (!value) { showStatus('error', 'Every file needs a destination: ' + r.source); r.input.focus(); return; }
            mapping[r.source] = value;
        }
        const mode = document.querySelector('input[name=mode]:checked').value;
        vscode.postMessage({ command: 'approve', mapping, mode });
    });

    // --- 3. Result -------------------------------------------------------------
    function renderDone(r) {
        $('done-title').textContent = r.mode === 'git' ? 'Restructured on branch ' + r.branch : 'Restructured into structured_project/';
        const chips = $('done-chips');
        chips.textContent = '';
        [
            r.health ? 'Health ' + r.health.before + ' → ' + r.health.after : null,
            r.offline ? 'No AI used' : 'AI: ' + r.usage.totalTokens + ' tokens',
            r.issues.length ? r.issues.length + ' smoke-test issue(s)' : null,
        ].filter(Boolean).forEach(text => chips.appendChild(el('span', { className: 'chip', text })));
        const details = $('done-details');
        details.textContent = '';
        const moved = r.changes.filter(c => c.from !== c.to).length;
        const rw = r.rewrites || {};
        [
            moved + ' file(s) moved' + (r.mode === 'git' ? ' (recorded as renames in commit ' + (r.commit || '').slice(0, 8) + ')' : ''),
            'Rewrote ' + (rw.pythonFiles || 0) + ' Python file(s), ' + (rw.notebooks || 0) + ' notebook(s), '
                + (rw.configFiles || 0) + ' config file(s) and ' + (rw.dataPaths || 0) + ' data-file path(s)',
            'Wrote README.md and PROJECT_WORKFLOW.md',
            generatedLine(r.generated || []),
        ].filter(Boolean).concat((rw.warnings || []).slice(0, 5)).concat(r.issues.slice(0, 5))
            .forEach(text => details.appendChild(el('li', { text })));
        $('reveal').hidden = r.mode === 'git';
        renderVerification(r.verification);
        show('done');
        const v = r.verification || {};
        if (v.passed === false) {
            showStatus('warn', 'Done, but verification found ' + v.newErrors + ' new problem(s). Fix them, or undo.');
        } else {
            showStatus('success', 'Done. Review the changes, or undo if you do not like the result.');
        }
    }

    function generatedLine(files) {
        const created = files.filter(f => f.status === 'created').map(f => f.path);
        const kept = files.filter(f => f.status === 'kept').map(f => f.path);
        if (!created.length && !kept.length) { return null; }
        return (created.length ? 'Generated ' + created.join(', ') : '')
            + (created.length && kept.length ? '; ' : '')
            + (kept.length ? 'kept your ' + kept.join(', ') : '');
    }

    function renderVerification(v) {
        v = v || { passed: null };
        const badge = $('verify-badge');
        badge.className = 'chip' + (v.passed === true ? ' ok' : v.passed === false ? ' bad' : '');
        badge.textContent = v.passed === true ? 'passed' : v.passed === false ? (v.newErrors + ' new problem(s)') : 'not run';
        const fixed = v.fixed ? ' ' + v.fixed + ' existing problem(s) went away.' : '';
        $('verify-summary').textContent = v.passed === null || v.passed === undefined
            ? 'Verification did not run' + (v.error ? ': ' + v.error : '') + '.'
            : 'The same checks ran on your original project and on the result; only new problems count.' + fixed;
        const tbody = $('verify-rows');
        tbody.textContent = '';
        (v.checks || []).forEach(c => {
            const skipped = c.status === 'skipped';
            const row = el('tr', { className: c.status, title: skipped ? c.detail : '' }, [
                el('td', { text: c.label + (skipped ? ' (' + c.detail + ')' : '') }),
                el('td', { className: 'num', text: skipped ? '' : String(c.before) }),
                el('td', { className: 'num', text: skipped ? '' : String(c.after) }),
                el('td', { className: 'num', text: skipped ? '' : String(c.new) }),
            ]);
            tbody.appendChild(row);
        });
        $('verify-table').hidden = !(v.checks || []).length;
        const problems = $('verify-problems');
        problems.textContent = '';
        (v.newProblems || []).slice(0, 15).forEach(p => {
            const open = el('button', { type: 'button', className: 'link', text: p.message });
            open.addEventListener('click', () => vscode.postMessage({ command: 'open-problem', path: p.path, line: p.line }));
            problems.appendChild(el('li', { className: p.severity === 'error' ? '' : 'warn' }, [open]));
        });
        if ((v.newProblems || []).length > 15) {
            problems.appendChild(el('li', { text: '… and ' + (v.newProblems.length - 15) + ' more in the output panel' }));
        }
        const repairs = $('verify-repairs');
        repairs.textContent = '';
        (v.repairs || []).forEach(r => repairs.appendChild(el('li', {
            text: 'Repaired ' + r.path + ':' + r.line + ': ' + r.statement + ' → ' + r.target
                + (r.source === 'ai' ? ' (chosen by AI)' : '') })));
        (v.notes || []).forEach(n => repairs.appendChild(el('li', { className: 'warn', text: n })));
    }

    $('review-changes').addEventListener('click', () => vscode.postMessage({ command: 'review' }));
    $('reveal').addEventListener('click', () => vscode.postMessage({ command: 'reveal' }));
    $('undo').addEventListener('click', () => vscode.postMessage({ command: 'undo' }));
    $('restart').addEventListener('click', () => { plan = null; show('form'); hideStatus(); });

    window.addEventListener('message', event => {
        const message = event.data;
        if (message.command === 'set-running') {
            setRunning(message.running, message.step);
            if (!message.running) { hideStatus(); }
        } else if (message.command === 'validation-error') {
            showStatus('error', message.message);
        } else if (message.command === 'plan-ready') {
            setRunning(false);
            renderPlan(message.plan);
            const gitRadio = $('mode-git');
            const preferGit = message.defaultMode === 'git' && !gitRadio.disabled;
            document.querySelector('input[name=mode][value=' + (preferGit ? 'git' : 'copy') + ']').checked = true;
        } else if (message.command === 'run-finished') {
            setRunning(false);
            const outcome = message.outcome;
            if (outcome.status === 'success' && outcome.result && outcome.result.runId) {
                renderDone(outcome.result);
            } else if (outcome.status === 'cancelled') {
                showStatus('info', 'Cancelled.');
            } else if (outcome.status === 'error') {
                showStatus('error', outcome.message);
            }
        } else if (message.command === 'verified') {
            setRunning(false);
            renderVerification(message.verification);
            showStatus(message.verification.passed ? 'success' : 'warn',
                message.verification.passed ? 'Verified again: no new problems.'
                    : 'Verified again: ' + message.verification.newErrors + ' new problem(s).');
        } else if (message.command === 'notice') {
            setRunning(false);
            showStatus(message.kind, message.message);
        } else if (message.command === 'undone') {
            setRunning(false);
            plan = null;
            show('form');
            showStatus('info', 'Undone: ' + message.detail);
        }
    });

    vscode.postMessage({ command: 'ready' });
}());
</script>
</body>
</html>`;
}
