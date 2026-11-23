// src/extension.ts
import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import { getApiKey, getOpenAIKey, promptForApiKey, promptForOpenAIKey } from './apiKey';
import { editorModelsAvailable } from './editorModels';
import { McpRegistration, setUpMcpServer } from './mcp';
import {
    ApplyMode, ApplyResult, Outcome, OUTPUT_DIR_NAME, OUTPUT_MARKER, PlanResult, applyPlan, describeVerification,
    isOffline, parseAgentInput, parseEditedMapping, planProject, provider, resolveInside, undoRun, verifyRun,
} from './agentRunner';
import { migrateLegacySettings } from './settings';
import { getWebviewContent } from './webview';

let outputChannel: vscode.OutputChannel;
let currentPanel: vscode.WebviewPanel | undefined;
let isRunning = false;

/** The plan being reviewed, and the last applied run (for diffs and undo). */
let pending: { projectPath: string; plan: PlanResult; apiKey: string | undefined } | undefined;
let lastRun: { projectPath: string; result: ApplyResult } | undefined;

/** Velora 1.x command IDs, still registered so existing keybindings keep working. */
const LEGACY_COMMANDS: Record<string, string> = {
    'ai-project-refactorer.start': 'velora.start',
    'ai-project-refactorer.setApiKey': 'velora.setApiKey',
};

export function activate(context: vscode.ExtensionContext) {
    outputChannel = vscode.window.createOutputChannel('Velora AI Agent');
    const mcp = new McpRegistration(context);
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
    };
    context.subscriptions.push(outputChannel);
    for (const [id, handler] of Object.entries(commands)) {
        context.subscriptions.push(vscode.commands.registerCommand(id, handler));
    }
    for (const [legacyId, id] of Object.entries(LEGACY_COMMANDS)) {
        context.subscriptions.push(vscode.commands.registerCommand(legacyId, () => vscode.commands.executeCommand(id)));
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
    try {
        return await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title, cancellable }, task);
    } catch (error) {
        return { status: 'error', message: error instanceof Error ? error.message : String(error) };
    } finally {
        isRunning = false;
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
        postToPanel({ command: 'plan-ready', plan: outcome.result });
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
        case 'editor':
            if (!editorModelsAvailable()) {
                vscode.window.showErrorMessage('Velora: this editor does not offer its AI models to extensions. '
                    + 'Set "Velora: Provider" to gemini, openaiCompatible or offline.');
                return null;
            }
            return undefined;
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
    const projectPath = lastRun?.projectPath ?? (await pickProjectFolder());
    if (!projectPath) {
        return;
    }
    const detail = lastRun?.result.mode === 'git'
        ? `Switches back to "${lastRun.result.originalBranch}" and deletes branch "${lastRun.result.branch}".`
        : `Deletes the "${OUTPUT_DIR_NAME}" folder Velora created. Your original files are not touched.`;
    const choice = await vscode.window.showWarningMessage('Undo the last Velora run?', { modal: true, detail }, 'Undo');
    if (choice !== 'Undo') {
        return;
    }
    const outcome = await withBusy('Velora: undoing', false,
        (progress, token) => undoRun(context, outputChannel, projectPath, lastRun?.result.runId, progress, token));
    if (outcome.status === 'success') {
        lastRun = undefined;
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

export function deactivate() {
    // Disposables registered in activate() are cleaned up by VS Code.
}
