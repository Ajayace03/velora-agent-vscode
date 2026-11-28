// src/extension.ts
import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import { getApiKey, getOpenAIKey, promptForApiKey, promptForOpenAIKey } from './apiKey';
import { editorModelCount, editorModelsAvailable, noEditorModelsMessage } from './editorModels';
import { McpRegistration, setUpMcpServer } from './mcp';
import {
    ApplyMode, ApplyResult, Outcome, OUTPUT_DIR_NAME, OUTPUT_MARKER, PlanResult, applyPlan, defaultMode,
    describeDocsUpdate, describeVerification, isOffline, parseAgentInput, parseEditedMapping, planProject, provider,
    resolveInside, syncProject, undoRun, updateDocs, verifyRun,
} from './agentRunner';
import { StatusBar } from './statusBar';
import { migrateLegacySettings } from './settings';
import { getWebviewContent } from './webview';

let outputChannel: vscode.OutputChannel;
let currentPanel: vscode.WebviewPanel | undefined;
let isRunning = false;

/** The plan being reviewed, and the last applied run (for diffs and undo). */
let pending: { projectPath: string; plan: PlanResult; apiKey: string | undefined } | undefined;
let lastRun: { projectPath: string; result: ApplyResult } | undefined;
/** The last run of any kind this session (restructure, sync, docs update): what Undo undoes. */
let lastUndoable: { projectPath: string; runId: string; detail: string } | undefined;
let statusBar: StatusBar | undefined;

export const WALKTHROUGH_ID = 'velora.gettingStarted';

/** Velora 1.x command IDs, still registered so existing keybindings keep working. */
const LEGACY_COMMANDS: Record<string, string> = {
    'ai-project-refactorer.start': 'velora.start',
    'ai-project-refactorer.setApiKey': 'velora.setApiKey',
};

export function activate(context: vscode.ExtensionContext) {
    outputChannel = vscode.window.createOutputChannel('Velora AI Agent');
    const mcp = new McpRegistration(context, line => outputChannel.appendLine(line));
    context.subscriptions.push(mcp);
    const commands: Record<string, () => unknown> = {
        'velora.start': () => showPanel(context),
        'velora.setApiKey': async () => {
            if (await promptForApiKey(context, true)) {
                vscode.window.showInformationMessage('Velora: Google API key saved.');
            }
        },
        'velora.undo': () => handleUndo(context),
        'velora.reviewChanges': () => reviewChanges(),
        'velora.verify': () => handleVerify(context),
        'velora.setupMcp': () => setUpMcpServer(context, outputChannel, mcp),
        'velora.setOpenAIKey': () => promptForOpenAIKey(context),
        'velora.updateDocs': () => handleUpdateDocs(context),
        'velora.sync': () => handleSync(context),
        'velora.openWalkthrough': () => vscode.commands.executeCommand(
            'workbench.action.openWalkthrough', `${context.extension.id}#${WALKTHROUGH_ID}`, false),
    };
    context.subscriptions.push(outputChannel);
    for (const [id, handler] of Object.entries(commands)) {
        context.subscriptions.push(vscode.commands.registerCommand(id, handler));
    }
    for (const [legacyId, id] of Object.entries(LEGACY_COMMANDS)) {
        context.subscriptions.push(vscode.commands.registerCommand(legacyId, () => vscode.commands.executeCommand(id)));
    }

    statusBar = new StatusBar();
    context.subscriptions.push(statusBar);

    // First install: show the getting-started walkthrough once (never during tests).
    if (!context.globalState.get<boolean>('velora.walkthroughShown') && context.extensionMode !== vscode.ExtensionMode.Test) {
        void context.globalState.update('velora.walkthroughShown', true);
        void vscode.commands.executeCommand('velora.openWalkthrough');
    }

    // Move `ai-project-refactorer.*` settings to `velora.*` (runs in the background).
    void migrateLegacySettings().then(moved => {
        if (moved.length) {
            outputChannel.appendLine(`Moved settings to the "velora" section: ${[...new Set(moved)].join(', ')}`);
        }
    });
}

function postToPanel(message: unknown) {
    currentPanel?.webview.postMessage(message);
}

function showPanel(context: vscode.ExtensionContext) {
    if (currentPanel) {
        currentPanel.reveal(vscode.ViewColumn.One);
        return;
    }
    currentPanel = vscode.window.createWebviewPanel(
        'aiProjectRefactorer',
        'Velora AI Agent',
        vscode.ViewColumn.One,
        { enableScripts: true, retainContextWhenHidden: true, localResourceRoots: [] },
    );
    currentPanel.iconPath = vscode.Uri.joinPath(context.extensionUri, 'images', 'icon.png');
    currentPanel.webview.html = getWebviewContent(currentPanel.webview);
    currentPanel.onDidDispose(() => { currentPanel = undefined; }, undefined, context.subscriptions);
    currentPanel.webview.onDidReceiveMessage(async message => {
        switch (message?.command) {
            case 'ready':
                postToPanel({ command: 'set-running', running: isRunning });
                break;
            case 'submit':
                await handlePlan(context, message.data);
                break;
            case 'approve':
                await handleApply(context, message.mapping, message.mode);
                break;
            case 'undo':
                await handleUndo(context);
                break;
            case 'review':
                await reviewChanges();
                break;
            case 'open-problem':
                await openProblem(message.path, message.line);
                break;
            case 'reveal':
                if (lastRun) {
                    await vscode.commands.executeCommand('revealInExplorer', vscode.Uri.file(lastRun.result.outputPath));
                }
                break;
        }
    }, undefined, context.subscriptions);
}

async function pickProjectFolder(): Promise<string | undefined> {
    const folders = vscode.workspace.workspaceFolders;
    if (!folders?.length) {
        vscode.window.showErrorMessage('Velora: open your project folder first (File > Open Folder).');
        return undefined;
    }
    if (folders.length === 1) {
        return folders[0].uri.fsPath;
    }
    const folder = await vscode.window.showWorkspaceFolderPick({ placeHolder: 'Which project should Velora restructure?' });
    return folder?.uri.fsPath;
}

/** Confirms replacing an earlier Velora output; refuses to touch any other folder. */
async function confirmOutputFolder(projectPath: string): Promise<boolean> {
    const outputDir = path.join(projectPath, OUTPUT_DIR_NAME);
    if (!fs.existsSync(outputDir) || fs.readdirSync(outputDir).length === 0) {
        return true;
    }
    if (!fs.existsSync(path.join(outputDir, OUTPUT_MARKER))) {
        vscode.window.showErrorMessage(
            `Velora: "${OUTPUT_DIR_NAME}" already exists in this project and was not created by Velora. ` +
            'Rename or move it, then run again.');
        return false;
    }
    const choice = await vscode.window.showWarningMessage(
        `Replace the previous Velora output in "${OUTPUT_DIR_NAME}"?`,
        { modal: true, detail: 'Your original project files are not changed.' },
        'Replace');
    return choice === 'Replace';
}

async function withBusy<T>(title: string, cancellable: boolean,
    task: (progress: vscode.Progress<{ message?: string }>, token: vscode.CancellationToken) => Promise<Outcome<T>>,
): Promise<Outcome<T>> {
    isRunning = true;
    postToPanel({ command: 'set-running', running: true, step: title });
    statusBar?.busy(title);
    try {
        return await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title, cancellable }, task);
    } catch (error) {
        return { status: 'error', message: error instanceof Error ? error.message : String(error) };
    } finally {
        isRunning = false;
        statusBar?.idle();
        postToPanel({ command: 'set-running', running: false });   // never leave the panel "working"
    }
}

/** Step 1: plan (nothing is changed) and show the plan for review. */
async function handlePlan(context: vscode.ExtensionContext, data: unknown) {
    if (isRunning) {
        vscode.window.showWarningMessage('Velora is already running.');
        return;
    }
    const input = parseAgentInput(data);
    if (typeof input === 'string') {
        postToPanel({ command: 'validation-error', message: input });
        return;
    }
    if (!vscode.workspace.isTrusted) {
        vscode.window.showErrorMessage('Velora: trust this workspace first. The agent reads and copies its files.');
        return;
    }
    const projectPath = await pickProjectFolder();
    if (!projectPath) {
        return;
    }
    const apiKey = await keyForProvider(context);
    if (apiKey === null) {
        return;
    }

    const outcome = await withBusy('Velora: planning', true,
        (progress, token) => planProject(context, outputChannel, projectPath, input, apiKey, progress, token));
    if (outcome.status === 'success') {
        pending = { projectPath, plan: outcome.result, apiKey };
        postToPanel({ command: 'plan-ready', plan: outcome.result, defaultMode: defaultMode() });
    } else {
        postToPanel({ command: 'run-finished', outcome });
        notifyFailure(outcome);
    }
}

/** Step 2: apply the reviewed (possibly edited) plan. */
async function handleApply(context: vscode.ExtensionContext, data: unknown, modeValue: unknown) {
    if (isRunning || !pending) {
        return;
    }
    const mode: ApplyMode = modeValue === 'git' ? 'git' : 'copy';
    const mapping = parseEditedMapping(data, pending.plan.fileMapping);
    if (typeof mapping === 'string') {
        postToPanel({ command: 'validation-error', message: mapping });
        return;
    }
    const { projectPath, plan, apiKey } = pending;
    if (mode === 'git' && !plan.git.clean) {
        vscode.window.showErrorMessage(`Velora: git-branch mode is not available. ${plan.git.reason ?? ''}`);
        return;
    }
    if (mode === 'copy' && !(await confirmOutputFolder(projectPath))) {
        return;
    }
    const edited = Object.keys(mapping).some(source => mapping[source] !== plan.fileMapping[source]);
    // Git mode changes files in place: do not offer cancel half-way (undo is available afterwards).
    const outcome = await withBusy('Velora: restructuring', mode === 'copy',
        (progress, token) => applyPlan(context, outputChannel, projectPath, plan.planId, edited ? mapping : undefined,
            mode, apiKey, progress, token));
    if (outcome.status === 'success') {
        pending = undefined;
        lastRun = { projectPath, result: outcome.result };
        const r = outcome.result;
        rememberUndo(projectPath, r.runId, r.mode === 'git'
            ? `Switches back to "${r.originalBranch}" and deletes branch "${r.branch}".`
            : `Deletes the "${OUTPUT_DIR_NAME}" folder Velora created. Your original files are not touched.`);
        statusBar?.showRun(r);
    }
    postToPanel({ command: 'run-finished', outcome });
    if (outcome.status === 'success') {
        const r = outcome.result;
        const where = r.mode === 'git' ? `branch "${r.branch}"` : `"${OUTPUT_DIR_NAME}"`;
        const health = r.health ? ` Health score ${r.health.before} → ${r.health.after}.` : '';
        const text = `Velora finished! Your restructured project is on ${where}.${health} ${describeVerification(r.verification)}`;
        const choice = r.verification?.passed === false
            ? await vscode.window.showWarningMessage(text, 'Review Changes', 'Undo')
            : await vscode.window.showInformationMessage(text, 'Review Changes', 'Undo');
        if (choice === 'Review Changes') {
            await reviewChanges();
        } else if (choice === 'Undo') {
            await handleUndo(context);
        }
    } else {
        notifyFailure(outcome);
    }
}

/**
 * The key the configured provider needs: the Gemini key, the optional OpenAI-compatible
 * key, or none (offline, editor models). null when the provider is not usable yet (a
 * message says how to fix it).
 */
async function keyForProvider(context: vscode.ExtensionContext): Promise<string | undefined | null> {
    const config = vscode.workspace.getConfiguration('velora');
    switch (provider()) {
        case 'offline':
            return undefined;
        case 'editor': {
            if (editorModelsAvailable() && (await editorModelCount()) > 0) {
                return undefined;
            }
            const choice = await vscode.window.showWarningMessage(`Velora: ${noEditorModelsMessage()}`,
                'Switch to offline', 'Set Up MCP Server');
            if (choice === 'Switch to offline') {
                await config.update('provider', 'offline', vscode.ConfigurationTarget.Global);
                return undefined;          // runs now, offline (no AI, no key)
            }
            if (choice === 'Set Up MCP Server') {
                void vscode.commands.executeCommand('velora.setupMcp');
            }
            return null;
        }
        case 'openaiCompatible':
            if (!(config.get<string>('openaiCompatible.baseUrl') ?? '').trim()
                || !(config.get<string>('openaiCompatible.model') ?? '').trim()) {
                vscode.window.showErrorMessage('Velora: set "velora.openaiCompatible.baseUrl" (e.g. '
                    + 'http://localhost:11434/v1 for Ollama) and "velora.openaiCompatible.model" first.');
                return null;
            }
            return getOpenAIKey(context);
        default: {
            const key = await getApiKey(context);
            if (!key) {
                vscode.window.showErrorMessage('Velora needs a Google Gemini API key. Run "Velora: Set Google API Key", '
                    + 'or set "Velora: Provider" to offline to restructure without AI.');
                return null;
            }
            return key;
        }
    }
}

function notifyFailure(outcome: Outcome<unknown>) {
    if (outcome.status === 'cancelled') {
        vscode.window.showInformationMessage('Velora was cancelled.');
    } else if (outcome.status === 'error') {
        vscode.window.showErrorMessage(`Velora: ${outcome.message}`);
    }
}

/** Undo the last run: removes the output folder or deletes the git branch. */
async function handleUndo(context: vscode.ExtensionContext) {
    if (isRunning) {
        return;
    }
    const target = lastUndoable;
    const projectPath = target?.projectPath ?? (await pickProjectFolder());
    if (!projectPath) {
        return;
    }
    const detail = target?.detail ?? 'Undoes the last Velora run in this project (a restructure, sync or docs update).';
    const choice = await vscode.window.showWarningMessage('Undo the last Velora run?', { modal: true, detail }, 'Undo');
    if (choice !== 'Undo') {
        return;
    }
    const outcome = await withBusy('Velora: undoing', false,
        (progress, token) => undoRun(context, outputChannel, projectPath, target?.runId, progress, token));
    if (outcome.status === 'success') {
        if (!target || target.runId === lastRun?.result.runId) {
            lastRun = undefined;
        }
        lastUndoable = undefined;
        statusBar?.showText('$(discard) Velora: undone', outcome.result.detail);
        postToPanel({ command: 'undone', detail: outcome.result.detail });
        vscode.window.showInformationMessage(`Velora: ${outcome.result.detail}`);
    } else {
        postToPanel({ command: 'set-running', running: false });
        notifyFailure(outcome);
    }
}

/** Check the last run's result again (after you edited it, or with other verify settings). */
async function handleVerify(context: vscode.ExtensionContext) {
    if (isRunning) {
        return;
    }
    const projectPath = lastRun?.projectPath ?? (await pickProjectFolder());
    if (!projectPath) {
        return;
    }
    const outcome = await withBusy('Velora: verifying', true,
        (progress, token) => verifyRun(context, outputChannel, projectPath, lastRun?.result.runId, progress, token));
    if (outcome.status === 'success') {
        if (lastRun) {
            lastRun.result.verification = outcome.result;
        }
        postToPanel({ command: 'verified', verification: outcome.result });
        const text = `Velora: ${describeVerification(outcome.result)}`;
        void (outcome.result.passed ? vscode.window.showInformationMessage(text) : vscode.window.showWarningMessage(text));
    } else {
        postToPanel({ command: 'set-running', running: false });
        notifyFailure(outcome);
    }
}

/** Opens a file named in a verification problem, at its line (only inside the run's output). */
async function openProblem(relPath: unknown, line: unknown) {
    if (!lastRun || typeof relPath !== 'string') {
        return;
    }
    const file = resolveInside(lastRun.result.outputPath, relPath);
    if (!file || !fs.existsSync(file)) {
        return;
    }
    const lineNumber = typeof line === 'number' && line > 0 ? line - 1 : 0;
    const document = await vscode.workspace.openTextDocument(vscode.Uri.file(file));
    const position = new vscode.Position(lineNumber, 0);
    await vscode.window.showTextDocument(document, { selection: new vscode.Range(position, position) });
}

/** Side-by-side diffs of every file Velora rewrote (original vs. new location). */
async function reviewChanges() {
    if (!lastRun) {
        vscode.window.showInformationMessage('Velora: no run to review yet.');
        return;
    }
    const { result } = lastRun;
    const rewritten = result.changes.filter(c => c.rewritten && c.original && fs.existsSync(c.original));
    const moved = result.changes.filter(c => !c.rewritten && c.from !== c.to).length;
    if (!rewritten.length) {
        vscode.window.showInformationMessage(`Velora: no file contents changed (${moved} file(s) only moved).`);
        return;
    }
    const pick = await vscode.window.showQuickPick(
        rewritten.map(c => ({
            label: c.to,
            description: (c.from !== c.to ? `from ${c.from}` : 'rewritten in place') + (c.repaired ? ' · imports repaired' : ''),
            change: c,
        })),
        { placeHolder: `${rewritten.length} rewritten file(s), ${moved} moved without changes. Pick one to compare.` });
    if (pick) {
        const left = vscode.Uri.file(pick.change.original!);
        const right = vscode.Uri.file(path.join(result.outputPath, pick.change.to));
        await vscode.commands.executeCommand('vscode.diff', left, right, `${pick.change.from} ↔ ${pick.change.to} (Velora)`);
    }
}

/** A one-line result in the panel's status area (the panel stays usable). */
function notifyPanel(kind: 'success' | 'info' | 'warn' | 'error', message: string) {
    postToPanel({ command: 'notice', kind, message });
}

function rememberUndo(projectPath: string, runId: string, detail: string) {
    lastUndoable = { projectPath, runId, detail };
}

/**
 * The folder to update or sync: the workspace folder, or Velora's restructured copy in it
 * (structured_project/) when there is one.
 */
async function pickTargetFolder(purpose: string): Promise<string | undefined> {
    const base = await pickProjectFolder();
    if (!base) {
        return undefined;
    }
    const copy = path.join(base, OUTPUT_DIR_NAME);
    if (!fs.existsSync(path.join(copy, OUTPUT_MARKER))) {
        return base;
    }
    const pick = await vscode.window.showQuickPick([
        { label: OUTPUT_DIR_NAME, description: "Velora's restructured copy", folder: copy },
        { label: path.basename(base), description: 'this folder', folder: base },
    ], { placeHolder: `Which folder should Velora ${purpose}?`, ignoreFocusOut: true });
    return pick?.folder;
}

/** Rebuilds Velora's docs from the code as it is now. Nothing moves; undo restores the old docs. */
async function handleUpdateDocs(context: vscode.ExtensionContext) {
    if (isRunning) {
        vscode.window.showWarningMessage('Velora is already running.');
        return;
    }
    if (!vscode.workspace.isTrusted) {
        vscode.window.showErrorMessage('Velora: trust this workspace first. Updating the docs reads its files.');
        return;
    }
    const projectPath = await pickTargetFolder('update the docs in');
    if (!projectPath) {
        return;
    }
    const apiKey = await keyForProvider(context);
    if (apiKey === null) {
        return;
    }
    const outcome = await withBusy('Velora: updating docs', true,
        (progress, token) => updateDocs(context, outputChannel, projectPath, apiKey, progress, token));
    if (outcome.status !== 'success') {
        notifyPanel(outcome.status === 'cancelled' ? 'info' : 'error',
            outcome.status === 'cancelled' ? 'Cancelled.' : `Updating the docs failed: ${outcome.message}`);
        notifyFailure(outcome);
        return;
    }
    const r = outcome.result;
    const text = `Velora: ${describeDocsUpdate(r)}`;
    notifyPanel(r.docsCheck.problems.length ? 'warn' : 'success', describeDocsUpdate(r)
        + (r.kept.length ? ` Kept (written or edited by you): ${r.kept.join(', ')}.` : ''));
    statusBar?.showText(r.docsCheck.problems.length ? '$(warning) Velora: docs updated' : '$(book) Velora: docs updated',
        text + (r.kept.length ? ` Kept (written by people): ${r.kept.join(', ')}.` : ''));
    if (!r.runId) {
        vscode.window.showInformationMessage(text);
        return;
    }
    rememberUndo(projectPath, r.runId, `Restores the ${r.created.length + r.updated.length} doc file(s) Velora just wrote `
        + 'to how they were (files you edited since are left alone).');
    const notify = r.docsCheck.problems.length ? vscode.window.showWarningMessage : vscode.window.showInformationMessage;
    const choice = await notify(text, 'Open README', 'Undo');
    if (choice === 'Open README' && fs.existsSync(path.join(projectPath, 'README.md'))) {
        await vscode.commands.executeCommand('markdown.showPreview', vscode.Uri.file(path.join(projectPath, 'README.md')));
    } else if (choice === 'Undo') {
        await handleUndo(context);
    }
}

/** Places new files (loose modules, tests, notebooks, data) in an already-restructured project. */
async function handleSync(context: vscode.ExtensionContext) {
    if (isRunning) {
        vscode.window.showWarningMessage('Velora is already running.');
        return;
    }
    if (!vscode.workspace.isTrusted) {
        vscode.window.showErrorMessage('Velora: trust this workspace first. Sync moves files in it.');
        return;
    }
    const projectPath = await pickTargetFolder('place new files in');
    if (!projectPath) {
        return;
    }
    const planned = await withBusy('Velora: looking for new files', true,
        (progress, token) => syncProject(context, outputChannel, projectPath, true, undefined, progress, token));
    if (planned.status !== 'success') {
        notifyPanel(planned.status === 'cancelled' ? 'info' : 'error',
            planned.status === 'cancelled' ? 'Cancelled.' : `Sync failed: ${planned.message}`);
        notifyFailure(planned);
        return;
    }
    const plan = planned.result;
    const sources = Object.keys(plan.placements);
    if (!sources.length) {
        const text = plan.note || 'Nothing to place: every file is already in the layout.';
        notifyPanel('info', text);
        vscode.window.showInformationMessage(`Velora: ${text}`);
        return;
    }
    const items = sources.map(source => ({
        label: `${source} → ${plan.placements[source]}`, detail: plan.reasons[source], picked: true, source,
    }));
    notifyPanel('info', `Found ${sources.length} new file(s) to place: choose which ones in the list at the top of the window.`);
    const chosen = await vscode.window.showQuickPick(items, {
        canPickMany: true, title: `Velora: place ${sources.length} new file(s)`,
        placeHolder: 'Untick files that should stay where they are, then press Enter (Esc cancels). Imports are rewritten and checked.',
        ignoreFocusOut: true,      // a click elsewhere (e.g. on the panel) must not cancel the sync
    });
    if (!chosen?.length) {
        notifyPanel('info', 'Sync cancelled: nothing was moved.');
        return;
    }
    const placements = Object.fromEntries(chosen.map(item => [item.source, plan.placements[item.source]]));
    const outcome = await withBusy('Velora: placing new files', false,
        (progress, token) => syncProject(context, outputChannel, projectPath, false, placements, progress, token));
    if (outcome.status !== 'success') {
        notifyPanel('error', outcome.status === 'cancelled' ? 'Cancelled.' : `Sync failed: ${outcome.message}`);
        notifyFailure(outcome);
        return;
    }
    const r = outcome.result;
    const count = Object.keys(r.placements).length;
    const where = r.mode === 'git' ? `on branch "${r.branch}"` : 'in place (backed up for undo)';
    if (r.runId) {
        rememberUndo(projectPath, r.runId, r.mode === 'git'
            ? `Switches back to "${r.originalBranch}" and deletes branch "${r.branch}".`
            : `Moves the ${count} file(s) back and restores the files whose imports were rewritten.`);
    }
    const text = `Velora placed ${count} new file(s) ${where}. ${describeVerification(r.verification)}`;
    const failed = r.verification?.passed === false;
    statusBar?.showText(failed ? '$(warning) Velora: synced' : '$(check) Velora: synced', text);
    notifyPanel(failed ? 'warn' : 'success', text);
    const notify = failed ? vscode.window.showWarningMessage : vscode.window.showInformationMessage;
    const choice = await notify(text, 'Update Docs', 'Undo');
    if (choice === 'Update Docs') {
        await handleUpdateDocs(context);
    } else if (choice === 'Undo') {
        await handleUndo(context);
    }
}

export function deactivate() {
    // Disposables registered in activate() are cleaned up by VS Code.
}
